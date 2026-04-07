#!/usr/bin/env python3
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from scan_ethusdt_ma_sabres import (
    Bar,
    atr_series,
    fetch_klines,
    parse_date_to_ms,
    split_bars,
    write_csv,
)


@dataclass
class StrategyConfig:
    symbol: str = "ETHUSDT"
    interval: str = "1h"
    htf_interval: str = "4h"
    fee_rate: float = 0.0004


@dataclass
class StrategyParams:
    htf_ema_len: int
    breakout_lookback: int
    adx_len: int
    long_adx_threshold: float
    short_adx_threshold: float
    atr_len: int
    atr_pct_floor: float
    stop_atr_mult: float
    long_trail_atr_mult: float
    short_trail_atr_mult: float
    long_max_bars_in_trade: int
    short_max_bars_in_trade: int
    long_htf_slope_min: float
    short_htf_slope_min: float
    volume_sma_len: int
    long_volume_ratio_min: float
    short_volume_ratio_min: float


@dataclass
class StrategyTrade:
    direction: str
    entry_time: int
    exit_time: int
    entry_price: float
    exit_price: float
    return_pct: float
    exit_reason: str
    bars_held: int


@dataclass
class StrategyMetrics:
    timeframe: str
    split: str
    trades: int
    long_trades: int
    short_trades: int
    win_rate_pct: float
    net_return_pct: float
    avg_trade_pct: float
    profit_factor: float
    max_drawdown_pct: float
    long_net_return_pct: float
    short_net_return_pct: float
    htf_ema_len: int
    breakout_lookback: int
    adx_len: int
    long_adx_threshold: float
    short_adx_threshold: float
    atr_len: int
    atr_pct_floor: float
    stop_atr_mult: float
    long_trail_atr_mult: float
    short_trail_atr_mult: float
    long_max_bars_in_trade: int
    short_max_bars_in_trade: int
    long_htf_slope_min: float
    short_htf_slope_min: float
    volume_sma_len: int
    long_volume_ratio_min: float
    short_volume_ratio_min: float


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="ETHUSDT 1h breakout strategy scanner v3"
    )
    parser.add_argument("--symbol", default="ETHUSDT")
    parser.add_argument("--start", default="2023-01-01")
    parser.add_argument("--end", default="")
    parser.add_argument("--cache-dir", default="cache")
    parser.add_argument("--results-dir", default="results")
    parser.add_argument("--proxy", default="")
    parser.add_argument("--limit-combos", type=int, default=0)
    parser.add_argument("--train-ratio", type=float, default=0.7)
    return parser.parse_args()


def ema(values: Sequence[float], length: int) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(values)
    alpha = 2.0 / (length + 1.0)
    prev: Optional[float] = None
    for idx, value in enumerate(values):
        prev = value if prev is None else prev + alpha * (value - prev)
        out[idx] = prev
    return out


def rma(values: Sequence[float], length: int) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(values)
    prev: Optional[float] = None
    for idx, value in enumerate(values):
        prev = value if prev is None else (prev * (length - 1) + value) / length
        out[idx] = prev
    return out


def sma(values: Sequence[float], length: int) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(values)
    rolling = 0.0
    for idx, value in enumerate(values):
        rolling += value
        if idx >= length:
            rolling -= values[idx - length]
        if idx >= length - 1:
            out[idx] = rolling / length
    return out


def adx(bars: Sequence[Bar], length: int) -> List[Optional[float]]:
    plus_dm = [0.0]
    minus_dm = [0.0]
    tr_values = [bars[0].high - bars[0].low]
    for idx in range(1, len(bars)):
        up_move = bars[idx].high - bars[idx - 1].high
        down_move = bars[idx - 1].low - bars[idx].low
        plus_dm.append(up_move if up_move > down_move and up_move > 0 else 0.0)
        minus_dm.append(down_move if down_move > up_move and down_move > 0 else 0.0)
        tr = max(
            bars[idx].high - bars[idx].low,
            abs(bars[idx].high - bars[idx - 1].close),
            abs(bars[idx].low - bars[idx - 1].close),
        )
        tr_values.append(tr)
    tr_rma = rma(tr_values, length)
    plus_rma = rma(plus_dm, length)
    minus_rma = rma(minus_dm, length)
    dx: List[float] = []
    for tr_val, plus_val, minus_val in zip(tr_rma, plus_rma, minus_rma):
        if tr_val is None or plus_val is None or minus_val is None or tr_val == 0:
            dx.append(0.0)
            continue
        plus_di = 100.0 * plus_val / tr_val
        minus_di = 100.0 * minus_val / tr_val
        denom = plus_di + minus_di
        dx.append(0.0 if denom == 0 else 100.0 * abs(plus_di - minus_di) / denom)
    return rma(dx, length)


