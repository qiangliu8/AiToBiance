#!/usr/bin/env python3
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from scan_ethusdt_ma_sabres import (
    Bar,
    build_htf_alignment,
    fetch_klines,
    ma_series,
    parse_date_to_ms,
    pine_falling,
    write_csv,
)


@dataclass
class BaseSignalConfig:
    symbol: str = "ETHUSDT"
    interval: str = "4h"
    htf_interval: str = "1d"
    ma_type: str = "TEMA"
    ma_len: int = 90
    trend_bars: int = 25
    use_htf_filter: bool = True
    htf_len: int = 90
    fee_rate: float = 0.0004


@dataclass
class AvgDownParams:
    tp_pct: float
    max_add_count: int
    break_even_enabled: bool
    catastrophe_stop_pct: Optional[float]
    max_basket_bars: int
    require_underwater_for_add: bool
    htf_invalidation_exit: bool


@dataclass
class BasketTrade:
    timeframe: str
    first_entry_time: int
    exit_time: int
    entry_count: int
    add_count: int
    avg_entry_price: float
    exit_price: float
    return_pct: float
    exit_reason: str
    bars_held: int
    total_cost: float
    total_qty: float


@dataclass
class BasketMetrics:
    timeframe: str
    trades: int
    win_rate_pct: float
    net_return_pct: float
    avg_trade_pct: float
    max_drawdown_pct: float
    max_adds_used: int
    max_basket_bars_held: int
    avg_add_count: float
    be_or_tp_exit_pct: float
    timeout_exit_pct: float
    catastrophe_exit_pct: float
    htf_invalidation_exit_pct: float
    tp_pct: float
    max_add_count: int
    break_even_enabled: bool
    catastrophe_stop_pct: Optional[float]
    max_basket_bars: int
    require_underwater_for_add: bool
    htf_invalidation_exit: bool


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="4h MA Sabres averaging-down backtest system"
    )
    parser.add_argument("--symbol", default="ETHUSDT")
    parser.add_argument("--start", default="2023-01-01")
    parser.add_argument("--end", default="")
    parser.add_argument("--cache-dir", default="cache")
    parser.add_argument("--results-dir", default="results")
    parser.add_argument("--proxy", default="")
    parser.add_argument("--limit-combos", type=int, default=0)
    return parser.parse_args()


def break_even_price(avg_entry_price: float, fee_rate: float) -> float:
    return avg_entry_price * (1.0 + fee_rate) / (1.0 - fee_rate)


def build_4h_long_signals(
    bars: Sequence[Bar],
    htf_bars: Sequence[Bar],
    base: BaseSignalConfig,
) -> tuple[list[bool], list[bool]]:
    ma = ma_series(bars, base.ma_type, base.ma_len)
    htf_ma = ma_series(htf_bars, base.ma_type, base.htf_len)
    htf_bull, htf_bear = build_htf_alignment(bars, htf_bars, htf_ma)
    signals = [False] * len(bars)
    for idx in range(1, len(bars)):
        if ma[idx] is None or ma[idx - 1] is None:
            continue
        fl_prev = pine_falling(ma, idx - 1, base.trend_bars)
        long_signal = fl_prev and ma[idx] > ma[idx - 1]
        if base.use_htf_filter:
            long_signal = long_signal and htf_bull[idx]
        signals[idx] = long_signal
    return signals, htf_bear


def parameter_grid() -> list[AvgDownParams]:
    combos: list[AvgDownParams] = []
    for tp_pct in (0.0, 0.01, 0.02, 0.03, 0.05, 0.08):
        for max_add_count in (1, 2, 3):
            for catastrophe_stop_pct in (None, 0.15, 0.20):
                for max_basket_bars in (12, 16, 20, 24):
                    combos.append(
                        AvgDownParams(
                            tp_pct=tp_pct,
                            max_add_count=max_add_count,
                            break_even_enabled=True,
                            catastrophe_stop_pct=catastrophe_stop_pct,
                            max_basket_bars=max_basket_bars,
                            require_underwater_for_add=True,
                            htf_invalidation_exit=True,
                        )
                    )
    return combos


