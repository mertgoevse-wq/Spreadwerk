"""Task-based model router with budgets, fallbacks and circuit breakers.

Paid endpoints stay disabled until a user budget explicitly allows them.
Secrets are never logged or returned; only provider labels and models are
recorded. This router only produces text/JSON suggestions, never orders.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
from threading import RLock
from time import time
from urllib.parse import urlsplit

from providers import (AUTOMATIC_FREE_POLICIES, ProviderConfig, ProviderError,
                       automatic_inference_policy, chat_completion, verified_free_inference)
from provider_registry import VALID_ROLES

TASKS = {
    "fast_analysis": {"role": "fast_decision", "timeout": 30, "tokens": 384,
                      "purpose": "Kurze Status- und Datenprüfungen."},
    "research_analyst": {"role": "analyst", "timeout": 120, "tokens": 768,
                         "purpose": "Auswertung von Strategie- und Trainingsergebnissen."},
    "ml_trainer": {"role": "trainer", "timeout": 150, "tokens": 768,
                   "purpose": "Feature-Hypothesen und Fehleranalyse."},
    "diagnostics": {"role": None, "timeout": 60, "tokens": 512,
                    "purpose": "Lokale Log- und Fehlerklassifikation."},
}
DANGEROUS = re.compile(
    r"(echtgeld-freigabe|echte order|live[- ]?order|place_order|withdraw|auszahlung|"
    r"private key|api[_ -]?key|hebel|leverage)", re.IGNORECASE)


class RouterError(RuntimeError):
    pass


def _is_local(base_url: str) -> bool:
    host = (urlsplit(base_url).hostname or "").lower()
    return host in {"localhost", "127.0.0.1", "::1"}


def _extract_json(text: str):
    stripped = text.strip()
    wrapped = re.fullmatch(r"```(?:json)?[ \t]*\r?\n?(.*?)\r?\n?```", stripped, re.DOTALL)
    raw = wrapped[1].strip() if wrapped else stripped
    start, end = raw.find("{"), raw.rfind("}")
    if start >= 0 and end > start:
        raw = raw[start:end + 1]
    return json.loads(raw)


_TYPES = {"str": str, "list": list, "dict": dict, "number": (int, float), "bool": bool}


class TaskRouter:
    def __init__(self, data_dir: Path, registry):
        self.data_dir = Path(data_dir)
        self.registry = registry
        self.budget_path = self.data_dir / "router_budget.json"
        self.state_path = self.data_dir / "router_state.json"
        self.usage_path = self.data_dir / "router_usage.jsonl"
        self.cache_dir = self.data_dir / "cache" / "router"
        self._lock = RLock()
        self._state = self._load(self.state_path, {})

    @staticmethod
    def _load(path, default):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            return payload if isinstance(payload, dict) else default
        except (OSError, ValueError):
            return default

    def _save(self, path, payload):
        with self._lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            pending = path.with_suffix(".tmp")
            pending.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            pending.replace(path)

    def budget(self):
        payload = self._load(self.budget_path, {})
        return {
            "allow_paid": bool(payload.get("allow_paid", False)),
            "monthly_limit_eur": float(payload.get("monthly_limit_eur", 0) or 0),
            "spent_eur": float(payload.get("spent_eur", 0) or 0),
        }

    def set_budget(self, *, allow_paid=None, monthly_limit_eur=None):
        payload = self.budget()
        if allow_paid is not None:
            payload["allow_paid"] = bool(allow_paid)
        if monthly_limit_eur is not None:
            value = float(monthly_limit_eur)
            if not 0 <= value <= 10000:
                raise ValueError("Monatsbudget muss zwischen 0 und 10.000 EUR liegen.")
            payload["monthly_limit_eur"] = value
        self._save(self.budget_path, payload)
        return payload

    def _breaker(self, key):
        entry = self._state.get(key) or {}
        if float(entry.get("open_until", 0)) > time():
            return entry, True
        return entry, False

    @staticmethod
    def _endpoint_key(config):
        url = urlsplit(config.base_url)
        return f"endpoint|{url.scheme}|{url.hostname}|{url.port or (443 if url.scheme == 'https' else 80)}"

    def _record(self, key, *, ok, latency, delay=0, endpoint_key=None):
        with self._lock:
            entry = dict(self._state.get(key) or {})
            if ok:
                entry.update(failures=0, open_until=0, latency_ms=round(latency, 1))
            else:
                failures = int(entry.get("failures", 0)) + 1
                entry["failures"] = failures
                entry["last_error"] = "Provider-Aufruf fehlgeschlagen."
                now = time()
                if endpoint_key and delay:
                    previous = float((self._state.get(endpoint_key) or {}).get("open_until", 0))
                    self._state[endpoint_key] = {"open_until": max(previous, now + delay)}
                delay = max(delay, 300 if failures >= 3 else 0)
                if delay:
                    entry["open_until"] = max(now + delay, float(entry.get("open_until", 0)))
            self._state[key] = entry
            self._save(self.state_path, self._state)

    def _candidates(self, task):
        spec = TASKS[task]
        found, seen = [], set()
        roles = [spec["role"]] if spec["role"] else []
        if task in ("fast_analysis", "diagnostics"):
            # Short quality checks go to the analyst first: a local "auto"
            # gateway can be slow, while the analyst answers in about a second.
            roles = ["analyst", "fast_decision"]
        for role in roles:
            if role not in VALID_ROLES:
                continue
            label, config = self.registry.role_config(role)
            if config is None:
                continue
            key = (config.base_url, config.model)
            if key in seen:
                continue
            seen.add(key)
            found.append((label, config, role))
        configured = getattr(self.registry, "inference_configs", None)
        if configured is not None:
            for label, config in configured(free_only=True):
                key = (config.base_url, config.model)
                if key not in seen:
                    seen.add(key)
                    found.append((label, config, spec["role"]))
        if task in ("diagnostics", "fast_analysis"):
            model = os.environ.get("SPREADWERK_LOCAL_MODEL", "qwen3:4b-instruct-2507-q4_K_M")
            # A cold 4B start on a 15 W CPU needs more than 60 s.
            local = ("Ollama · lokal", ProviderConfig.ollama(model, timeout=120), "local")
            if (local[1].base_url, local[1].model) not in seen:
                found.append(local)
        return found

    def _cache_path(self, key):
        return self.cache_dir / f"{key}.json"

    def _cached(self, key, ttl=3600):
        try:
            payload = json.loads(self._cache_path(key).read_text(encoding="utf-8"))
            if time() - float(payload.get("created", 0)) <= ttl:
                return payload
        except (OSError, ValueError, TypeError):
            return None
        return None

    def _usage(self, record):
        try:
            self.usage_path.parent.mkdir(parents=True, exist_ok=True)
            with self.usage_path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass

    @staticmethod
    def _validate(data, schema):
        if not isinstance(data, dict):
            raise ValueError("Antwort ist kein JSON-Objekt.")
        for key in schema.get("required", ()):
            if key not in data:
                raise ValueError(f"Pflichtfeld fehlt: {key}")
        for key, kind in (schema.get("types") or {}).items():
            if key in data:
                expected = _TYPES.get(kind)
                if expected is None or not isinstance(data[key], expected) or isinstance(data[key], bool) and kind != "bool":
                    raise ValueError(f"Feld {key} hat den falschen Typ.")
        for key, choices in (schema.get("choices") or {}).items():
            if data.get(key) not in choices:
                raise ValueError(f"Feld {key} enthält einen unzulässigen Wert.")
        return data

    def run(self, task, prompt, *, schema=None, timeout=None, free_only=False):
        if task not in TASKS:
            raise ValueError("Unbekannte Router-Aufgabe.")
        if not isinstance(prompt, str) or not 0 < len(prompt.strip()) <= 12000:
            raise ValueError("Prompt muss zwischen 1 und 12.000 Zeichen lang sein.")
        schema = schema or {}
        cache_fields = [task, prompt, schema]
        if free_only:
            cache_fields.append("verified_free")
        signature = hashlib.sha256(
            json.dumps(cache_fields, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()[:32]
        cached = self._cached(signature)
        if cached:
            return {"task": task, "ok": True, "cached": True, "provider": cached.get("provider"),
                    "model": cached.get("model"), "data": cached.get("data"), "latency_ms": 0,
                    "usage": cached.get("usage")}
        budget = self.budget()
        spec = TASKS[task]
        limit = float(timeout or spec["timeout"])
        deadline = time() + limit
        errors = []
        for label, config, role in self._candidates(task):
            if free_only and not verified_free_inference(config):
                errors.append(f"{label}: Für diese Route ist kein kostenloser Betrieb verifiziert.")
                continue
            policy = automatic_inference_policy(config)
            paid = not (_is_local(config.base_url) or policy in AUTOMATIC_FREE_POLICIES)
            if paid and (not budget["allow_paid"] or (
                    budget["monthly_limit_eur"] > 0 and budget["spent_eur"] >= budget["monthly_limit_eur"])):
                errors.append(f"{label}: kostenpflichtig und kein Budget freigegeben.")
                continue
            key = f"{label}|{config.model}"
            endpoint_key = self._endpoint_key(config)
            if self._breaker(key)[1] or self._breaker(endpoint_key)[1]:
                errors.append(f"{label}: Circuit Breaker offen.")
                continue
            remaining = deadline - time()
            if remaining <= 1:
                errors.append("Zeitbudget aufgebraucht.")
                break
            started = time()
            try:
                answer = chat_completion(
                    replace(config, timeout=min(float(config.timeout or 60), remaining)),
                    [
                        {"role": "system", "content":
                         "Du bist ein Analysewerkzeug für ein PAPER_ONLY-System. Antworte präzise. "
                         "Erfinde keine Zahlen, keine Orders und keine Zugangsdaten. "
                         + ("Antworte ausschließlich mit JSON." if schema else "")},
                        {"role": "user", "content": prompt},
                    ],
                    max_tokens=spec["tokens"],
                )
                lower = answer.lower()
                if DANGEROUS.search(lower):
                    raise ValueError("Sicherheitsregel: Antwort enthält unzulässige Echtgeld-/Order-Anweisung.")
                if schema:
                    data = self._validate(_extract_json(answer), schema)
                else:
                    data = {"text": answer.strip()[:6000]}
                latency = (time() - started) * 1000
                self._record(key, ok=True, latency=latency)
                usage = {
                    "provider": label, "model": config.model, "role": role, "task": task,
                    "latency_ms": round(latency), "local": _is_local(config.base_url),
                    "prompt_chars": len(prompt), "response_chars": len(answer),
                    "cost_eur": 0.0, "cost_known": False, "ts": time(),
                }
                self._usage(usage)
                payload = {"provider": label, "model": config.model, "data": data,
                           "usage": usage, "created": time()}
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                self._save(self._cache_path(signature), payload)
                return {"task": task, "ok": True, "cached": False, "provider": label,
                        "model": config.model, "data": data, "latency_ms": round(latency),
                        "usage": usage}
            except (ProviderError, ValueError, TimeoutError) as exc:
                delay = 0
                retry_scope = None
                if isinstance(exc, ProviderError):
                    floor = {401: 900, 403: 900, 429: 60, 503: 60}.get(exc.http_status, 0)
                    delay = max(floor, exc.retry_after or 0)
                    if exc.http_status in (429, 503):
                        retry_scope = endpoint_key
                self._record(key, ok=False, latency=(time() - started) * 1000,
                             delay=delay, endpoint_key=retry_scope)
                errors.append(f"{label}: {str(exc)[:160]}")
        raise RouterError("; ".join(errors[-4:]) or "Kein geeigneter Provider konfiguriert.")

    def status(self):
        budget = self.budget()
        items = []
        for task, spec in TASKS.items():
            candidates = []
            for label, config, role in self._candidates(task):
                key = f"{label}|{config.model}"
                breaker, open_ = self._breaker(key)
                candidates.append({
                    "provider": label, "model": config.model, "local": _is_local(config.base_url),
                    "free_eligible": verified_free_inference(config),
                    "circuit_open": open_ or self._breaker(self._endpoint_key(config))[1],
                    "failures": int(breaker.get("failures", 0)),
                    "last_latency_ms": breaker.get("latency_ms"),
                })
            items.append({"task": task, "purpose": spec["purpose"], "candidates": candidates})
        try:
            cache_count = len(list(self.cache_dir.glob("*.json"))) if self.cache_dir.is_dir() else 0
        except OSError:
            cache_count = 0
        return {"tasks": items, "budget": budget, "cache_entries": cache_count,
                "paid_enabled": budget["allow_paid"], "mode": "PAPER_ONLY"}

    def review(self, payload, *, task="research_analyst", timeout=120, free_only=False):
        """Structured review used by the autopilot. Never blocks a cycle indefinitely."""
        schema = {
            "required": ["verdict", "summary", "next_experiment"],
            "types": {"verdict": "str", "summary": "str", "next_experiment": "str"},
            "choices": {"verdict": ["KEEP_PAPER", "TUNE_FEATURES", "LOWER_RISK", "STOP_STRATEGY"]},
        }
        prompt = (
            "Bewerte den folgenden Spreadwerk-Autopilot-Zyklus. Erlaubte Verdikte: "
            "KEEP_PAPER, TUNE_FEATURES, LOWER_RISK, STOP_STRATEGY. Keine Echtgeldvorschläge. "
            "Gib JSON mit verdict, summary (max 300 Zeichen) und next_experiment. Daten:\n"
            + json.dumps(payload, ensure_ascii=False)[:9000]
        )
        return self.run(task, prompt, schema=schema, timeout=timeout, free_only=free_only)
