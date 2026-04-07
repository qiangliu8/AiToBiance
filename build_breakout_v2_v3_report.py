#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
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
        description="Build 1h breakout v2 vs v3 comparison workbook"
    )
    parser.add_argument("--v2-best", required=True)
    parser.add_argument("--v2-trades", required=True)
    parser.add_argument("--v3-best", required=True)
    parser.add_argument("--v3-trades", required=True)
    parser.add_argument(
        "--output", default="results/ETHUSDT_1h_breakout_v2_vs_v3_report.xlsx"
    )
    return parser.parse_args()


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def style_header(ws) -> None:
    for cell in ws[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")


def set_widths(ws) -> None:
    widths = {}
    for row in ws.iter_rows():
        for cell in row:
            if cell.value is None:
                continue
            widths[cell.column] = max(widths.get(cell.column, 0), len(str(cell.value)))
    for idx, width in widths.items():
        ws.column_dimensions[get_column_letter(idx)].width = min(max(width + 2, 10), 30)


def append_table(ws, headers, rows) -> None:
    ws.append(headers)
    for row in rows:
        ws.append(row)
    style_header(ws)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    set_widths(ws)


def summarize_trades(rows: list[dict[str, str]]) -> dict[str, float]:
    returns = [float(r["return_pct"]) for r in rows]
    longs = [float(r["return_pct"]) for r in rows if r["direction"] == "long"]
    shorts = [float(r["return_pct"]) for r in rows if r["direction"] == "short"]
    wins = sum(1 for r in returns if r > 0)
    return {
        "trade_count": len(rows),
        "win_rate": wins / len(rows) * 100.0 if rows else 0.0,
        "avg_trade": sum(returns) / len(returns) if returns else 0.0,
        "best_trade": max(returns) if returns else 0.0,
        "worst_trade": min(returns) if returns else 0.0,
        "long_avg": sum(longs) / len(longs) if longs else 0.0,
        "short_avg": sum(shorts) / len(shorts) if shorts else 0.0,
    }


def color_compare_sheet(ws) -> None:
    for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
        metric = row[0].value
        v2 = row[1].value
        v3 = row[2].value
        if not isinstance(v2, (int, float)) or not isinstance(v3, (int, float)):
            continue
        if metric in {"最大回撤%", "测试段回撤%"}:
            better_v2 = v2 < v3
        else:
            better_v2 = v2 > v3
        row[1].fill = GOOD_FILL if better_v2 else BAD_FILL
        row[2].fill = GOOD_FILL if not better_v2 else BAD_FILL


def build_trade_rows(rows: list[dict[str, str]], label: str) -> list[list[object]]:
    out = []
    for r in rows:
        out.append(
            [
                label,
                r["direction"],
                r["entry_time"],
                r["exit_time"],
                float(r["entry_price"]),
                float(r["exit_price"]),
                float(r["return_pct"]),
                r["exit_reason"],
                int(r["bars_held"]),
            ]
        )
    return out


def main() -> None:
    args = parse_args()
    v2_best = read_csv(Path(args.v2_best))[0]
    v3_best = read_csv(Path(args.v3_best))[0]
    v2_trades = read_csv(Path(args.v2_trades))
    v3_trades = read_csv(Path(args.v3_trades))
    v2_stats = summarize_trades(v2_trades)
    v3_stats = summarize_trades(v3_trades)

    wb = Workbook()
    ws = wb.active
    ws.title = "中文对比"
    rows = [
        [
            "总收益%",
            float(v2_best["net_return_pct"]),
            float(v3_best["net_return_pct"]),
            "v2收益更高，v3更保守",
        ],
        [
            "训练集收益%",
            float(v2_best["train_net_return_pct"]),
            float(v3_best["train_net_return_pct"]),
            "两者都为正，v2略高",
        ],
        [
            "测试集收益%",
            float(v2_best["test_net_return_pct"]),
            float(v3_best["test_net_return_pct"]),
            "v2略高",
        ],
        [
            "最大回撤%",
            float(v2_best["max_drawdown_pct"]),
            float(v3_best["max_drawdown_pct"]),
            "v3显著更低",
        ],
        [
            "测试段回撤%",
            float(v2_best["test_max_drawdown_pct"]),
            float(v3_best["test_max_drawdown_pct"]),
            "v3显著更低",
        ],
        [
            "Profit Factor",
            float(v2_best["profit_factor"]),
            float(v3_best["profit_factor"]),
            "v3显著更高",
        ],
        ["交易数", int(v2_best["trades"]), int(v3_best["trades"]), "v3大幅减少交易"],
        [
            "Long交易数",
            int(v2_best["long_trades"]),
            int(v3_best["long_trades"]),
            "long基本不变",
        ],
        [
            "Short交易数",
            int(v2_best["short_trades"]),
            int(v3_best["short_trades"]),
            "v3大幅过滤short",
        ],
        ["平均单笔%", v2_stats["avg_trade"], v3_stats["avg_trade"], "v3单笔质量更高"],
        ["Long平均单笔%", v2_stats["long_avg"], v3_stats["long_avg"], "long侧几乎一致"],
        [
            "Short平均单笔%",
            v2_stats["short_avg"],
            v3_stats["short_avg"],
            "v3 short更干净",
        ],
        ["最佳单笔%", v2_stats["best_trade"], v3_stats["best_trade"], "观察极值"],
        [
            "最差单笔%",
            v2_stats["worst_trade"],
            v3_stats["worst_trade"],
            "v3尾部风险更小",
        ],
    ]
    append_table(ws, ["指标", "v2", "v3", "解读"], rows)
    color_compare_sheet(ws)

    ws_params = wb.create_sheet("参数对比")
    param_rows = [
        ["版本", "核心参数摘要"],
        [
            "v2",
            f"EMA {v2_best['htf_ema_len']} / Breakout {v2_best['breakout_lookback']} / ADX {v2_best['adx_threshold']} / ATR% {v2_best['atr_pct_floor']} / Stop {v2_best['stop_atr_mult']} / Trail {v2_best['trail_atr_mult']} / Bars {v2_best['max_bars_in_trade']} / Vol {v2_best['volume_ratio_min']}",
        ],
        [
            "v3",
            f"EMA {v3_best['htf_ema_len']} / Breakout {v3_best['breakout_lookback']} / Long ADX {v3_best['long_adx_threshold']} / Short ADX {v3_best['short_adx_threshold']} / ATR% {v3_best['atr_pct_floor']} / Long Trail {v3_best['long_trail_atr_mult']} / Short Trail {v3_best['short_trail_atr_mult']} / Long Bars {v3_best['long_max_bars_in_trade']} / Short Bars {v3_best['short_max_bars_in_trade']} / Short Slope {v3_best['short_htf_slope_min']} / Short Vol {v3_best['short_volume_ratio_min']}",
        ],
    ]
    append_table(ws_params, param_rows[0], param_rows[1:])

    ws_all = wb.create_sheet("全部交易")
    all_trade_rows = build_trade_rows(v2_trades, "v2") + build_trade_rows(
        v3_trades, "v3"
    )
    append_table(
        ws_all,
        [
            "版本",
            "方向",
            "开仓时间",
            "平仓时间",
            "开仓价",
            "平仓价",
            "收益率%",
            "平仓原因",
            "持仓K数",
        ],
        all_trade_rows,
    )

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    wb.save(output)
    print(output)


if __name__ == "__main__":
    main()
