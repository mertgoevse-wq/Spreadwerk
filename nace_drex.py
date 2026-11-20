"""Nace Drex decision calls for Spreadwerk's paper lab.

Drex answers typed questions (``noul``, ``choice``, ``score``) about one JSON
``state`` and returns a calibrated probability per option instead of free
text. This module sends a case state and its questions to
``POST /v1/systemone`` and routes on those probabilities: whether a case is
strong enough for the paper book and which role looks at it next. It reads
``NACE_API_KEY`` from the environment, speaks the public HTTP API with the
standard library only and never places an order.
"""
from __future__ import annotations

import json
import os
import random
import re
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

BASE_URL = "https://console.nace.ai"
DECIDE_PATH = "/v1/systemone"
MODELS_PATH = "/v1/models"
API_KEY_ENV = "NACE_API_KEY"
DEFAULT_MODEL = "drex-latest"
MAX_STATE_BYTES = 4_194_304
MAX_RESPONSE = 4_000_000
MAX_QUESTIONS = 512
DEFAULT_TIMEOUT = 60.0
RETRYABLE = frozenset({408, 429, 500, 503, 529})
MAX_RETRY_WAIT = 30.0
ENTRY_THRESHOLD = 0.5
ROUTE_THRESHOLD = 0.6
ROLE_ROUTES = {
    "risk": "risk_review",
    "research": "research_queue",
    "trainer": "trainer_queue",
    "idle": "wait",
}
MODEL_PATTERN = re.compile(r"^(?:drex|nacedm)-[A-Za-z0-9.-]+$")


class DrexError(Exception):
    """A Drex call failed or answered outside the documented schema."""


def api_key() -> str | None:
    """The key from the environment; it is never stored, logged or echoed."""
    value = os.environ.get(API_KEY_ENV)
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value or None


def unavailable_reason() -> str | None:
    """Why a Drex call cannot start; ``None`` when a key is present."""
    if api_key() is None:
        return f"{API_KEY_ENV} fehlt in der Umgebung."
    return None


def _text(value, limit=2000):
    if not isinstance(value, str):
        raise DrexError("Eine Drex-Frage braucht eine Anweisung als Text.")
    cleaned = " ".join(value.split())[:limit]
    if not cleaned:
        raise DrexError("Eine Drex-Frage braucht eine nicht leere Anweisung.")
    return cleaned


def noul(instructions):
    """Yes-or-no question; the answer is the probability of yes."""
    return {"type": "noul", "instructions": _text(instructions)}


def choice(instructions, criteria):
    """Pick-one-label question; ``criteria`` maps each label to its meaning."""
    if not isinstance(criteria, dict) or not criteria:
        raise DrexError("Eine choice-Frage braucht mindestens ein Label.")
    labels = {}
    for label, meaning in criteria.items():
        if not isinstance(label, str) or not label.strip() or len(label) > 80:
            raise DrexError("Ungültiges Label in einer choice-Frage.")
        description = " ".join(meaning.split())[:400] if isinstance(meaning, str) else ""
        if not description:
            raise DrexError(f"choice-Label {label.strip()!r} braucht eine Beschreibung.")
        labels[label.strip()] = description
    return {"type": "choice", "instructions": _text(instructions), "criteria": labels}


def score(instructions, levels):
    """Ordered-scale question; the index of a level in ``levels`` is its score."""
    if not isinstance(levels, (list, tuple)) or not 2 <= len(levels) <= 255:
        raise DrexError("Eine score-Frage braucht zwei bis 255 Stufen.")
    labels = []
    for level in levels:
        description = " ".join(level.split())[:400] if isinstance(level, str) else ""
        if not description:
            raise DrexError("Jede score-Stufe braucht eine Beschreibung.")
        labels.append(description)
    return {"type": "score", "instructions": _text(instructions), "criteria": labels}


def _question(identifier, question):
    if not isinstance(identifier, str) or not identifier.strip():
        raise DrexError("Jede Drex-Frage braucht eine nicht leere Kennung.")
    if not isinstance(question, dict):
        raise DrexError(f"Drex-Frage {identifier!r} ist kein Objekt.")
    kind = question.get("type")
    if kind == "noul":
        return noul(question.get("instructions"))
    if kind == "choice":
        return choice(question.get("instructions"), question.get("criteria"))
    if kind == "score":
        return score(question.get("instructions"), question.get("criteria"))
    raise DrexError(f"Unbekannter Drex-Fragetyp {kind!r}.")


def _probability(value):
    if type(value) not in (int, float) or not 0.0 <= float(value) <= 1.0:
        raise DrexError("Drex lieferte eine Wahrscheinlichkeit außerhalb von 0 bis 1.")
    return float(value)


