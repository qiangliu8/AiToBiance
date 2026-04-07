# AGENTS.md

## Repo shape
- This repo is a flat collection of standalone Python scripts for ETHUSDT backtesting, parameter scans, CSV export, and Excel report generation. There is no package layout, README, test suite, CI workflow, or root dependency manifest to rely on.
- `scan_ethusdt_ma_sabres.py` is the shared core module. Most strategy scripts import common utilities from it (`fetch_klines`, `parse_date_to_ms`, `split_bars`, `write_csv`, indicator helpers, HTF mapping).
- `*.pine` files are TradingView reference strategies, not Python entrypoints.

## Important directories
- `cache/` stores Binance kline responses as JSON files keyed by `symbol_interval_start_end`. Reuse it when possible; do not hand-edit cached data.
- `results/` is the output directory for generated CSV/XLSX artifacts and logs. Treat it as generated output unless the task is explicitly about report contents.
- `__pycache__/` and `.ruff_cache/` are disposable generated directories.

## Runtime + dependencies
- Scripts are written as direct CLI entrypoints: run them with `python <script>.py ...` from repo root.
- The only non-stdlib dependency visible in source is `openpyxl`, used by the `build_*.py` report generators. The backtest/scan scripts otherwise use the standard library.
- Market data comes from Binance Spot REST in `scan_ethusdt_ma_sabres.py`; if direct access is blocked, pass `--proxy` or rely on existing cache files. The shared fetcher also honors `HTTPS_PROXY` / `HTTP_PROXY` env vars.

## Entry points that matter
- `scan_ethusdt_ma_sabres.py`: multi-timeframe scanner; writes `scan_results_*.csv`, `best_by_timeframe_*.csv`, and `best_trades_by_timeframe_*.csv` into `results/`.
- `export_best_trades.py`: replays rows from an existing `best_by_timeframe_*.csv` and emits `results/exported_trades_*.csv`.
- `build_strategy_excel.py`: converts one `best` CSV plus one `trades` CSV into `results/ETHUSDT_策略回测汇总.xlsx` by default.
- `build_breakout_v2_v3_report.py` and `build_breakout_v2_v3_v4_report.py`: compare breakout strategy outputs and generate Excel workbooks.
- Strategy/backtest scripts such as `strategy_eth_15m_breakout_v2.py`, `strategy_eth_1h_breakout_v4.py`, `strategy_eth_1h_long_short.py`, `backtest_1h_basket.py`, and `backtest_4h_avg_down.py` are self-contained scanners that fetch/cache bars and emit timestamped CSVs to `results/`.

## Common CLI conventions
- Most scan scripts accept the same core flags: `--symbol`, `--start`, `--end`, `--cache-dir`, `--results-dir`, `--proxy`, and often `--limit-combos`.
- Many strategy scanners also support `--train-ratio`; `backtest_4h_avg_down.py` does not.
- Fast smoke test for a scanner: run it with `--limit-combos 1` and keep the default `cache/` + `results/` paths so imports and output wiring stay realistic.

## Useful commands
- Multi-timeframe scan smoke test: `python scan_ethusdt_ma_sabres.py --limit-combos 1`
- Single-strategy smoke test: `python strategy_eth_1h_breakout_v4.py --limit-combos 1`
- Export trades from an existing best-file: `python export_best_trades.py --best-file results/<best_by_timeframe_file>.csv`
- Build summary workbook: `python build_strategy_excel.py --best-file results/<best_file>.csv --trades-file results/<trades_file>.csv`
- Build v2/v3 comparison workbook: `python build_breakout_v2_v3_report.py --v2-best results/<v2_best>.csv --v2-trades results/<v2_trades>.csv --v3-best results/<v3_best>.csv --v3-trades results/<v3_trades>.csv`

## Change guidance
- Prefer modifying shared behavior in `scan_ethusdt_ma_sabres.py` only when multiple scripts depend on it; otherwise keep changes local to the target strategy script.
- Preserve timestamped output naming unless the task is explicitly about changing downstream report filenames; other scripts assume these CSV shapes and naming patterns.
- When validating a change, verify the smallest relevant CLI path instead of looking for nonexistent test/lint commands.