def align_htf_series(
    current_bars: Sequence[Bar],
    htf_bars: Sequence[Bar],
    values: Sequence[Optional[float]],
) -> List[Optional[float]]:
    aligned: List[Optional[float]] = [None] * len(current_bars)
    htf_idx = -1
    for idx, bar in enumerate(current_bars):
        while (
            htf_idx + 1 < len(htf_bars)
            and htf_bars[htf_idx + 1].close_time <= bar.close_time
        ):
            htf_idx += 1
        if htf_idx >= 0:
            aligned[idx] = values[htf_idx]
    return aligned


def highest_high(values: Sequence[float], lookback: int, idx: int) -> Optional[float]:
    if idx < lookback:
        return None
    return max(values[idx - lookback : idx])


def lowest_low(values: Sequence[float], lookback: int, idx: int) -> Optional[float]:
    if idx < lookback:
        return None
    return min(values[idx - lookback : idx])


def parameter_grid() -> List[StrategyParams]:
    combos: List[StrategyParams] = []
    for long_adx_threshold in (18.0, 20.0):
        for short_adx_threshold in (22.0, 25.0, 28.0):
            for short_htf_slope_min in (0.001, 0.002, 0.003):
                for short_volume_ratio_min in (1.1, 1.2, 1.3):
                    for short_max_bars_in_trade in (10, 12, 14):
                        for short_trail_atr_mult in (2.5, 2.8, 3.0):
                            combos.append(
                                StrategyParams(
                                    htf_ema_len=200,
                                    breakout_lookback=12,
                                    adx_len=14,
                                    long_adx_threshold=long_adx_threshold,
                                    short_adx_threshold=short_adx_threshold,
                                    atr_len=14,
                                    atr_pct_floor=0.016,
                                    stop_atr_mult=1.8,
                                    long_trail_atr_mult=3.0,
                                    short_trail_atr_mult=short_trail_atr_mult,
                                    long_max_bars_in_trade=16,
                                    short_max_bars_in_trade=short_max_bars_in_trade,
                                    long_htf_slope_min=0.0,
                                    short_htf_slope_min=short_htf_slope_min,
                                    volume_sma_len=20,
                                    long_volume_ratio_min=1.0,
                                    short_volume_ratio_min=short_volume_ratio_min,
                                )
                            )
    return combos


