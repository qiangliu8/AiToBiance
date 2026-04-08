#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path


AI_DISCLOSURE = (
    "说明：本系列会结合 AI 做前帖追踪、关键位整理和情景推演，"
    "用来提升分析的连续性和完整度。AI负责辅助整理，最终判断仍由我自己完成。"
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate a Binance Square ETHUSDT post template."
    )
    parser.add_argument("--post-index", default="")
    parser.add_argument(
        "--card-file", default="", help="Path to a JSON daily analysis card."
    )
    parser.add_argument("--author", default="")
    parser.add_argument("--previous-thesis", default="")
    parser.add_argument("--previous-levels", default="")
    parser.add_argument("--previous-status", default="")
    parser.add_argument("--current-bias", default="")
    parser.add_argument("--continuation-condition", default="")
    parser.add_argument("--main-path", default="")
    parser.add_argument("--reversal-condition", default="")
    parser.add_argument("--fallback-path", default="")
    parser.add_argument("--support", default="")
    parser.add_argument("--resistance", default="")
    parser.add_argument("--divider", default="")
    parser.add_argument("--strategy-line", default="")
    parser.add_argument(
        "--analysis-mode",
        default="normal",
        choices=["", "normal", "high-change"],
    )
    parser.add_argument(
        "--change-summary",
        default="",
        help="Required when --analysis-mode=high-change.",
    )
    parser.add_argument(
        "--output",
        default="",
        help="Optional path to save the generated post as UTF-8 text.",
    )
    return parser.parse_args()


def normalize_text(value: str) -> str:
    return value.strip()


def strip_terminal_punctuation(value: str) -> str:
    return value.rstrip("。！？!?；;,.， ")


def normalize_args(args: argparse.Namespace) -> None:
    text_fields = [
        "card_file",
        "post_index",
        "author",
        "previous_thesis",
        "previous_levels",
        "previous_status",
        "current_bias",
        "continuation_condition",
        "main_path",
        "reversal_condition",
        "fallback_path",
        "support",
        "resistance",
        "divider",
        "strategy_line",
        "analysis_mode",
        "change_summary",
        "output",
    ]
    for field in text_fields:
        setattr(args, field, normalize_text(getattr(args, field)))


