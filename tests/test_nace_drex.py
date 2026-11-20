import io
import json
import os
import unittest
from unittest import mock
from urllib.error import HTTPError

import nace_drex

KEY = "nace_sk_" + "x" * 43
CASE = {"symbol": "BTC", "venue": "Coinbase", "net_bps": 14.2}


class _Response:
    def __init__(self, body):
        self.body = json.dumps(body).encode("utf-8")

    def read(self, limit=None):
        return self.body if limit is None else self.body[:limit]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _body(answers, model="drex-v2.0"):
    return {"model": model, "answers": answers,
            "usage": {"input_tokens": 12, "output_tokens": 8},
            "evaluation_time_ms": 7.5, "request_id": "req_" + "0" * 32}


def _noul(probability):
    return {"type": "noul", "noul": probability, "confidence": max(probability, 1 - probability)}


def _choice(label, probabilities):
    return {"type": "choice", "choice": label, "confidence": max(probabilities.values()),
            "probabilities": probabilities}


def _score(score, probabilities):
    return {"type": "score", "score": score, "legend": ["keine", "schwach", "mittel", "stark"],
            "confidence": max(probabilities.values()), "probabilities": probabilities}


def _case_answers(entry=0.72, role="risk", role_probability=0.81):
    return {
        "paper_entry": _noul(entry),
        "next_role": _choice(role, {"risk": role_probability, "research": 0.11,
                                    "trainer": 0.05, "idle": round(1 - role_probability - 0.16, 4)}),
        "conviction": _score(2.4, {"0": 0.05, "1": 0.15, "2": 0.4, "3": 0.4}),
    }


