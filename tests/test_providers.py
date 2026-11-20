import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError

from providers import (ProviderConfig, ProviderError, automatic_inference_policy, chat_completion,
                       verified_free_inference)


class Handler(BaseHTTPRequestHandler):
    response = {"choices": [{"message": {"content": "Abwarten"}}]}
    status = 200
    last_request = None

    def do_POST(self):
        size = int(self.headers["Content-Length"])
        type(self).last_request = (self.path, dict(self.headers), json.loads(self.rfile.read(size)))
        self.send_response(type(self).status)
        if type(self).status == 429:
            self.send_header("Retry-After", "49")
        self.end_headers()
        self.wfile.write(json.dumps(type(self).response).encode())

    def log_message(self, *args):
        pass


class ProviderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        Handler.response = {"choices": [{"message": {"content": "Abwarten"}}]}
        Handler.status = 200
        self.base = f"http://127.0.0.1:{self.server.server_port}/v1"

    def test_chat_returns_text_and_sends_configured_request(self):
        config = ProviderConfig.custom(self.base, "test-model", api_key_env="TEST_LLM_KEY")
        with patch.dict(os.environ, {"TEST_LLM_KEY": "secret"}):
            result = chat_completion(config, [{"role": "user", "content": "Hallo"}])
        self.assertEqual(result, "Abwarten")
        path, headers, body = Handler.last_request
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(headers["Authorization"], "Bearer secret")
        self.assertEqual(body["model"], "test-model")
        self.assertEqual(body["messages"][0]["content"], "Hallo")

    def test_missing_key_fails_closed(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ProviderError):
                chat_completion(ProviderConfig.custom(self.base, "m", "MISSING_KEY"), [{"role": "user", "content": "hi"}])

    def test_malformed_response_is_error(self):
        Handler.response = {"unexpected": True}
        with self.assertRaises(ProviderError):
            chat_completion(ProviderConfig.custom(self.base, "m"), [{"role": "user", "content": "hi"}])

    def test_http_failure_is_error_without_response_body(self):
        Handler.status = 401
        Handler.response = {"error": "secret"}
        with self.assertRaises(ProviderError) as caught:
            chat_completion(ProviderConfig.custom(self.base, "m"), [{"role": "user", "content": "hi"}])
        self.assertNotIn("secret", str(caught.exception))

    def test_chat_does_not_return_an_echoed_api_key(self):
        key = "local-test-token"
        Handler.response = {"choices": [{"message": {"content": f"The key is {key}"}}]}
        config = ProviderConfig(self.base, "m", api_key=key)
        with self.assertRaises(ProviderError) as caught:
            chat_completion(config, [{"role": "user", "content": "hi"}])
        self.assertNotIn(key, str(caught.exception))

    def test_defaults(self):
        self.assertEqual(ProviderConfig.ollama("m").base_url, "http://localhost:11434/v1")
        self.assertEqual(ProviderConfig.nvidia("m").base_url, "https://integrate.api.nvidia.com/v1")

    def test_rate_limit_preserves_only_status_and_bounded_retry(self):
        Handler.status = 429
        Handler.response = {"error": "private provider response"}
        with self.assertRaises(ProviderError) as caught:
            chat_completion(ProviderConfig.custom(self.base, "m"), [{"role": "user", "content": "hi"}])
        self.assertEqual((caught.exception.http_status, caught.exception.retry_after), (429, 49))
        self.assertNotIn("private provider", str(caught.exception))

    def test_groq_unavailable_model_reports_actionable_error_without_remote_body(self):
        endpoint = "https://api.groq.com/openai/v1"
        error = HTTPError(endpoint, 404, "not found", {}, BytesIO(b"private error"))
        with patch("providers.build_opener") as opener:
            opener.return_value.open.side_effect = error
            with self.assertRaises(ProviderError) as caught:
                chat_completion(ProviderConfig(endpoint, "m"), [{"role": "user", "content": "hi"}])
        self.assertEqual(caught.exception.http_status, 404)
        self.assertIn("Modellliste", str(caught.exception))
        self.assertNotIn("private error", str(caught.exception))

    def test_bounded_completion_uses_host_specific_thinking_controls(self):
        messages = [{"role": "user", "content": "Return one JSON object."}]
        bolt = ProviderConfig.nvidia("nvidia/nemotron-3.5-bolt-e4b")
        ultra = ProviderConfig.nvidia("nvidia/nemotron-3-ultra-550b-a55b")
        groq = ProviderConfig("https://api.groq.com/openai/v1", "openai/gpt-oss-20b")
        defaults = ProviderConfig.custom(self.base, "qwen3.5:2b")
        expected_options = (
            (bolt, {"chat_template_kwargs": {"enable_thinking": False}, "max_tokens": 64}),
            (ultra, {"chat_template_kwargs": {"enable_thinking": False}, "max_tokens": 64}),
            (groq, {"reasoning_effort": "low", "max_completion_tokens": 64}),
            (ProviderConfig.ollama("qwen3.5:2b"), {"reasoning_effort": "none", "max_tokens": 64}),
            (defaults, {"max_tokens": 64}),
        )
        response = {"choices": [{"message": {"content": "{}"}}]}
        with (patch("providers._request_json", return_value=response) as send,
              patch.dict(os.environ, {"NVIDIA_API_KEY": "test-token"})):
            for provider, expected in expected_options:
                chat_completion(provider, messages, max_tokens=64)
                payload = json.loads(send.call_args.kwargs["payload"])
                self.assertEqual({field: payload[field] for field in expected}, expected)
            chat_completion(ultra, messages, max_tokens=384)
            self.assertEqual(json.loads(send.call_args.kwargs["payload"])["chat_template_kwargs"], {"enable_thinking": False})
            chat_completion(bolt, messages, max_tokens=1024)
            self.assertEqual(json.loads(send.call_args.kwargs["payload"])["chat_template_kwargs"],
                             {"enable_thinking": False})

    def test_verified_free_inference_requires_an_official_free_router_or_known_runtime(self):
        self.assertTrue(verified_free_inference(ProviderConfig.ollama("qwen3.5:2b")))
        self.assertFalse(verified_free_inference(ProviderConfig.ollama("qwen3:cloud")))
        self.assertFalse(verified_free_inference(
            ProviderConfig("http://localhost:3001/v1", "auto", preset="freellmapi")))
        self.assertTrue(verified_free_inference(
            ProviderConfig("https://ai-gateway.kilo.ai/api/v1", "kilo-auto/free")))
        self.assertFalse(verified_free_inference(
            ProviderConfig("https://openrouter.ai/api/v1", "vendor/unverified:free")))
        self.assertFalse(verified_free_inference(
            ProviderConfig("https://other.example/v1", "openrouter/free")))
        self.assertTrue(verified_free_inference(
            ProviderConfig.nvidia("nvidia/nemotron-3.5-lightning-30b-a3b")))

    def test_automatic_policy_distinguishes_local_inference_from_gateways(self):
        self.assertEqual(automatic_inference_policy(ProviderConfig.ollama("qwen3.5:2b")), "local")
        self.assertEqual(automatic_inference_policy(ProviderConfig.ollama("qwen3:cloud")), "unknown")
        self.assertEqual(automatic_inference_policy(ProviderConfig("http://localhost:18790/v1", "openclaw/fast")), "local")
        self.assertEqual(automatic_inference_policy(ProviderConfig("http://127.0.0.1:18789/v1", "qwen3:4b")), "local")
        self.assertEqual(automatic_inference_policy(ProviderConfig("http://localhost:3001/v1", "auto")), "local")
        self.assertEqual(automatic_inference_policy(ProviderConfig("http://127.0.0.1:31415/v1", "auto")), "local")
        self.assertEqual(automatic_inference_policy(ProviderConfig("http://localhost:20128/v1", "auto")), "local")
        self.assertEqual(automatic_inference_policy(ProviderConfig("http://127.0.0.1:9000/v1", "m", preset="openclaw")), "local")
        self.assertEqual(automatic_inference_policy(ProviderConfig("http://127.0.0.1:9000/v1", "m", preset="freellmapi")), "local")
        self.assertEqual(automatic_inference_policy(ProviderConfig("http://127.0.0.1:9000/v1", "m", preset="omniroute")), "local")
        self.assertEqual(automatic_inference_policy(ProviderConfig("https://remote.example/v1", "m", preset="freellmapi")), "unknown")
        self.assertEqual(automatic_inference_policy(ProviderConfig("http://localhost:9999/v1", "m")), "unknown")
        self.assertEqual(automatic_inference_policy(ProviderConfig("https://openrouter.ai/api/v1", "openrouter/free")), "free_model")
        self.assertEqual(automatic_inference_policy(ProviderConfig("https://ai-gateway.kilo.ai/api/v1", "z-ai/glm-5:free")), "free_model")
        self.assertEqual(automatic_inference_policy(ProviderConfig("https://api.groq.com/openai/v1", "openai/gpt-oss-20b")), "unknown")
        self.assertEqual(automatic_inference_policy(ProviderConfig.nvidia("nvidia/nemotron-3.5-bolt-e4b")), "free_tier")
        self.assertEqual(automatic_inference_policy(
            ProviderConfig.nvidia("nvidia/nemotron-3.5-lightning-30b-a3b")), "free_tier")
        self.assertEqual(automatic_inference_policy(
            ProviderConfig.nvidia("nvidia/nvclip")), "unknown")


if __name__ == "__main__":
    unittest.main()
