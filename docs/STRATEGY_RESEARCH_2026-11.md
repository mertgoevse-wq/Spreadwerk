# Strategie-Recherche · 19. November 2026

Kurzreview öffentlicher Forschung und Abgleich mit Spreadwerk. Ziel ist keine
Gewinngarantie, sondern eine ehrliche Landkarte: was ist implementiert, was ist nur
Literatur, was fehlt für einen belastbaren breiten Backtest.

| Familie | Forschungsidee | Spreadwerk-Stand |
|---|---|---|
| Trend / Momentum | 10–50-Tage-Hochs, zeitreihenübergreifendes Momentum; MAX-Regel hielt im Out-of-Sample besser als MIN | `momentum`, `breakout`, `atr_trend` im Schwarm |
| Mean Reversion | RSI/Bollinger/Rolling-Z-Score; funktioniert regimeabhängig | `mean_reversion`, `rsi_reversion`, `bollinger` |
| MACD | Klassischer Trendfilter mit Signal-Cross | `macd` neu ergänzt |
| Paar-/Statistical-Arbitrage | Kointegration, adaptive Stop-Loss, Volatilitätsfilter; Out-of-Sample instabil | `pair_zscore` vorhanden, aber ohne Kointegrations- und Liquiditätsprüfung |
| Dreiecks-Arbitrage | Drei Quotes derselben Börse, Ausführungsreihenfolge und Gebühren entscheidend | nur als nicht-testbare Familie markiert |
| Volatilitätsmanagement | Momentum-Crashes durch Volatilitäts-Skalierung dämpfen | Regime-Gate und Volatilitäts-Sizing vorhanden; kein eigenes Vol-Managed-Momentum |
| Triple-Barrier / Meta-Labeling | Ziel-, Stop- und Zeitbarriere statt Next-Bar-Label; CUSUM-/Dollar-Bars als Alternative zu Zeitkerzen | `strategy_validation.triple_barrier` neu; Tagesmodell-Anbindung und Informationsbars fehlen |
| ML/DRL | Multi-Faktor-Netze, PPO, Walk-Forward und Overfitting-Kontrollen | LightGBM/LSTM/PPO im Modelllabor, aber kein durchgehender breiter Walk-Forward |

## Quellen

- Springer, *Cryptocurrency trading: a comprehensive survey* (2021):
  https://link.springer.com/content/pdf/10.1186/s40854-021-00321-6.pdf
- QuantPedia, *Revisiting Trend-following and Mean-reversion Strategies in Bitcoin* (2024):
  https://quantpedia.com/revisiting-trend-following-and-mean-reversion-strategies-in-bitcoin
- Wiley, *Trading Games: Beating Passive Strategies in the Bullish Crypto Market* (2025):
  https://onlinelibrary.wiley.com/doi/10.1002/fut.70018
- Springer, *Cryptocurrency momentum has (not) its moments* (2025):
  https://link.springer.com/article/10.1007/s11408-025-00474-9
- Springer, *Algorithmic crypto trading using information-driven bars, triple barrier
  labeling and deep learning* (2025):
  https://link.springer.com/article/10.1186/s40854-025-00866-w
- arXiv, *Deep Reinforcement Learning for Cryptocurrency Trading: Practical Approach to
  Address Backtest Overfitting* (2022): https://arxiv.org/html/2209.05559v4
- Concretum, *Catching Crypto Trends* (2025):
  https://concretumgroup.com/wp-content/uploads/2026/02/Catching-Crypto-Trends.pdf

## Konsequenzen für Spreadwerk

1. **Kein „alle Strategien“-Versprechen.** Die Bibliothek deckt die wichtigsten
   Familien ab, aber ein vollständiger Backtest über 350 Märkte mit identischen Kosten
   und Walk-Forward-Fenstern ist noch nicht gelaufen.
2. **Nächster belegbarer Schritt:** CUSUM-/Dollar-Bars und Kointegration ergänzen, dann
   Triple-Barrier-Labels auf Tagesmodelle anwenden und die Nachbarparameter prüfen.
3. **Out-of-Sample zählt.** Die Paper-Demo mit 350 Positionen beweist Buchhaltung und
   FX-Pfad, nicht Profitabilität. Für eine Profitaussage braucht es einen langen
   Forward-Paper-Lauf mit echten Kosten und Regimewechseln.
