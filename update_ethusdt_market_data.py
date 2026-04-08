#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fetch_ethusdt_klines import fetch_klines, ms_to_iso8601


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Update local ETHUSDT market data cache for the post pipeline."
    )
    parser.add_argument("--symbol", default="ETHUSDT")
    parser.add_argument("--intervals", default="15m,1h,4h,1d")
    parser.add_argument("--lookback-days", type=int, default=180)
    parser.add_argument("--cache-dir", default="cache")
    parser.add_argument("--proxy", default="")
    parser.add_argument(
        "--output",
        default="results/eth_market_snapshot.json",
        help="Where to save the market snapshot JSON.",
    )
    return parser.parse_args()


def build_market_snapshot(args: argparse.Namespace) -> dict[str, object]:
    intervals = [item.strip() for item in args.intervals.split(",") if item.strip()]
    now = datetime.now(tz=timezone.utc)
    start = now - timedelta(days=max(args.lookback_days, 5))
    start_ms = int(start.timestamp() * 1000)
    end_ms = int(now.timestamp() * 1000)
    cache_dir = Path(args.cache_dir)

    interval_rows: list[dict[str, object]] = []
    for interval in intervals:
        bars = fetch_klines(
            args.symbol,
            interval,
            start_ms,
            end_ms,
            cache_dir,
            args.proxy,
        )
        if not bars:
            raise SystemExit(f"No bars loaded for {args.symbol} {interval}.")
        latest = bars[-1]
        interval_rows.append(
            {
                "interval": interval,
                "bars": len(bars),
                "latest_open_time": latest.open_time,
                "latest_open_time_iso": ms_to_iso8601(latest.open_time),
                "latest_close": latest.close,
                "latest_high": latest.high,
                "latest_low": latest.low,
                "latest_volume": latest.volume,
            }
        )

    return {
        "symbol": args.symbol,
        "lookback_days": args.lookback_days,
        "generated_at": now.strftime("%Y-%m-%d %H:%M:%S UTC"),
        "intervals": interval_rows,
    }


def write_output(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def main() -> None:
    args = parse_args()
    payload = build_market_snapshot(args)
    output_path = Path(args.output)
    write_output(output_path, payload)
    print(f"Updated market snapshot: {output_path}")


if __name__ == "__main__":
    main()
