# Projektkarte (automatisch erzeugt)

Stand: 2026-11-21T19:52:15+00:00 · 197 Module · 350 Import-Kanten · 44 API-Pfade · 84 Testdateien.

Die JSON-Datei ist die maschinenlesbare Quelle: `docs/PROJECT_GRAPH.json`.

## Einstiegspunkte

| Datei | Zeilen | Klassen | zentrale Funktionen |
|---|---:|---|---|
| `app.py` | 1906 | Application, Server, Handler | numeric, ai_config, load_settings, open_running_dashboard, available_sample_day, _extract_message_text, _parse_agent_command, _finite_or_none |
| `autopilot.py` | 927 | JobCancelled, Autopilot | _read_json, _report_fresh |
| `desktop.py` | 230 | WindowHandler | is_running_spreadwerk, dashboard, window_profile, initial_window_size, show_window, keep_browser_session, main |
| `model_services.py` | 1206 | ModelServices | ml_python |
| `news_feed.py` | 311 | Feed, Headline, NewsScore, _PlainText | _plain_text, _published, _relevant_symbols, parse_feed, _checked_scores, read_news_scores, write_news_scores, market_sentiment |
| `strategy_lab.py` | 748 | – | iso, folds, atomic_write, fit_lightgbm, model_predict, _trend_is_up, apply_hysteresis, select_hysteresis |
| `swarm_lab.py` | 398 | SwarmLab | _best_holdout, _stamp, _json, _request, _longest_contiguous |

## API-Pfade

`/api/ai`, `/api/allocation`, `/api/autopilot`, `/api/autopilot/cancel`, `/api/autopilot/report`, `/api/benchmark`, `/api/catalog`, `/api/champions`, `/api/dashboard`, `/api/global`, `/api/health`, `/api/lifecycle`, `/api/live-gate`, `/api/news`, `/api/optimize`, `/api/paper-live`, `/api/pipeline`, `/api/providers`, `/api/providers/`, `/api/providers/models`, `/api/providers/prepare`, `/api/providers/remove`, `/api/providers/role`, `/api/providers/save`, `/api/qualification`, `/api/research`, `/api/research/cancel`, `/api/research/report`, `/api/router`, `/api/run`, `/api/sentiment`, `/api/sentiment/news`, `/api/sentiment/refresh`, `/api/sentiment/train`, `/api/state`, `/api/strategy`, `/api/strategy/cancel`, `/api/strategy/coach`, `/api/strategy/qwen`, `/api/strategy/report`, `/api/swarm`, `/api/training/suite`, `/api/universe`, `/api/universe/broad`

## Dokumente

- `docs/AGENT_HANDOFF.md`
- `docs/ENSEMBLE_AND_NEWS.md`
- `docs/EXECUTION_LIMITS.md`
- `docs/FORWARD_TEST.md`
- `docs/FREEBUFF_CLAUDE_CHECKPOINT.md`
- `docs/FX_DATA.md`
- `docs/GITHUB_RESEARCH.md`
- `docs/LOCAL_AI_STACK.md`
- `docs/ML_LAB.md`
- `docs/OPENCLAW.md`
- `docs/ORDERBOOK_LAB.md`
- `docs/PREREGISTRATION_ROTATION_RISK.md`
- `docs/PROFITABILITY_PLAN.md`
- `docs/PROJECT_GRAPH.md`
- `docs/PROJEKTANALYSE_2026-11-19.md`
- `docs/RESEARCH_2026-11-21.md`
- `docs/ROADMAP.md`
- `docs/STRATEGY_RESEARCH_2026-11.md`
- `docs/SWARM_LAB.md`
- `docs/TRAINING_GOVERNANCE.md`
- `docs/UNIVERSE.md`
- `docs/VIDEO_BPn8QK7epbs.md`
- `docs/VIDEO_RESEARCH.md`
- `docs/VIDEO_RESEARCH_2026-11.md`
- `docs/VIDEO_RESEARCH_REFRESH.md`
- `docs/binance_evidence.md`
