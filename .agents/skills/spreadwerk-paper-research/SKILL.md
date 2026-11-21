---
name: spreadwerk-paper-research
description: "Use for any Spreadwerk strategy, backtest, model, sizing or report change. Enforces the paper-only research sequence: audit causality, fix the universe, cost the trade, validate out of sample, size for drawdown, then forward-test. Prevents claiming a profit edge from a backtest."
---

# Spreadwerk Paper Research

Spreadwerk is **PAPER_ONLY**. A backtest is evidence, never an order or a promise.

## Order of work

1. **Causality first.** Read `ml4t-lookahead-bias`, `ml4t-data-leakage`,
   `lookahead-bias-detection-methodology`. Run a truncation test: compute signals
   on bars `[:cut]` and on the full series; every signal before `cut` must match.
   Corrupt all future bars and repeat. A failure blocks every other step.
2. **Universe and calendar.** Read `ml4t-survivorship-bias`,
   `ml4t-define-universe`, `ml4t-calendar-ops`. Report delisted titles as missing;
   never call a survivor-only universe complete. Flag FX/equity gaps instead of
   smoothing them away.
3. **Execution reality.** Read `ml4t-transaction-costs`, `ml4t-cost-model`,
   `ml4t-point-in-time`. Costs are per market: fee + half-spread + impact, plus a
   stress fold. FX uses the previous close, never the same bar's rate.
4. **Validation.** Read `ml4t-backtest-overfitting`, `ml4t-walk-forward-cv`,
   `ml4t-deflated-sharpe`, `ml4t-sensitivity-analysis`. Selection uses only the
   first N−1 folds. The last fold is read only in `holdout_check` and never feeds
   back into `qualified`, `best`, `families` or the watchlist.
5. **Authenticity gate.** Read `backtest-result-authenticity-audit`,
   `backtesting-engine-selection-and-known-bugs`. Reject same-bar fills,
   impossible fills and missing-cost results before discussing sizing.
6. **Models as filters.** Read `ml4t-meta-labels`, `ml4t-triple-barrier`.
   Meta-labeling only filters an existing primary signal. With fewer than the
   minimum resolved labels, report `insufficient_evidence`; do not invent skill.
7. **Risk and sizing.** Read `ml4t-position-sizing`, `ml4t-risk-metrics`,
   `monte-carlo-trade-resampling-and-drawdown-distribution`. Size against the
   pessimistic drawdown tail, not the median. Correlation caps and a drawdown
   stop are mandatory; fractional Kelly is optional, never a guarantee.
8. **Forward test.** Read `paper-trading-and-forward-test-protocol`,
   `live-vs-backtest-drift-monitoring`. A 6–12 month paper run needs calendar
   time and at least 30 round trips per policy. Until then, say "not tested",
   not "profitable".
9. **Reproducibility.** Read `reproducibility-and-experiment-tracking` and
   `ml4t-model-validation`. Record report paths, data range, costs, seed and
   commit. Regenerate the monthly report; keep negative results visible.

## Spreadwerk commands

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
.\.venv\Scripts\python.exe -X utf8 tools\global_backtest.py --offline
.\.venv\Scripts\python.exe -X utf8 tools\anchored_walk_forward.py --offline
.\.venv\Scripts\python.exe -X utf8 execution_reality.py --offline
.\.venv\Scripts\python.exe -X utf8 meta_labeling.py
.\.venv\Scripts\python.exe -X utf8 tools\monthly_report.py
```

## Non-negotiables

- Do not promote a strategy because one market or one fold looks good.
- Do not remove the last-fold isolation to make a result pass.
- Do not present a paper fill as an executed trade.
- Do not enable real money without exchange keys, a passed 5-gate review and a
  written forward-test result.
- Keep the honest limits in `docs/AGENT_HANDOFF.md` and `docs/ROADMAP.md`
  current when a number changes.
