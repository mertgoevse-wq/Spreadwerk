# 6–12-Monats-Paper-Forward-Test

Stand 21. November 2026.

Ein Backtest wird nicht dadurch zum Vorwärtstest, dass man wartet. Startdatum,
Horizont, Mindestzahl und Baseline werden **vor** dem ersten gezählten Trade
festgeschrieben. `forward_test.py` liest danach nur, was das lokale
Papier-Ledger beweist.

## Registrierung

`data/forward-test/registration.json` (lokal, ignoriert), geschrieben am
**2026-11-21T16:09:08Z**:

```json
{
  "started_at": "2026-11-21T16:09:08+00:00",
  "horizon_months": 6,
  "min_trades": 30,
  "capital_eur": 100.0,
  "baseline": {
    "source": "anchored-latest.json",
    "mean_monthly_pct": 0.1742,
    "cagr_pct": 1.9284,
    "max_drawdown_pct": 10.7399
  },
  "policies": [{"id": "paper_multi_live", "database": "paper-multi-live.db",
                "table": "trades"}]
}
```

Die Datei wird nur einmal geschrieben. Ein zweiter `--register`-Aufruf gibt die
bestehende Registrierung zurück und überschreibt sie nicht.

## Was gezählt wird

- **Geschlossene Trades:** FIFO-Matching der Käufe gegen Verkäufe je Markt.
  Offene Positionen zählen nicht.
- **P&L:** `Menge × (Verkaufspreis − Einstandspreis)` in EUR, Gebühren
  eingerechnet; `fx_eur` wird berücksichtigt.
- **Drawdown:** kumulierter realisierter P&L gegen den Höchststand, als
  Prozent des registrierten Kapitals.
- **CUSUM:** standardisierte Abweichung der Trade-P&L von ihrem Mittelwert;
  Alarm ab 3,0.
- **Drift:** realisierter Prozentsatz minus erwarteter Prozentsatz aus der
  Baseline, zeitanteilig.

## Statuslogik

| Status | Bedingung |
|---|---|
| `insufficient_trades` | weniger als 30 geschlossene Trades und Horizont nicht erreicht |
| `drift_alert` | Drawdown über 20 % des Kapitals |
| `completed` | Horizont erreicht und mindestens 30 Trades |
| `failed_min_trades` | Horizont erreicht, aber weniger als 30 Trades |

`promotion_allowed` ist **immer** `false`. Ein `completed` ist Evidenz für eine
Prüfung, keine Orderfreigabe.

## Aktueller Stand

```
Status insufficient_trades · 21/182 Tage · 9/30 geschlossene Trades
Realisiert 0.1632 % · erwartet 0.1201 % · Drift 0.0431 pp · DD 0.0214 %
Freigabe: nein
```

Stand 12. Dezember 2026, geprüft mit `forward_test.py --status`. Die neun
Trades sind FIFO-Treffer auf dem alten 1-€-Sammel-Loop bis zum 22.11.; sie
gehören keiner registrierten Politik und belegen keinen Vorteil. Nach dem
22.11. kam kein Trade hinzu, weil der Dienst aus ist.

Der Test braucht Kalenderzeit; er kann nicht durch einen schnelleren Replay
ersetzt werden, ohne seinen Zweck zu verlieren.

## Befehle

```powershell
.\.venv\Scripts\python.exe -X utf8 forward_test.py --register
.\.venv\Scripts\python.exe -X utf8 forward_test.py --status
.\.venv\Scripts\python.exe -X utf8 forward_test.py --status --json
```
