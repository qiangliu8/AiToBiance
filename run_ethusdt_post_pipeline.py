#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path

from build_ethusdt_strategy_context import build_context, write_output as write_context
from generate_ethusdt_analysis_card import build_card, write_output as write_card
from generate_ethusdt_post_template import render_post, validate_args
from update_ethusdt_market_data import (
    build_market_snapshot,
    write_output as write_market,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the full ETHUSDT post generation pipeline."
    )
    parser.add_argument("--symbol", default="ETHUSDT")
    parser.add_argument("--author", default="[你的名字/昵称]")
    parser.add_argument("--post-index", default="")
    parser.add_argument("--previous-thesis", default="")
    parser.add_argument("--previous-levels", default="")
    parser.add_argument(
        "--previous-status",
        default="生效中",
        choices=["生效中", "已验证", "部分验证", "失效"],
    )
    parser.add_argument("--previous-card", default="")
    parser.add_argument("--lookback-days", type=int, default=180)
    parser.add_argument("--cache-dir", default="cache")
    parser.add_argument("--results-dir", default="results")
    parser.add_argument("--proxy", default="")
    parser.add_argument(
        "--post-output",
        default="",
        help="Where to save the rendered post text.",
    )
    return parser.parse_args()


def build_context_args(
    args: argparse.Namespace, results_dir: Path
) -> argparse.Namespace:
    return argparse.Namespace(
        symbol=args.symbol,
        author=args.author,
        post_index=args.post_index,
        previous_thesis=args.previous_thesis
        or "等待 ETH 在关键分界附近给出方向确认，再决定按延续还是按回撤节奏处理。",
        previous_levels=args.previous_levels
        or "1H 分界、上方最近一档压力和下方最近一档支撑。",
        previous_status=args.previous_status,
        level_lookback_1h=72,
        level_lookback_4h=30,
        atr_period=14,
        output=str(results_dir / "eth_strategy_context.json"),
    )


def build_market_args(
    args: argparse.Namespace, results_dir: Path
) -> argparse.Namespace:
    return argparse.Namespace(
        symbol=args.symbol,
        intervals="15m,1h,4h,1d",
        lookback_days=args.lookback_days,
        cache_dir=args.cache_dir,
        proxy=args.proxy,
        output=str(results_dir / "eth_market_snapshot.json"),
    )


def build_card_args(args: argparse.Namespace, results_dir: Path) -> argparse.Namespace:
    return argparse.Namespace(
        symbol=args.symbol,
        context_file=str(results_dir / "eth_strategy_context.json"),
        previous_card=args.previous_card,
        market_snapshot=str(results_dir / "eth_market_snapshot.json"),
        cache_dir=args.cache_dir,
        proxy=args.proxy,
        lookback_days=args.lookback_days,
        output=str(results_dir / "eth_analysis_card.json"),
    )


def main() -> None:
    args = parse_args()
    results_dir = Path(args.results_dir)
    results_dir.mkdir(parents=True, exist_ok=True)

    context_args = build_context_args(args, results_dir)
    context = build_context(context_args)
    write_context(Path(context_args.output), context)

    market_args = build_market_args(args, results_dir)
    market_snapshot = build_market_snapshot(market_args)
    write_market(Path(market_args.output), market_snapshot)

    card_args = build_card_args(args, results_dir)
    card = build_card(card_args)
    write_card(Path(card_args.output), card)

    render_args = argparse.Namespace(**card)
    validate_args(render_args)
    content = render_post(render_args)
    post_output = (
        Path(args.post_output) if args.post_output else results_dir / "eth_post.txt"
    )
    post_output.parent.mkdir(parents=True, exist_ok=True)
    post_output.write_text(content + "\n", encoding="utf-8")

    print(f"Strategy context: {context_args.output}")
    print(f"Market snapshot: {market_args.output}")
    print(f"Analysis card: {card_args.output}")
    print(f"Post output: {post_output}")


if __name__ == "__main__":
    main()
