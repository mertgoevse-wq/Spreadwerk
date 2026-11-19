# Open-Source-Methodenrecherche & Umsetzung in Spreadwerk

Stand 19. November 2026 (Branch `main`). Diese Dokumentation hält die untersuchten offenen Trading- und ML-Referenzarchitekturen fest — insbesondere **Freqtrade / FreqAI**, **Hummingbot** und **FinRL** — sowie ihre konkrete, kausale und kostenbewusste Umsetzung in Spreadwerk (`PAPER_ONLY`).

## Überblick: Vom Open-Source-Konzept zum Spreadwerk-Modul

| Projekt & Konzept | Kernidee in der Literatur / Codebasis | Umsetzung in Spreadwerk |
| --- | --- | --- |
| **Freqtrade / FreqAI** · Dissimilarity Index (DI) | Erkennt beim Inferenzschritt Eingabevektoren, die statistisch zu weit von der Trainingsverteilung entfernt liegen, und unterdrückt unzuverlässige Signale. | `FeatureGuard` in [model_features.py](../model_features.py), integriert in [strategy_lab.py](../strategy_lab.py) (`di_blocked_signals`) und [model_live.py](../model_live.py) (`di_blocked`). |
| **Hummingbot** · Inventory Skew & Spread/Depth-Gewichtung | Bestandsungleichgewicht verschiebt die Zielgewichtung weg von bereits übergewichteten Beständen hin zu untergewichteten Paaren bei engem Spread und ausreichender Tiefe. | `compute_allocation()` in [allocator.py](../allocator.py), gesteuert über `#capital` und `POST /api/allocation`. |
| **FinRL** · DRL (`DRLAgent`/PPO) & gepurgte chronologische Validierung | Deep Reinforcement Learning auf kostenbewusster Marktumgebung; strikte zeitliche Trennung durch Verwerfen überlappender Label-Horizonte vor Prüffenstern (Purging). | `ppo_fit()` in [model_experiments.py](../model_experiments.py), Purging (`row[3] < test_first`) in [strategy_lab.py](../strategy_lab.py) & [model_live.py](../model_live.py), plus 5-Gate-Freigabe in [live_gate.py](../live_gate.py). |

---

## 1. Freqtrade / FreqAI: Dissimilarity Index (`FeatureGuard`)

### Methodischer Hintergrund
In adaptiven ML-Trading-Systemen (wie Freqtrade FreqAI) driften Marktregime (Volatilität, Spreads, Volumen-Spikes) häufig von den Verteilungen des Trainingsfensters weg. Wenn ein Klassifikator auf solchen Ausreißern ohne Schutzschicht agiert, entstehen unkontrollierte Fehlsignale. Der **Dissimilarity Index (DI)** misst die normierte Distanz zwischen einem neuen Feature-Vektor und dem Trainingsraum.

### Implementierung in Spreadwerk
- **Klasse `FeatureGuard(threshold=3.5)`** in [model_features.py](../model_features.py):
  - `fit(rows)`: Berechnet ausschließlich auf dem jeweiligen Trainingsfenster je Feature Mittelwert (`means`) und Populations-Standardabweichung (`stds`) über alle endlichen Werte (`NaN`/`inf` werden sauber ignoriert).
  - `score(row)`: Berechnet den Root-Mean-Square der standardisierten z-Distanzen über alle Features mit `std > 1e-12`:
    $$\text{DI}(x) = \sqrt{\frac{1}{|J|}\sum_{j \in J}\left(\frac{x_j - \mu_j}{\sigma_j}\right)^2}$$
  - `is_outlier(row, threshold=None)`: Meldet `True`, sobald `score(row) > threshold` (Standard `3.5`).
- **Walk-Forward-Integration** in [strategy_lab.py](../strategy_lab.py):
  - In `evaluate()` wird für jeden der drei chronologischen Prüfschnitte ein eigener `FeatureGuard` strikt auf den Trainingszeilen (`train_features`) gefittet.
  - Auf den Testzeilen wird ein vorhergesagtes `BUY`-Signal bei `guard.is_outlier(row[1])` konservativ auf `HOLD` herabgestuft und in `di_blocked_signals` pro Prüffenster sowie gesamt je Markt gezählt.
- **1s-Echtzeit-Schattenmodell** in [model_live.py](../model_live.py):
  - `LiveFeatures.fit()` trainiert ebenfalls `FeatureGuard` auf den gecleanten Trainingsbeispielen; `observe()` blockiert `BUY`-Ausreißer zu `HOLD` und weist `di_blocked` im Live-Status aus.
- **Nachvollziehbarkeit**: Alle geblockten Signale pro Lauf fließen in das unveränderliche `training_ledger.jsonl` (`di_blocked_signals`) und erscheinen im Dashboard im **Verifizierten Trainings-Register**.

---

## 2. Hummingbot: Inventory Skew & Mikro-Kapital-Allokation

### Methodischer Hintergrund
Market-Making- und Rebalancing-Strategien nach dem Avellaneda-Stoikov- / Hummingbot-Prinzip passen Positionen aktiv an das aktuelle Bestandsverhältnis (*Inventory Skew*) an: Ein bereits übergewichteter Coin wird heruntergestuft, ein untergewichteter Coin bei attraktivem Spread bevorzugt. Bei kleinen Konten (z. B. 25 € Startbudget) kommt eine zweite harte Nebenbedingung hinzu: Mindestordergrößen (`min_quote` / `min_notional`) und relative Spreads zerstören naiv aufgesplittete Mini-Positionen.

