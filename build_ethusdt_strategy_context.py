#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build the default strategy context used by the ETHUSDT post pipeline."
    )
    parser.add_argument("--symbol", default="ETHUSDT")
    parser.add_argument("--author", default="[你的名字/昵称]")
    parser.add_argument("--post-index", default="")
    parser.add_argument(
        "--previous-thesis",
        default="等待 ETH 在关键分界附近给出方向确认，再决定按延续还是按回撤节奏处理。",
    )
    parser.add_argument(
        "--previous-levels",
        default="1H 分界、上方最近一档压力和下方最近一档支撑。",
    )
    parser.add_argument(
        "--previous-status",
        default="生效中",
        choices=["生效中", "已验证", "部分验证", "失效"],
    )
    parser.add_argument("--level-lookback-1h", type=int, default=72)
    parser.add_argument("--level-lookback-4h", type=int, default=30)
    parser.add_argument("--atr-period", type=int, default=14)
    parser.add_argument(
        "--output",
        default="results/eth_strategy_context.json",
        help="Where to save the strategy context JSON.",
    )
    return parser.parse_args()


def build_context(args: argparse.Namespace) -> dict[str, object]:
    return {
        "symbol": args.symbol,
        "author": args.author.strip() or "[你的名字/昵称]",
        "post_index": args.post_index.strip(),
        "previous_thesis": args.previous_thesis.strip(),
        "previous_levels": args.previous_levels.strip(),
        "previous_status": args.previous_status,
        "timeframes": {
            "trigger": "1h",
            "trend": "4h",
            "macro": "1d",
            "execution": "15m",
        },
        "level_config": {
            "level_lookback_1h": max(args.level_lookback_1h, 24),
            "level_lookback_4h": max(args.level_lookback_4h, 10),
            "atr_period": max(args.atr_period, 5),
        },
        "narrative_preferences": {
            "bias_labels": ["多头延续", "空头延续", "震荡整理", "转折过渡"],
            "focus": "持续跟踪 ETHUSDT 的结构变化与关键位得失",
        },
    }


def write_output(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def main() -> None:
    args = parse_args()
    payload = build_context(args)
    output_path = Path(args.output)
    write_output(output_path, payload)
    print(f"Built strategy context: {output_path}")


if __name__ == "__main__":
    main()