def build_signals(
    bars: Sequence[Bar], htf_bars: Sequence[Bar], params: StrategyParams
) -> Tuple[List[bool], List[bool], List[Optional[float]]]:
    closes = [bar.close for bar in bars]
    highs = [bar.high for bar in bars]
    lows = [bar.low for bar in bars]
    volumes = [bar.volume for bar in bars]
    ltf_atr = atr_series(bars, params.atr_len)
    ltf_adx = adx(bars, params.adx_len)
    vol_sma = sma(volumes, params.volume_sma_len)
    htf_closes = [bar.close for bar in htf_bars]
    htf_ema = ema(htf_closes, params.htf_ema_len)
    aligned_htf_ema = align_htf_series(bars, htf_bars, htf_ema)
    aligned_prev_htf_ema = [None] + aligned_htf_ema[:-1]

    long_signals = [False] * len(bars)
    short_signals = [False] * len(bars)
    for idx in range(1, len(bars)):
        hh = highest_high(highs, params.breakout_lookback, idx)
        ll = lowest_low(lows, params.breakout_lookback, idx)
        if any(
            x is None
            for x in (
                hh,
                ll,
                ltf_atr[idx],
                ltf_adx[idx],
                vol_sma[idx],
                aligned_htf_ema[idx],
                aligned_prev_htf_ema[idx],
            )
        ):
            continue
        atr_pct = ltf_atr[idx] / closes[idx] if closes[idx] else 0.0
        volume_ratio = volumes[idx] / vol_sma[idx] if vol_sma[idx] else 0.0
        slope = (
            (
                (aligned_htf_ema[idx] - aligned_prev_htf_ema[idx])
                / aligned_prev_htf_ema[idx]
            )
            if aligned_prev_htf_ema[idx]
            else 0.0
        )
        long_vol_ok = (
            atr_pct >= params.atr_pct_floor
            and ltf_adx[idx] >= params.long_adx_threshold
            and volume_ratio >= params.long_volume_ratio_min
        )
        short_vol_ok = (
            atr_pct >= params.atr_pct_floor
            and ltf_adx[idx] >= params.short_adx_threshold
            and volume_ratio >= params.short_volume_ratio_min
        )
        htf_bull = (
            closes[idx] > aligned_htf_ema[idx] and slope >= params.long_htf_slope_min
        )
        htf_bear = (
            closes[idx] < aligned_htf_ema[idx] and slope <= -params.short_htf_slope_min
        )
        long_signals[idx] = htf_bull and long_vol_ok and closes[idx] > hh
        short_signals[idx] = htf_bear and short_vol_ok and closes[idx] < ll
    return long_signals, short_signals, ltf_atr


def trade_to_row(params: StrategyParams, trade: StrategyTrade) -> Dict[str, object]:
    return {
        "timeframe": "1h",
        "direction": trade.direction,
        "entry_time": datetime.fromtimestamp(
            trade.entry_time / 1000.0, tz=timezone.utc
        ).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "exit_time": datetime.fromtimestamp(
            trade.exit_time / 1000.0, tz=timezone.utc
        ).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "entry_price": trade.entry_price,
        "exit_price": trade.exit_price,
        "return_pct": trade.return_pct,
        "exit_reason": trade.exit_reason,
        "bars_held": trade.bars_held,
        "htf_ema_len": params.htf_ema_len,
        "breakout_lookback": params.breakout_lookback,
        "adx_len": params.adx_len,
        "long_adx_threshold": params.long_adx_threshold,
        "short_adx_threshold": params.short_adx_threshold,
        "atr_len": params.atr_len,
        "atr_pct_floor": params.atr_pct_floor,
        "stop_atr_mult": params.stop_atr_mult,
        "long_trail_atr_mult": params.long_trail_atr_mult,
        "short_trail_atr_mult": params.short_trail_atr_mult,
        "long_max_bars_in_trade": params.long_max_bars_in_trade,
        "short_max_bars_in_trade": params.short_max_bars_in_trade,
        "long_htf_slope_min": params.long_htf_slope_min,
        "short_htf_slope_min": params.short_htf_slope_min,
        "volume_sma_len": params.volume_sma_len,
        "long_volume_ratio_min": params.long_volume_ratio_min,
        "short_volume_ratio_min": params.short_volume_ratio_min,
    }


