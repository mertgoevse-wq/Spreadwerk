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

    def test_free_preparation_keeps_roles_and_adds_ephemeral_canonical_routers(self):
        paid = self.registry.save({"preset": "openrouter", "model": "vendor/paid",
                                   "api_key": "test-key-with-secret-material", "role": "trainer"})
        self.registry.save({"preset": "kilo", "model": "vendor/unchecked:free", "role": "none"})
        local = self.registry.save({"preset": "ollama", "model": "local-chat", "role": "none"})
        self.registry.save({"preset": "omniroute", "model": "auto", "role": "none"})

        with patch("provider_registry.fetch_models") as fetch:
            status = self.registry.prepare(free_only=True)
        fetch.assert_not_called()
        profiles = self.registry.snapshot()
        self.assertEqual(profiles["roles"]["trainer"], paid["id"])
        self.assertEqual(profiles["roles"]["analyst"], local["id"])
        self.assertEqual(profiles["roles"]["fast_decision"], local["id"])
        self.assertEqual({row["model"] for row in status["free_routes"]},
                         {"local-chat", "openrouter/free", "kilo-auto/free"})
        self.assertEqual([p["model"] for p in profiles["profiles"]],
                         ["vendor/paid", "vendor/unchecked:free", "local-chat", "auto"])
        self.assertNotIn("test-key-with-secret-material", json.dumps(status))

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
        catalog = [{"id": "openai/gpt-oss-20b"}, {"id": "llama-3.1-8b-instant"},
                   {"id": "whisper-large-v3"}, {"id": "canopylabs/orpheus-v1-english"},
                   {"id": "openai/gpt-oss-safeguard-20b"}, {"id": "chat-offline", "active": False}]
        with patch("provider_registry.fetch_models", return_value=catalog):
            models = self.registry.discover({"preset": "groq", "api_key": "test-token"})["models"]
        self.assertEqual({m["id"] for m in models}, {"openai/gpt-oss-20b", "llama-3.1-8b-instant"})
        self.assertEqual({m["id"] for m in models if m.get("recommended")}, {"openai/gpt-oss-20b"})
        self.assertFalse(any(m.get("free") for m in models))

    def test_strict_roles_never_fall_through_to_active_profile_or_analyst(self):
        local = self.registry.save({"preset": "ollama", "model": "qwen3:0.6b", "activate": True, "role": "analyst"})
        self.assertIsNotNone(self.registry.role_config("fast_decision")[1])
        self.assertEqual(self.registry.role_config("fast_decision", assigned_only=True), ("off", None))
        self.assertEqual(self.registry.trainer_configs(assigned_only=True), [])
        self.registry.set_role("trainer", local["id"])
        self.assertEqual(len(self.registry.trainer_configs(assigned_only=True)), 1)
        self.assertIsNotNone(self.registry.role_config("analyst", assigned_only=True)[1])

    def test_editing_a_ready_profile_preserves_an_explicitly_cleared_role(self):
        profile = self.registry.save({"preset": "ollama", "model": "qwen3.5:2b"})
        self.assertEqual(profile["roles"], ["fast_decision"])
        self.registry.set_role("fast_decision", None)
        updated = self.registry.save({"id": profile["id"], "label": "Lokaler Anbieter"})
        self.assertEqual(updated["roles"], [])
        self.assertIsNone(self.registry.snapshot()["roles"]["fast_decision"])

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

    def test_freellmapi_and_openrouter_presets_and_free_tagging(self):
        presets = {preset["id"]: preset for preset in self.registry.snapshot()["presets"]}
        self.assertIn("freellmapi", presets)
        self.assertEqual(presets["freellmapi"]["base_url"], "http://127.0.0.1:31415/v1")
        self.assertFalse(presets["freellmapi"]["key_required"])
        self.assertEqual(presets["freellmapi"]["suggested"], "auto")

        # FreeLLMAPI allows custom editable local/remote endpoint
        free_saved = self.registry.save({
            "preset": "freellmapi",
            "base_url": self.base,
            "model": "auto",
            "api_key": "freellmapi-demo-key",
        })
        self.assertEqual(free_saved["base_url"], self.base)
        self.assertTrue(free_saved["key_set"])

        # OpenRouter enforces fixed endpoint and recommends openrouter/free + :free tagging
        self.assertIn("openrouter", presets)
        self.assertEqual(presets["openrouter"]["base_url"], "https://openrouter.ai/api/v1")
        self.assertTrue(presets["openrouter"]["key_required"])
        self.assertEqual(presets["openrouter"]["suggested"], "openrouter/free")
        with self.assertRaises((ValueError, ProviderError)):
            self.registry.save({
                "preset": "openrouter",
                "base_url": self.base,
                "model": "openrouter/free",
                "api_key": "or-secret",
            })

        catalog = [
            {"id": "openrouter/free", "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "meta-llama/llama-3.3-70b-instruct:free", "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "qwen/qwen-2.5-7b:free"},
            {"id": "openai/gpt-4o", "pricing": {"prompt": "0.005", "completion": "0.015"}},
            {"id": "anthropic/claude-paid:free", "pricing": {"prompt": "0.001", "completion": "0.002"}},
        ]
        with patch("provider_registry.fetch_models", return_value=catalog):
            models = self.registry.discover({"preset": "openrouter", "api_key": "or-secret"})["models"]
        self.assertEqual(
            {m["id"] for m in models if m.get("free")},
            {"openrouter/free", "meta-llama/llama-3.3-70b-instruct:free", "qwen/qwen-2.5-7b:free"},
        )
        self.assertEqual({m["id"] for m in models if m.get("recommended")}, {"openrouter/free"})

    def test_key_only_save_without_model_persists_encrypted_without_activating(self):
        secret = "sk-or-v1-super-secret-key-987654"
        saved = self.registry.save({
            "preset": "openrouter",
            "api_key": secret,
            "activate": False,
        })
        self.assertEqual(saved["model"], "")
        self.assertTrue(saved["key_set"])
        self.assertEqual(saved["roles"], [])
        snap = self.registry.snapshot()
        self.assertIsNone(snap["active"])
        self.assertEqual(snap["roles"], {"fast_decision": None, "trainer": None, "analyst": None})
        self.assertNotIn(secret, json.dumps(snap))
        for file in self.path.iterdir():
            raw = file.read_bytes()
            self.assertNotIn(secret.encode(), raw)
        if os.name == "nt":
            stored = json.loads((self.path / "provider_profiles.json").read_text(encoding="utf-8"))
            self.assertIn("protected_key", stored["profiles"][0])

        reloaded = ProviderRegistry(self.path)
        reloaded_snap = reloaded.snapshot()
        self.assertEqual(reloaded_snap["profiles"][0]["model"], "")
        self.assertIs(reloaded_snap["profiles"][0]["key_set"], os.name == "nt")
        if os.name == "nt":
            with patch("provider_registry.fetch_models", return_value=[{"id": "openrouter/free"}]) as mock_fetch:
                res = reloaded.discover({"id": saved["id"]})
            mock_fetch.assert_called_once_with("https://openrouter.ai/api/v1", secret)
            self.assertEqual(res["models"], [{"id": "openrouter/free", "free": True, "recommended": True}])

    def test_roles_assignment_trainer_configs_cleanup_and_secret_guard(self):
        or_secret = "sk-or-trainer-secret-abc"
        free_secret = "freellmapi-analyst-secret-xyz"

        # Unready profile (no model yet) cannot be assigned to a role
        unready = self.registry.save({"preset": "openrouter", "api_key": or_secret, "activate": False, "role": "trainer"})
        self.assertEqual(unready["roles"], [])
        with self.assertRaises(ValueError):
            self.registry.set_role("trainer", unready["id"])

        # Complete profile setup and save local fast_decision + cloud trainer + analyst
        fast = self.registry.save({"preset": "ollama", "model": "qwen3:4b-instruct-2507-q4_K_M", "activate": True})
        trainer = self.registry.save({"id": unready["id"], "model": "openrouter/free"})
        analyst = self.registry.save({
            "preset": "freellmapi",
            "base_url": self.base,
            "model": "auto",
            "api_key": free_secret,
            "role": "analyst",
        })

        snap = self.registry.snapshot()
        self.assertEqual(snap["roles"]["fast_decision"], fast["id"])
        self.assertEqual(snap["roles"]["trainer"], trainer["id"])
        self.assertEqual(snap["roles"]["analyst"], analyst["id"])

        # Role config & trainer_configs order: trainer first, then analyst
        fast_label, fast_cfg = self.registry.role_config("fast_decision")
        self.assertEqual(fast_label, "Ollama")
        self.assertEqual(fast_cfg.model, "qwen3:4b-instruct-2507-q4_K_M")

        t_configs = self.registry.trainer_configs()
        self.assertEqual([lbl for lbl, _ in t_configs], ["OpenRouter", "FreeLLMAPI", "Ollama"])
        self.assertEqual(t_configs[0][1].api_key, or_secret)
        self.assertEqual(t_configs[1][1].api_key, free_secret)

        # Even when trainer is assigned, additional ready cloud gateways and fast_decision are appended up to 6
        extra_nv = self.registry.save({
            "preset": "nvidia",
            "model": "nvidia/nemotron-3.5-bolt-e4b",
            "api_key": "nvapi-extra-fallback-key",
            "activate": False,
            "role": "none",
        })
        all_t_configs = self.registry.trainer_configs()
        self.assertEqual([lbl for lbl, _ in all_t_configs], ["OpenRouter", "FreeLLMAPI", "NVIDIA NIM", "Ollama"])
        self.registry.remove(extra_nv["id"])

        # Unassigning explicit trainer falls back to analyst + cloud gateway profiles + fast_decision
        self.registry.set_role("trainer", None)
        fallback_configs = self.registry.trainer_configs()
        self.assertEqual([lbl for lbl, _ in fallback_configs], ["FreeLLMAPI", "OpenRouter", "Ollama"])

        # Re-assign trainer, check invalid role rejection and persistence
        self.registry.set_role("trainer", trainer["id"])
        with self.assertRaises(ValueError):
            self.registry.set_role("unknown_role", fast["id"])

        reloaded = ProviderRegistry(self.path)
        self.assertEqual(
            reloaded.snapshot()["roles"],
            {"fast_decision": fast["id"], "trainer": trainer["id"], "analyst": analyst["id"]},
        )

        # Secret non-leakage in snapshot and error guards
        dumped = json.dumps(reloaded.snapshot())
        self.assertNotIn(or_secret, dumped)
        self.assertNotIn(free_secret, dumped)
        with self.assertRaises(ValueError):
            self.registry.save({"preset": "custom", "base_url": self.base, "model": or_secret, "api_key": or_secret})

        # Remove cleans up roles, active pointer, and secret
        self.registry.remove(trainer["id"])
        self.registry.remove(fast["id"])
        after = self.registry.snapshot()
        self.assertIsNone(after["active"])
        self.assertEqual(after["roles"], {"fast_decision": None, "trainer": None, "analyst": analyst["id"]})
        self.assertEqual(len(after["profiles"]), 1)
        self.assertNotIn(or_secret, (self.path / "provider_profiles.json").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
