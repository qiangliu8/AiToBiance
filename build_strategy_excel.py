#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
HEADER_FONT = Font(color="FFFFFF", bold=True)
GOOD_FILL = PatternFill("solid", fgColor="E2F0D9")
BAD_FILL = PatternFill("solid", fgColor="FCE4D6")
WARN_FILL = PatternFill("solid", fgColor="FFF2CC")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build a readable Excel report from strategy CSV outputs."
    )
    parser.add_argument("--best-file", required=True)
    parser.add_argument("--trades-file", required=True)
    parser.add_argument("--output", default="results/ETHUSDT_策略回测汇总.xlsx")
    return parser.parse_args()


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def get_float(row: dict[str, str], key: str, default: float = 0.0) -> float:
    value = row.get(key, "")
    return float(value) if value not in ("", None) else default


def get_int(row: dict[str, str], key: str, default: int = 0) -> int:
    value = row.get(key, "")
    return int(float(value)) if value not in ("", None) else default


def summary_param_label(row: dict[str, str]) -> str:
    if "stop_mode" in row:
        return (
            f"{row['stop_mode']} / ATR {row['initial_atr_mult']} / TP1 {row['tp1_r_multiple']}R / "
            f"Trail {row['trail_atr_mult']} / Bars {row['max_bars_in_trade']}"
        )
    if "breakout_lookback" in row:
        return (
            f"HTF EMA {row['htf_ema_len']} / Breakout {row['breakout_lookback']} / ADX {row['adx_threshold']} / "
            f"ATR% {row['atr_pct_floor']} / Stop {row['stop_atr_mult']} / Trail {row['trail_atr_mult']} / Bars {row['max_bars_in_trade']}"
        )
    return "参数见明细"


def trade_param_label(row: dict[str, str]) -> str:
    if "stop_mode" in row:
        return (
            f"{row['stop_mode']} / ATR {row['initial_atr_mult']} / TP1 {row['tp1_r_multiple']}R / "
            f"Trail {row['trail_atr_mult']} / Bars {row['max_bars_in_trade']}"
        )
    if "breakout_lookback" in row:
        return (
            f"HTF EMA {row['htf_ema_len']} / Breakout {row['breakout_lookback']} / ADX {row['adx_threshold']} / "
            f"ATR% {row['atr_pct_floor']} / Stop {row['stop_atr_mult']} / Trail {row['trail_atr_mult']} / Bars {row['max_bars_in_trade']}"
        )
    return "参数见明细"


def set_widths(ws) -> None:
    widths = {}
    for row in ws.iter_rows():
        for cell in row:
            if cell.value is None:
                continue
            widths[cell.column] = max(widths.get(cell.column, 0), len(str(cell.value)))
    for idx, width in widths.items():
        ws.column_dimensions[get_column_letter(idx)].width = min(max(width + 2, 10), 28)


def style_header(ws, row: int = 1) -> None:
    for cell in ws[row]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")


def append_table(ws, headers: list[str], rows: list[list[object]]) -> None:
    ws.append(headers)
    for row in rows:
        ws.append(row)
    style_header(ws)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    set_widths(ws)


def build_summary_rows(best_rows: list[dict[str, str]]) -> list[list[object]]:
    output = []
    rank_map = {"4h": 1, "2h": 2, "1h": 3, "30m": 4, "15m": 5}
    for row in sorted(best_rows, key=lambda item: rank_map.get(item["timeframe"], 99)):
        timeframe = row["timeframe"]
        full_return = float(row["net_return_pct"])
        test_return = float(row["test_net_return_pct"])
        drawdown = float(row["max_drawdown_pct"])
        if timeframe == "4h":
            verdict = "最优，优先使用"
        elif timeframe == "2h":
            verdict = "次优，可用"
        elif timeframe == "1h":
            verdict = "一般，可观察"
        elif timeframe == "30m":
            verdict = "不推荐"
        else:
            verdict = "明显不适合"
        output.append(
            [
                timeframe,
                verdict,
                round(full_return, 2),
                round(test_return, 2),
                round(drawdown, 2),
                int(row["trades"]),
                summary_param_label(row),
            ]
        )
    return output


def apply_summary_colors(ws) -> None:
    for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
        full_return = row[2].value
        drawdown = row[4].value
        if isinstance(full_return, (int, float)):
            row[2].fill = GOOD_FILL if full_return > 0 else BAD_FILL
        if isinstance(drawdown, (int, float)):
            row[4].fill = (
                GOOD_FILL
                if drawdown <= 15
                else WARN_FILL
                if drawdown <= 30
                else BAD_FILL
            )


def build_trade_rows(
    trades: list[dict[str, str]], default_timeframe: str = ""
) -> list[list[object]]:
    rows = []
    for row in trades:
        rows.append(
            [
                row.get("timeframe", default_timeframe),
                row["direction"],
                row["entry_time"],
                row["exit_time"],
                float(row["entry_price"]),
                float(row["exit_price"]),
                float(row["return_pct"]),
                row["exit_reason"],
                int(row["bars_held"]),
                trade_param_label(row),
            ]
        )
    return rows


def add_stats_sheet(wb: Workbook, trades: list[dict[str, str]]) -> None:
    grouped = defaultdict(list)
    for row in trades:
        grouped[row.get("timeframe", "1h")].append(float(row["return_pct"]))
    ws = wb.create_sheet("交易统计")
    headers = ["周期", "交易数", "胜率%", "平均单笔%", "最大盈利%", "最大亏损%"]
    rows = []
    order = ["4h", "2h", "1h", "30m", "15m"]
    for timeframe in order:
        values = grouped.get(timeframe, [])
        if not values:
            continue
        wins = sum(1 for value in values if value > 0)
        rows.append(
            [
                timeframe,
                len(values),
                round(wins / len(values) * 100, 2),
                round(sum(values) / len(values), 4),
                round(max(values), 4),
                round(min(values), 4),
            ]
        )
    append_table(ws, headers, rows)


def main() -> None:
    args = parse_args()
    best_rows = read_csv(Path(args.best_file))
    trades = read_csv(Path(args.trades_file))

    wb = Workbook()
    ws_summary = wb.active
    ws_summary.title = "中文汇总"
    summary_headers = [
        "周期",
        "结论",
        "总收益%",
        "测试段收益%",
        "最大回撤%",
        "交易次数",
        "核心参数",
    ]
    append_table(ws_summary, summary_headers, build_summary_rows(best_rows))
    apply_summary_colors(ws_summary)

    add_stats_sheet(wb, trades)

    trade_headers = [
        "周期",
        "方向",
        "开仓时间",
        "平仓时间",
        "开仓价",
        "平仓价",
        "收益率%",
        "平仓原因",
        "持仓K数",
        "参数摘要",
    ]
    ws_all = wb.create_sheet("全部交易")
    default_timeframe = best_rows[0]["timeframe"] if best_rows else ""
    append_table(ws_all, trade_headers, build_trade_rows(trades, default_timeframe))

    order = ["4h", "2h", "1h", "30m", "15m"]
    for timeframe in order:
        subset = [
            row
            for row in trades
            if row.get("timeframe", default_timeframe) == timeframe
        ]
        if not subset:
            continue
        ws = wb.create_sheet(f"交易_{timeframe}")
        append_table(ws, trade_headers, build_trade_rows(subset, timeframe))

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    wb.save(output)
    print(output)


if __name__ == "__main__":
    main()
