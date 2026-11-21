# Installierte Agent Skills

Stand 21. November 2026. Freebuff liest Projekt-Skills aus `.agents/skills/<name>/SKILL.md`.
Die Sammlung ist kuratiert, nicht vollständig kopiert: 28 externe Skills plus der
lokale Ablauf `spreadwerk-paper-research` (29 insgesamt).

## Vorrang vor Fremd-Skills

Externe Skills sind Methodenhinweise, keine Projektregeln. Bei Konflikt gelten
`AGENTS.md`, `PAPER_ONLY` und die Holdout-Regel aus `AGENTS.md`:

- Kein Broker, keine Exchange-Keys, keine Live-Order; Papier heißt internes Ledger.
- Keine Preise, FX-Kurse oder Returns forward-füllen; Lücken bleiben sichtbar.
- Der letzte Fold wird nur einmal als Holdout gelesen und nie zur Auswahl benutzt.

Zwei Upstream-Skills wurden für diese Regeln angepasst und sind entsprechend
markiert: `ml4t-calendar-ops` (kein Preis-Forward-Fill) und
`paper-trading-and-forward-test-protocol` (internes Ledger statt Broker-Sandbox).

## Quellen und Lizenzen

- [ml4t/skills](https://github.com/ml4t/skills) – 21 ausgewählte Skills aus
  *Machine Learning for Algorithmic Trading*, Apache-2.0. Lizenz:
  `docs/SKILL_LICENSES/ml4t-LICENSE`. Die fünf Abhängigkeiten (`cpcv`,
  `purging-embargo`, `risk-metrics`, `shap-analysis`, `run-backtest`) sind
  mitinstalliert. `ml4t-kill-switch` wurde bewusst entfernt: Er ist auf Live-Broker
  und `close_all_positions` ausgelegt; Spreadwerk hat dafür `live_gate.py`.
- [Kryhr/26-quant-trading-skills](https://github.com/Kryhr/26-quant-trading-skills) –
  7 ausgewählte Skills, MIT. Lizenz: `docs/SKILL_LICENSES/kryhr-LICENSE`.

Die Ordner enthalten die Upstream-`SKILL.md`-Dateien und ihre Referenzen. Namen
mit `ml4t-` entsprechen dem Präfix des Upstream-Installers; die Kryhr-Ordner
behalten ihre Originalnamen, damit das Frontmatter passt. Die YAML-Abhängigkeiten
der ML4T-Skills wurden auf die installierten `ml4t-*`-Namen umgestellt; Links im
Fließtext behalten die Upstream-Namen. Einige Kryhr-Skills verlinken auf nicht
installierte Geschwister (z. B. `fill-feasibility-and-impossible-fill-detection`);
das sind optionale Vertiefungen, keine Loader-Abhängigkeit. Genaue Commits stehen
in `manifest.json`.

## Reihenfolge

1. `spreadwerk-paper-research` – Einstieg und verbindliche Reihenfolge.
2. `ml4t-lookahead-bias`, `ml4t-data-leakage`,
   `lookahead-bias-detection-methodology` – Kausalität.
3. `ml4t-survivorship-bias`, `ml4t-define-universe`, `ml4t-calendar-ops` –
   Universum und Kalender.
4. `ml4t-transaction-costs`, `ml4t-cost-model`, `ml4t-point-in-time` –
   Ausführung und Kosten.
5. `ml4t-backtest-overfitting`, `ml4t-walk-forward-cv`,
   `ml4t-deflated-sharpe`, `ml4t-sensitivity-analysis` – Validierung.
6. `backtest-result-authenticity-audit`,
   `backtesting-engine-selection-and-known-bugs` – Härtetest.
7. `ml4t-meta-labels`, `ml4t-triple-barrier` – Modellfilter.
8. `ml4t-position-sizing`, `ml4t-risk-metrics`,
   `monte-carlo-trade-resampling-and-drawdown-distribution` – Risiko.
9. `paper-trading-and-forward-test-protocol`,
   `live-vs-backtest-drift-monitoring` – Vorwärtstest.
10. `reproducibility-and-experiment-tracking`, `ml4t-model-validation` –
    Reproduzierbarkeit und Abschluss.

## Nicht installiert

- `Lumiwealth/lumibot-trading-skills` würde einen zweiten Backtest-Stack
  einführen; Spreadwerk hat bereits `walk_forward.py` und `tools/global_backtest.py`.
- `agiprolabs/claude-trading-skills` und `HimanshuJ16/Algo-Trading-Skills` sind
  sehr breit (68 bzw. 500+ Skills); die relevante Methodik ist bereits durch
  ML4T und Kryhr abgedeckt.
- Die gefundenen „Freebuff-Plugins“ (`plugin-freebuf`, `herdr-freebuff-plugin`,
  `zest-freebuff`) sind Integrationen für Agent of Empires, Herdr und Zest, keine
  Skills. Freebuff hat kein natives Plugin-Marketplace; sie würden hier nur
  Fremdprozesse und Shell-Hooks installieren.