def trade_to_row(
    base: BaseSignalConfig, params: AvgDownParams, trade: BasketTrade
) -> Dict[str, object]:
    return {
        "timeframe": trade.timeframe,
        "first_entry_time": datetime.fromtimestamp(
            trade.first_entry_time / 1000.0, tz=timezone.utc
        ).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "exit_time": datetime.fromtimestamp(
            trade.exit_time / 1000.0, tz=timezone.utc
        ).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "entry_count": trade.entry_count,
        "add_count": trade.add_count,
        "avg_entry_price": trade.avg_entry_price,
        "exit_price": trade.exit_price,
        "return_pct": trade.return_pct,
        "exit_reason": trade.exit_reason,
        "bars_held": trade.bars_held,
        "total_cost": trade.total_cost,
        "total_qty": trade.total_qty,
        "tp_pct": params.tp_pct,
        "max_add_count": params.max_add_count,
        "break_even_enabled": params.break_even_enabled,
        "catastrophe_stop_pct": params.catastrophe_stop_pct
        if params.catastrophe_stop_pct is not None
        else "",
        "max_basket_bars": params.max_basket_bars,
        "require_underwater_for_add": params.require_underwater_for_add,
        "htf_invalidation_exit": params.htf_invalidation_exit,
        "signal_ma_type": base.ma_type,
        "signal_ma_len": base.ma_len,
        "signal_trend_bars": base.trend_bars,
        "signal_htf_interval": base.htf_interval,
        "fee_rate": base.fee_rate,
    }


