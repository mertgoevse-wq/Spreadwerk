"""Saved OpenAI-compatible provider profiles and live model catalogs."""
import base64
import ctypes
import json
import os
import tempfile
import threading
from contextlib import suppress
from ctypes import wintypes
from dataclasses import asdict, dataclass, replace
from decimal import Decimal, InvalidOperation
from pathlib import Path
from time import sleep
from urllib.parse import urlsplit
from uuid import uuid4

from providers import (ProviderConfig, ProviderError, automatic_inference_policy,
                       contains_api_key, fetch_models, validate_base_url,
                       verified_free_inference, NVIDIA_FREE_MODELS)
import respan_bridge


@dataclass(frozen=True)
class Preset:
    id: str
    label: str
    base_url: str
    key_required: bool = False
    hint: str = ""
    suggested: str = ""
    protocol: str = "openai"


PRESETS = {preset.id: preset for preset in (
    Preset("freellmapi", "FreeLLMAPI", "http://localhost:3001/v1", False,
           "Lokaler oder eigener FreeLLMAPI-Endpunkt (Standard http://localhost:3001/v1, editierbar). Schlüssel startet meist mit freellmapi-.",
           "auto"),
    Preset("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", True,
           "OpenRouter-Gateway mit Gratis- (:free) und Cloud-Modellen.",
           "openrouter/free"),
    Preset("nvidia", "NVIDIA NIM", "https://integrate.api.nvidia.com/v1", True,
           "Kostenlose Entwickler-Endpunkte für Nemotron und weitere Modelle; ein Schlüssel von build.nvidia.com genügt.",
           "nvidia/nemotron-3.5-lightning-30b-a3b"),
    Preset("bluesminds", "BluesMinds", "https://api.bluesminds.com/v1", True,
           "Hier stehen ausschließlich Nemotron-Modelle zur Auswahl."),
    Preset("omniroute", "OmniRoute", "http://localhost:20128/v1",
           hint="Trage einen OmniRoute-Schlüssel ein, wenn dein Gateway eine Anmeldung verlangt."),
    Preset("groq", "Groq", "https://api.groq.com/openai/v1", True,
           "Der Free-Tarif hat begrenzte Kontokontingente. Bei einem bezahlten Tarif können Kosten anfallen.",
           "openai/gpt-oss-20b"),
    Preset("kilo", "Kilo AI Gateway", "https://ai-gateway.kilo.ai/api/v1",
           hint="Gratis-Modelle sind auch ohne Schlüssel verfügbar und haben Nutzungslimits.",
           suggested="kilo-auto/free"),
    Preset("ollama", "Ollama", "http://localhost:11434/v1",
           hint="Empfohlen für Intel Core i5-1240U (16 GB RAM, Iris Xe): qwen3:4b-instruct-2507-q4_K_M (~3,19 GB RAM, thinking off).",
           suggested="qwen3:4b-instruct-2507-q4_K_M"),
    Preset("openclaw", "OpenClaw Gateway (Lokal)", "http://localhost:18789/v1",
           hint="Lokales OpenClaw-Gateway oder Ollama-Backend für Agentensteuerung.",
           suggested="qwen3:4b-instruct-2507-q4_K_M"),
    Preset("respan", "Respan Gateway (lokal)", respan_bridge.base_url(),
           hint="In-Process-Gateway aus respan_bridge.py; nutzt gateway.toml oder die Provider-Schlüssel der Umgebung.",
           suggested=""),
    Preset("bionic", "Bionic", "http://localhost:1234/v1",
           hint="Aktiviere den Server unter Local Model API. Übernimm bei Bedarf die dort angezeigte /v1-Adresse."),
    Preset("lmstudio", "LM Studio", "http://localhost:1234/v1"),
    Preset("openai", "OpenAI", "https://api.openai.com/v1", True),
    Preset("gemini", "Gemini (OpenAI-API)", "https://generativelanguage.googleapis.com/v1beta/openai", True),
    Preset("anthropic", "Anthropic", "https://api.anthropic.com/v1", True, protocol="anthropic"),
    Preset("anthropic_custom", "Eigene Anthropic-API", "", protocol="anthropic"),
    Preset("custom", "Eigener Provider", "", hint="Verwende die Basisadresse einer OpenAI-kompatiblen API."),
)}

