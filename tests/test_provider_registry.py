import ctypes
import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from provider_registry import ProviderRegistry
from providers import ProviderError


class ModelCatalog(BaseHTTPRequestHandler):
    requests = []

    def do_GET(self):
        type(self).requests.append((self.path, self.headers.get("Authorization")))
        if self.path == "/redirect/models":
            self.send_response(302)
            self.send_header("Location", "/v1/models")
            self.end_headers()
            return
        self.send_response(200)
        self.end_headers()
        response = {"object": "list", "data": [{"id": "tiny-chat"}, {"id": "tiny-chat"}]}
        self.wfile.write(json.dumps(response).encode())

    def log_message(self, *args):
        pass


class RegistryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), ModelCatalog)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.registry = ProviderRegistry(self.path)
        self.base = f"http://127.0.0.1:{self.server.server_port}/v1"
        ModelCatalog.requests.clear()

    def test_profiles_persist_api_key_protected_and_active_profile_survives_restart(self):
        key = "test-key-with-secret-material"
        profile = self.registry.save({"preset": "custom", "base_url": self.base,
                                      "model": "tiny-chat", "api_key": key, "activate": True})
        self.registry.save({"preset": "ollama", "model": "local-chat"})
        self.assertNotIn(key, json.dumps(self.registry.snapshot()))
        self.assertNotIn(key, repr(self.registry.active_config()))
        self.assertTrue(profile["key_set"])
        for file in self.path.iterdir():
            self.assertNotIn(key.encode(), file.read_bytes())
        reloaded = ProviderRegistry(self.path)
        self.assertEqual(reloaded.snapshot()["active"], profile["id"])
        self.assertEqual(len(reloaded.snapshot()["profiles"]), 2)
        self.assertIs(reloaded.snapshot()["profiles"][0]["key_set"], os.name == "nt")
        if os.name == "nt":
            reloaded.discover({"id": profile["id"]})
            self.assertEqual(ModelCatalog.requests, [("/v1/models", f"Bearer {key}")])

    def test_try_models_with_saved_key_and_clear_it(self):
        profile = self.registry.save({"preset": "custom", "base_url": self.base,
                                      "api_key": "test-token"})
        self.registry.save({"id": profile["id"], "api_key": "", "label": "Test"})
        result = self.registry.discover({"id": profile["id"]})
        self.assertEqual(result["models"], [{"id": "tiny-chat"}])
        cleared = self.registry.save({"id": profile["id"], "clear_key": True})
        self.assertFalse(cleared["key_set"])
        self.registry.discover({"id": profile["id"]})
        self.assertEqual(ModelCatalog.requests, [("/v1/models", "Bearer test-token"), ("/v1/models", None)])

    def test_replaced_endpoint_does_not_receive_retained_key(self):
        profile = self.registry.save({"preset": "custom", "base_url": self.base,
                                      "api_key": "test-token"})
        changed = {"id": profile["id"], "base_url": self.base.removesuffix("/v1") + "/other"}
        with self.assertRaises((ProviderError, ValueError)):
            self.registry.discover(changed)
        with self.assertRaises((ProviderError, ValueError)):
            self.registry.save(changed)
        self.assertEqual(ModelCatalog.requests, [])
        self.registry.discover({**changed, "clear_key": True})
        self.assertEqual(ModelCatalog.requests, [("/other/models", None)])

    def test_redirect_does_not_access_target(self):
        redirect = self.base.removesuffix("/v1") + "/redirect"
        with self.assertRaises(ProviderError):
            self.registry.discover({"preset": "custom", "base_url": redirect, "api_key": "test-key"})
        self.assertEqual(ModelCatalog.requests, [("/redirect/models", "Bearer test-key")])

    def test_unsafe_endpoints_are_rejected(self):
        for url in ("http://example.com/v1", "https://name:secret@example.com/v1",
                    "https://example.com/v1?api_key=secret", "http://localhost:99999/v1"):
            with self.subTest(url=url), self.assertRaises((ValueError, ProviderError)):
                self.registry.save({"preset": "custom", "base_url": url, "model": "tiny-chat"})
        with self.assertRaises((ValueError, ProviderError)):
            self.registry.save({"preset": "bluesminds", "base_url": self.base, "model": "nemotron"})

    def test_nemotron_filter_applies_to_discovery_and_manual_models(self):
        catalog = [{"id": "vendor/NeMoTrOn-Nano"}, {"id": "gpt-4o"}]
        with patch("provider_registry.fetch_models", return_value=catalog):
            models = self.registry.discover({"preset": "bluesminds", "api_key": "test-token"})
        self.assertEqual(models["models"], [{"id": "vendor/NeMoTrOn-Nano"}])
        with self.assertRaises((ValueError, ProviderError)):
            self.registry.save({"preset": "bluesminds", "model": "gpt-4o"})

    def test_only_verified_kilo_free_models_get_free_label(self):
        catalog = [
            {"id": "community/model:free", "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "kilo-auto/free", "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "community/model-zero", "pricing": {"prompt": "0.0", "completion": 0}},
            {"id": "community/model-paid", "pricing": {"prompt": "0", "completion": "0.003"}},
            {"id": "community/model-unpriced"},
        ]
        with patch("provider_registry.fetch_models", return_value=catalog):
            models = self.registry.discover({"preset": "kilo"})["models"]
        self.assertEqual({m["id"] for m in models if m.get("free")},
                         {"community/model:free", "kilo-auto/free", "community/model-zero"})

    def test_groq_only_recommends_fast_model_when_returned_by_catalog(self):
        catalog = [{"id": "openai/gpt-oss-20b"}, {"id": "llama-3.1-8b-instant"}]
        with patch("provider_registry.fetch_models", return_value=catalog):
            models = self.registry.discover({"preset": "groq", "api_key": "test-token"})["models"]
        self.assertEqual({m["id"] for m in models if m.get("recommended")}, {"openai/gpt-oss-20b"})
        self.assertFalse(any(m.get("free") for m in models))

    def test_remove_active_profile(self):
        profile = self.registry.save({"preset": "ollama", "model": "tiny-chat", "activate": True})
        self.registry.remove(profile["id"])
        self.assertIsNone(ProviderRegistry(self.path).snapshot()["active"])
        self.assertIsNone(self.registry.active_config()[1])

    @unittest.skipUnless(os.name == "nt", "Windows sharing behavior")
    def test_temporary_windows_access_denied_does_not_lose_the_profile_update(self):
        profile = self.registry.save({"preset": "ollama", "model": "tiny-chat", "activate": True})
        original = Path.replace
        blocked = False

        def replace_after_transient_denial(path, target):
            nonlocal blocked
            if not blocked:
                blocked = True
                raise ctypes.WinError(5)
            return original(path, target)

        with patch.object(Path, "replace", replace_after_transient_denial):
            self.registry.save({"id": profile["id"], "label": "Aktualisiert"})
        self.assertEqual(ProviderRegistry(self.path).active_config()[0], "Aktualisiert")

    def test_openclaw_and_ollama_presets_suggest_local_qwen_model(self):
        snapshot = self.registry.snapshot()
        presets = {preset["id"]: preset for preset in snapshot["presets"]}
        self.assertIn("openclaw", presets)
        self.assertEqual(presets["openclaw"]["base_url"], "http://localhost:18789/v1")
        self.assertEqual(presets["openclaw"]["suggested"], "qwen3:4b-instruct-2507-q4_K_M")
        self.assertEqual(presets["ollama"]["suggested"], "qwen3:4b-instruct-2507-q4_K_M")
        self.assertIn("i5-1240U", presets["ollama"]["hint"])

        saved = self.registry.save({
            "preset": "openclaw",
            "base_url": self.base,
            "model": "tiny-chat",
            "activate": True,
        })
        self.assertEqual(saved["preset"], "openclaw")
        discovered = self.registry.discover({"id": saved["id"]})
        self.assertEqual(discovered["models"], [{"id": "tiny-chat"}])
        self.assertEqual(self.registry.active_config()[1].base_url, self.base)


if __name__ == "__main__":
    unittest.main()
