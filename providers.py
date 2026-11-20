"""OpenAI Chat Completions and Anthropic Messages clients."""
import json
import os
from dataclasses import dataclass, field
from http.client import HTTPException
from ipaddress import ip_address
from time import monotonic
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from http_retry import retry_after_seconds

class ProviderError(Exception):
    """The provider configuration or request could not be completed."""

    def __init__(self, message: str, *, http_status: int | None = None,
                 retry_after: int | None = None):
        super().__init__(message)
        self.http_status = http_status
        self.retry_after = retry_after


@dataclass(frozen=True)
class ProviderConfig:
    base_url: str
    model: str
    api_key_env: str | None = None
    timeout: float = 20.0
    api_key: str | None = field(default=None, repr=False)
    protocol: str = "openai"
    preset: str | None = None

    @classmethod
    def ollama(cls, model: str, timeout: float = 20.0):
        return cls("http://localhost:11434/v1", model, timeout=timeout, preset="ollama")

    @classmethod
    def nvidia(cls, model: str, api_key_env: str = "NVIDIA_API_KEY", timeout: float = 20.0):
        return cls("https://integrate.api.nvidia.com/v1", model, api_key_env, timeout)

    @classmethod
    def custom(cls, base_url: str, model: str, api_key_env: str | None = None, timeout: float = 20.0):
        return cls(base_url, model, api_key_env, timeout)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _loopback(hostname: str) -> bool:
    if hostname in ("localhost", "localhost."):
        return True
    try:
        return ip_address(hostname).is_loopback
    except ValueError:
        return False


def validate_base_url(base_url: str) -> str:
    """Accept HTTPS endpoints and plain HTTP on the local machine."""
    try:
        if (not isinstance(base_url, str) or len(base_url) > 512 or "\\" in base_url
                or "?" in base_url or "#" in base_url
                or any(not 33 <= ord(char) <= 126 for char in base_url)):
            raise ValueError
        parsed = urlsplit(base_url)
        if (parsed.scheme not in ("http", "https") or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.port == 0 or "%" in parsed.netloc
                or (parsed.scheme == "http" and not _loopback(parsed.hostname))):
            raise ValueError
        return base_url.rstrip("/")
    except ValueError:
        raise ProviderError("Die API-Basisadresse muss HTTPS verwenden. Lokal ist auch HTTP möglich.") from None


def contains_api_key(text: str, key: str | None) -> bool:
    return bool(key and (text == key or (len(key) >= 8 and key in text)))


# Chat models reachable through the NVIDIA developer key (build.nvidia.com free
# endpoints).  Verified against the live catalog; reasoning models are included
# because their answers arrive in ``reasoning_content``.
NVIDIA_FREE_MODELS = frozenset({
    "deepseek-ai/deepseek-v4.1-flash",
    "nvidia/nemotron-3.5-lightning-30b-a3b",
    "nvidia/nemotron-3.5-bolt-e4b",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
    "nvidia/nemotron-3-ultra-550b-a55b",
    "nvidia/nemotron-3.5-super-vl-120b-a12b",
    "google/gemma-3-12b-it",
    "google/gemma-3-4b-it",
    "meta/muse-glimmer-30b",
    "minimaxai/minimax-m3.1-flash",
    "stepfun-ai/step-5-preview",
    "z-ai/glm-5.3-flash",
})

AUTOMATIC_FREE_POLICIES = frozenset({"local", "free_model", "free_tier"})


def automatic_inference_policy(config: ProviderConfig) -> str:
    """Classify endpoints whose model identifier or local setup indicates no API fee."""
    endpoint = urlsplit(validate_base_url(config.base_url))
    host = endpoint.hostname
    model = config.model.casefold()
    if _loopback(host):
        if config.preset == "ollama" or endpoint.port == 11434 and endpoint.path == "/v1":
            if not model.endswith(("-cloud", ":cloud")) and not model.startswith("cloud/"):
                return "local"
        elif config.preset in {"lmstudio", "bionic"}:
            return "local"
        elif (config.preset in {"openclaw", "freellmapi", "omniroute"}
              or endpoint.port in (18790, 18789, 3001, 31415, 20128)):
            return "local"
    if endpoint.scheme == "https" and endpoint.port in (None, 443):
        if host == "openrouter.ai" and endpoint.path == "/api/v1":
            if config.model == "openrouter/free" or config.model.endswith(":free"):
                return "free_model"
        if host == "ai-gateway.kilo.ai" and endpoint.path == "/api/v1":
            if config.model == "kilo-auto/free" or config.model.endswith(":free"):
                return "free_model"
        if host == "integrate.api.nvidia.com" and endpoint.path == "/v1":
            if config.model in NVIDIA_FREE_MODELS:
                return "free_tier"
    return "unknown"


