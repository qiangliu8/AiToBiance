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
        description="Build breakout v2/v3/v4 comparison workbook"
    )
    parser.add_argument("--v2-best", required=True)
    parser.add_argument("--v2-trades", required=True)
    parser.add_argument("--v3-best", required=True)
    parser.add_argument("--v3-trades", required=True)
    parser.add_argument("--v4-best", required=True)
    parser.add_argument("--v4-trades", required=True)
    parser.add_argument(
        "--output", default="results/ETHUSDT_1h_breakout_v2_v3_v4_report.xlsx"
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
        ws.column_dimensions[get_column_letter(idx)].width = min(max(width + 2, 10), 32)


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


def classify_style(best_row: dict[str, str], label: str) -> str:
    dd = float(best_row["max_drawdown_pct"])
    trades = int(best_row["trades"])
    if label == "v2":
        return "激进"
    if label == "v3":
        return "稳健"
    if dd <= 5 and trades <= 20:
        return "稳健"
    if dd >= 10:
        return "激进"
    return "均衡"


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
    variants = {
        "v2": {
            "best": read_csv(Path(args.v2_best))[0],
            "trades": read_csv(Path(args.v2_trades)),
        },
        "v3": {
            "best": read_csv(Path(args.v3_best))[0],
            "trades": read_csv(Path(args.v3_trades)),
        },
        "v4": {
            "best": read_csv(Path(args.v4_best))[0],
            "trades": read_csv(Path(args.v4_trades)),
        },
    }
    stats = {key: summarize_trades(value["trades"]) for key, value in variants.items()}

    wb = Workbook()
    ws = wb.active
    ws.title = "中文总览"
    rows = []
    for key in ("v2", "v3", "v4"):
        best = variants[key]["best"]
        rows.append(
            [
                key,
                classify_style(best, key),
                round(float(best["net_return_pct"]), 2),
                round(float(best["train_net_return_pct"]), 2),
                round(float(best["test_net_return_pct"]), 2),
                round(float(best["max_drawdown_pct"]), 2),
                round(float(best["profit_factor"]), 2),
                int(best["trades"]),
                int(best["long_trades"]),
                int(best["short_trades"]),
                round(stats[key]["avg_trade"], 4),
                round(stats[key]["long_avg"], 4),
                round(stats[key]["short_avg"], 4),
            ]
        )
    append_table(
        ws,
        [
            "版本",
            "风格定位",
            "总收益%",
            "训练集收益%",
            "测试集收益%",
            "最大回撤%",
            "Profit Factor",
            "交易数",
            "Long数",
            "Short数",
            "平均单笔%",
            "Long平均%",
            "Short平均%",
        ],
        rows,
    )

    for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
        full_ret = row[2].value
        dd = row[5].value
        pf = row[6].value
        if isinstance(full_ret, (int, float)):
            row[2].fill = GOOD_FILL if full_ret > 0 else BAD_FILL
        if isinstance(dd, (int, float)):
            row[5].fill = GOOD_FILL if dd <= 5 else WARN_FILL if dd <= 12 else BAD_FILL
        if isinstance(pf, (int, float)):
            row[6].fill = (
                GOOD_FILL if pf >= 1.5 else WARN_FILL if pf >= 1.0 else BAD_FILL
            )

    ws2 = wb.create_sheet("参数对比")
    param_rows = [
        [
            "v2",
            f"EMA {variants['v2']['best']['htf_ema_len']} / Breakout {variants['v2']['best']['breakout_lookback']} / ADX {variants['v2']['best']['adx_threshold']} / ATR% {variants['v2']['best']['atr_pct_floor']} / Stop {variants['v2']['best']['stop_atr_mult']} / Trail {variants['v2']['best']['trail_atr_mult']} / Bars {variants['v2']['best']['max_bars_in_trade']} / Vol {variants['v2']['best']['volume_ratio_min']}",
        ],
        [
            "v3",
            f"EMA {variants['v3']['best']['htf_ema_len']} / Breakout {variants['v3']['best']['breakout_lookback']} / Long ADX {variants['v3']['best']['long_adx_threshold']} / Short ADX {variants['v3']['best']['short_adx_threshold']} / Short Slope {variants['v3']['best']['short_htf_slope_min']} / Short Vol {variants['v3']['best']['short_volume_ratio_min']} / Long Bars {variants['v3']['best']['long_max_bars_in_trade']} / Short Bars {variants['v3']['best']['short_max_bars_in_trade']}",
        ],
        [
            "v4",
            f"EMA {variants['v4']['best']['htf_ema_len']} / Breakout {variants['v4']['best']['breakout_lookback']} / Long ADX {variants['v4']['best']['long_adx_threshold']} / Short ADX {variants['v4']['best']['short_adx_threshold']} / Short Slope {variants['v4']['best']['short_htf_slope_min']} / Short Vol {variants['v4']['best']['short_volume_ratio_min']} / Long Bars {variants['v4']['best']['long_max_bars_in_trade']} / Short Bars {variants['v4']['best']['short_max_bars_in_trade']}",
        ],
    ]
    append_table(ws2, ["版本", "核心参数摘要"], param_rows)

    ws3 = wb.create_sheet("使用建议")
    advice_rows = [
        ["v2", "激进", "追求更高收益，接受更高回撤和更多 short 暴露"],
        ["v3", "稳健", "优先稳健和低回撤，适合更保守的执行"],
        [
            "v4",
            "稳健候选",
            "本次优化没有明显超越 v3，可视为 v3 的近似替代，不建议取代 v3",
        ],
    ]
    append_table(ws3, ["版本", "适合风格", "说明"], advice_rows)

    ws4 = wb.create_sheet("全部交易")
    trade_rows = []
    for key in ("v2", "v3", "v4"):
        trade_rows.extend(build_trade_rows(variants[key]["trades"], key))
    append_table(
        ws4,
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
        trade_rows,
    )

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    wb.save(output)
    print(output)


if __name__ == "__main__":
    main()
