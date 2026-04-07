#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List

from scan_ethusdt_ma_sabres import (
    DEFAULT_HTF_MAP,
    backtest_with_trades,
    fetch_klines,
    parse_date_to_ms,
    strategy_params_from_row,
    trade_to_row,
    write_csv,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export per-trade records from an existing best_by_timeframe CSV."
    )
    parser.add_argument("--best-file", required=True)
    parser.add_argument("--symbol", default="ETHUSDT")
    parser.add_argument("--start", default="2023-01-01")
    parser.add_argument("--end", default="")
    parser.add_argument("--cache-dir", default="cache")
    parser.add_argument("--results-dir", default="results")
    parser.add_argument("--proxy", default="")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    best_file = Path(args.best_file)
    results_dir = Path(args.results_dir)
    cache_dir = Path(args.cache_dir)
    rows: List[Dict[str, str]] = []
    with best_file.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))

    if not rows:
        raise SystemExit("No best rows found in provided CSV.")

    start_ms = parse_date_to_ms(args.start)
    end_ms = (
        parse_date_to_ms(args.end)
        if args.end
        else int(datetime.now(tz=timezone.utc).timestamp() * 1000)
    )

    needed_intervals = {row["timeframe"] for row in rows}
    base_intervals = list(needed_intervals)
    needed_intervals.update(DEFAULT_HTF_MAP[interval] for interval in base_intervals)

    bars_by_interval = {}
    for interval in sorted(needed_intervals):
        bars_by_interval[interval] = fetch_klines(
            args.symbol, interval, start_ms, end_ms, cache_dir, args.proxy
        )

    trade_rows = []
    for row in rows:
        params = strategy_params_from_row(row)
        bars = bars_by_interval[params.interval]
        htf_bars = bars_by_interval[params.htf_interval]
        result = backtest_with_trades(bars, htf_bars, params, split_name="full")
        trade_rows.extend(
            trade_to_row(params.interval, params, trade, split_name="full")
            for trade in result.trades
        )

    timestamp = datetime.now(tz=timezone.utc).strftime("%Y%m%d_%H%M%S")
    output = results_dir / f"exported_trades_{timestamp}.csv"
    write_csv(output, trade_rows)
    print(output)


if __name__ == "__main__":
    main()