def verified_free_inference(config: ProviderConfig) -> bool:
    """Gate unattended inference on a known free endpoint or local model runtime."""
    if not config.model.strip():
        return False
    policy = automatic_inference_policy(config)
    if policy == "free_model":
        # These documented routers select the currently available free models.
        # An arbitrary configured suffix is insufficient for unattended use.
        return config.model in {"openrouter/free", "kilo-auto/free"}
    if policy != "local":
        return policy in AUTOMATIC_FREE_POLICIES
    endpoint = urlsplit(config.base_url.rstrip("/"))
    # A loopback gateway may pass the request through to a paid remote service.
    return (config.preset in {"ollama", "bionic", "lmstudio"}
            or endpoint.port == 11434 and endpoint.path == "/v1")


def _request_json(base_url: str, endpoint: str, *, api_key: str | None, timeout: float,
                  limit: int, payload: bytes | None = None, protocol="openai"):
    base_url = validate_base_url(base_url)
    headers = {"Accept": "application/json"}
    if protocol == "anthropic":
        headers["anthropic-version"] = "2023-06-01"
    if api_key:
        if not isinstance(api_key, str) or len(api_key) > 4096 or any(not 33 <= ord(char) <= 126 for char in api_key):
            raise ProviderError("Der API-Schlüssel enthält ungültige Zeichen oder ist zu lang.")
        if protocol == "anthropic":
            headers["x-api-key"] = api_key
        else:
            headers["Authorization"] = "Bearer " + api_key
    if payload is not None:
        headers["Content-Type"] = "application/json"
    request = Request(base_url + endpoint, data=payload, headers=headers)
    handlers = [_NoRedirect()]
    if _loopback(urlsplit(base_url).hostname):
        handlers.append(ProxyHandler({}))
    deadline = monotonic() + timeout
    try:
        with build_opener(*handlers).open(request, timeout=timeout) as response:
            raw = bytearray()
            while monotonic() < deadline and len(raw) <= limit:
                chunk = response.read1(min(65_536, limit + 1 - len(raw)))
                if not chunk:
                    break
                raw.extend(chunk)
        if monotonic() >= deadline:
            raise TimeoutError
        if len(raw) > limit:
            raise ProviderError("Provider-Antwort ist zu groß.")
        return json.loads(raw)
    except HTTPError as exc:
        code = exc.code
        retry = exc.headers.get("Retry-After", "") if exc.headers else ""
        retry_after = retry_after_seconds(retry)
        hostname = urlsplit(base_url).hostname
        exc.close()
        if code in (401, 403):
            raise ProviderError(f"Provider verweigert den Zugriff (HTTP {code}). Prüfe Schlüssel und Berechtigungen.",
                                http_status=code, retry_after=retry_after) from None
        if code == 429:
            raise ProviderError("Anfragelimit des Providers erreicht (HTTP 429).",
                                http_status=code, retry_after=retry_after) from None
        if hostname == "api.groq.com" and endpoint == "/chat/completions" and code in (400, 404, 422):
            raise ProviderError(f"Groq lehnt die Anfrage ab (HTTP {code}). Lade die Modellliste neu und wähle ein verfügbares Chatmodell.",
                                http_status=code) from None
        raise ProviderError(f"Provider hat HTTP-Fehler {code} gemeldet.",
                            http_status=code, retry_after=retry_after) from None
    except (OSError, HTTPException):
        raise ProviderError("Provider nicht erreichbar oder Zeitlimit überschritten.") from None
    except (ValueError, RecursionError):
        raise ProviderError("Provider hat eine ungültige Antwort geliefert.") from None