_FIXED_ENDPOINTS = {"openrouter", "nvidia", "bluesminds", "groq", "kilo", "openai", "gemini", "anthropic"}
VALID_ROLES = ("fast_decision", "trainer", "analyst")
_SAVE_ROLE_CHOICES = frozenset(VALID_ROLES) | {"both", "none", ""}
_FAST_PRESETS = frozenset({"ollama", "bionic", "lmstudio", "openclaw"})
_TRAINER_PRESETS = frozenset({
    "openrouter", "nvidia", "freellmapi", "omniroute", "groq", "kilo", "openai", "anthropic", "gemini",
    "respan",
})
_CLOUD_GATEWAY_PRESETS = _TRAINER_PRESETS | {"bluesminds", "custom", "anthropic_custom"}
_FREE_ROUTERS = {"openrouter": "openrouter/free", "kilo": "kilo-auto/free"}
_MAX_PROFILES = 64
_MAX_FILE_BYTES = 1_048_576


class _DataBlob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi(data: bytes, entropy: bytes, *, protect: bool) -> bytes:
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    operation = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    operation.argtypes = (ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.POINTER(_DataBlob),
                          ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob))
    operation.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = (ctypes.c_void_p,)
    kernel32.LocalFree.restype = ctypes.c_void_p

    data_buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    entropy_buffer = (ctypes.c_ubyte * len(entropy)).from_buffer_copy(entropy)
    source = _DataBlob(len(data), data_buffer)
    salt = _DataBlob(len(entropy), entropy_buffer)
    result = _DataBlob()
    # CRYPTPROTECT_UI_FORBIDDEN and the Windows user's standard protection scope.
    if not operation(ctypes.byref(source), None, ctypes.byref(salt), None, None, 1, ctypes.byref(result)):
        raise OSError(ctypes.get_last_error(), "DPAPI operation failed")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel32.LocalFree(result.data)


def _profile_entropy(profile: dict) -> bytes:
    return json.dumps([profile["id"], profile["preset"], profile["base_url"]]).encode("utf-8")


def _text(value, limit: int) -> str:
    if not isinstance(value, str) or len(value) > limit or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("Ein Feld enthält ungültige Zeichen oder ist zu lang.")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("Ein Feld enthält ungültige Zeichen.") from None
    return value.strip()


def _is_free_model(model_id: str, pricing) -> bool:
    explicitly_free = model_id.endswith(":free") or model_id in {"kilo-auto/free", "openrouter/free"}
    if not isinstance(pricing, dict):
        return explicitly_free
    try:
        prices = {
            name: Decimal(str(value))
            for name, value in pricing.items()
            if name != "discount" and value is not None
        }
    except InvalidOperation:
        return False
    return (explicitly_free or {"prompt", "completion"} <= prices.keys()) and all(
        price.is_finite() and price == 0 for price in prices.values()
    )


