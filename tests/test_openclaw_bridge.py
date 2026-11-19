import subprocess
import unittest
from unittest.mock import patch

import openclaw_bridge


class RoleProfileTests(unittest.TestCase):
    def test_defaults_use_main_agent_without_model_override(self):
        profiles = openclaw_bridge.role_profiles({})
        self.assertEqual(set(profiles), {"openclaw/fast", "openclaw/trainer", "openclaw/analyst"})
        for role, profile in profiles.items():
            self.assertEqual(profile["role"], role.split("/", 1)[1])
            self.assertEqual(profile["agent"], "main")
            self.assertEqual(profile["model"], "")

    def test_configured_agents_and_models_are_used(self):
        profiles = openclaw_bridge.role_profiles({"openclaw": {
            "trainer_agent": "spreadwerk-trainer",
            "trainer_model": "nvidia/nemotron-3.5-lightning-30b-a3b",
        }})
        self.assertEqual(profiles["openclaw/trainer"]["agent"], "spreadwerk-trainer")
        self.assertEqual(profiles["openclaw/trainer"]["model"], "nvidia/nemotron-3.5-lightning-30b-a3b")
        self.assertEqual(profiles["openclaw/fast"]["agent"], "main")

    def test_invalid_overrides_fall_back_to_defaults(self):
        profiles = openclaw_bridge.role_profiles({"openclaw": {
            "analyst_agent": "bad agent; rm -rf",
            "analyst_model": "model with spaces",
        }})
        self.assertEqual(profiles["openclaw/analyst"]["agent"], "main")
        self.assertEqual(profiles["openclaw/analyst"]["model"], "")

    def test_missing_section_is_tolerated(self):
        self.assertEqual(len(openclaw_bridge.role_profiles(None)), 3)
        self.assertEqual(len(openclaw_bridge.role_profiles({"openclaw": "off"})), 3)


class PromptTests(unittest.TestCase):
    def test_system_prompt_precedes_the_user_turn(self):
        prompt = openclaw_bridge.build_prompt([
            {"role": "user", "content": "Status?"},
            {"role": "system", "content": "Antworte knapp."},
        ])
        self.assertEqual(prompt, "Antworte knapp.\n\nStatus?")

    def test_empty_messages_are_rejected(self):
        with self.assertRaises(openclaw_bridge.BridgeError):
            openclaw_bridge.build_prompt([{"role": "user", "content": "   "}])

    def test_oversized_prompt_is_rejected(self):
        with self.assertRaises(openclaw_bridge.BridgeError):
            openclaw_bridge.build_prompt([
                {"role": "user", "content": "x" * (openclaw_bridge.MAX_PROMPT + 1)},
            ])


class RunRoleTests(unittest.TestCase):
    def test_run_role_parses_json_with_surrounding_warning_lines(self):
        noisy_stdout = (
            "[warn] plugin initialization notice\n"
            "WARNING: deprecated flag\n"
            '{"ok": true, "outputs": [{"text": "  KEEP_PAPER {ok}  "}]}\n'
            "[warn] shutdown complete\n"
        )
        completed = subprocess.CompletedProcess(["openclaw"], 0, stdout=noisy_stdout, stderr="")
        with (
            patch("openclaw_bridge.openclaw_executable", return_value="openclaw"),
            patch("openclaw_bridge.subprocess.run", return_value=completed),
        ):
            text = openclaw_bridge.run_role({"agent": "main", "model": ""}, "Status?")
        self.assertEqual(text, "KEEP_PAPER {ok}")

    def test_run_role_rejects_invalid_or_empty_outputs_even_with_warnings(self):
        bad_outputs = [
            "plain warning without json",
            'warning\n{"ok": false, "outputs": [{"text": "nope"}]}\ntrailer',
            'warning\n{"ok": true, "outputs": [{"text": "   "}]}\ntrailer',
            'warning\n{"ok": true, "outputs": []}\ntrailer',
        ]
        for stdout in bad_outputs:
            completed = subprocess.CompletedProcess(["openclaw"], 0, stdout=stdout, stderr="")
            with (
                patch("openclaw_bridge.openclaw_executable", return_value="openclaw"),
                patch("openclaw_bridge.subprocess.run", return_value=completed),
                self.assertRaises(openclaw_bridge.BridgeError),
            ):
                openclaw_bridge.run_role({"agent": "main", "model": ""}, "Status?")


if __name__ == "__main__":
    unittest.main()
