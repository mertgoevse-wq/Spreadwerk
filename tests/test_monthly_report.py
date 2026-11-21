from __future__ import annotations

import unittest

from tools.monthly_report import build


class MonthlyReportTests(unittest.TestCase):
    def test_report_names_paper_only_and_the_open_gaps(self):
        text = build(
            "2026-11",
            anchored={"portfolio": {"total_pct": 15.02, "cagr_pct": 2.02,
                                    "max_drawdown_pct": 10.6, "probability_positive": 0.874,
                                    "probability_edge_vs_passive": 0.0,
                                    "passive": {"total_pct": 224.64, "cagr_pct": 18.32},
                                    "monthly": [{"month": "2026-11", "strategy": -0.01,
                                                 "passive": 0.02}]}},
            world={"evaluated": 56, "qualified": [], "watchlist": [],
                   "selection_folds": 2, "holdout_candidates": ["EURCHF=X"],
                   "holdout_passed": [], "execution": {"calendar_issue_count": 0,
                                                       "fx_rule": "Vortagesschluss",
                                                       "delisted_titles": "nicht enthalten"}},
            meta={"families": 56, "improved": 5, "insufficient": ["A"],
                  "base_ending_eur": 1744.29, "gated_ending_eur": 1459.88},
            overlay={"base": {"total_pct": 15.02, "max_drawdown_pct": 10.6},
                     "overlay": {"total_pct": 14.9, "max_drawdown_pct": 10.6},
                     "kelly": {"total_pct": 7.07, "max_drawdown_pct": 5.7},
                     "average_scale": 1.0},
            leadlag={"rows": [{}], "passed": []},
            explanations=[{"symbol": "EURCHF=X", "name": "EUR/CHF", "family": "supertrend",
                           "blocked_by": ["kein_einstiegssignal"],
                           "reasons": ["Kein neuer Einstieg."]}],
        )
        self.assertIn("PAPER_ONLY", text)
        self.assertIn("Warum kein Trade", text)
        self.assertIn("Survivorship-Lücke", text)
        self.assertIn("Kein Ergebnis dieser Seite ist eine Echtgeldorder", text)
        self.assertNotIn("Kaufempfehlung:", text)


if __name__ == "__main__":
    unittest.main()
