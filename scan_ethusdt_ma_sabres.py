#!/usr/bin/env python3
"""Binance ETHUSDT scanner for MA Sabres-style exit optimization.

This script mirrors the Pine strategy logic at a practical level:
- MA Sabres reversal entries
- optional higher-timeframe trend filter
- initial stop by swing / ATR / wider-of-both
- partial TP1 at R multiple
- ATR runner trailing stop
- optional time exit
- optional HTF flip exit

It fetches Binance Spot klines directly from the public REST API, caches them
locally, scans parameter combinations across 15m/30m/1h/2h/4h, and writes CSV
reports for full results plus the selected best config per timeframe.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import time
import urllib.parse
import urllib.request
import urllib.error
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple


BASE_URLS = [
    "https://api.binance.com/api/v3/klines",
    "https://api1.binance.com/api/v3/klines",
    "https://api2.binance.com/api/v3/klines",
    "https://api3.binance.com/api/v3/klines",
]
INTERVAL_MS = {
    "15m": 15 * 60 * 1000,
    "30m": 30 * 60 * 1000,
    "1h": 60 * 60 * 1000,
    "2h": 2 * 60 * 60 * 1000,
    "4h": 4 * 60 * 60 * 1000,
    "1d": 24 * 60 * 60 * 1000,
}
DEFAULT_HTF_MAP = {
    "15m": "1h",
    "30m": "2h",
    "1h": "4h",
    "2h": "4h",
    "4h": "1d",
}


@dataclass
class Bar:
    open_time: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    close_time: int


@dataclass
class StrategyParams:
    interval: str
    htf_interval: str
    ma_type: str
    ma_len: int
    trend_bars: int
    use_htf_filter: bool
    htf_len: int
    stop_mode: str
    swing_lookback: int
    initial_atr_mult: float
    tp1_qty_pct: float
    tp1_r_multiple: float
    trail_atr_mult: float
    use_time_exit: bool
    max_bars_in_trade: int
    close_on_htf_flip: bool
    reverse_on_signal: bool
    fee_rate: float


@dataclass
class Trade:
    direction: int
    entry_time: int
    exit_time: int
    entry_price: float
    exit_price: float
    return_pct: float
    exit_reason: str
    bars_held: int


@dataclass
class BacktestMetrics:
    timeframe: str
    split: str
    ma_type: str
    ma_len: int
    trend_bars: int
    use_htf_filter: bool
    htf_interval: str
    htf_len: int
    stop_mode: str
    swing_lookback: int
    initial_atr_mult: float
    tp1_qty_pct: float
    tp1_r_multiple: float
    trail_atr_mult: float
    use_time_exit: bool
    max_bars_in_trade: int
    close_on_htf_flip: bool
    reverse_on_signal: bool
    fee_rate: float
    bars: int
    trades: int
    win_rate_pct: float
    net_return_pct: float
    avg_trade_pct: float
    profit_factor: float
    max_drawdown_pct: float
    exposure_pct: float
    buy_hold_return_pct: float


@dataclass
class BacktestResult:
    metrics: BacktestMetrics
    trades: List[Trade]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Scan MA Sabres ETHUSDT exit parameters using Binance spot klines."
    )
    parser.add_argument("--symbol", default="ETHUSDT")
    parser.add_argument("--intervals", default="15m,30m,1h,2h,4h")
    parser.add_argument(
        "--start", default="2023-01-01", help="UTC start date YYYY-MM-DD"
    )
    parser.add_argument(
        "--end", default="", help="UTC end date YYYY-MM-DD (default: now)"
    )
    parser.add_argument("--cache-dir", default="cache")
    parser.add_argument("--results-dir", default="results")
    parser.add_argument("--train-ratio", type=float, default=0.7)
    parser.add_argument(
        "--limit-combos", type=int, default=0, help="0 means scan all combinations"
    )
    parser.add_argument(
        "--proxy",
        default="",
        help="Proxy URL, e.g. http://127.0.0.1:7890 or socks5://127.0.0.1:1080",
    )
    return parser.parse_args()


def parse_date_to_ms(date_str: str) -> int:
    dt = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def build_opener(proxy: str) -> urllib.request.OpenerDirector:
    proxy_url = (
        proxy
        or os.environ.get("HTTPS_PROXY")
        or os.environ.get("HTTP_PROXY")
        or os.environ.get("https_proxy")
        or os.environ.get("http_proxy")
    )
    if proxy_url:
        handler = urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
        return urllib.request.build_opener(handler)
    return urllib.request.build_opener()


def http_get_json(
    query: str, opener: urllib.request.OpenerDirector
) -> Sequence[Sequence[object]]:
    last_error: Optional[Exception] = None
    for base_url in BASE_URLS:
        url = f"{base_url}?{query}"
        for attempt in range(3):
            try:
                request = urllib.request.Request(
                    url,
                    headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
                )
                with opener.open(request, timeout=30) as response:
                    return json.loads(response.read().decode("utf-8"))
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = exc
                time.sleep(min(2 + attempt, 5))
                continue
    raise RuntimeError(
        "Unable to reach Binance kline endpoints after retries. "
        "If your network blocks Binance, rerun with existing cache files or from a network that can access Binance Spot REST."
    ) from last_error


def cumulative_cache_file(cache_dir: Path, symbol: str, interval: str) -> Path:
    return cache_dir / f"{symbol}_{interval}.json"


def parse_legacy_cache_name(path: Path) -> Optional[Tuple[int, int]]:
    parts = path.stem.split("_")
    if len(parts) < 4:
        return None
    try:
        return int(parts[-2]), int(parts[-1])
    except ValueError:
        return None


def find_best_legacy_cache(
    cache_dir: Path, symbol: str, interval: str
) -> Optional[Path]:
    prefix = f"{symbol}_{interval}_"
    best_path: Optional[Path] = None
    best_score: Tuple[int, int] = (-1, -1)
    for path in cache_dir.glob(f"{prefix}*.json"):
        parsed = parse_legacy_cache_name(path)
        if parsed is None:
            continue
        start_ms, end_ms = parsed
        score = (end_ms - start_ms, end_ms)
        if score > best_score:
            best_path = path
            best_score = score
    return best_path


def read_cached_raw(path: Path) -> List[Sequence[object]]:
    return list(json.loads(path.read_text(encoding="utf-8")))


def merge_raw_klines(
    existing: Sequence[Sequence[object]], incoming: Sequence[Sequence[object]]
) -> List[Sequence[object]]:
    merged: Dict[int, Sequence[object]] = {}
    for item in existing:
        merged[int(item[0])] = item
    for item in incoming:
        merged[int(item[0])] = item
    return [merged[key] for key in sorted(merged)]


def fetch_klines_range(
    symbol: str,
    interval: str,
    start_ms: int,
    end_ms: int,
    opener: urllib.request.OpenerDirector,
) -> List[Sequence[object]]:
    if start_ms >= end_ms:
        return []
    step = INTERVAL_MS[interval]
    raw: List[Sequence[object]] = []
    cursor = start_ms
    calls = 0
    while cursor < end_ms:
        params = {
            "symbol": symbol,
            "interval": interval,
            "startTime": cursor,
            "endTime": end_ms,
            "limit": 1000,
        }
        query = urllib.parse.urlencode(params)
        batch = http_get_json(query, opener)
        if not batch:
            break
        raw.extend(batch)
        calls += 1
        if len(batch) < 1000:
            break
        cursor = int(batch[-1][0]) + step
        if calls % 3 == 0:
            time.sleep(1)
    return raw


def fetch_klines(
    symbol: str,
    interval: str,
    start_ms: int,
    end_ms: int,
    cache_dir: Path,
    proxy: str,
) -> List[Bar]:
    ensure_dir(cache_dir)
    cache_file = cumulative_cache_file(cache_dir, symbol, interval)
    opener = build_opener(proxy)

    if cache_file.exists():
        raw = read_cached_raw(cache_file)
    else:
        legacy_cache = find_best_legacy_cache(cache_dir, symbol, interval)
        raw = read_cached_raw(legacy_cache) if legacy_cache is not None else []

    if raw:
        available_start = min(int(item[0]) for item in raw)
        available_end = max(int(item[0]) for item in raw) + INTERVAL_MS[interval]

        if start_ms < available_start:
            raw = merge_raw_klines(
                fetch_klines_range(symbol, interval, start_ms, available_start, opener),
                raw,
            )
        if end_ms > available_end:
            raw = merge_raw_klines(
                raw,
                fetch_klines_range(symbol, interval, available_end, end_ms, opener),
            )
    else:
        raw = fetch_klines_range(symbol, interval, start_ms, end_ms, opener)

    if raw:
        cache_file.write_text(json.dumps(raw), encoding="utf-8")

    bars: List[Bar] = []
    seen = set()
    for item in raw:
        open_time = int(item[0])
        if open_time < start_ms or open_time >= end_ms:
            continue
        if open_time in seen:
            continue
        seen.add(open_time)
        bars.append(
            Bar(
                open_time=open_time,
                open=float(item[1]),
                high=float(item[2]),
                low=float(item[3]),
                close=float(item[4]),
                volume=float(item[5]),
                close_time=int(item[6]),
            )
        )
    bars.sort(key=lambda bar: bar.open_time)
    return bars


def ema(values: Sequence[float], length: int) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(values)
    alpha = 2.0 / (length + 1.0)
    prev = None
    for idx, value in enumerate(values):
        prev = value if prev is None else prev + alpha * (value - prev)
        out[idx] = prev
    return out


def rma(values: Sequence[float], length: int) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(values)
    prev = None
    for idx, value in enumerate(values):
        prev = value if prev is None else (prev * (length - 1) + value) / length
        out[idx] = prev
    return out


def sma(values: Sequence[float], length: int) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(values)
    rolling_sum = 0.0
    for idx, value in enumerate(values):
        rolling_sum += value
        if idx >= length:
            rolling_sum -= values[idx - length]
        if idx >= length - 1:
            out[idx] = rolling_sum / length
    return out


def wma(values: Sequence[float], length: int) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(values)
    denom = length * (length + 1) / 2.0
    for idx in range(length - 1, len(values)):
        numerator = 0.0
        weight = 1
        for value in values[idx - length + 1 : idx + 1]:
            numerator += value * weight
            weight += 1
        out[idx] = numerator / denom
    return out


def vwma(
    closes: Sequence[float], volumes: Sequence[float], length: int
) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(closes)
    pv_sum = 0.0
    vol_sum = 0.0
    for idx, (close, volume) in enumerate(zip(closes, volumes)):
        pv_sum += close * volume
        vol_sum += volume
        if idx >= length:
            pv_sum -= closes[idx - length] * volumes[idx - length]
            vol_sum -= volumes[idx - length]
        if idx >= length - 1 and vol_sum != 0:
            out[idx] = pv_sum / vol_sum
    return out


def hma(values: Sequence[float], length: int) -> List[Optional[float]]:
    half = max(length // 2, 1)
    sqrt_len = max(int(math.sqrt(length)), 1)
    wma_half = wma(values, half)
    wma_full = wma(values, length)
    diff: List[float] = []
    for a, b in zip(wma_half, wma_full):
        if a is None or b is None:
            diff.append(float("nan"))
        else:
            diff.append(2.0 * a - b)
    out_raw = wma(diff, sqrt_len)
    return [None if value is None or math.isnan(value) else value for value in out_raw]


def ma_series(bars: Sequence[Bar], ma_type: str, length: int) -> List[Optional[float]]:
    closes = [bar.close for bar in bars]
    volumes = [bar.volume for bar in bars]
    if ma_type == "SMA":
        return sma(closes, length)
    if ma_type == "EMA":
        return ema(closes, length)
    if ma_type == "SMMA (RMA)":
        return rma(closes, length)
    if ma_type == "HullMA":
        return hma(closes, length)
    if ma_type == "WMA":
        return wma(closes, length)
    if ma_type == "VWMA":
        return vwma(closes, volumes, length)
    if ma_type == "DEMA":
        ema1 = ema(closes, length)
        ema2 = ema(
            [
                value if value is not None else closes[idx]
                for idx, value in enumerate(ema1)
            ],
            length,
        )
        out = [None] * len(closes)
        for idx, (a, b) in enumerate(zip(ema1, ema2)):
            if a is not None and b is not None:
                out[idx] = 2.0 * a - b
        return out
    if ma_type == "TEMA":
        ema1 = ema(closes, length)
        ema2 = ema(
            [
                value if value is not None else closes[idx]
                for idx, value in enumerate(ema1)
            ],
            length,
        )
        ema3 = ema(
            [
                value if value is not None else closes[idx]
                for idx, value in enumerate(ema2)
            ],
            length,
        )
        out = [None] * len(closes)
        for idx, (a, b, c) in enumerate(zip(ema1, ema2, ema3)):
            if a is not None and b is not None and c is not None:
                out[idx] = 3.0 * a - 3.0 * b + c
        return out
    return list(closes)


def atr_series(bars: Sequence[Bar], length: int = 14) -> List[Optional[float]]:
    trs: List[float] = []
    prev_close = None
    for bar in bars:
        if prev_close is None:
            tr = bar.high - bar.low
        else:
            tr = max(
                bar.high - bar.low,
                abs(bar.high - prev_close),
                abs(bar.low - prev_close),
            )
        trs.append(tr)
        prev_close = bar.close
    return rma(trs, length)


def pine_falling(values: Sequence[Optional[float]], idx: int, length: int) -> bool:
    if idx < length or values[idx] is None:
        return False
    current = values[idx]
    for prev in values[idx - length : idx]:
        if prev is None or current >= prev:
            return False
    return True


def pine_rising(values: Sequence[Optional[float]], idx: int, length: int) -> bool:
    if idx < length or values[idx] is None:
        return False
    current = values[idx]
    for prev in values[idx - length : idx]:
        if prev is None or current <= prev:
            return False
    return True


def build_htf_alignment(
    current_bars: Sequence[Bar],
    htf_bars: Sequence[Bar],
    htf_ma: Sequence[Optional[float]],
) -> Tuple[List[bool], List[bool]]:
    htf_bull = [False] * len(current_bars)
    htf_bear = [False] * len(current_bars)
    htf_idx = -1
    for idx, bar in enumerate(current_bars):
        while (
            htf_idx + 1 < len(htf_bars)
            and htf_bars[htf_idx + 1].close_time <= bar.close_time
        ):
            htf_idx += 1
        if htf_idx <= 0:
            continue
        ma_value = htf_ma[htf_idx]
        prev_ma = htf_ma[htf_idx - 1]
        htf_close = htf_bars[htf_idx].close
        if ma_value is None or prev_ma is None:
            continue
        htf_bull[idx] = htf_close > ma_value and ma_value >= prev_ma
        htf_bear[idx] = htf_close < ma_value and ma_value <= prev_ma
    return htf_bull, htf_bear


def parameter_grid(interval: str) -> List[StrategyParams]:
    htf_interval = DEFAULT_HTF_MAP[interval]
    combos: List[StrategyParams] = []
    for stop_mode in ("Swing", "ATR", "Wider of Swing/ATR"):
        for initial_atr_mult in (1.5, 2.0, 2.5):
            for tp1_qty_pct in (30.0, 50.0):
                for tp1_r_multiple in (1.0, 1.5, 2.0):
                    for trail_atr_mult in (1.0, 1.5, 2.0):
                        for max_bars_in_trade in (8, 12, 16):
                            combos.append(
                                StrategyParams(
                                    interval=interval,
                                    htf_interval=htf_interval,
                                    ma_type="TEMA",
                                    ma_len=90,
                                    trend_bars=25,
                                    use_htf_filter=True,
                                    htf_len=90,
                                    stop_mode=stop_mode,
                                    swing_lookback=10,
                                    initial_atr_mult=initial_atr_mult,
                                    tp1_qty_pct=tp1_qty_pct,
                                    tp1_r_multiple=tp1_r_multiple,
                                    trail_atr_mult=trail_atr_mult,
                                    use_time_exit=True,
                                    max_bars_in_trade=max_bars_in_trade,
                                    close_on_htf_flip=True,
                                    reverse_on_signal=True,
                                    fee_rate=0.0004,
                                )
                            )
    return combos


def calc_long_initial_stop(
    bars: Sequence[Bar],
    idx: int,
    entry_price: float,
    atr_value: float,
    params: StrategyParams,
) -> float:
    start = max(0, idx - params.swing_lookback + 1)
    swing_stop = min(bar.low for bar in bars[start : idx + 1])
    atr_stop = entry_price - atr_value * params.initial_atr_mult
    if params.stop_mode == "Swing":
        return swing_stop
    if params.stop_mode == "ATR":
        return atr_stop
    return min(swing_stop, atr_stop)


def calc_short_initial_stop(
    bars: Sequence[Bar],
    idx: int,
    entry_price: float,
    atr_value: float,
    params: StrategyParams,
) -> float:
    start = max(0, idx - params.swing_lookback + 1)
    swing_stop = max(bar.high for bar in bars[start : idx + 1])
    atr_stop = entry_price + atr_value * params.initial_atr_mult
    if params.stop_mode == "Swing":
        return swing_stop
    if params.stop_mode == "ATR":
        return atr_stop
    return max(swing_stop, atr_stop)


def score_metrics(metrics: BacktestMetrics) -> Tuple[float, float, float, float]:
    drawdown_penalty = -metrics.max_drawdown_pct
    return (
        metrics.net_return_pct,
        drawdown_penalty,
        metrics.profit_factor,
        metrics.win_rate_pct,
    )


def backtest_with_trades(
    bars: Sequence[Bar],
    htf_bars: Sequence[Bar],
    params: StrategyParams,
    split_name: str,
) -> BacktestResult:
    ma = ma_series(bars, params.ma_type, params.ma_len)
    atr = atr_series(bars, 14)
    htf_ma = ma_series(htf_bars, params.ma_type, params.htf_len)
    htf_bull, htf_bear = build_htf_alignment(bars, htf_bars, htf_ma)
    closes = [bar.close for bar in bars]

    equity = 1.0
    peak_equity = 1.0
    max_drawdown = 0.0
    exposure_bars = 0
    trades: List[Trade] = []

    position = 0
    entry_idx = -1
    entry_price = 0.0
    initial_stop = 0.0
    runner_stop = 0.0
    tp1_hit = False
    remaining_weight = 0.0
    realized_return = 0.0

    def apply_entry_fee() -> None:
        nonlocal equity, realized_return
        equity *= 1.0 - params.fee_rate
        realized_return -= params.fee_rate

    for idx in range(len(bars)):
        bar = bars[idx]
        atr_value = atr[idx]
        ma_value = ma[idx]
        if atr_value is None or ma_value is None:
            continue

        if position != 0:
            exposure_bars += 1
            if idx > entry_idx:
                exit_reason = None
                exit_price = None
                bars_held = idx - entry_idx
                risk = abs(entry_price - initial_stop)
                tp1_price = entry_price + position * risk * params.tp1_r_multiple

                if position > 0:
                    full_stop = initial_stop
                    trail_stop_now = max(initial_stop, runner_stop)
                    ambiguous_tp1 = (
                        not tp1_hit and bar.low <= full_stop and bar.high >= tp1_price
                    )
                    ambiguous_runner = (
                        tp1_hit and bar.low <= trail_stop_now and bar.high >= tp1_price
                    )
                    if ambiguous_tp1 or ambiguous_runner:
                        exit_reason = "ambiguous_stop_first"
                        exit_price = full_stop if not tp1_hit else trail_stop_now
                    elif not tp1_hit and bar.low <= full_stop:
                        exit_reason = "initial_stop"
                        exit_price = full_stop
                    elif tp1_hit and bar.low <= trail_stop_now:
                        exit_reason = "runner_stop"
                        exit_price = trail_stop_now
                    elif not tp1_hit and bar.high >= tp1_price:
                        realized_part = (
                            (tp1_price - entry_price)
                            / entry_price
                            * (params.tp1_qty_pct / 100.0)
                        )
                        realized_part -= params.fee_rate * (params.tp1_qty_pct / 100.0)
                        equity *= 1.0 + realized_part
                        realized_return += realized_part
                        peak_equity = max(peak_equity, equity)
                        max_drawdown = max(
                            max_drawdown, (peak_equity - equity) / peak_equity
                        )
                        tp1_hit = True
                        remaining_weight = 1.0 - params.tp1_qty_pct / 100.0
                else:
                    full_stop = initial_stop
                    trail_stop_now = min(initial_stop, runner_stop)
                    ambiguous_tp1 = (
                        not tp1_hit and bar.high >= full_stop and bar.low <= tp1_price
                    )
                    ambiguous_runner = (
                        tp1_hit and bar.high >= trail_stop_now and bar.low <= tp1_price
                    )
                    if ambiguous_tp1 or ambiguous_runner:
                        exit_reason = "ambiguous_stop_first"
                        exit_price = full_stop if not tp1_hit else trail_stop_now
                    elif not tp1_hit and bar.high >= full_stop:
                        exit_reason = "initial_stop"
                        exit_price = full_stop
                    elif tp1_hit and bar.high >= trail_stop_now:
                        exit_reason = "runner_stop"
                        exit_price = trail_stop_now
                    elif not tp1_hit and bar.low <= tp1_price:
                        realized_part = (
                            (entry_price - tp1_price)
                            / entry_price
                            * (params.tp1_qty_pct / 100.0)
                        )
                        realized_part -= params.fee_rate * (params.tp1_qty_pct / 100.0)
                        equity *= 1.0 + realized_part
                        realized_return += realized_part
                        peak_equity = max(peak_equity, equity)
                        max_drawdown = max(
                            max_drawdown, (peak_equity - equity) / peak_equity
                        )
                        tp1_hit = True
                        remaining_weight = 1.0 - params.tp1_qty_pct / 100.0

                if exit_reason is not None and exit_price is not None:
                    close_weight = 1.0 if not tp1_hit else remaining_weight
                    gross_return = (
                        ((exit_price - entry_price) / entry_price)
                        * position
                        * close_weight
                    )
                    gross_return -= params.fee_rate * close_weight
                    equity *= 1.0 + gross_return
                    peak_equity = max(peak_equity, equity)
                    max_drawdown = max(
                        max_drawdown, (peak_equity - equity) / peak_equity
                    )
                    trades.append(
                        Trade(
                            direction=position,
                            entry_time=bars[entry_idx].open_time,
                            exit_time=bar.open_time,
                            entry_price=entry_price,
                            exit_price=exit_price,
                            return_pct=(realized_return + gross_return) * 100.0,
                            exit_reason=exit_reason,
                            bars_held=bars_held,
                        )
                    )
                    position = 0
                    entry_idx = -1
                    entry_price = 0.0
                    initial_stop = 0.0
                    runner_stop = 0.0
                    tp1_hit = False
                    remaining_weight = 0.0
                    realized_return = 0.0
                    continue

        long_signal = False
        short_signal = False
        if idx >= 1 and ma[idx - 1] is not None and ma_value is not None:
            fl_prev = pine_falling(ma, idx - 1, params.trend_bars)
            rs_prev = pine_rising(ma, idx - 1, params.trend_bars)
            long_signal = fl_prev and ma_value > ma[idx - 1]
            short_signal = rs_prev and ma_value < ma[idx - 1]
            if params.use_htf_filter:
                long_signal = long_signal and htf_bull[idx]
                short_signal = short_signal and htf_bear[idx]

        if position != 0:
            bars_held = idx - entry_idx
            if params.use_time_exit and bars_held >= params.max_bars_in_trade:
                close_weight = 1.0 if not tp1_hit else remaining_weight
                gross_return = (
                    ((bar.close - entry_price) / entry_price) * position * close_weight
                )
                gross_return -= params.fee_rate * close_weight
                equity *= 1.0 + gross_return
                peak_equity = max(peak_equity, equity)
                max_drawdown = max(max_drawdown, (peak_equity - equity) / peak_equity)
                trades.append(
                    Trade(
                        position,
                        bars[entry_idx].open_time,
                        bar.open_time,
                        entry_price,
                        bar.close,
                        (realized_return + gross_return) * 100.0,
                        "time_exit",
                        bars_held,
                    )
                )
                position = 0
                tp1_hit = False
                remaining_weight = 0.0
                realized_return = 0.0
                continue
            if params.close_on_htf_flip and params.use_htf_filter:
                if (position > 0 and htf_bear[idx]) or (position < 0 and htf_bull[idx]):
                    close_weight = 1.0 if not tp1_hit else remaining_weight
                    gross_return = (
                        ((bar.close - entry_price) / entry_price)
                        * position
                        * close_weight
                    )
                    gross_return -= params.fee_rate * close_weight
                    equity *= 1.0 + gross_return
                    peak_equity = max(peak_equity, equity)
                    max_drawdown = max(
                        max_drawdown, (peak_equity - equity) / peak_equity
                    )
                    trades.append(
                        Trade(
                            position,
                            bars[entry_idx].open_time,
                            bar.open_time,
                            entry_price,
                            bar.close,
                            (realized_return + gross_return) * 100.0,
                            "htf_flip",
                            bars_held,
                        )
                    )
                    position = 0
                    tp1_hit = False
                    remaining_weight = 0.0
                    realized_return = 0.0
                    continue

        if position == 0:
            if long_signal:
                position = 1
                entry_idx = idx
                entry_price = bar.close
                initial_stop = calc_long_initial_stop(
                    bars, idx, entry_price, atr_value, params
                )
                runner_stop = entry_price - atr_value * params.trail_atr_mult
                tp1_hit = False
                remaining_weight = 1.0
                realized_return = 0.0
                apply_entry_fee()
                continue
            if short_signal:
                position = -1
                entry_idx = idx
                entry_price = bar.close
                initial_stop = calc_short_initial_stop(
                    bars, idx, entry_price, atr_value, params
                )
                runner_stop = entry_price + atr_value * params.trail_atr_mult
                tp1_hit = False
                remaining_weight = 1.0
                realized_return = 0.0
                apply_entry_fee()
                continue
        elif params.reverse_on_signal:
            if position > 0 and short_signal:
                gross_return = (
                    (bar.close - entry_price) / entry_price
                ) * remaining_weight
                gross_return -= params.fee_rate * remaining_weight
                equity *= 1.0 + gross_return
                peak_equity = max(peak_equity, equity)
                max_drawdown = max(max_drawdown, (peak_equity - equity) / peak_equity)
                trades.append(
                    Trade(
                        position,
                        bars[entry_idx].open_time,
                        bar.open_time,
                        entry_price,
                        bar.close,
                        (realized_return + gross_return) * 100.0,
                        "reverse_to_short",
                        idx - entry_idx,
                    )
                )
                position = -1
                entry_idx = idx
                entry_price = bar.close
                initial_stop = calc_short_initial_stop(
                    bars, idx, entry_price, atr_value, params
                )
                runner_stop = entry_price + atr_value * params.trail_atr_mult
                tp1_hit = False
                remaining_weight = 1.0
                realized_return = 0.0
                apply_entry_fee()
                continue
            if position < 0 and long_signal:
                gross_return = (
                    ((bar.close - entry_price) / entry_price) * -1.0 * remaining_weight
                )
                gross_return -= params.fee_rate * remaining_weight
                equity *= 1.0 + gross_return
                peak_equity = max(peak_equity, equity)
                max_drawdown = max(max_drawdown, (peak_equity - equity) / peak_equity)
                trades.append(
                    Trade(
                        position,
                        bars[entry_idx].open_time,
                        bar.open_time,
                        entry_price,
                        bar.close,
                        (realized_return + gross_return) * 100.0,
                        "reverse_to_long",
                        idx - entry_idx,
                    )
                )
                position = 1
                entry_idx = idx
                entry_price = bar.close
                initial_stop = calc_long_initial_stop(
                    bars, idx, entry_price, atr_value, params
                )
                runner_stop = entry_price - atr_value * params.trail_atr_mult
                tp1_hit = False
                remaining_weight = 1.0
                realized_return = 0.0
                apply_entry_fee()
                continue

        if position > 0:
            runner_stop = max(
                runner_stop, bar.close - atr_value * params.trail_atr_mult
            )
        elif position < 0:
            runner_stop = min(
                runner_stop, bar.close + atr_value * params.trail_atr_mult
            )

    if position != 0:
        last_bar = bars[-1]
        close_weight = 1.0 if not tp1_hit else remaining_weight
        gross_return = (
            ((last_bar.close - entry_price) / entry_price) * position * close_weight
        )
        gross_return -= params.fee_rate * close_weight
        equity *= 1.0 + gross_return
        peak_equity = max(peak_equity, equity)
        max_drawdown = max(max_drawdown, (peak_equity - equity) / peak_equity)
        trades.append(
            Trade(
                position,
                bars[entry_idx].open_time,
                last_bar.open_time,
                entry_price,
                last_bar.close,
                (realized_return + gross_return) * 100.0,
                "end_of_data",
                len(bars) - 1 - entry_idx,
            )
        )

    gross_profits = sum(trade.return_pct for trade in trades if trade.return_pct > 0)
    gross_losses = -sum(trade.return_pct for trade in trades if trade.return_pct < 0)
    avg_trade = (
        sum(trade.return_pct for trade in trades) / len(trades) if trades else 0.0
    )
    win_rate = (
        (sum(1 for trade in trades if trade.return_pct > 0) / len(trades) * 100.0)
        if trades
        else 0.0
    )
    profit_factor = (
        gross_profits / gross_losses
        if gross_losses > 0
        else (999.0 if gross_profits > 0 else 0.0)
    )
    exposure_pct = exposure_bars / len(bars) * 100.0 if bars else 0.0
    buy_hold = (closes[-1] / closes[0] - 1.0) * 100.0 if len(closes) > 1 else 0.0

    metrics = BacktestMetrics(
        timeframe=params.interval,
        split=split_name,
        ma_type=params.ma_type,
        ma_len=params.ma_len,
        trend_bars=params.trend_bars,
        use_htf_filter=params.use_htf_filter,
        htf_interval=params.htf_interval,
        htf_len=params.htf_len,
        stop_mode=params.stop_mode,
        swing_lookback=params.swing_lookback,
        initial_atr_mult=params.initial_atr_mult,
        tp1_qty_pct=params.tp1_qty_pct,
        tp1_r_multiple=params.tp1_r_multiple,
        trail_atr_mult=params.trail_atr_mult,
        use_time_exit=params.use_time_exit,
        max_bars_in_trade=params.max_bars_in_trade,
        close_on_htf_flip=params.close_on_htf_flip,
        reverse_on_signal=params.reverse_on_signal,
        fee_rate=params.fee_rate,
        bars=len(bars),
        trades=len(trades),
        win_rate_pct=win_rate,
        net_return_pct=(equity - 1.0) * 100.0,
        avg_trade_pct=avg_trade,
        profit_factor=profit_factor,
        max_drawdown_pct=max_drawdown * 100.0,
        exposure_pct=exposure_pct,
        buy_hold_return_pct=buy_hold,
    )
    return BacktestResult(metrics=metrics, trades=trades)


def backtest(
    bars: Sequence[Bar],
    htf_bars: Sequence[Bar],
    params: StrategyParams,
    split_name: str,
) -> BacktestMetrics:
    return backtest_with_trades(bars, htf_bars, params, split_name).metrics


def split_bars(bars: Sequence[Bar], ratio: float) -> Tuple[List[Bar], List[Bar]]:
    split_idx = max(100, int(len(bars) * ratio))
    split_idx = min(split_idx, len(bars) - 1)
    return list(bars[:split_idx]), list(bars[split_idx:])


def write_csv(path: Path, rows: Iterable[Dict[str, object]]) -> None:
    rows = list(rows)
    if not rows:
        return
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def strategy_params_from_row(row: Dict[str, object]) -> StrategyParams:
    return StrategyParams(
        interval=str(row["timeframe"]),
        htf_interval=str(row["htf_interval"]),
        ma_type=str(row["ma_type"]),
        ma_len=int(row["ma_len"]),
        trend_bars=int(row["trend_bars"]),
        use_htf_filter=str(row["use_htf_filter"]).lower() == "true",
        htf_len=int(row["htf_len"]),
        stop_mode=str(row["stop_mode"]),
        swing_lookback=int(row["swing_lookback"]),
        initial_atr_mult=float(row["initial_atr_mult"]),
        tp1_qty_pct=float(row["tp1_qty_pct"]),
        tp1_r_multiple=float(row["tp1_r_multiple"]),
        trail_atr_mult=float(row["trail_atr_mult"]),
        use_time_exit=str(row["use_time_exit"]).lower() == "true",
        max_bars_in_trade=int(row["max_bars_in_trade"]),
        close_on_htf_flip=str(row["close_on_htf_flip"]).lower() == "true",
        reverse_on_signal=str(row["reverse_on_signal"]).lower() == "true",
        fee_rate=float(row.get("fee_rate", 0.0004)),
    )


def ms_to_iso8601(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S UTC"
    )


def trade_to_row(
    timeframe: str, params: StrategyParams, trade: Trade, split_name: str = "full"
) -> Dict[str, object]:
    direction_label = "long" if trade.direction > 0 else "short"
    return {
        "timeframe": timeframe,
        "split": split_name,
        "direction": direction_label,
        "entry_time": ms_to_iso8601(trade.entry_time),
        "exit_time": ms_to_iso8601(trade.exit_time),
        "entry_price": trade.entry_price,
        "exit_price": trade.exit_price,
        "return_pct": trade.return_pct,
        "exit_reason": trade.exit_reason,
        "bars_held": trade.bars_held,
        "ma_type": params.ma_type,
        "ma_len": params.ma_len,
        "trend_bars": params.trend_bars,
        "htf_interval": params.htf_interval,
        "htf_len": params.htf_len,
        "stop_mode": params.stop_mode,
        "swing_lookback": params.swing_lookback,
        "initial_atr_mult": params.initial_atr_mult,
        "tp1_qty_pct": params.tp1_qty_pct,
        "tp1_r_multiple": params.tp1_r_multiple,
        "trail_atr_mult": params.trail_atr_mult,
        "max_bars_in_trade": params.max_bars_in_trade,
        "fee_rate": params.fee_rate,
    }


def main() -> None:
    args = parse_args()
    intervals = [item.strip() for item in args.intervals.split(",") if item.strip()]
    start_ms = parse_date_to_ms(args.start)
    end_ms = (
        parse_date_to_ms(args.end)
        if args.end
        else int(datetime.now(tz=timezone.utc).timestamp() * 1000)
    )

    cache_dir = Path(args.cache_dir)
    results_dir = Path(args.results_dir)
    ensure_dir(cache_dir)
    ensure_dir(results_dir)

    bars_by_interval: Dict[str, List[Bar]] = {}
    needed_intervals = set(intervals)
    needed_intervals.update(DEFAULT_HTF_MAP[interval] for interval in intervals)
    for interval in sorted(needed_intervals, key=lambda item: INTERVAL_MS[item]):
        print(f"Fetching {args.symbol} {interval}...")
        bars_by_interval[interval] = fetch_klines(
            args.symbol, interval, start_ms, end_ms, cache_dir, args.proxy
        )
        print(f"  loaded {len(bars_by_interval[interval])} bars")

    all_rows: List[Dict[str, object]] = []
    best_rows: List[Dict[str, object]] = []
    best_trade_rows: List[Dict[str, object]] = []

    for interval in intervals:
        print(f"Scanning timeframe {interval}...")
        bars = bars_by_interval[interval]
        htf_bars = bars_by_interval[DEFAULT_HTF_MAP[interval]]
        train_bars, test_bars = split_bars(bars, args.train_ratio)

        combos = parameter_grid(interval)
        if args.limit_combos > 0:
            combos = combos[: args.limit_combos]

        for combo_idx, params in enumerate(combos, start=1):
            train_result = backtest(train_bars, htf_bars, params, split_name="train")
            test_result = backtest(test_bars, htf_bars, params, split_name="test")
            full_result = backtest(bars, htf_bars, params, split_name="full")
            row = asdict(full_result)
            row.update(
                {
                    "train_net_return_pct": train_result.net_return_pct,
                    "train_max_drawdown_pct": train_result.max_drawdown_pct,
                    "train_profit_factor": train_result.profit_factor,
                    "train_trades": train_result.trades,
                    "test_net_return_pct": test_result.net_return_pct,
                    "test_max_drawdown_pct": test_result.max_drawdown_pct,
                    "test_profit_factor": test_result.profit_factor,
                    "test_trades": test_result.trades,
                }
            )
            all_rows.append(row)
            if combo_idx % 25 == 0:
                print(f"  tested {combo_idx}/{len(combos)} combinations")

        ranked = [row for row in all_rows if row["timeframe"] == interval]
        ranked.sort(
            key=lambda row: (
                row["test_net_return_pct"],
                -row["test_max_drawdown_pct"],
                row["test_profit_factor"],
                row["net_return_pct"],
            ),
            reverse=True,
        )
        if ranked:
            best = dict(ranked[0])
            best_rows.append(best)
            best_params = strategy_params_from_row(best)
            best_result = backtest_with_trades(
                bars, htf_bars, best_params, split_name="full"
            )
            best_trade_rows.extend(
                trade_to_row(interval, best_params, trade, split_name="full")
                for trade in best_result.trades
            )
            print(
                f"  best {interval}: test_return={best['test_net_return_pct']:.2f}% "
                f"drawdown={best['test_max_drawdown_pct']:.2f}% params="
                f"stop={best['stop_mode']}, atr={best['initial_atr_mult']}, tp1={best['tp1_r_multiple']}R, trail={best['trail_atr_mult']}"
            )

    timestamp = datetime.now(tz=timezone.utc).strftime("%Y%m%d_%H%M%S")
    write_csv(results_dir / f"scan_results_{timestamp}.csv", all_rows)
    write_csv(results_dir / f"best_by_timeframe_{timestamp}.csv", best_rows)
    write_csv(
        results_dir / f"best_trades_by_timeframe_{timestamp}.csv", best_trade_rows
    )

    print("Done.")
    print(f"Full results: {results_dir / f'scan_results_{timestamp}.csv'}")
    print(f"Best configs: {results_dir / f'best_by_timeframe_{timestamp}.csv'}")
    print(f"Best trades: {results_dir / f'best_trades_by_timeframe_{timestamp}.csv'}")


if __name__ == "__main__":
    main()
