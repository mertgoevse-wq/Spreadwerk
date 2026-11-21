# Vorabregistrierung: Risk-Managed Rotation (Volatilitätsziel + Drawdown-Stopp)

**Status:** vor dem ersten Lauf auf den Weltmarktdaten registriert.
**Registriert:** `2026-11-21T21:15:00+00:00`
**Kennung:** `rotation-risk-vol-dd-v1`
**SHA-256 der Konfiguration:** `9933214d808ce5745b3b96b57c39ff02baabff662c48ad8947af505737220af0`
**Modus:** `PAPER_ONLY`, keine Order, keine Promotion.

## Hypothese

Die bestehende Cross-Sectional-Rotation hat einen positiven Pfad, aber einen
Drawdown von über 70 % und verliert bei doppelten Kosten gegen
Gleichgewichtung. Ein Volatilitätsziel und ein Drawdown-Stopp sollen den
Drawdown senken, ohne den Überschuss nach Kosten zu zerstören.

## Einzige vorab festgelegte Regeln

- Universum und Signal exakt wie `rotation_review.py`: Top 5 nach
  120-Tage-Momentum, nur Titel über ihrem 200-Tage-Durchschnitt, Rebalance alle
  21 Handelstage, Entry/Exit am nächsten Open.
- **Volatilitätsziel:** 15 % annualisiert, geschätzt aus den letzten 63
  Tagesrenditen des aktuell gewählten Gleichgewichtskorbs. Exposure =
  `min(1, 0.15 / vol)`. Keine Leverage, kein Shorting.
- **Drawdown-Stopp:** Wenn der Drawdown der Strategie vom bisherigen Peak bei
  einem Rebalance über 15 % liegt, wird für **zwei** Rebalance-Perioden
  vollständig in Cash gegangen. Danach wird der Peak auf das dann aktuelle
  Eigenkapital zurückgesetzt und das Volatilitätsziel wieder aufgenommen.
- **Kosten:** identischer Stufenplan 10/20/30/60 bp. Kosten fallen auf
  Namensumschlag **und** auf jede Exposure-Änderung an (konservativ addiert).
- **Holdout:** die letzten 25 % der Perioden, einmal gelesen.
- **Benchmark:** dieselbe Entry-/Exit-Regel als Gleichgewichtung des jeweils
  qualifizierten Universums.

## Endpunkte

**Primär:** Überschuss gegen Gleichgewichtung bei 20 bp > 0 **und**
Holdout-Überschuss > 0 **und** Drawdown bei 20 bp < 25 %.

**Sekundär:** positiv bei 10 bp und 30 bp; positiv bei 60 bp.

Das Urteil lautet nur dann „bestanden“, wenn alle Verdict-Felder außer dem
informellen Holdout-Überschuss wahr sind. Ein positiver Holdout allein ist
keine Promotion.

## Kein Parameter-Sweep

Es werden keine alternativen Vol-Ziele, Drawdown-Schwellen, Cooldowns,
Lookbacks oder Top-N-Werte getestet. Die Parameter stehen im Code und im
Bericht; der Hash oben deckt sie ab. Eine spätere Änderung wäre eine neue
Registrierung, keine stille Optimierung.

## Bekannte Grenzen

- Survivorship bleibt offen; das Universum ist der heutige Katalog.
- Der Drawdown-Stopp ist pfadabhängig und kann den Wiedereinstieg verpassen.
- Die Volatilitätsschätzung nutzt Tagesrenditen; Intrabar-Pfade sind nicht
  modelliert.
- Die Kapazitätsgrenze wird aus der Basisrotation übernommen und nicht neu
  geschätzt.

## Auswertung

Der Lauf schreibt `data/backtests/rotation-risk.json`. Der Bericht enthält
`preregistration.hash`, den Kostenstufenplan, Auswahl, Holdout, Exposure,
Stopp-Perioden und `changes_failed_verdict`. Es wird nichts nachträglich
angepasst, wenn das Ergebnis nicht gefällt.

## Transparente Implementierungskorrektur

Nach dem ersten Lauf wurde ein reiner Buchungsfehler korrigiert: Der Backtest
startete mit `previous_exposure=1.0`, obwohl er in Cash beginnt. Dadurch wurde
die erste Entry-Kostenlast nicht verbucht. Jetzt startet er mit 0.0. Das ist
**keine** Änderung von Parametern, Endpunkten oder Regeln; die Korrektur macht
den Lauf höchstens teurer und kann das negative Überschussurteil nicht retten.
Der Bericht führt sie unter `implementation_correction`.
