# Speicherstand für Freebuff und Claude – 20.11.2026

Codex stoppte am vereinbarten Kontingentlimit. Bei der letzten Messung waren 6 % der Wochenquote frei. Es wurden keine neuen Branches oder Worktrees angelegt. Der beobachtete Papierdienst auf Port 8766 und sein Datenordner `data` wurden nicht verändert. Vor einem Neustart Prozess, Datenordner und Archivjob erneut prüfen. In dieser Sitzung wurden keine Tests oder Trainingsläufe abgeschlossen.

`docs/paper-ensemble-test-wip.py.txt` ist ein gesicherter Testentwurf für eine noch nicht implementierte Schnittstelle, kein ausführbarer Test der aktuellen Version. Den zuletzt dokumentierten Betriebsstand beschreibt `docs/AGENT_HANDOFF.md`.

## Nächste Schritte

1. **Papierbudget:** In `paper_live.py` und `static/workbench.js` Sollbudget, verfügbares Spielgeld und Depotwert getrennt ausweisen. Bestehende Datenbank und Positionen nicht implizit auffüllen oder zurücksetzen.
2. **Modellvergleich:** LightGBM, LSTM, PPO, FinBERT und das gemeinsame Entscheidungsmodell auf demselben getrennten Zeitfenster mit identischen Kosten, Risikoregeln und einer passiven Baseline vergleichen. Früheste Ausführung an der nächsten Kerze. Bei unaufgelösten Konflikten oder fehlenden Pflichtsignalen kein KI-Einstieg. Forschungsmodelle nicht automatisch in die Orderausführung übernehmen.
3. **Nachrichten:** Ein frei zugängliches Archiv für 2021–2026 auf Abdeckung, Veröffentlichungszeit, tatsächliche Verfügbarkeit und Duplikate prüfen. Mit `SentimentCursor` nur zum Entscheidungszeitpunkt verfügbare Meldungen zuordnen. Dasselbe Modell mit und ohne Nachrichtensignale vergleichen; Datenlücken ausweisen.
4. **Training und Oberfläche:** Die vorhandene Ein-Klick-Suite in `tools/train_all_models.py` erweitern, statt einen weiteren Button einzubauen. Pro Modell und Bot Erfolg, Fehler oder Auslassen nachvollziehbar machen. Eine beendete Suite ist kein Nachweis erfolgreicher Trainings. Die LONA-Dokumentation war erreichbar; es wurden kein LONA-Backtest und keine Integration eingerichtet.

PAPER_ONLY bleibt gesetzt. Profitabilität nach Kosten auf neuen Daten ist nicht nachgewiesen.
