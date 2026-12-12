# Vorab-Registrierung · Politik `microtrade-z1`

Stand 12. Dezember 2026. Diese Datei beschreibt die eine Politik, die im
Vorwärtstest läuft. Die verbindliche Fassung liegt als JSON mit Hash unter
`data/preregistration/microtrade-z1.json` (lokal, nicht im Repository).

## Registrierung

| Feld | Wert |
| --- | --- |
| Politik | `microtrade-z1` |
| Registriert | 2026-12-12T22:39:22+00:00 |
| Laufzeit | 2026-12-12T22:39:22+00:00 bis 2027-01-11T22:39:22+00:00 |
| Horizont | 30 Kalendertage oder 60 geschlossene Politik-Trades |
| Hash (SHA-256) | `2e2ed8f034e0c22b87d8dbbf29f4bca2068bbfbed5b5144a71389081e60f6c35` |
| Hash-Verfahren | SHA-256 über kanonisches JSON (sortierte Schlüssel, keine Leerzeichen) |
| Datei | `data/preregistration/microtrade-z1.json` |
| Freigabe | **nein** (`promotion_allowed: false`) |

Der Hash ändert sich, wenn ein Zeichen des Dokuments geändert wird. Die Datei
wird nur einmal geschrieben; ein zweiter `--register`-Aufruf gibt die erste
Fassung zurück.

## Die Regel

| Schritt | Bedingung |
| --- | --- |
| Signal | z-Wert des letzten Mittelkurses gegen die letzten 20 Ticks |
| Einstieg | `z <= -1.5`, nur bei frischem Zwei-Seiten-Kurs, Spread ≤ 40 bp |
| Ausstieg | Take-Profit 120 bp, Stop 90 bp, Zeitstopp 900 s oder `z >= 0.25` |
| Richtung | long-only, Quote EUR, ein Ticket je Symbol |
| Märkte | alle frischen EUR-Märkte der Börsen Kraken, Coinbase, Bitstamp, Bitvavo, Binance |
| Ausgeschlossen | Stablecoins, Symbole ohne frischen Zwei-Seiten-Kurs |

## Größe und Kosten

| Feld | Wert |
| --- | --- |
| Ticket | 2 % des Eigenkapitals, mindestens 1 €, höchstens 25 € |
| Positionen | höchstens 25, ein Ticket je Symbol |
| Exposure | höchstens 60 % des Eigenkapitals |
| Gebühr | 10 bp je Seite, 20 bp je Umlauf |
| Slippage | kein Abschlag; Papier füllt zum gestellten Kurs |
| Startkapital | 100 € (Papier) |

## Harte Grenzen

- Tagesverlust 3 %: keine Einstiege bis zum nächsten UTC-Tag.
- Kill-Drawdown 10 %: Einstiege gesperrt, Bestand wird glattgestellt.
- Datenlücke über 24 h: Lauf abbrechen und prüfen.
- Drei Verluste in Folge: Lauf abbrechen und prüfen.
- Keine Parameteränderung während des Laufs.

## Erfolg und Benchmark

Erfolg heißt **alle** vier Punkte:

1. Netto nach Kosten größer als null.
2. Besser als die **gleiche Exposition**: 20 % des Kontos in Bitcoin, Rest
   Cash, auf dieselbe Kontogröße gerechnet.
3. Maximaler Drawdown unter 5 %.
4. Mindestens 10 geschlossene Politik-Trades.

## Was der Lauf nicht kann

Bei 30 Trades und etwa 150 bp Streuung je Trade liegt der Standardfehler bei
rund 27 bp. Sicher messbar ist erst ein Effekt von etwa 80 bp. Ein Vorteil von
20 bp bleibt im Rauschen. Der Lauf ist ein **Smoke-Test**: Er kann eine
schlechte Politik sauber beenden, aber einen kleinen Vorteil nicht beweisen.

## Erste Messung

Stand 12.12.2026, 23:07 UTC, rund 28 Minuten nach dem Start:

| Feld | Wert |
| --- | --- |
| Politik-Trades | 24 |
| Übernommene Alttickets geschlossen | 89 |
| Netto | **−0,1376 €** |
| Erwartung je Trade | **−32,61 bp** nach 20 bp Rundlaufkosten |
| Maximaler Drawdown | 0,14 % |
| Zustand | `running` |

Das ist kein Urteil nach 24 Trades. Es ist die erste Zahl aus der
registrierten Politik statt aus dem alten Sammel-Loop, und sie liegt unter den
Kosten. Genau dafür gibt es die Registrierung: Der Lauf kann schlecht
aussehen, ohne dass jemand die Regel im Nachhinein ändert.

## Übernommene Alttickets

Beim Start lagen 90 Positionen aus dem alten 1-€-Sammel-Loop im Konto. Der
Motor schließt sie über dieselben Ausstiegsregeln. Diese Abschlüsse stehen im
Journal mit `adopted: true`, zählen aber **nicht** als Politik-Trades und nicht
in die Erwartung der Politik. `tools/ops.py --status` zeigt sie getrennt als
`Alttickets`.

## Prüfen

```powershell
.\.venv\Scripts\python.exe tools\preregister.py --status
.\.venv\Scripts\python.exe tools\preregister.py --status --json
.\.venv\Scripts\python.exe tools\ops.py --status
```

`Prüfung: unverändert` bedeutet: Datei-Hash stimmt und die laufende
`[microtrade]`-Konfiguration entspricht dem registrierten Dokument. Eine
Abweichung listet die betroffenen Parameter und macht den Lauf ungültig.

Der Zustand `state` ist einer von:

| Zustand | Bedeutung |
| --- | --- |
| `running` | Lauf ist offen, Limits sind nicht erreicht |
| `completed` | 60 Politik-Trades oder 30 Kalendertage erreicht |
| `aborted` | drei Verluste in Folge; der Motor sperrt und stellt glatt |
| `failed_min_trades` | Horizont erreicht, aber weniger als 10 Trades |
| `invalid` | Datei-Hash oder Konfiguration weicht ab |

Die Abbruchgrenzen (60 Trades, 3 Verluste) liest der Motor aus der
Registrierungsdatei; sie stehen nicht als zweite Kopie im Code.