def fetch_models(base_url: str, api_key: str | None = None, *, protocol="openai") -> list:
    """Read a models catalog using the selected provider protocol."""
    models = []
    after = None
    for _ in range(10):
        endpoint = "/models"
        if after:
            from urllib.parse import urlencode
            endpoint += "?" + urlencode({"after_id": after})
        result = _request_json(base_url, endpoint, api_key=api_key, timeout=8.0, limit=4_194_304,
                               protocol=protocol)
        if not isinstance(result, dict) or not isinstance(result.get("data"), list):
            raise ProviderError("Der Provider hat keine gültige Modellliste geliefert.")
        models.extend(result["data"])
        if protocol != "anthropic" or result.get("has_more") is not True:
            return models
        cursor = result.get("last_id")
        if not isinstance(cursor, str) or not cursor or cursor == after or len(cursor) > 256:
            break
        after = cursor
    if models:
        return models
    raise ProviderError("Der Provider hat keine gültige Modellliste geliefert.")


def chat_completion(config: ProviderConfig, messages: list[dict], *, max_tokens: int | None = None) -> str:
    """Send a bounded request and return the model's text without executing it."""
    try:
        if not config.model.strip() or not (0 < config.timeout <= 300) or not messages:
            raise ValueError
        if config.protocol not in ("openai", "anthropic"):
            raise ValueError
        if max_tokens is not None and (type(max_tokens) is not int or not 1 <= max_tokens <= 4096):
            raise ValueError
        if not all(isinstance(m, dict) and m.get("role") in ("system", "user", "assistant")
                   and isinstance(m.get("content"), str) for m in messages):
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise ProviderError("Ungültige Provider-Konfiguration oder Nachrichten.") from None

    key = config.api_key
    if not key and config.api_key_env:
        key = os.environ.get(config.api_key_env)
        if not key:
            raise ProviderError("API-Schlüssel in der angegebenen Umgebungsvariable fehlt.")
    endpoint = "/chat/completions"
    body = {"model": config.model, "messages": messages, "stream": False}
    if config.protocol == "anthropic":
        endpoint = "/messages"
        body["messages"] = [message for message in messages if message["role"] != "system"]
        if not body["messages"]:
            raise ProviderError("Anthropic benötigt mindestens eine Dialognachricht.")
        system = "\n\n".join(message["content"] for message in messages if message["role"] == "system")
        if system:
            body["system"] = system
        body["max_tokens"] = max_tokens or 512
    elif max_tokens is not None:
        endpoint_url = urlsplit(validate_base_url(config.base_url))
        host = endpoint_url.hostname
        groq = host == "api.groq.com"
        body["max_completion_tokens" if groq else "max_tokens"] = max_tokens
        if groq and config.model in {"openai/gpt-oss-20b", "openai/gpt-oss-120b"}:
            body.update(reasoning_effort="low", response_format={"type": "json_object"})
        elif host == "integrate.api.nvidia.com" and "nemotron-3" in config.model:
            # The free endpoints answer only in reasoning_content while thinking
            # is on; the council needs a short, direct JSON answer.
            body["chat_template_kwargs"] = {"enable_thinking": False}
        elif host == "ai-gateway.kilo.ai" and (
                config.model == "kilo-auto/free" or config.model.endswith(":free")):
            # Kilo free endpoints otherwise return only the thinking trace.
            body["reasoning_effort"] = "none"
        elif (_loopback(host) and (config.preset == "ollama" or endpoint_url.port == 11434)
              and config.model.startswith(("qwen3:", "qwen3.5:", "spreadwerk-qwen")) and max_tokens <= 128):
            body["reasoning_effort"] = "none"
        elif _loopback(host) and config.model == "nvidia/nemotron-3-nano-4b":
            body.update(max_tokens=min(max_tokens, 192), temperature=0,
                        chat_template_kwargs={"enable_thinking": False})
    payload = json.dumps(body).encode("utf-8")
    if len(payload) > 1_048_576:
        raise ProviderError("Provider-Anfrage ist zu groß.")
    result = _request_json(config.base_url, endpoint, api_key=key,
                           timeout=config.timeout, limit=1_048_576, payload=payload,
                           protocol=config.protocol)
    try:
        if config.protocol == "anthropic":
            content = "\n".join(part["text"] for part in result["content"] if part["type"] == "text")
        else:
            message = result["choices"][0]["message"]
            content = message.get("content")
            if not isinstance(content, str) or not content.strip():
                # Nemotron and other reasoning models return only their trace.
                content = message.get("reasoning_content") or message.get("reasoning")
        if not isinstance(content, str) or contains_api_key(content, key):
            raise ValueError
        return content
    except (ValueError, KeyError, IndexError, TypeError):
        raise ProviderError("Provider hat eine ungültige Antwort geliefert.") from None