class ProviderRegistry:
    def __init__(self, data_dir):
        self._path = Path(data_dir) / "provider_profiles.json"
        self._lock = threading.RLock()
        self._profiles = {}
        self._keys = {}
        self._active = None
        self._roles = {role: None for role in VALID_ROLES}
        self._read_failed = False
        self._load()

    def _load(self):
        try:
            with self._path.open("rb") as handle:
                raw = handle.read(_MAX_FILE_BYTES + 1)
            if len(raw) > _MAX_FILE_BYTES:
                raise ValueError
            state = json.loads(raw)
            if state["version"] != 1 or not isinstance(state["profiles"], list) or len(state["profiles"]) > _MAX_PROFILES:
                raise ValueError
            profiles = {}
            keys = {}
            for saved in state["profiles"]:
                profile_id = _text(saved["id"], 32)
                if len(profile_id) != 32 or any(char not in "0123456789abcdef" for char in profile_id) or profile_id in profiles:
                    raise ValueError
                profile = self._profile(saved, existing=None, profile_id=profile_id)
                if "protected_key" in saved:
                    profile["protected_key"] = _text(saved["protected_key"], 8192)
                    if os.name == "nt":
                        try:
                            blob = base64.b64decode(profile["protected_key"], validate=True)
                            key = _dpapi(blob, _profile_entropy(profile), protect=False).decode("ascii")
                            keys[profile_id] = self._validated_key(key)
                        except (OSError, ValueError, UnicodeError):
                            pass
                profiles[profile_id] = profile
            active = state["active"]
            if active is not None and active not in profiles:
                raise ValueError
            raw_roles = state.get("roles")
            roles = {role: None for role in VALID_ROLES}
            if raw_roles is not None:
                if not isinstance(raw_roles, dict) or not set(raw_roles) <= set(VALID_ROLES):
                    raise ValueError
                for role in VALID_ROLES:
                    assigned = raw_roles.get(role)
                    if assigned is not None and assigned not in profiles:
                        raise ValueError
                    roles[role] = assigned
            self._profiles, self._keys, self._active, self._roles = profiles, keys, active, roles
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, ProviderError, RecursionError):
            self._read_failed = True

    def _write(self, profiles, active, roles):
        if self._read_failed:
            raise ProviderError("Die Datei mit den Provider-Profilen konnte nicht gelesen werden.")
        temp_path = None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self._path.parent,
                                             prefix=".provider_profiles-", delete=False) as handle:
                temp_path = Path(handle.name)
                json.dump(
                    {
                        "version": 1,
                        "active": active,
                        "roles": dict(roles),
                        "profiles": list(profiles.values()),
                    },
                    handle,
                    ensure_ascii=False,
                    indent=2,
                )
                handle.flush()
                os.fsync(handle.fileno())
            # On Windows, another process may briefly open the file without allowing replacement.
            for delay in (0.02, 0.04, 0.08, 0.16, None):
                try:
                    temp_path.replace(self._path)
                    break
                except PermissionError as exc:
                    if delay is None or getattr(exc, "winerror", None) not in (5, 32, 33):
                        raise
                    sleep(delay)
        except OSError:
            raise ProviderError("Die Provider-Profile konnten nicht gespeichert werden.") from None
        finally:
            if temp_path is not None:
                with suppress(OSError):
                    temp_path.unlink(missing_ok=True)

    def _public_profile(self, profile: dict) -> dict:
        info = {field: profile[field] for field in ("id", "label", "preset", "base_url", "model")}
        info["key_set"] = bool(self._keys.get(profile["id"]))
        info["roles"] = [role for role in VALID_ROLES if self._roles.get(role) == profile["id"]]
        return info

    def snapshot(self) -> dict:
        with self._lock:
            return {"presets": [asdict(preset) for preset in PRESETS.values()],
                    "profiles": [self._public_profile(profile) for profile in self._profiles.values()],
                    "active": self._active,
                    "roles": dict(self._roles)}

    def _existing(self, profile_id):
        if profile_id is None:
            return None
        if not isinstance(profile_id, str) or profile_id not in self._profiles:
            raise ValueError("Dieses Provider-Profil wurde nicht gefunden.")
        return self._profiles[profile_id]

    @staticmethod
    def _endpoint(data, existing):
        existing = existing or {}
        preset_id = _text(data.get("preset", existing.get("preset", "custom")), 32)
        if preset_id not in PRESETS:
            raise ValueError("Unbekannter Provider.")
        preset = PRESETS[preset_id]
        default = existing["base_url"] if existing.get("preset") == preset_id else preset.base_url
        base_url = validate_base_url(_text(data.get("base_url", default), 512) or preset.base_url)
        if preset_id in _FIXED_ENDPOINTS and base_url != preset.base_url:
            raise ValueError("Für eine abweichende API-Basisadresse wähle Eigener Provider.")
        return preset, base_url

    @classmethod
    def _profile(cls, data, *, existing, profile_id):
        preset, base_url = cls._endpoint(data, existing)
        previous = existing or {}
        label = _text(data.get("label", previous.get("label", "")), 80) or preset.label
        model = _text(data.get("model", previous.get("model", "")), 256)
        if preset.id == "bluesminds" and model and "nemotron" not in model.casefold():
            raise ValueError("BluesMinds ist auf Nemotron-Modelle beschränkt.")
        return {"id": profile_id, "preset": preset.id, "base_url": base_url, "label": label, "model": model}

    @staticmethod
    def _validated_key(value):
        key = _text(value, 4096)
        if any(not 33 <= ord(char) <= 126 for char in key):
            raise ValueError("Der API-Schlüssel enthält ungültige Zeichen.")
        return key

    def _candidate_key(self, data, existing, preset_id, base_url):
        clear = data.get("clear_key", False)
        supplied = self._validated_key(data.get("api_key", ""))
        if not isinstance(clear, bool) or (clear and supplied):
            raise ValueError("Gib einen neuen API-Schlüssel ein oder entferne den gespeicherten Schlüssel.")
        if clear or supplied or existing is None:
            return supplied or None, True
        retained = self._keys.get(existing["id"])
        if (retained or existing.get("protected_key")) and (preset_id, base_url) != (existing["preset"], existing["base_url"]):
            raise ValueError("Gib für den geänderten Provider einen neuen API-Schlüssel ein oder entferne den alten.")
        return retained, False

    @staticmethod
    def _require_ready(profile, key):
        if not profile["model"]:
            raise ValueError("Wähle ein Modell für dieses Provider-Profil.")
        if PRESETS[profile["preset"]].key_required and not key:
            raise ValueError("Für diesen Provider fehlt der API-Schlüssel.")

    @classmethod
    def _is_ready(cls, profile, key) -> bool:
        try:
            cls._require_ready(profile, key)
            return True
        except ValueError:
            return False

    @staticmethod
    def _validated_role_choice(data: dict) -> str:
        raw_role = data.get("role", "")
        if raw_role is None:
            return ""
        if not isinstance(raw_role, str):
            raise ValueError("Ungültige Anbieter-Rolle.")
        role_choice = raw_role.strip()
        if role_choice not in _SAVE_ROLE_CHOICES:
            raise ValueError("Ungültige Anbieter-Rolle.")
        return role_choice

    @staticmethod
    def _updated_roles(current_roles: dict, profile: dict, ready: bool, role_choice: str, *, suggest: bool) -> dict:
        profile_id = profile["id"]
        roles = dict(current_roles)
        if role_choice == "none" or not ready:
            for role in VALID_ROLES:
                if roles.get(role) == profile_id:
                    roles[role] = None
            return roles
        if role_choice in ("fast_decision", "trainer", "analyst", "both"):
            for role in VALID_ROLES:
                if roles.get(role) == profile_id:
                    roles[role] = None
            if role_choice == "both":
                roles["fast_decision"] = profile_id
                roles["trainer"] = profile_id
            else:
                roles[role_choice] = profile_id
            return roles
        if suggest and not any(assigned == profile_id for assigned in roles.values()):
            preset_id = profile["preset"]
            if preset_id in _FAST_PRESETS and roles.get("fast_decision") is None:
                roles["fast_decision"] = profile_id
            elif preset_id in _TRAINER_PRESETS and roles.get("trainer") is None:
                roles["trainer"] = profile_id
        return roles

    def save(self, data: dict) -> dict:
        if not isinstance(data, dict) or not isinstance(data.get("activate", False), bool):
            raise ValueError("Ungültige Provider-Einstellungen.")
        role_choice = self._validated_role_choice(data)
        with self._lock:
            existing = self._existing(data.get("id"))
            if existing is None and len(self._profiles) >= _MAX_PROFILES:
                raise ValueError("Es sind bereits 64 Provider-Profile gespeichert.")
            profile = self._profile(data, existing=existing, profile_id=existing["id"] if existing else uuid4().hex)
            profile_id = profile["id"]
            key, changed = self._candidate_key(data, existing, profile["preset"], profile["base_url"])
            if any(contains_api_key(profile[field], key) for field in ("label", "base_url", "model")):
                raise ValueError("Der API-Schlüssel gehört ausschließlich in das Schlüsselfeld.")
            active = self._active
            if data.get("activate"):
                self._require_ready(profile, key)
                active = profile_id
            ready = self._is_ready(profile, key)
            suggest = existing is None or not self._is_ready(existing, self._keys.get(profile_id))
            roles = self._updated_roles(self._roles, profile, ready, role_choice, suggest=suggest)
            if changed and key and os.name == "nt":
                try:
                    blob = _dpapi(key.encode("ascii"), _profile_entropy(profile), protect=True)
                    profile["protected_key"] = base64.b64encode(blob).decode("ascii")
                except OSError:
                    raise ProviderError("Windows konnte den API-Schlüssel nicht verschlüsseln.") from None
            elif not changed and existing and "protected_key" in existing:
                profile["protected_key"] = existing["protected_key"]
            profiles = {**self._profiles, profile_id: profile}
            self._write(profiles, active, roles)
            self._profiles, self._active, self._roles = profiles, active, roles
            if key:
                self._keys[profile_id] = key
            else:
                self._keys.pop(profile_id, None)
            return self._public_profile(profile)

    def discover(self, data: dict) -> dict:
        if not isinstance(data, dict):
            raise ValueError("Ungültige Provider-Einstellungen.")
        with self._lock:
            existing = self._existing(data.get("id"))
            preset, base_url = self._endpoint(data, existing)
            key, _ = self._candidate_key(data, existing, preset.id, base_url)
        if preset.id in {"bluesminds", "groq"} and not key:
            raise ValueError("Für die Modellliste dieses Providers fehlt der API-Schlüssel.")
        models = {}
        catalogue = (fetch_models(base_url, key, protocol=preset.protocol)
                     if preset.protocol != "openai" else fetch_models(base_url, key))
        for item in catalogue:
            if not isinstance(item, dict):
                continue
            architecture = item.get("architecture")
            if preset.id == "kilo" and isinstance(architecture, dict):
                output = architecture.get("output_modalities")
                if isinstance(output, list) and any(modality != "text" for modality in output):
                    continue
            try:
                model_id = _text(item.get("id"), 256)
            except ValueError:
                continue
            if (not model_id or model_id in models or contains_api_key(model_id, key)
                    or (preset.id == "bluesminds" and "nemotron" not in model_id.casefold())):
                continue
            if preset.id == "groq" and (item.get("active") is False or model_id.startswith((
                    "whisper-", "canopylabs/orpheus-", "meta-llama/llama-prompt-guard-",
                    "openai/gpt-oss-safeguard-"))):
                continue
            model = {"id": model_id}
            if preset.id in {"kilo", "openrouter"} and _is_free_model(model_id, item.get("pricing")):
                model["free"] = True
            if preset.id == "nvidia" and model_id in NVIDIA_FREE_MODELS:
                model["free"] = True
            if model_id == preset.suggested:
                model["recommended"] = True
            models[model_id] = model
            if len(models) == 5000:
                break
        return {"models": sorted(models.values(), key=lambda model: (
            not model.get("recommended"), not model.get("free"), model["id"].casefold()))}

    def remove(self, profile_id):
        with self._lock:
            if self._existing(profile_id) is None:
                raise ValueError("Dieses Provider-Profil wurde nicht gefunden.")
            profiles = dict(self._profiles)
            del profiles[profile_id]
            active = None if profile_id == self._active else self._active
            roles = {role: (None if assigned == profile_id else assigned) for role, assigned in self._roles.items()}
            self._write(profiles, active, roles)
            self._profiles, self._active, self._roles = profiles, active, roles
            self._keys.pop(profile_id, None)

    def activate(self, profile_id):
        with self._lock:
            profile = self._existing(profile_id)
            if profile is not None:
                self._require_ready(profile, self._keys.get(profile_id))
            self._write(self._profiles, profile_id, self._roles)
            self._active = profile_id

    def set_role(self, role: str, profile_id: str | None) -> dict:
        if role not in VALID_ROLES:
            raise ValueError("Ungültige Anbieter-Rolle.")
        with self._lock:
            profile = self._existing(profile_id)
            if profile is not None:
                self._require_ready(profile, self._keys.get(profile_id))
            roles = dict(self._roles)
            roles[role] = profile_id
            self._write(self._profiles, self._active, roles)
            self._roles = roles
            return dict(self._roles)

    def prepare(self, *, free_only=False) -> dict:
        """Audit stored profiles and wire the connected AI into the training roles."""
        with self._lock:
            ready, missing = [], []
            for profile in self._profiles.values():
                if self._is_ready(profile, self._keys.get(profile["id"])):
                    ready.append(profile)
                else:
                    missing.append({"id": profile["id"], "label": profile["label"],
                                    "reason": "Modell oder API-Schlüssel fehlt."})
            roles = dict(self._roles)
            assigned = []
            eligible = ready
            if free_only:
                eligible = [profile for profile in ready
                            if verified_free_inference(self._profile_config(profile["id"])[1])]
                if roles.get("fast_decision") is None:
                    local = next((p for p in eligible if p["preset"] in _FAST_PRESETS), None)
                    if local:
                        roles["fast_decision"] = local["id"]
                        assigned.append("fast_decision")
            if roles.get("trainer") is None:
                candidates = [p for p in eligible if p["preset"] in _TRAINER_PRESETS] or eligible
                if candidates:
                    roles["trainer"] = candidates[0]["id"]
                    assigned.append("trainer")
            if roles.get("analyst") is None:
                candidates = [p for p in eligible if p["preset"] in _CLOUD_GATEWAY_PRESETS] or eligible
                if candidates:
                    roles["analyst"] = candidates[0]["id"]
                    assigned.append("analyst")
            if assigned:
                self._write(self._profiles, self._active, roles)
                self._roles = roles
            trainer = self._profiles.get(roles.get("trainer"))
            return {
                "profiles": len(self._profiles),
                "ready": len(ready),
                "assigned": assigned,
                "trainer": {"label": trainer["label"], "model": trainer["model"],
                            "preset": trainer["preset"]} if trainer else None,
                "missing": missing,
                "free_routes": [
                    {"label": label, "model": config.model, "policy": automatic_inference_policy(config)}
                    for label, config in self.inference_configs(free_only=True)
                ],
                "provider_capability": "inference_only",
            }

    def _profile_config(self, profile_id: str | None) -> tuple[str, ProviderConfig | None]:
        profile = self._profiles.get(profile_id)
        if profile is None:
            return "off", None
        key = self._keys.get(profile_id)
        try:
            self._require_ready(profile, key)
        except ValueError:
            return profile["label"], None
        hostname = urlsplit(profile["base_url"]).hostname
        # Local agent bridges (OpenClaw, Ollama) need room for a cold model start.
        timeout = 120 if hostname in {"localhost", "127.0.0.1", "::1"} else 20
        return profile["label"], ProviderConfig(
            profile["base_url"],
            profile["model"],
            timeout=timeout,
            api_key=key,
            protocol=PRESETS[profile["preset"]].protocol,
            preset=profile["preset"],
        )

    def active_config(self) -> tuple[str, ProviderConfig | None]:
        with self._lock:
            return self._profile_config(self._active)

    def inference_configs(self, *, free_only=False) -> list[tuple[str, ProviderConfig]]:
        """Enumerate configured models and canonical free aliases without probing providers."""
        with self._lock:
            configured, aliases, seen = [], [], set()
            for profile_id, profile in self._profiles.items():
                label, config = self._profile_config(profile_id)
                free_model = _FREE_ROUTERS.get(profile["preset"])
                if config is None:
                    # A key-only profile can still use the official free router.
                    key = self._keys.get(profile_id)
                    if free_model and (key or not PRESETS[profile["preset"]].key_required):
                        aliases.append((label, ProviderConfig(profile["base_url"], free_model,
                                                             api_key=key, preset=profile["preset"])))
                    continue
                if not free_only or verified_free_inference(config):
                    configured.append((label, config))
                if free_model and config.model != free_model:
                    aliases.append((label, replace(config, model=free_model)))

            result = []
            for label, config in (*configured, *aliases):
                signature = (config.base_url, config.model, config.protocol)
                if signature not in seen:
                    result.append((label, config))
                    seen.add(signature)
            return result

    def role_config(self, role: str, *, assigned_only=False) -> tuple[str, ProviderConfig | None]:
        if role not in VALID_ROLES:
            raise ValueError("Ungültige Anbieter-Rolle.")
        with self._lock:
            profile_id = self._roles.get(role)
            if profile_id is None:
                if role == "fast_decision" and not assigned_only:
                    return self.active_config()
                return "off", None
            return self._profile_config(profile_id)

    def trainer_configs(self, *, assigned_only=False) -> list[tuple[str, ProviderConfig]]:
        with self._lock:
            if assigned_only:
                label, config = self._profile_config(self._roles["trainer"])
                return [(label, config)] if config is not None else []
            configs = []
            seen = set()
            for role in ("trainer", "analyst"):
                pid = self._roles.get(role)
                if pid and pid not in seen:
                    label, cfg = self._profile_config(pid)
                    if cfg is not None:
                        configs.append((label, cfg))
                        seen.add(pid)
            for pid, profile in self._profiles.items():
                if len(configs) >= 6:
                    break
                if pid in seen or profile["preset"] not in _CLOUD_GATEWAY_PRESETS:
                    continue
                label, cfg = self._profile_config(pid)
                if cfg is not None:
                    configs.append((label, cfg))
                    seen.add(pid)
            fast_id = self._roles.get("fast_decision")
            if len(configs) < 6 and fast_id and fast_id not in seen:
                label, cfg = self._profile_config(fast_id)
                if cfg is not None:
                    configs.append((label, cfg))
                    seen.add(fast_id)
            return configs