def _answer(question, value):
    """One documented answer shape, narrowed to the question that was asked."""
    if not isinstance(value, dict) or value.get("type") != question["type"]:
        raise DrexError("Drex lieferte eine Antwort in einem unerwarteten Format.")
    kind = value["type"]
    if kind == "noul":
        return {"type": "noul", "noul": _probability(value.get("noul")),
                "confidence": _probability(value.get("confidence"))}
    raw = value.get("probabilities")
    if not isinstance(raw, dict) or not raw:
        raise DrexError("Drex lieferte keine Optionen mit Wahrscheinlichkeiten.")
    probabilities = {str(label): _probability(item) for label, item in raw.items()}
    confidence = _probability(value.get("confidence"))
    if kind == "choice":
        selected = value.get("choice")
        if selected not in probabilities:
            raise DrexError("Drex wählte ein Label außerhalb der gestellten Frage.")
        return {"type": "choice", "choice": selected, "confidence": confidence,
                "probabilities": probabilities}
    point = value.get("score")
    if type(point) not in (int, float):
        raise DrexError("Drex lieferte keinen Score.")
    legend = value.get("legend")
    labels = [str(item) for item in legend] if isinstance(legend, list) else []
    return {"type": "score", "score": float(point), "legend": labels,
            "confidence": confidence, "probabilities": probabilities}


def _retry_wait(headers, attempt):
    """The server's retry-after-ms when it is short enough, capped backoff otherwise."""
    hint = headers.get("retry-after-ms") if headers is not None else None
    if isinstance(hint, str) and hint.strip().isdigit():
        milliseconds = int(hint.strip())
        if 0 < milliseconds <= MAX_RETRY_WAIT * 1000:
            return milliseconds / 1000.0
    capped = min(0.5 * 2 ** attempt, 5.0)
    return capped / 2 + random.random() * capped / 2


def _error_text(exc):
    """One German message with Drex' error type and request id, never the key."""
    detail = ""
    try:
        body = json.loads(exc.read(65_536))
    except (ValueError, OSError, RecursionError):
        body = None
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            parts = [str(part).strip() for part in (error.get("type"), error.get("message"))
                     if isinstance(part, str) and part.strip()]
            if parts:
                detail = ": " + " – ".join(parts)
        request_id = body.get("request_id")
        if isinstance(request_id, str) and request_id:
            detail += f" [{request_id}]"
    return f"Drex antwortete mit HTTP {exc.code}{detail}."


def _call(path, *, payload=None, url=None, timeout=DEFAULT_TIMEOUT, max_retries=2):
    """One authorized request; retries only what the docs call retryable."""
    key = api_key()
    if key is None:
        raise DrexError(f"{API_KEY_ENV} fehlt in der Umgebung.")
    data = None
    headers = {"Accept": "application/json", "Authorization": f"Bearer {key}"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    target = (url or BASE_URL).rstrip("/") + path
    for attempt in range(max_retries + 1):
        request = Request(target, data=data, headers=headers, method="POST" if data else "GET")
        try:
            with urlopen(request, timeout=timeout) as response:
                raw = response.read(MAX_RESPONSE + 1)
        except HTTPError as exc:
            if exc.code not in RETRYABLE or attempt >= max_retries:
                raise DrexError(_error_text(exc)) from None
            sleep(_retry_wait(exc.headers, attempt))
            continue
        except (URLError, TimeoutError, OSError):
            if attempt >= max_retries:
                raise DrexError("Drex ist nicht erreichbar.") from None
            sleep(_retry_wait(None, attempt))
            continue
        if len(raw) > MAX_RESPONSE:
            raise DrexError("Drex-Antwort ist zu groß.")
        try:
            body = json.loads(raw)
        except (ValueError, RecursionError):
            raise DrexError("Drex lieferte kein gültiges JSON.") from None
        if not isinstance(body, dict):
            raise DrexError("Drex lieferte kein JSON-Objekt.")
        return body
    raise DrexError("Drex ist nicht erreichbar.")


def models(*, url=None, timeout=10.0):
    """Model ids this key may request; also checks a key without spending credit."""
    payload = _call(MODELS_PATH, url=url, timeout=timeout, max_retries=1)
    rows = payload.get("models")
    if not isinstance(rows, list):
        raise DrexError("Drex lieferte keine Modellliste.")
    return sorted({str(row["name"]) for row in rows
                   if isinstance(row, dict) and isinstance(row.get("name"), str)})


def decide(state, questions, *, model=DEFAULT_MODEL, url=None, timeout=DEFAULT_TIMEOUT,
           max_retries=2):
    """Ask Drex all typed questions about one state and return the validated answers."""
    if not isinstance(model, str) or not MODEL_PATTERN.match(model):
        raise DrexError("Ungültiger Drex-Modellname; erwartet wird z. B. drex-latest.")
    if not isinstance(questions, dict) or not 1 <= len(questions) <= MAX_QUESTIONS:
        raise DrexError("Drex erwartet ein bis 512 Fragen.")
    normalized = {identifier: _question(identifier, question)
                  for identifier, question in questions.items()}
    body = {"model": model, "state": state, "questions": normalized}
    try:
        encoded = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError):
        raise DrexError("Der Fallzustand ist kein gültiges JSON.") from None
    if len(encoded) > MAX_STATE_BYTES:
        raise DrexError("Drex-Anfrage ist zu groß (über 4 MiB).")
    payload = _call(DECIDE_PATH, payload=body, url=url, timeout=timeout,
                    max_retries=max_retries)
    answers = payload.get("answers")
    if not isinstance(answers, dict) or set(answers) != set(normalized):
        raise DrexError("Drex beantwortete nicht alle gestellten Fragen.")
    usage = payload.get("usage")
    return {
        "model": str(payload.get("model") or ""),
        "answers": {identifier: _answer(normalized[identifier], answers[identifier])
                    for identifier in normalized},
        "usage": usage if isinstance(usage, dict) else {},
        "evaluation_time_ms": payload.get("evaluation_time_ms"),
        "request_id": str(payload.get("request_id") or ""),
        "paper_only": True,
        "order_permission": False,
    }