def backtest_avg_down(
    bars: Sequence[Bar],
    htf_bars: Sequence[Bar],
    base: BaseSignalConfig,
    params: AvgDownParams,
) -> tuple[BasketMetrics, list[BasketTrade]]:
    long_signals, htf_bear = build_4h_long_signals(bars, htf_bars, base)

    equity = 1.0
    peak_equity = 1.0
    max_drawdown = 0.0
    trades: list[BasketTrade] = []

    entry_prices: list[float] = []
    first_entry_idx = -1
    last_add_idx = -1

    def close_basket(exit_idx: int, exit_price: float, exit_reason: str) -> None:
        nonlocal \
            equity, \
            peak_equity, \
            max_drawdown, \
            entry_prices, \
            first_entry_idx, \
            last_add_idx
        qty = float(len(entry_prices))
        gross_cost = sum(entry_prices)
        total_cost = gross_cost * (1.0 + base.fee_rate)
        exit_value = qty * exit_price * (1.0 - base.fee_rate)
        return_pct = (exit_value / total_cost - 1.0) * 100.0
        equity *= 1.0 + return_pct / 100.0
        peak_equity = max(peak_equity, equity)
        max_drawdown = max(max_drawdown, (peak_equity - equity) / peak_equity)
        trades.append(
            BasketTrade(
                timeframe=base.interval,
                first_entry_time=bars[first_entry_idx].open_time,
                exit_time=bars[exit_idx].open_time,
                entry_count=len(entry_prices),
                add_count=max(len(entry_prices) - 1, 0),
                avg_entry_price=gross_cost / qty,
                exit_price=exit_price,
                return_pct=return_pct,
                exit_reason=exit_reason,
                bars_held=exit_idx - first_entry_idx,
                total_cost=total_cost,
                total_qty=qty,
            )
        )
        entry_prices = []
        first_entry_idx = -1
        last_add_idx = -1

    for idx, bar in enumerate(bars):
        if entry_prices:
            avg_entry = sum(entry_prices) / len(entry_prices)
            be_price = (
                break_even_price(avg_entry, base.fee_rate)
                if params.break_even_enabled
                else avg_entry
            )
            tp_price = max(
                avg_entry * (1.0 + params.tp_pct),
                be_price
                if params.break_even_enabled
                else avg_entry * (1.0 + params.tp_pct),
            )
            cat_price = (
                avg_entry * (1.0 - params.catastrophe_stop_pct)
                if params.catastrophe_stop_pct is not None
                else None
            )
            bars_held = idx - first_entry_idx

            if idx > first_entry_idx:
                if cat_price is not None and bar.low <= cat_price:
                    close_basket(idx, cat_price, "catastrophe_stop")
                    continue
                if bar.high >= tp_price:
                    close_basket(idx, tp_price, "break_even_or_tp")
                    continue
                if params.htf_invalidation_exit and htf_bear[idx]:
                    close_basket(idx, bar.close, "htf_invalidation")
                    continue
                if bars_held >= params.max_basket_bars:
                    close_basket(idx, bar.close, "basket_timeout")
                    continue

            underwater = bar.close <= avg_entry
            can_add = len(entry_prices) - 1 < params.max_add_count
            new_signal = long_signals[idx]
            if (
                new_signal
                and idx != last_add_idx
                and can_add
                and (underwater or not params.require_underwater_for_add)
            ):
                entry_prices.append(bar.close)
                last_add_idx = idx
                continue

        if not entry_prices and long_signals[idx]:
            entry_prices = [bar.close]
            first_entry_idx = idx
            last_add_idx = idx

    if entry_prices:
        close_basket(len(bars) - 1, bars[-1].close, "end_of_data")

    win_rate = (
        (sum(1 for trade in trades if trade.return_pct > 0) / len(trades) * 100.0)
        if trades
        else 0.0
    )
    avg_trade_pct = (
        sum(trade.return_pct for trade in trades) / len(trades) if trades else 0.0
    )
    max_adds_used = max((trade.add_count for trade in trades), default=0)
    max_basket_bars_held = max((trade.bars_held for trade in trades), default=0)
    avg_add_count = (
        sum(trade.add_count for trade in trades) / len(trades) if trades else 0.0
    )
    be_tp_pct = (
        sum(1 for trade in trades if trade.exit_reason == "break_even_or_tp")
        / len(trades)
        * 100.0
        if trades
        else 0.0
    )
    timeout_pct = (
        sum(1 for trade in trades if trade.exit_reason == "basket_timeout")
        / len(trades)
        * 100.0
        if trades
        else 0.0
    )
    catastrophe_pct = (
        sum(1 for trade in trades if trade.exit_reason == "catastrophe_stop")
        / len(trades)
        * 100.0
        if trades
        else 0.0
    )
    htf_pct = (
        sum(1 for trade in trades if trade.exit_reason == "htf_invalidation")
        / len(trades)
        * 100.0
        if trades
        else 0.0
    )

    metrics = BasketMetrics(
        timeframe=base.interval,
        trades=len(trades),
        win_rate_pct=win_rate,
        net_return_pct=(equity - 1.0) * 100.0,
        avg_trade_pct=avg_trade_pct,
        max_drawdown_pct=max_drawdown * 100.0,
        max_adds_used=max_adds_used,
        max_basket_bars_held=max_basket_bars_held,
        avg_add_count=avg_add_count,
        be_or_tp_exit_pct=be_tp_pct,
        timeout_exit_pct=timeout_pct,
        catastrophe_exit_pct=catastrophe_pct,
        htf_invalidation_exit_pct=htf_pct,
        tp_pct=params.tp_pct,
        max_add_count=params.max_add_count,
        break_even_enabled=params.break_even_enabled,
        catastrophe_stop_pct=params.catastrophe_stop_pct,
        max_basket_bars=params.max_basket_bars,
        require_underwater_for_add=params.require_underwater_for_add,
        htf_invalidation_exit=params.htf_invalidation_exit,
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

    base = BaseSignalConfig(symbol=args.symbol)
    bars = fetch_klines(
        base.symbol, base.interval, start_ms, end_ms, cache_dir, args.proxy
    )
    htf_bars = fetch_klines(
        base.symbol, base.htf_interval, start_ms, end_ms, cache_dir, args.proxy
    )

    all_rows: list[Dict[str, object]] = []
    best_metrics: Optional[BasketMetrics] = None
    best_params: Optional[AvgDownParams] = None
    best_trades: list[BasketTrade] = []

    combos = parameter_grid()
    if args.limit_combos > 0:
        combos = combos[: args.limit_combos]

    for idx, params in enumerate(combos, start=1):
        metrics, trades = backtest_avg_down(bars, htf_bars, base, params)
        all_rows.append(asdict(metrics))
        if idx % 25 == 0:
            print(f"tested {idx}/{len(combos)} combinations")
        if best_metrics is None or (
            metrics.net_return_pct,
            -metrics.max_drawdown_pct,
            metrics.win_rate_pct,
        ) > (
            best_metrics.net_return_pct,
            -best_metrics.max_drawdown_pct,
            best_metrics.win_rate_pct,
        ):
            best_metrics = metrics
            best_params = params
            best_trades = trades

    timestamp = datetime.now(tz=timezone.utc).strftime("%Y%m%d_%H%M%S")
    summary_path = results_dir / f"avg_down_4h_scan_{timestamp}.csv"
    best_path = results_dir / f"avg_down_4h_best_{timestamp}.csv"
    trades_path = results_dir / f"avg_down_4h_best_trades_{timestamp}.csv"
    write_csv(summary_path, all_rows)
    if best_metrics is not None and best_params is not None:
        write_csv(best_path, [asdict(best_metrics)])
        write_csv(
            trades_path,
            [trade_to_row(base, best_params, trade) for trade in best_trades],
        )
        print(
            f"best net_return={best_metrics.net_return_pct:.2f}% drawdown={best_metrics.max_drawdown_pct:.2f}% tp={best_metrics.tp_pct:.2%} adds={best_metrics.max_add_count} cat_stop={best_metrics.catastrophe_stop_pct}"
        )
    print(summary_path)
    print(best_path)
    print(trades_path)


if __name__ == "__main__":
    main()