def load_card_file(path: Path) -> dict[str, str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise SystemExit(f"Card file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise SystemExit(f"Invalid JSON in card file: {path}") from exc
    if not isinstance(data, dict):
        raise SystemExit("Card file must contain a JSON object.")
    return {
        str(key): "" if value is None else str(value) for key, value in data.items()
    }


def merge_card(args: argparse.Namespace) -> None:
    if not args.card_file:
        return
    card = load_card_file(Path(args.card_file))
    field_map = {
        "post_index": "post_index",
        "author": "author",
        "previous_thesis": "previous_thesis",
        "previous_levels": "previous_levels",
        "previous_status": "previous_status",
        "current_bias": "current_bias",
        "continuation_condition": "continuation_condition",
        "main_path": "main_path",
        "reversal_condition": "reversal_condition",
        "fallback_path": "fallback_path",
        "support": "support",
        "resistance": "resistance",
        "divider": "divider",
        "strategy_line": "strategy_line",
        "analysis_mode": "analysis_mode",
        "change_summary": "change_summary",
    }
    for arg_name, card_key in field_map.items():
        current_value = getattr(args, arg_name)
        if current_value:
            continue
        if card_key in card:
            setattr(args, arg_name, card[card_key])


def validate_args(args: argparse.Namespace) -> None:
    required_text_fields = [
        "previous_thesis",
        "previous_levels",
        "previous_status",
        "current_bias",
        "continuation_condition",
        "main_path",
        "reversal_condition",
        "fallback_path",
        "support",
        "resistance",
        "divider",
        "strategy_line",
    ]
    for field in required_text_fields:
        if not getattr(args, field):
            raise SystemExit(f"--{field.replace('_', '-')} cannot be empty.")
    if args.previous_status not in {"生效中", "已验证", "部分验证", "失效"}:
        raise SystemExit(
            "--previous-status must be one of: 生效中, 已验证, 部分验证, 失效."
        )
    if args.current_bias not in {"多头延续", "空头延续", "震荡整理", "转折过渡"}:
        raise SystemExit(
            "--current-bias must be one of: 多头延续, 空头延续, 震荡整理, 转折过渡."
        )
    if args.analysis_mode == "high-change" and not args.change_summary.strip():
        raise SystemExit(
            "--change-summary is required when --analysis-mode=high-change."
        )
    if args.analysis_mode == "":
        args.analysis_mode = "normal"


def build_title(post_index: str) -> str:
    if post_index.strip():
        return f"ETH 跟踪手记 #{post_index}｜ETHUSDT 结构更新"
    return "ETH 跟踪手记｜ETHUSDT 结构更新"


def build_analysis_section(args: argparse.Namespace) -> str:
    if args.analysis_mode == "high-change":
        return "\n".join(
            [
                "【这次我是怎么分析的】",
                "今天和上一帖最大的不同，不是涨跌本身，而是结构发生了变化。",
                "",
                "我会先看大级别方向有没有被破坏，再看 1H 关键位是有效突破、跌破，还是一次假动作，最后用更小级别确认这里到底是延续、修正，还是重新回到区间。",
                f"和上一帖相比，这次最关键的变化在于：{args.change_summary}。",
                "这篇内容也结合了 AI 做前帖追踪、关键位整理和情景推演，但最终方向判断仍由我自己完成。",
            ]
        )

    return "\n".join(
        [
            "【这次我是怎么分析的】",
            "我会先看大级别结构有没有变化，再看 1H 的关键位是否被有效突破或跌破，最后结合更小级别确认这里是延续、假突破，还是重新回到区间。",
            "这篇内容会结合 AI 做前帖追踪、关键位整理和情景推演，但最终方向判断仍由我自己来定。",
        ]
    )


def render_post(args: argparse.Namespace) -> str:
    author_name = args.author.strip() or "[你的名字/昵称]"
    previous_thesis = strip_terminal_punctuation(args.previous_thesis)
    previous_levels = strip_terminal_punctuation(args.previous_levels)
    main_path = strip_terminal_punctuation(args.main_path)
    fallback_path = strip_terminal_punctuation(args.fallback_path)
    strategy_line = strip_terminal_punctuation(args.strategy_line)
    sections = [
        build_title(args.post_index),
        "",
        AI_DISCLOSURE,
        "",
        "【延续上篇】",
        f"上一帖我提到的核心逻辑是：{previous_thesis}。",
        f"当时重点看的关键位是：{previous_levels}。",
        f"到目前为止，这套逻辑属于：{args.previous_status}。",
        f"这次更新，重点不是重新猜方向，而是看 {args.divider} 这个位置现在是否还成立。",
        "",
        "【今天我怎么看】",
        f"ETHUSDT 当前更偏向：{args.current_bias}。",
        f"只要价格继续维持在 {args.continuation_condition}，我更倾向于先看向 {main_path}。",
        f"如果重新跌回 / 站回 {args.reversal_condition}，那今天的节奏就要按{fallback_path}去处理。",
        "",
        "【关键位先记住】",
        f"- 支撑：{args.support}",
        f"- 压力：{args.resistance}",
        f"- 分界：{args.divider}",
        "",
        build_analysis_section(args),
        "",
        "【一句策略】",
        f"我的思路是：{strategy_line}。",
        f"今天真正值得盯住的，不是情绪，而是 {args.divider} 的得失。",
        "",
        "【签名收尾】",
        f"我是 {author_name}。",
        "继续只做 ETH 的连续跟踪，不追热点，只跟踪关键变化。",
        "结论可以更新，但逻辑必须连续。",
    ]
    return "\n".join(sections)


def write_output(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content + "\n", encoding="utf-8")


def main() -> None:
    args = parse_args()
    normalize_args(args)
    merge_card(args)
    normalize_args(args)
    validate_args(args)
    content = render_post(args)
    print(content)
    if args.output:
        write_output(Path(args.output), content)


if __name__ == "__main__":
    main()
