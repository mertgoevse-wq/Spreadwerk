import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from providers import ProviderConfig, ProviderError, chat_completion


class Handler(BaseHTTPRequestHandler):
    response = {"choices": [{"message": {"content": "Abwarten"}}]}
    status = 200
    last_request = None

    def do_POST(self):
        size = int(self.headers["Content-Length"])
        type(self).last_request = (self.path, dict(self.headers), json.loads(self.rfile.read(size)))
        self.send_response(type(self).status)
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


if __name__ == "__main__":
    unittest.main()