def best_option(answer):
    """The most likely option of one answer and that option's probability."""
    if not isinstance(answer, dict):
        raise DrexError("Keine Drex-Antwort übergeben.")
    if answer.get("type") == "noul":
        yes = _probability(answer.get("noul"))
        return ("yes", yes) if yes >= 0.5 else ("no", 1.0 - yes)
    probabilities = answer.get("probabilities")
    if not isinstance(probabilities, dict) or not probabilities:
        raise DrexError("Die Drex-Antwort enthält keine Optionen.")
    label = max(sorted(probabilities), key=lambda item: probabilities[item])
    return label, _probability(probabilities[label])


def route_choice(answer, routes, *, threshold=ROUTE_THRESHOLD, fallback="wait"):
    """Route on the winning option only when its probability reaches ``threshold``."""
    if not isinstance(routes, dict) or not routes:
        raise DrexError("Keine Routen für die Drex-Optionen übergeben.")
    option, probability = best_option(answer)
    target = routes.get(option) if probability >= threshold else None
    return {
        "option": option,
        "probability": round(probability, 4),
        "route": target if isinstance(target, str) else fallback,
        "accepted": target is not None,
        "threshold": threshold,
    }


def case_questions():
    """The three typed questions Spreadwerk asks about one paper case."""
    return {
        "paper_entry": noul(
            "Rechtfertigt dieser Fall einen Eintrag im Spielgeldbuch, gemessen an "
            "Nettospread nach Gebühren, Datenlage und Drawdown-Grenze?"),
        "next_role": choice(
            "Welche Rolle soll den Fall als Nächstes prüfen?",
            {"risk": "Drawdown, Kill-Linie oder Positionsgröße sind unklar",
             "research": "Die Datenlage oder das Signal braucht eine Gegenprobe",
             "trainer": "Ein Modell oder Trainingslauf muss neu bewertet werden",
             "idle": "Nichts davon ist nötig, der Fall kann warten"}),
        "conviction": score(
            "Wie überzeugend ist die Datenlage für diesen Fall?",
            ["keine belastbare Datenlage", "schwach", "mittel", "stark"]),
    }


def review_case(case, *, model=DEFAULT_MODEL, entry_threshold=ENTRY_THRESHOLD,
                route_threshold=ROUTE_THRESHOLD, url=None, timeout=DEFAULT_TIMEOUT):
    """Route one paper case by the probabilities Drex returns for it."""
    if not isinstance(case, dict) or not case:
        raise DrexError("Der Fall muss ein nicht leeres JSON-Objekt sein.")
    result = decide({"case": case, "mode": "paper", "orders": "disabled"}, case_questions(),
                    model=model, url=url, timeout=timeout)
    entry = result["answers"]["paper_entry"]["noul"]
    role = route_choice(result["answers"]["next_role"], ROLE_ROUTES, threshold=route_threshold)
    conviction = result["answers"]["conviction"]
    enter = entry >= entry_threshold
    return {
        "route": role["route"] if enter else "wait",
        "enter_paper": enter,
        "entry_probability": round(entry, 4),
        "next_role": role["option"],
        "role_probability": role["probability"],
        "conviction": round(conviction["score"], 4),
        "conviction_probabilities": conviction["probabilities"],
        "model": result["model"],
        "request_id": result["request_id"],
        "usage": result["usage"],
        "paper_only": True,
        "order_permission": False,
    }