### Implementierung in Spreadwerk
- **Funktion `compute_allocation(...)`** in [allocator.py](../allocator.py):
  1. **Reserve- und Positionsgrenzen**: Validiert `budget_eur` (`10–100.000 €`), `reserve_share` (`5–90 %`, Standard `20 %`) und `max_coin_share` (`10–100 %`, Standard `40 %`). Berechnet centgenau `reserve_eur` und `deployable_eur`.
  2. **Mindestorder-Filter**: Prüft gegen die Katalog- und Quote-Daten jede Börse/Symbol-Kombination und verwirft Märkte, deren `min_quote_eur` das einsetzbare Kapital übersteigt.
  3. **Liquiditäts- & Spread-Scoring**: Bewertet jede zulässige Börsenroute anhand von:
     - Orderbuchtiefe (`5.0 * log1p(min(bid_size, ask_size) * mid)`),
     - Spread-Kostenabzug (`-0.6 * spread_bps`),
     - Mindestorder-Anteil (`-4.0 * min_quote_eur / max(deployable_eur, 1.0)`),
     - **Hummingbot-Inventory-Skew**: Vergleicht vorhandenen Bestand (`held_eur`) gegen die Zielgröße `target_eur` und verschiebt den Score über `inventory_adj = -15.0 * skew_ratio` (`skew_ratio` begrenzt auf `[-1.0, 2.0]`),
     - **Qualifikations-Bonus**: `+25.0` ausschließlich dann, wenn der Markt die chronologische Walk-Forward-Prüfung bestanden hat (`qualified == True`), sowie `+5.0` bei positivem Live-Prüfkonto-Umlauf.
  4. **Cent-genaue Zuteilung**: Verteilt `deployable_eur` iterativ proportional zu den Scores unter Beachtung von `max_coin_share * budget_eur` und `min_quote_eur`, ohne Phantom-Splits unterhalb der Börsenmindestorder zuzulassen.

---

## 3. FinRL: Deep Reinforcement Learning & gepurgte chronologische Validierung

### Methodischer Hintergrund
FinRL kombiniert Gymnasium-basierte Handelsumgebungen mit Stable-Baselines3-Algorithmen (u. a. PPO) und betont wie Marcos López de Prado die Notwendigkeit von **Purging** bei mehrperiodigen Zielhorizonten: Wenn Trainingslabels auf zukünftige Balken (`horizon = 4` Tage bzw. `HORIZON = 12` Sekunden) blicken, dürfen direkt an den Testbeginn angrenzende Trainingsbeispiele, deren Zielzeitpunkt in den Testzeitraum ragt, nicht im Training verbleiben.

### Implementierung in Spreadwerk
- **DRL-Agent in 25-€-Umgebung** ([model_experiments.py](../model_experiments.py)):
  - `ppo_fit()` bettet `MarketEnv(gym.Env)` direkt auf `Portfolio` ([model_portfolio.py](../model_portfolio.py)) auf: 12 kausale Marktfeatures (`StandardScaler` ausschließlich auf Training gefittet) plus 3 Wallet-Zustände (Cash-Anteil, Positionsanteil, aktueller Drawdown), mit expliziten Gebühren (`fee_bps=10`), Slippage (`slippage_bps=10`), 6-%-Close-Stop und 12-%-Drawdown-Sperre.
  - Nutzt `finrl.agents.stablebaselines3.models.DRLAgent` (mit sauberem Fallback auf `stable_baselines3.PPO`) auf CPU und prüft gegen `Passiv`, `20/80-Trend` und Stresskosten (`fee_bps=20`, `slippage_bps=20`).
- **Striktes Purging vor jedem Testfenster**:
  - In `strategy_lab.py` (`evaluate()`): `train = [row for row in rows[:left] if row[3] < test_first]` schließt alle Trainingszeilen aus, deren Label-Endindex `row[3]` den Beginn des Testfensters berührt oder überschreitet.
  - In `model_experiments.py` (`run_experiments()`): `train = [row for row in rows[:left] if row[3] < test[0][0]]`.
  - In `model_live.py` (`LiveFeatures.fit()`): `training = [row for row in self.examples[:left] if row[3] < test[0][0]]`.
- **Verifizierbarkeit & Schutzschleuse**:
  - Jeder abgeschlossene Lauf wird in `training_ledger.jsonl` mit exakten Datenzeiträumen (`data_from`, `data_until`), `realtime_quotes_count`, `di_blocked_signals` und verifizierter Rohdaten-Bereinigung (`remaining == 0`, `verified == True`) dokumentiert.
  - `LiveGate` ([live_gate.py](../live_gate.py)) verknüpft 5 objektive Bedingungen (u. a. `>= 3` verifizierte Trainingsläufe, bestandene Walk-Forward-Qualifikation, `>= 5` positive Live-Prüfkonto-Umläufe, Drawdown `< 5,0 %`, manuelle Bestätigung `"ECHTGELD-FREIGABE"` + Kill-Switch) und erzwingt unabhängig davon dauerhaft `mode == "PAPER_ONLY"`.
