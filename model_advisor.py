"""Constrained model assistance for the paper trader."""
import json
import re

from providers import ProviderError, chat_completion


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
    wrapped = re.fullmatch(r"```(?:json)?[ \t]*\r?\n(.+)\r?\n```", result.strip(), re.DOTALL)
    try:
        parsed = json.loads(wrapped[1] if wrapped else result)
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