class NaceDrexTest(unittest.TestCase):
    def test_decide_sends_state_questions_model_and_key(self):
        seen = {}

        def fake(request, timeout=None):
            seen["url"] = request.full_url
            seen["headers"] = dict(request.headers)
            seen["body"] = json.loads(request.data)
            return _Response(_body({"is_urgent": _noul(0.84)}))

        with mock.patch.dict(os.environ, {"NACE_API_KEY": KEY}), \
                mock.patch.object(nace_drex, "urlopen", fake):
            result = nace_drex.decide(CASE, {"is_urgent": nace_drex.noul("Ist das dringend?")})

        self.assertEqual(seen["url"], "https://console.nace.ai/v1/systemone")
        self.assertEqual(seen["headers"]["Authorization"], f"Bearer {KEY}")
        self.assertEqual(seen["body"]["model"], "drex-latest")
        self.assertEqual(seen["body"]["state"], CASE)
        self.assertEqual(seen["body"]["questions"]["is_urgent"]["type"], "noul")
        self.assertNotIn(KEY, json.dumps(seen["body"]))
        self.assertEqual(result["answers"]["is_urgent"]["noul"], 0.84)
        self.assertEqual(result["request_id"], "req_" + "0" * 32)
        self.assertFalse(result["order_permission"])
        self.assertTrue(result["paper_only"])

    def test_models_requests_the_drex_model_list(self):
        seen = {}

        def fake(request, timeout=None):
            seen["url"] = request.full_url
            return _Response({"models": [
                {"name": "drex-v2.0", "description": "Drex 2.0", "release_date": "2026-10-06",
                 "alias_for": None},
                {"name": "drex-latest", "description": "latest", "release_date": "2026-10-06",
                 "alias_for": "drex-v2.0"},
            ], "request_id": "req_" + "0" * 32})

        with mock.patch.dict(os.environ, {"NACE_API_KEY": KEY}), \
                mock.patch.object(nace_drex, "urlopen", fake):
            names = nace_drex.models()

        self.assertEqual(seen["url"], "https://console.nace.ai/v1/models")
        self.assertEqual(names, ["drex-latest", "drex-v2.0"])

    def test_review_case_routes_on_the_winning_probability(self):
        with mock.patch.dict(os.environ, {"NACE_API_KEY": KEY}), \
                mock.patch.object(nace_drex, "urlopen",
                                  lambda request, timeout=None: _Response(_body(_case_answers()))):
            decision = nace_drex.review_case(CASE)

        self.assertTrue(decision["enter_paper"])
        self.assertEqual(decision["route"], "risk_review")
        self.assertEqual(decision["next_role"], "risk")
        self.assertEqual(decision["entry_probability"], 0.72)
        self.assertEqual(decision["conviction"], 2.4)
        self.assertFalse(decision["order_permission"])

    def test_unlikely_entry_waits_instead_of_routing(self):
        with mock.patch.dict(os.environ, {"NACE_API_KEY": KEY}), \
                mock.patch.object(nace_drex, "urlopen",
                                  lambda request, timeout=None: _Response(_body(_case_answers(entry=0.31)))):
            decision = nace_drex.review_case(CASE)
        self.assertFalse(decision["enter_paper"])
        self.assertEqual(decision["route"], "wait")

    def test_choice_below_threshold_falls_back(self):
        answer = _choice("risk", {"risk": 0.55, "idle": 0.45})
        routed = nace_drex.route_choice(answer, nace_drex.ROLE_ROUTES, threshold=0.6)
        self.assertFalse(routed["accepted"])
        self.assertEqual(routed["route"], "wait")
        accepted = nace_drex.route_choice(answer, nace_drex.ROLE_ROUTES, threshold=0.5)
        self.assertTrue(accepted["accepted"])
        self.assertEqual(accepted["route"], "risk_review")

    def test_rate_limit_retry_honors_retry_after_ms(self):
        waits, calls = [], []

        def fake(request, timeout=None):
            calls.append(request.full_url)
            if len(calls) == 1:
                error = HTTPError(request.full_url, 429, "rate limit", {"retry-after-ms": "250"},
                                  io.BytesIO(b'{"error":{"type":"rate_limit_error"},'
                                             b'"request_id":"req_' + b"0" * 32 + b'"}'))
                raise error
            return _Response(_body({"is_urgent": _noul(0.6)}))

        with mock.patch.dict(os.environ, {"NACE_API_KEY": KEY}), \
                mock.patch.object(nace_drex, "urlopen", fake), \
                mock.patch.object(nace_drex, "sleep", waits.append):
            result = nace_drex.decide(CASE, {"is_urgent": nace_drex.noul("Dringend?")})

        self.assertEqual(len(calls), 2)
        self.assertEqual(waits, [0.25])
        self.assertEqual(result["answers"]["is_urgent"]["noul"], 0.6)

    def test_auth_error_is_reported_without_the_key(self):
        def fake(request, timeout=None):
            raise HTTPError(request.full_url, 401, "unauthorized", {},
                            io.BytesIO(b'{"error":{"type":"authentication_error",'
                                       b'"message":"Invalid API key."},"request_id":"req_' + b"0" * 32 + b'"}'))

        with mock.patch.dict(os.environ, {"NACE_API_KEY": KEY}), \
                mock.patch.object(nace_drex, "urlopen", fake), \
                self.assertRaises(nace_drex.DrexError) as caught:
            nace_drex.decide(CASE, {"is_urgent": nace_drex.noul("Dringend?")})

        message = str(caught.exception)
        self.assertIn("authentication_error", message)
        self.assertIn("HTTP 401", message)
        self.assertNotIn(KEY, message)

    def test_answer_outside_the_question_is_rejected(self):
        answers = {"team": _choice("support", {"payments": 0.9, "engineering": 0.1})}
        with mock.patch.dict(os.environ, {"NACE_API_KEY": KEY}), \
                mock.patch.object(nace_drex, "urlopen",
                                  lambda request, timeout=None: _Response(_body(answers))), \
                self.assertRaises(nace_drex.DrexError):
            nace_drex.decide(CASE, {"team": nace_drex.choice(
                "Welches Team?", {"payments": "Zahlungen", "engineering": "Fehler"})})

    def test_missing_or_invalid_input_is_refused_before_the_call(self):
        with mock.patch.dict(os.environ, {"NACE_API_KEY": ""}):
            self.assertIsNotNone(nace_drex.unavailable_reason())
            with self.assertRaises(nace_drex.DrexError):
                nace_drex.decide(CASE, {"is_urgent": nace_drex.noul("Dringend?")})
        with mock.patch.dict(os.environ, {"NACE_API_KEY": KEY}):
            with self.assertRaises(nace_drex.DrexError):
                nace_drex.decide(CASE, {"is_urgent": nace_drex.noul("Dringend?")}, model="latest")
            with self.assertRaises(nace_drex.DrexError):
                nace_drex.decide(CASE, {})
            with self.assertRaises(nace_drex.DrexError):
                nace_drex.review_case({})


if __name__ == "__main__":
    unittest.main()