def backtest_strategy(
    bars: Sequence[Bar],
    htf_bars: Sequence[Bar],
    config: StrategyConfig,
    params: StrategyParams,
    split_name: str,
) -> Tuple[StrategyMetrics, List[StrategyTrade]]:
    long_signals, short_signals, ltf_atr = build_signals(bars, htf_bars, params)
    equity = 1.0
    peak_equity = 1.0
    max_drawdown = 0.0
    trades: List[StrategyTrade] = []
    position = 0
    entry_idx = -1
    entry_price = 0.0
    stop_price = 0.0
    trail_price = 0.0
    max_hold = 0
    trail_mult = 0.0
    long_equity = 1.0
    short_equity = 1.0

    def close_trade(idx: int, exit_price: float, reason: str) -> None:
        nonlocal \
            equity, \
            peak_equity, \
            max_drawdown, \
            position, \
            entry_idx, \
            entry_price, \
            stop_price, \
            trail_price, \
            max_hold, \
            trail_mult, \
            long_equity, \
            short_equity
        gross_return = ((exit_price - entry_price) / entry_price) * position
        net_return = gross_return - (config.fee_rate * 2.0)
        equity *= 1.0 + net_return
        if position > 0:
            long_equity *= 1.0 + net_return
        else:
            short_equity *= 1.0 + net_return
        peak_equity = max(peak_equity, equity)
        max_drawdown = max(max_drawdown, (peak_equity - equity) / peak_equity)
        trades.append(
            StrategyTrade(
                direction="long" if position > 0 else "short",
                entry_time=bars[entry_idx].open_time,
                exit_time=bars[idx].open_time,
                entry_price=entry_price,
                exit_price=exit_price,
                return_pct=net_return * 100.0,
                exit_reason=reason,
                bars_held=idx - entry_idx,
            )
        )
        position = 0
        entry_idx = -1
        entry_price = 0.0
        stop_price = 0.0
        trail_price = 0.0
        max_hold = 0
        trail_mult = 0.0

    for idx, bar in enumerate(bars):
        if position != 0 and idx > entry_idx and ltf_atr[idx] is not None:
            bars_held = idx - entry_idx
            if position > 0:
                trail_price = max(trail_price, bar.close - ltf_atr[idx] * trail_mult)
                effective_stop = max(stop_price, trail_price)
                if bar.low <= effective_stop:
                    close_trade(idx, effective_stop, "trail_or_stop")
                    continue
            else:
                trail_price = min(trail_price, bar.close + ltf_atr[idx] * trail_mult)
                effective_stop = min(stop_price, trail_price)
                if bar.high >= effective_stop:
                    close_trade(idx, effective_stop, "trail_or_stop")
                    continue
            if bars_held >= max_hold:
                close_trade(idx, bar.close, "time_exit")
                continue

        if position == 0 and ltf_atr[idx] is not None:
            if long_signals[idx]:
                position = 1
                entry_idx = idx
                entry_price = bar.close
                stop_price = entry_price - ltf_atr[idx] * params.stop_atr_mult
                trail_mult = params.long_trail_atr_mult
                trail_price = entry_price - ltf_atr[idx] * trail_mult
                max_hold = params.long_max_bars_in_trade
            elif short_signals[idx]:
                position = -1
                entry_idx = idx
                entry_price = bar.close
                stop_price = entry_price + ltf_atr[idx] * params.stop_atr_mult
                trail_mult = params.short_trail_atr_mult
                trail_price = entry_price + ltf_atr[idx] * trail_mult
                max_hold = params.short_max_bars_in_trade

    if position != 0:
        close_trade(len(bars) - 1, bars[-1].close, "end_of_data")

    gross_profits = sum(trade.return_pct for trade in trades if trade.return_pct > 0)
    gross_losses = -sum(trade.return_pct for trade in trades if trade.return_pct < 0)
    profit_factor = (
        gross_profits / gross_losses
        if gross_losses > 0
        else (999.0 if gross_profits > 0 else 0.0)
    )
    win_rate = (
        (sum(1 for trade in trades if trade.return_pct > 0) / len(trades) * 100.0)
        if trades
        else 0.0
    )
    avg_trade_pct = (
        sum(trade.return_pct for trade in trades) / len(trades) if trades else 0.0
    )
    long_trades = sum(1 for trade in trades if trade.direction == "long")
    short_trades = sum(1 for trade in trades if trade.direction == "short")

    metrics = StrategyMetrics(
        timeframe=config.interval,
        split=split_name,
        trades=len(trades),
        long_trades=long_trades,
        short_trades=short_trades,
        win_rate_pct=win_rate,
        net_return_pct=(equity - 1.0) * 100.0,
        avg_trade_pct=avg_trade_pct,
        profit_factor=profit_factor,
        max_drawdown_pct=max_drawdown * 100.0,
        long_net_return_pct=(long_equity - 1.0) * 100.0,
        short_net_return_pct=(short_equity - 1.0) * 100.0,
        htf_ema_len=params.htf_ema_len,
        breakout_lookback=params.breakout_lookback,
        adx_len=params.adx_len,
        long_adx_threshold=params.long_adx_threshold,
        short_adx_threshold=params.short_adx_threshold,
        atr_len=params.atr_len,
        atr_pct_floor=params.atr_pct_floor,
        stop_atr_mult=params.stop_atr_mult,
        long_trail_atr_mult=params.long_trail_atr_mult,
        short_trail_atr_mult=params.short_trail_atr_mult,
        long_max_bars_in_trade=params.long_max_bars_in_trade,
        short_max_bars_in_trade=params.short_max_bars_in_trade,
        long_htf_slope_min=params.long_htf_slope_min,
        short_htf_slope_min=params.short_htf_slope_min,
        volume_sma_len=params.volume_sma_len,
        long_volume_ratio_min=params.long_volume_ratio_min,
        short_volume_ratio_min=params.short_volume_ratio_min,
    )
    return metrics, trades


