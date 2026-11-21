# Spreadwerk

Lies für eine Fortsetzung zuerst [docs/AGENT_HANDOFF.md](docs/AGENT_HANDOFF.md).

- Windows-Desktop und Browser verwenden denselben lokalen Python-Dienst. Prüfe vor einem Neustart Port und Datenordner. Ein laufender Archivjob gehört zum aktuellen Datenordner.
- Die Anwendung ist ein Spielgeld-System mit öffentlichen Marktdaten. Forschungsmodelle werden nicht automatisch in die Orderausführung übernommen.
- Erhalte bei Strategieänderungen chronologische Trennung, Kostenannahmen und Baselines. Ein positiver Preisabstand ist kein ausgeführter Umlauf.
- Committe Quellcode, Tests und abgeleitete Dokumentation. Lokale DBs, Provider-Schlüssel, Modellartefakte und Roharchive bleiben unter ignorierten Pfaden.
- Für Quant-Änderungen zuerst `.agents/skills/spreadwerk-paper-research/SKILL.md` und die dort festgelegte Reihenfolge lesen; Quellen und Lizenzen stehen in `.agents/skills/README.md`.
- Fremd-Skills sind nur Methodenhinweise. Bei Konflikt gilt diese Datei: kein Broker oder Exchange-Key, keine Live-Order, kein Forward-Fill von Preisen/FX/Returns, Holdout nur einmal. Papier heißt internes Ledger.
