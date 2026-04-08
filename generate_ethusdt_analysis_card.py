#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Sequence

from fetch_ethusdt_klines import Bar, atr_series, ema, fetch_klines, ms_to_iso8601
from build_ethusdt_strategy_context import build_context


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate an ETHUSDT analysis card for the post template pipeline."
    )
    parser.add_argument("--symbol", default="ETHUSDT")
    parser.add_argument("--context-file", default="results/eth_strategy_context.json")
    parser.add_argument("--previous-card", default="")
    parser.add_argument("--market-snapshot", default="results/eth_market_snapshot.json")
    parser.add_argument("--cache-dir", default="cache")
    parser.add_argument("--proxy", default="")
    parser.add_argument("--lookback-days", type=int, default=180)
    parser.add_argument(
        "--output",
        default="results/eth_analysis_card.json",
        help="Where to save the generated analysis card JSON.",
    )
    return parser.parse_args()


def load_json_file(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise SystemExit(f"JSON file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise SystemExit(f"Invalid JSON in file: {path}") from exc
    if not isinstance(data, dict):
        raise SystemExit(f"JSON root must be an object: {path}")
    return data


def load_context(args: argparse.Namespace) -> dict[str, Any]:
    path = Path(args.context_file)
    if path.exists():
        return load_json_file(path)
    fallback_args = argparse.Namespace(
        symbol=args.symbol,
        author="[你的名字/昵称]",
        post_index="",
        previous_thesis="等待 ETH 在关键分界附近给出方向确认，再决定按延续还是按回撤节奏处理。",
        previous_levels="1H 分界、上方最近一档压力和下方最近一档支撑。",
        previous_status="生效中",
        level_lookback_1h=72,
        level_lookback_4h=30,
        atr_period=14,
        output=args.context_file,
    )
    return build_context(fallback_args)


def load_previous_card(path_text: str) -> dict[str, Any]:
    if not path_text:
        return {}
    return load_json_file(Path(path_text))


def load_market_snapshot(path_text: str) -> dict[str, Any]:
    if not path_text:
        return {}
    path = Path(path_text)
    if not path.exists():
        return {}
    return load_json_file(path)


def validate_market_snapshot(snapshot: dict[str, Any], symbol: str) -> None:
    if not snapshot:
        return
    snapshot_symbol = str(snapshot.get("symbol", "")).strip()
    if snapshot_symbol and snapshot_symbol != symbol:
        raise SystemExit(
            f"Market snapshot symbol mismatch: expected {symbol}, got {snapshot_symbol}."
        )
    intervals = snapshot.get("intervals")
    if not isinstance(intervals, list):
        raise SystemExit("Market snapshot intervals must be a list.")
    required = {"15m", "1h", "4h", "1d"}
    present = {
        str(item.get("interval", "")).strip()
        for item in intervals
        if isinstance(item, dict)
    }
    missing = sorted(required - present)
    if missing:
        raise SystemExit(
            f"Market snapshot is missing required intervals: {', '.join(missing)}."
        )
    if not str(snapshot.get("generated_at", "")).strip():
        raise SystemExit("Market snapshot generated_at cannot be empty.")


def format_price(value: float) -> str:
    return f"{round(value):.0f}"


def format_level_pair(first: float, second: float) -> str:
    return f"{format_price(first)} / {format_price(second)}"


def recent_low(bars: Sequence[Bar], lookback: int) -> float:
    window = bars[-min(len(bars), max(lookback, 1)) :]
    return min(bar.low for bar in window)


def recent_high(bars: Sequence[Bar], lookback: int) -> float:
    window = bars[-min(len(bars), max(lookback, 1)) :]
    return max(bar.high for bar in window)


def level_distance_pct(price: float, level: float) -> float:
    if price == 0:
        return 0.0
    return abs(price - level) / price * 100.0


def next_post_index(context: dict[str, Any], previous_card: dict[str, Any]) -> str:
    previous_value = str(previous_card.get("post_index", "")).strip()
    if previous_value.isdigit():
        return str(int(previous_value) + 1)
    context_value = str(context.get("post_index", "")).strip()
    return context_value


def determine_bias(
    price_1h: float,
    ema20_1h: float,
    ema50_1h: float,
    price_4h: float,
    ema20_4h: float,
    ema50_4h: float,
    divider: float,
    atr_1h: float,
) -> tuple[str, str]:
    buffer_pct = level_distance_pct(price_1h, divider)
    bullish = price_1h > ema20_1h > ema50_1h and price_4h > ema20_4h > ema50_4h
    bearish = price_1h < ema20_1h < ema50_1h and price_4h < ema20_4h < ema50_4h
    transition = (price_1h > ema20_1h and price_4h < ema20_4h) or (
        price_1h < ema20_1h and price_4h > ema20_4h
    )
    near_divider = buffer_pct <= max(
        level_distance_pct(price_1h, price_1h - atr_1h), 0.6
    )

    if bullish and not near_divider:
        return "多头延续", "1H 和 4H 都维持在趋势均线上方，结构偏向继续上探。"
    if bearish and not near_divider:
        return "空头延续", "1H 和 4H 都压在趋势均线下方，结构偏向继续下探。"
    if transition:
        return "转折过渡", "短周期与大级别方向暂时不一致，行情更像在切换节奏。"
    return "震荡整理", "价格贴近分界来回拉扯，更适合按区间与确认处理。"


def build_paths(
    bias: str,
    divider: float,
    support_1: float,
    support_2: float,
    resistance_1: float,
    resistance_2: float,
) -> dict[str, str]:
    divider_text = format_price(divider)
    support_pair = format_level_pair(support_1, support_2)
    resistance_pair = format_level_pair(resistance_1, resistance_2)

    if bias == "多头延续":
        return {
            "continuation_condition": f"{divider_text} 上方",
            "main_path": f"{resistance_pair} 区域",
            "reversal_condition": f"{divider_text} 下方",
            "fallback_path": f"回踩 {support_pair} 一带重新整理",
            "strategy_line": f"先看 {divider_text} 上方的延续质量，不追高，等回踩确认后再处理上方 {resistance_pair}",
        }
    if bias == "空头延续":
        return {
            "continuation_condition": f"{divider_text} 下方",
            "main_path": f"{support_pair} 区域",
            "reversal_condition": f"{divider_text} 上方",
            "fallback_path": f"重新回到 {resistance_pair} 压力带内震荡",
            "strategy_line": f"先看 {divider_text} 下方是否继续走弱，反抽不过再处理回落，重点盯住 {support_pair}",
        }
    if bias == "转折过渡":
        return {
            "continuation_condition": f"{divider_text} 一线被重新站稳 / 跌回后确认",
            "main_path": f"先看价格往 {resistance_pair} 或 {support_pair} 哪边选择方向",
            "reversal_condition": f"{divider_text} 附近再度假突破 / 假跌破",
            "fallback_path": "继续按转折失败后的区间震荡去应对",
            "strategy_line": f"先等 {divider_text} 一线给出真确认，再跟随，不在分界中间追单",
        }
    return {
        "continuation_condition": f"{divider_text} 一带反复拉扯后仍守住区间",
        "main_path": f"继续按 {support_pair} 到 {resistance_pair} 的箱体处理",
        "reversal_condition": f"{divider_text} 被有效突破或跌破",
        "fallback_path": "从整理切换到趋势延续节奏",
        "strategy_line": f"区间里少追单，等 {divider_text} 及边界位确认后再做处理",
    }


def build_change_summary(
    bias: str,
    previous_card: dict[str, Any],
    divider: float,
    price_1h: float,
) -> tuple[str, str]:
    previous_bias = str(previous_card.get("current_bias", "")).strip()
    previous_divider_text = str(previous_card.get("divider", "")).strip()
    if not previous_bias and not previous_divider_text:
        return "normal", ""

    summary_parts: list[str] = []
    mode = "normal"
    if previous_bias and previous_bias != bias:
        summary_parts.append(f"方向判断从“{previous_bias}”切换到“{bias}”")
        mode = "high-change"

    if previous_divider_text:
        try:
            previous_divider = float(previous_divider_text.replace("/", " ").split()[0])
        except ValueError:
            previous_divider = divider
        delta_pct = level_distance_pct(previous_divider, divider)
        if delta_pct >= 1.0:
            summary_parts.append(
                f"关键分界从 {format_price(previous_divider)} 调整到 {format_price(divider)}，当前价格在 {format_price(price_1h)} 一带"
            )
            mode = "high-change"

    return mode, "；".join(summary_parts)


def ensure_interval_data(
    symbol: str,
    interval: str,
    lookback_days: int,
    cache_dir: Path,
    proxy: str,
) -> list[Bar]:
    end_dt = datetime.now(tz=timezone.utc)
    start_dt = end_dt - timedelta(days=max(lookback_days, 30))
    return fetch_klines(
        symbol,
        interval,
        int(start_dt.timestamp() * 1000),
        int(end_dt.timestamp() * 1000),
        cache_dir,
        proxy,
    )


def latest_indicator(series: Sequence[float | None], label: str) -> float:
    value = series[-1]
    if value is None:
        raise SystemExit(f"Latest {label} is unavailable.")
    return float(value)


def build_card(args: argparse.Namespace) -> dict[str, Any]:
    context = load_context(args)
    previous_card = load_previous_card(args.previous_card)
    market_snapshot = load_market_snapshot(args.market_snapshot)
    validate_market_snapshot(market_snapshot, args.symbol)
    cache_dir = Path(args.cache_dir)
    bars_1h = ensure_interval_data(
        args.symbol, "1h", args.lookback_days, cache_dir, args.proxy
    )
    bars_4h = ensure_interval_data(
        args.symbol, "4h", args.lookback_days, cache_dir, args.proxy
    )
    bars_1d = ensure_interval_data(
        args.symbol, "1d", args.lookback_days, cache_dir, args.proxy
    )
    bars_15m = ensure_interval_data(
        args.symbol, "15m", max(args.lookback_days // 4, 30), cache_dir, args.proxy
    )
    if min(len(bars_1h), len(bars_4h), len(bars_1d), len(bars_15m)) < 60:
        raise SystemExit("Not enough market data loaded to build the analysis card.")

    ema20_1h = latest_indicator(ema([bar.close for bar in bars_1h], 20), "1h EMA20")
    ema50_1h = latest_indicator(ema([bar.close for bar in bars_1h], 50), "1h EMA50")
    ema20_4h = latest_indicator(ema([bar.close for bar in bars_4h], 20), "4h EMA20")
    ema50_4h = latest_indicator(ema([bar.close for bar in bars_4h], 50), "4h EMA50")
    ema20_1d = latest_indicator(ema([bar.close for bar in bars_1d], 20), "1d EMA20")
    atr_period = int(context.get("level_config", {}).get("atr_period", 14))
    atr_1h = latest_indicator(atr_series(bars_1h, atr_period), "1h ATR")

    price_1h = bars_1h[-1].close
    price_4h = bars_4h[-1].close
    divider = (ema20_1h + ema20_4h) / 2.0
    level_cfg = context.get("level_config", {})
    lookback_1h = int(level_cfg.get("level_lookback_1h", 72))
    lookback_4h = int(level_cfg.get("level_lookback_4h", 30))

    support_1 = min(recent_low(bars_1h, lookback_1h), divider - atr_1h * 0.5)
    support_2 = min(recent_low(bars_4h, lookback_4h), support_1 - atr_1h * 0.8)
    resistance_1 = max(recent_high(bars_1h, lookback_1h), divider + atr_1h * 0.5)
    resistance_2 = max(recent_high(bars_4h, lookback_4h), resistance_1 + atr_1h * 0.8)

    bias, bias_reason = determine_bias(
        price_1h,
        ema20_1h,
        ema50_1h,
        price_4h,
        ema20_4h,
        ema50_4h,
        divider,
        atr_1h,
    )
    path_bundle = build_paths(
        bias, divider, support_1, support_2, resistance_1, resistance_2
    )
    analysis_mode, change_summary = build_change_summary(
        bias, previous_card, divider, price_1h
    )

    previous_levels = str(
        previous_card.get("previous_levels")
        or previous_card.get("support")
        or context.get("previous_levels", "")
    ).strip()
    if not previous_levels:
        previous_levels = context.get("previous_levels", "")

    previous_thesis = str(
        previous_card.get("previous_thesis") or context.get("previous_thesis", "")
    ).strip()
    previous_status = str(
        previous_card.get("previous_status") or context.get("previous_status", "生效中")
    ).strip()

    latest_execution_close = bars_15m[-1].close
    generated_at = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    support_text = format_level_pair(support_1, support_2)
    resistance_text = format_level_pair(resistance_1, resistance_2)
    divider_text = format_price(divider)

    card = {
        "post_index": next_post_index(context, previous_card),
        "author": str(context.get("author", "[你的名字/昵称]")),
        "previous_thesis": previous_thesis,
        "previous_levels": previous_levels,
        "previous_status": previous_status,
        "current_bias": bias,
        "continuation_condition": path_bundle["continuation_condition"],
        "main_path": path_bundle["main_path"],
        "reversal_condition": path_bundle["reversal_condition"],
        "fallback_path": path_bundle["fallback_path"],
        "support": support_text,
        "resistance": resistance_text,
        "divider": divider_text,
        "strategy_line": path_bundle["strategy_line"],
        "analysis_mode": analysis_mode,
        "change_summary": change_summary,
        "meta": {
            "symbol": args.symbol,
            "generated_at": generated_at,
            "latest_price_1h": round(price_1h, 2),
            "latest_price_15m": round(latest_execution_close, 2),
            "ema20_1h": round(ema20_1h, 2),
            "ema50_1h": round(ema50_1h, 2),
            "ema20_4h": round(ema20_4h, 2),
            "ema50_4h": round(ema50_4h, 2),
            "ema20_1d": round(ema20_1d, 2),
            "atr_1h": round(atr_1h, 2),
            "bias_reason": bias_reason,
            "market_snapshot_generated_at": market_snapshot.get("generated_at", ""),
            "latest_1h_open_time": ms_to_iso8601(bars_1h[-1].open_time),
        },
    }
    return card


def write_output(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def main() -> None:
    args = parse_args()
    payload = build_card(args)
    output_path = Path(args.output)
    write_output(output_path, payload)
    print(f"Generated analysis card: {output_path}")


if __name__ == "__main__":
    main()