def main() -> None:
    args = parse_args()
    start_ms = parse_date_to_ms(args.start)
    end_ms = (
        parse_date_to_ms(args.end)
        if args.end
        else int(datetime.now(tz=timezone.utc).timestamp() * 1000)
    )
    cache_dir = Path(args.cache_dir)
    results_dir = Path(args.results_dir)
    results_dir.mkdir(parents=True, exist_ok=True)
    config = StrategyConfig(symbol=args.symbol)
    bars = fetch_klines(
        config.symbol, config.interval, start_ms, end_ms, cache_dir, args.proxy
    )
    htf_bars = fetch_klines(
        config.symbol, config.htf_interval, start_ms, end_ms, cache_dir, args.proxy
    )
    train_bars, test_bars = split_bars(bars, args.train_ratio)
    combos = parameter_grid()
    if args.limit_combos > 0:
        combos = combos[: args.limit_combos]

    all_rows: List[Dict[str, object]] = []
    best_row: Optional[Dict[str, object]] = None
    best_params: Optional[StrategyParams] = None
    best_trades: List[StrategyTrade] = []

    for idx, params in enumerate(combos, start=1):
        train_metrics, _ = backtest_strategy(
            train_bars, htf_bars, config, params, "train"
        )
        test_metrics, _ = backtest_strategy(test_bars, htf_bars, config, params, "test")
        full_metrics, full_trades = backtest_strategy(
            bars, htf_bars, config, params, "full"
        )
        row = asdict(full_metrics)
        row.update(
            {
                "train_net_return_pct": train_metrics.net_return_pct,
                "train_max_drawdown_pct": train_metrics.max_drawdown_pct,
                "train_profit_factor": train_metrics.profit_factor,
                "test_net_return_pct": test_metrics.net_return_pct,
                "test_max_drawdown_pct": test_metrics.max_drawdown_pct,
                "test_profit_factor": test_metrics.profit_factor,
            }
        )
        all_rows.append(row)
        if idx % 50 == 0:
            print(f"tested {idx}/{len(combos)} combinations")
        score = (
            row["test_net_return_pct"],
            row["train_net_return_pct"],
            row["test_profit_factor"],
            -row["test_max_drawdown_pct"],
            row["net_return_pct"],
        )
        if best_row is None or score > (
            best_row["test_net_return_pct"],
            best_row["train_net_return_pct"],
            best_row["test_profit_factor"],
            -best_row["test_max_drawdown_pct"],
            best_row["net_return_pct"],
        ):
            best_row = row
            best_params = params
            best_trades = full_trades

    timestamp = datetime.now(tz=timezone.utc).strftime("%Y%m%d_%H%M%S")
    scan_path = results_dir / f"eth_1h_breakout_v3_scan_{timestamp}.csv"
    best_path = results_dir / f"eth_1h_breakout_v3_best_{timestamp}.csv"
    trades_path = results_dir / f"eth_1h_breakout_v3_best_trades_{timestamp}.csv"
    write_csv(scan_path, all_rows)
    if best_row is not None and best_params is not None:
        write_csv(best_path, [best_row])
        write_csv(
            trades_path, [trade_to_row(best_params, trade) for trade in best_trades]
        )
        print(
            f"best test_return={best_row['test_net_return_pct']:.2f}% train_return={best_row['train_net_return_pct']:.2f}% full_return={best_row['net_return_pct']:.2f}% drawdown={best_row['max_drawdown_pct']:.2f}% pf={best_row['profit_factor']:.2f}"
        )
    print(scan_path)
    print(best_path)
    print(trades_path)


if __name__ == "__main__":
    main()
