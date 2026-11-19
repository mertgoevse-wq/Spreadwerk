"""Constrained model assistance for the paper trader."""
import json
import os
import re
from dataclasses import replace

from providers import ProviderError, chat_completion, contains_api_key

_VALID_VERDICTS = frozenset({"KEEP_PAPER", "TUNE_FEATURES", "LOWER_RISK"})


def _clean_text(value: str, limit: int) -> str:
    cleaned = " ".join(re.sub(r"[\x00-\x1f\x7f]+", " ", value).split())
    if len(cleaned) > limit:
        cleaned = cleaned[: limit - 3].rstrip() + "..."
    return cleaned


def _config_secret(config) -> str | None:
    key = getattr(config, "api_key", None)
    if key:
        return key
    env_name = getattr(config, "api_key_env", None)
    return os.environ.get(env_name) if env_name else None


def _extract_json_text(text: str) -> str:
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE).strip()
    if "</think>" in cleaned.casefold():
        cleaned = re.split(r"</think>", cleaned, flags=re.IGNORECASE)[-1].strip()
    fenced = re.search(r"```(?:json)?[ \t]*\r?\n?(.*?)\r?\n?```", cleaned, re.DOTALL | re.IGNORECASE)
    if fenced:
        cleaned = fenced.group(1).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start >= 0 and end > start:
        return cleaned[start:end + 1]
    return cleaned


def advice(config, context):
    prompt = (
        "Überwache die Spielgeld-Arbitrage. Antworte als JSON mit action und einem kurzen "
        "deutschen message. HOLD wenn routes leer ist. PAUSE nur bei feed_alert=true. "
        'BUY_SELL nur für eine gelieferte Route, dann ergänze "route":["SYMBOL","KAUFORT","VERKAUFSORT"]. '
        "Erfinde keine Zahlen."
    )
    result = chat_completion(config, [
        {"role": "system", "content": prompt},
        {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
    ], max_tokens=512)
    try:
        parsed = json.loads(_extract_json_text(result))
        if (not isinstance(parsed, dict) or parsed.keys() not in ({"action", "message"},
                                                                 {"action", "message", "route"})
                or parsed["action"] not in ("HOLD", "PAUSE", "BUY_SELL")
                or not isinstance(parsed["message"], str)
                or not 0 < len(parsed["message"].strip()) <= 320):
            raise ValueError
        action = parsed["action"]
        message = " ".join(parsed["message"].split())
        if action == "BUY_SELL":
            route = parsed.get("route")
            if (not isinstance(route, list) or len(route) != 3
                    or not all(isinstance(item, str) and 0 < len(item) <= 40 for item in route)):
                raise ValueError
            return action, message, tuple(route)
        if "route" in parsed:
            raise ValueError
    except ValueError:
        raise ProviderError("Modellantwort fehlt oder hat kein gültiges Aktionsformat.") from None
    return action, message


def select_paper_route(config, routes):
    """Bound a model to the already executable route indices of this snapshot."""
    if not routes:
        return "HOLD", "Keine zulässige Paper-Route."
    payload = [[row["symbol"], row["buy"], row["sell"], row["net_bps"]] for row in routes]
    result = chat_completion(replace(config, timeout=min(config.timeout, 3.0)), [
        {"role": "system", "content": (
            'Wähle eine Paper-Arbitrageroute. Nur JSON {"index":0}. Index ab 0, -1 für HOLD. '
            'Jede Zeile enthält Symbol, Kaufort, Verkaufsort, Nettoabstand in Basispunkten.')},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))},
    ], max_tokens=64)
    try:
        response = json.loads(_extract_json_text(result))
        if (type(response) is not dict or response.keys() != {"index"}
                or type(response["index"]) is not int or not -1 <= response["index"] < len(routes)):
            raise ValueError
    except (TypeError, ValueError):
        raise ProviderError("Schnellauswahl lieferte keinen gültigen Routenindex.") from None
    index = response["index"]
    if index == -1:
        return "HOLD", "Die Schnellauswahl wartet auf eine bessere Paper-Route."
    return "BUY_SELL", "Schnellauswahl für eine geprüfte Paper-Route.", tuple(payload[index][:3])


def training_review(config, summary) -> dict:
    """Request a compact, strict JSON strategy/risk coaching review from a trainer model."""
    prompt = (
        "Bewerte als KI-Trading-Coach die Papier-Trainingsdaten (strikt PAPER_ONLY, keine automatischen "
        "Echtgeld-Orders). Antworte ausschließlich mit kompaktem JSON: "
        '{"verdict":"KEEP_PAPER"|"TUNE_FEATURES"|"LOWER_RISK","summary":"<kurzer deutscher Text <=320>",'
        '"actions":["<kurzer Schritt>",...]}. Erfinde keine Zahlen.'
    )
    payload = json.dumps(summary, ensure_ascii=False, separators=(",", ":"))
    result = chat_completion(config, [
        {"role": "system", "content": prompt},
        {"role": "user", "content": payload},
    ], max_tokens=384)
    key = _config_secret(config)
    if not isinstance(result, str) or contains_api_key(result, key):
        raise ProviderError("Trainer-Antwort ungültig oder enthält vertrauliche Daten.")
    raw = _extract_json_text(result)
    try:
        parsed = json.loads(raw)
        if (not isinstance(parsed, dict)
                or set(parsed) != {"verdict", "summary", "actions"}
                or parsed["verdict"] not in _VALID_VERDICTS
                or not isinstance(parsed["summary"], str)
                or not isinstance(parsed["actions"], list)
                or not all(isinstance(item, str) for item in parsed["actions"])):
            raise ValueError
        clean_summary = _clean_text(parsed["summary"], 320)
        if not clean_summary:
            raise ValueError
        actions = [cleaned for item in parsed["actions"] if (cleaned := _clean_text(item, 160))][:6]
        if contains_api_key(clean_summary, key) or any(contains_api_key(item, key) for item in actions):
            raise ProviderError("Trainer-Antwort enthält vertrauliche Daten.")
    except ValueError:
        raise ProviderError("Trainer-Auswertung fehlt oder hat kein gültiges JSON-Format.") from None
    return {"verdict": parsed["verdict"], "summary": clean_summary, "actions": actions}
