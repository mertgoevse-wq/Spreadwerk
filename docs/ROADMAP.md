# Spreadwerk · nächste Ausbauschritte

Stand 19. November 2026. Nutzen und Aufwand sind relativ zur aktuellen Papier-Architektur
bewertet. „Begonnen“ heißt: Code vorhanden, Tests grün, Live-Abnahme teilweise offen.

| Rang | Schritt | Nutzen | Aufwand | Status |
|---:|---|---|---|---|
| 1 | **Echte FinBERT-Labels + entkoppeltes Fine-Tuning** | Hoch: Lernen aus Kursreaktion statt aus eigenen Scores; läuft während des Trainings | Niedrig | Begonnen, Code fertig |
| 2 | **Multi-Provider-Rat (Bot-Netzwerk)** | Hoch: freie Modelle prüfen sich gegenseitig, weniger Einzelmodell-Fehler | Mittel | Kern + Tests fertig, im AI-Review verdrahtet |
| 3 | **100 zusätzliche Videos automatisch einspeisen** | Mittel–hoch: neue Strategieideen, aber viele Wiederholungen | Hoch | Manifest/Fetch läuft |
| 4 | **Kill-Linien und Korrelation ≤ 0,6** | Hoch für Risiko: verhindert, dass eine Strategie das Konto aufzehrt | Mittel | Modul + Tests fertig, Registry offen |
| 5 | **Triple-Barrier + Nachbartest** | Hoch für Validität: bessere Labels, weniger Zufallssieger | Mittel | Modul + Tests fertig, Tagesmodell-Anbindung offen |
| 6 | **Gold-/FX-Daten mit Krypto und Nachrichten fusionieren** | Mittel: breitere Regime-Erkennung, aber neue Datenquellen | Hoch | Offen |
| 7 | **UI weiter vereinfachen** | Mittel: weniger Fehlbedienung | Niedrig | Laufend |
| 8 | **Multi-Quote-Papierausführung** | Hoch: 351 Märkte mit getrennten Quote-Beständen statt nur Research | Mittel | Kern + CLI fertig, Live-Anbindung offen |
| 9 | **Paper-Ausführung mit Latenz/Teilfüllungen härten** | Hoch vor Echtgeld, aber blockiert durch `PAPER_ONLY` | Hoch | Später |

## 1. Echte FinBERT-Labels (begonnen)

- `news_labels.py` erzeugt pro Schlagzeile und Markt ein Label aus dem Mid-Preis nach
  30 Minuten, mit 20-bp-Hürde. Es liest nur Preise, die zum Startzeitpunkt schon da waren.
- `model_services.py` speichert offene Beobachtungen und löst sie nach Ablauf der Frist auf.
  Die Preise kommen aus den Sekunden-Quotes, nicht aus einem nachträglichen Backfill.
- Auto-Fine-Tuning nutzt ausschließlich diese Reaktionslabels, sobald 30 neue vorliegen.
- Das Training schreibt nur in einen privaten Temp-Ordner; der exklusive `research.lock`
  wird nicht mehr benötigt. Das Fine-Tuning kann deshalb während des langen Trainings laufen.
- `sentiment_worker.py` zeitlich trennt Training/Test (80/20) und meldet
  `time_split_accuracy` im Manifest. Die Bewertung bleibt damit getrennt.

**Offen:** Live-Abnahme mit 30 echten Labels; aktuell sammelt der Dienst erst.

## 2. Bot-Netzwerk aus freien Providern (nächster Schritt)

Ziel: Drei bis fünf Rollen (Research, Risiko, Trainer, Kritiker, Ausführung) nutzen
ausschließlich freie/auto-Modelle aus `provider_registry.py`. Sie tauschen strukturierte
Nachrichten über eine lokale JSONL-Bus aus, stimmen über Vorschläge ab und speichern
Meinungsverschiedenheiten. Keine Rolle darf Orders auslösen; die Ausführung bleibt beim
Papier-System.

Vorschlag:
1. `bot_network.py` mit `AgentMessage`, `Council`, Rollen und einem begrenzten
   Nachrichtenarchiv.
2. Ein gemeinsames Prompt-Schema: Markt, Regime, letzte Trades, Nachrichten-Score,
   Vorschlag `BUY/SELL/HOLD` mit Konfidenz und Begründung.
3. Mehrheitsentscheid plus explizite Minderheitsnotiz; Widersprüche werden geloggt.
4. Freie Profile zuerst, `paid=false`; 429/Timeout fällt auf das nächste Profil zurück.
5. Ein Readings-Panel zeigt nur die letzte Runde, keine neuen Knöpfe.

## 3. Videos

`tools/fetch_transcripts.py` lädt den bestehenden 100er-Korpus resumierbar. Von 100 Videos
lieferten 19 neue Transkripte, 60 keine englische Spur, 18 waren IP-blockiert. Der frühere
Korpus hatte 85 Texte. Als Nächstes: 100 neue Kandidaten über `yt-dlp`-Suche erfassen,
Metadaten (Views, Datum, Dauer) speichern und nur die Transkripte mit echtem Inhalt
aufnehmen. Keine erfundene Vollständigkeit.

## 4.–8.

- Kill-Linie je Strategie: 2× schlechtester getesteter Drawdown; Frequenzprüfung.
- Korrelation neuer Strategien ≤ 0,6 zum Kern.
- Triple-Barrier: Gewinn-, Verlust- und Zeitbarriere statt nur nächster Kurs.
- Nachbartest: Parameter in der Nähe müssen ebenfalls profitabel sein.
- Gold/FX nur aufnehmen, wenn die Datenquelle lizenz- und ratenbegrenzungskonform ist.
- UI: Details bleiben in vorhandenen Klappbereichen; keine neuen Hauptknöpfe.
