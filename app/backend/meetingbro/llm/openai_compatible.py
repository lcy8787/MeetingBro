from __future__ import annotations

import json
import math
import os
import re
import urllib.error
import urllib.request
from urllib.parse import urlparse, urlsplit
from dataclasses import dataclass
import logging
import time
from pathlib import Path
from typing import Any
from functools import lru_cache

_DOTENV_LOADED = False

_LOGGER = logging.getLogger(__name__)


class LLMResponseError(RuntimeError):
    """A provider response cannot be used as a completed model answer."""

    def __init__(self, code: str, message: str, *, retryable: bool = False,
                 structured_unsupported: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.partial_content: str | None = None
        self.retryable = retryable
        self.structured_unsupported = structured_unsupported


def extract_json_object(raw: str) -> dict[str, Any]:
    """Read the outer value once. Never reinterpret a child of a broken report."""
    text = (raw or "").lstrip("\ufeff").strip()
    start = re.search(r"[\[{]", text)
    if start is None:
        raise json.JSONDecodeError("No JSON object found", text, 0)
    value, end = json.JSONDecoder().raw_decode(text, start.start())
    if not isinstance(value, dict):
        raise json.JSONDecodeError("Expected a report object", text, start.start())
    suffix = text[end:]
    if suffix.lstrip().startswith(('}', ']')):
        raise json.JSONDecodeError("Unexpected closing delimiter", text, end)
    if '{' in suffix or re.search(r"\[\s*\{", suffix):
        raise LLMResponseError("ambiguous_response", "The answer contains additional JSON outside the report.")
    return value


@lru_cache(maxsize=1)
def _openrouter_reasoning_options() -> dict[str, dict | None]:
    """Public model metadata, fetched once without credentials or completions."""
    try:
        with urllib.request.urlopen('https://openrouter.ai/api/v1/models', timeout=5) as response:
            payload = json.load(response)
        return {item['id']: item.get('reasoning') for item in payload['data'] if isinstance(item, dict) and isinstance(item.get('id'), str)}
    except (OSError, ValueError, KeyError, TypeError):
        _LOGGER.debug('OpenRouter model capabilities are unavailable')
        return {}


def _openrouter_reasoning(model: str) -> dict | None:
    options = _openrouter_reasoning_options()
    if model in options and options[model] is None:
        return None  # Do not require reasoning support from non-reasoning models.
    capabilities = options.get(model) or {}
    efforts = capabilities.get('supported_efforts') or []
    if capabilities.get('mandatory') is False and 'none' in efforts:
        return {'effort': 'none', 'exclude': True}
    effort = next((value for value in ('minimal', 'low', 'medium', 'high') if value in efforts), 'low')
    return {'effort': effort, 'exclude': True}


def _load_dotenv_if_present() -> None:
    """Load a local .env file without adding a runtime dependency.

    Supports both common dotenv lines:
        MEETINGBRO_LLM_API_KEY=...

    and PowerShell-style lines users often paste into .env on Windows:
        $env:MEETINGBRO_LLM_API_KEY="..."

    Existing process environment variables win over .env values.
    """

    global _DOTENV_LOADED
    if _DOTENV_LOADED:
        return
    _DOTENV_LOADED = True

    candidates = [
        Path.cwd() / ".env",
        Path(__file__).resolve().parents[4] / ".env",
    ]
    for path in candidates:
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            item = line.strip()
            if not item or item.startswith("#") or "=" not in item:
                continue
            key, value = item.split("=", 1)
            key = key.strip()
            if key.lower().startswith("$env:"):
                key = key[5:]
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
        return


def is_local_ollama_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        return (parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
                and parsed.port == 11434 and parsed.username is None and not parsed.query
                and not parsed.fragment and parsed.path.rstrip("/") in {"", "/v1"})
    except ValueError:
        return False


def lm_studio_base_url(url: str, *, allow_custom_port: bool = False) -> str | None:
    """Normalize the local server URL to the OpenAI-compatible API root."""
    try:
        parsed = urlsplit(url.strip())
        port = parsed.port
    except ValueError:
        return None
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
        or port is None
        or not (port == 1234 or (allow_custom_port and port > 0))
        or parsed.username is not None
        or parsed.query
        or parsed.fragment
        or parsed.path.rstrip("/") not in {"", "/v1"}
    ):
        return None
    host = "127.0.0.1" if parsed.hostname == "localhost" else parsed.hostname
    return f"http://{'[::1]' if host == '::1' else host}:{port}/v1"


def uses_lm_studio(base_url: str, provider: str) -> bool:
    return provider == "lmstudio" or lm_studio_base_url(base_url) is not None


def lm_studio_selected_in_env() -> bool:
    return uses_lm_studio(
        os.environ.get("MEETINGBRO_LLM_BASE_URL", ""),
        os.environ.get("MEETINGBRO_LLM_PROVIDER", "").strip(),
    )


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _open_local_model(request: urllib.request.Request, *, timeout: float):
    # Local providers must never forward a transcript or token off-device.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    return opener.open(request, timeout=timeout)


_open_lm_studio = _open_local_model


def _read_lm_studio_json(url: str, api_key: str, *, timeout: float):
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    with _open_lm_studio(urllib.request.Request(url, headers=headers), timeout=timeout) as response:
        return json.load(response)


def list_lm_studio_models(base_url: str, api_key: str) -> list[str]:
    local_url = lm_studio_base_url(base_url, allow_custom_port=True)
    if local_url is None:
        raise ValueError("Enter a local LM Studio URL, such as http://127.0.0.1:1234/v1.")
    try:
        payload = _read_lm_studio_json(f"{local_url}/models", api_key, timeout=5)
    except (json.JSONDecodeError, UnicodeError) as exc:
        raise ValueError("LM Studio returned an invalid model list.") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("LM Studio returned an invalid model list.")
    visible_ids = list(dict.fromkeys(
        item["id"] for item in payload["data"]
        if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"].strip()
    ))
    if not visible_ids:
        return visible_ids

    # The compatibility API reports the IDs usable for inference. On newer
    # versions, the native API also lets us exclude non-chat models.
    try:
        catalog = _read_lm_studio_json(f"{local_url.removesuffix('/v1')}/api/v1/models", api_key, timeout=2)
        chat_ids = set()
        for model in catalog["models"]:
            if model["type"] == "llm":
                chat_ids.add(model["key"])
                chat_ids.update(model.get("variants", []))
                chat_ids.update(instance["id"] for instance in model["loaded_instances"])
    except (OSError, ValueError, KeyError, TypeError):
        return visible_ids
    return [model_id for model_id in visible_ids if model_id in chat_ids]


@dataclass(frozen=True)
class OpenAICompatibleConfig:
    api_key: str
    base_url: str
    model: str
    timeout_seconds: float = 45.0
    max_output_tokens: int = 0  # 0 = provider-appropriate default
    max_attempts: int = 2  # one transient retry; output errors are never retried here
    retry_backoff_seconds: float = 0.5
    provider: str = ""


class OpenAICompatibleClient:
    """Tiny stdlib client for OpenAI-compatible chat-completions APIs.

    This avoids requiring the OpenAI SDK just to use providers such as LongCat.
    It is intentionally non-streaming because MeetingBro's summary/translation
    workers need one complete result per snapshot.
    """

    def __init__(self, config: OpenAICompatibleConfig, *, open_request=None) -> None:
        self._cfg = config
        self._open_request = open_request

    @classmethod
    def from_env(cls) -> "OpenAICompatibleClient | None":
        """Build a client from MeetingBro/LongCat environment variables.

        LongCat shortcut:
          LONGCAT_API_KEY=<key>

        Generic OpenAI-compatible config:
          MEETINGBRO_LLM_API_KEY=<key>
          MEETINGBRO_LLM_BASE_URL=https://api.longcat.chat/openai
          MEETINGBRO_LLM_MODEL=LongCat-Flash-Chat
        """

        _load_dotenv_if_present()
        base_url = os.environ.get("MEETINGBRO_LLM_BASE_URL", "").strip()
        provider = os.environ.get("MEETINGBRO_LLM_PROVIDER", "").strip()
        api_key = os.environ.get("MEETINGBRO_LLM_API_KEY", "")
        model = os.environ.get("MEETINGBRO_LLM_MODEL")
        lm_studio = uses_lm_studio(base_url, provider)
        if lm_studio:
            api_key = api_key.strip()
            base_url = lm_studio_base_url(base_url, allow_custom_port=True)
            model = (model or "").strip()
            if base_url is None or not model:
                return None
        else:
            longcat_key = os.environ.get("LONGCAT_API_KEY")
            api_key = api_key or longcat_key
            if not api_key and base_url and is_local_ollama_url(base_url):
                api_key = "ollama"  # Ollama ignores this compatibility header.
            if not api_key:
                return None
            base_url = base_url or (
                "https://api.longcat.chat/openai" if longcat_key else "https://api.openai.com"
            )
            model = model or (
                "LongCat-Flash-Chat"
                if "longcat.chat" in base_url
                else os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
            )

        default_timeout = 180.0 if lm_studio else 45.0
        try:
            timeout = float(os.environ.get("MEETINGBRO_LLM_TIMEOUT_SECONDS", default_timeout))
        except ValueError:
            timeout = default_timeout
        if not math.isfinite(timeout) or timeout <= 0:
            timeout = default_timeout
        timeout = min(600.0, max(1.0, timeout))
        try:
            max_output = max(0, int(os.environ.get("MEETINGBRO_LLM_MAX_OUTPUT_TOKENS", "0")))
        except ValueError:
            max_output = 0
        try:
            max_attempts = min(3, max(1, int(os.environ.get("MEETINGBRO_LLM_MAX_ATTEMPTS", "2"))))
        except ValueError:
            max_attempts = 2
        try:
            backoff = max(0.0, min(5.0, float(os.environ.get("MEETINGBRO_LLM_RETRY_BACKOFF_SECONDS", "0.5"))))
        except ValueError:
            backoff = 0.5
        return cls(
            OpenAICompatibleConfig(
                api_key=api_key,
                base_url=base_url.rstrip("/"),
                model=model,
                timeout_seconds=timeout,
                max_output_tokens=max_output,
                max_attempts=max_attempts,
                retry_backoff_seconds=backoff,
                provider=provider,
            )
        )

    @classmethod
    def from_env_fast(cls) -> "OpenAICompatibleClient | None":
        """Build an optional fast/cheap model client for inventory, repair, and header calls."""
        _load_dotenv_if_present()
        fast_model = (os.environ.get("MEETINGBRO_FAST_LLM_MODEL") or "").strip()
        if not fast_model:
            return None

        base_url = (
            os.environ.get("MEETINGBRO_FAST_LLM_BASE_URL")
            or os.environ.get("MEETINGBRO_LLM_BASE_URL", "")
        ).strip()
        provider = (
            os.environ.get("MEETINGBRO_FAST_LLM_PROVIDER")
            or os.environ.get("MEETINGBRO_LLM_PROVIDER", "")
        ).strip()
        api_key = (
            os.environ.get("MEETINGBRO_FAST_LLM_API_KEY")
            or os.environ.get("MEETINGBRO_LLM_API_KEY", "")
        )
        lm_studio = uses_lm_studio(base_url, provider)
        if lm_studio:
            api_key = api_key.strip()
            base_url = lm_studio_base_url(base_url, allow_custom_port=True)
            if base_url is None:
                return None
        else:
            longcat_key = os.environ.get("LONGCAT_API_KEY")
            api_key = api_key or longcat_key
            if not api_key and base_url and is_local_ollama_url(base_url):
                api_key = "ollama"
            if not api_key:
                return None
            base_url = base_url or (
                "https://api.longcat.chat/openai" if longcat_key else "https://api.openai.com"
            )

        default_timeout = 180.0 if lm_studio else 45.0
        raw_timeout = os.environ.get("MEETINGBRO_FAST_LLM_TIMEOUT_SECONDS") or os.environ.get("MEETINGBRO_LLM_TIMEOUT_SECONDS")
        try:
            timeout = float(raw_timeout) if raw_timeout is not None else default_timeout
        except ValueError:
            timeout = default_timeout
        if not math.isfinite(timeout) or timeout <= 0:
            timeout = default_timeout
        timeout = min(600.0, max(1.0, timeout))

        raw_max_output = os.environ.get("MEETINGBRO_FAST_LLM_MAX_OUTPUT_TOKENS") or os.environ.get("MEETINGBRO_LLM_MAX_OUTPUT_TOKENS", "0")
        try:
            max_output = max(0, int(raw_max_output))
        except ValueError:
            max_output = 0
        try:
            max_attempts = min(3, max(1, int(os.environ.get("MEETINGBRO_LLM_MAX_ATTEMPTS", "2"))))
        except ValueError:
            max_attempts = 2
        try:
            backoff = max(0.0, min(5.0, float(os.environ.get("MEETINGBRO_LLM_RETRY_BACKOFF_SECONDS", "0.5"))))
        except ValueError:
            backoff = 0.5
        return cls(
            OpenAICompatibleConfig(
                api_key=api_key,
                base_url=base_url.rstrip("/"),
                model=fast_model,
                timeout_seconds=timeout,
                max_output_tokens=max_output,
                max_attempts=max_attempts,
                retry_backoff_seconds=backoff,
                provider=provider,
            )
        )

    @property
    def model(self) -> str:
        return self._cfg.model

    @property
    def max_output_tokens(self) -> int:
        """Bound for one completion; reasoning-disabled OpenRouter models can emit long JSON."""
        if self._cfg.max_output_tokens > 0:
            return self._cfg.max_output_tokens
        host = (urlparse(self._cfg.base_url).hostname or "").casefold()
        model = self._cfg.model.casefold()
        if host == "openrouter.ai" or any(name in model for name in ("gemini", "claude", "deepseek", "gpt-4o", "gpt-4.1", "qwen")):
            return 12000
        return 7200

    def chat(
        self,
        *,
        system: str,
        user: str,
        max_tokens: int,
        temperature: float = 0.2,
        response_schema: dict[str, Any] | None = None,
        single_attempt: bool = False,
    ) -> str:
        base_url = self._cfg.base_url.rstrip("/")
        lm_studio = uses_lm_studio(base_url, self._cfg.provider)
        if lm_studio:
            base_url = lm_studio_base_url(base_url, allow_custom_port=True)
            if base_url is None:
                raise LLMResponseError("provider_error", "Enter a local LM Studio URL, such as http://127.0.0.1:1234/v1.")
        if base_url.endswith("/v1"):
            url = f"{base_url}/chat/completions"
        else:
            url = f"{base_url}/v1/chat/completions"
        expects_json = response_schema is not None
        body: dict[str, Any] = {
            "model": self._cfg.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        if urlparse(base_url).hostname == "openrouter.ai":
            # Reasoning models can otherwise spend the whole output allowance
            # thinking and return no answer. Keep room for the actual summary.
            reasoning = _openrouter_reasoning(self._cfg.model) if self._open_request is None else None
            if reasoning is not None:
                body["reasoning"] = reasoning
            versioned_report = (response_schema or {}).get('properties', {}).get('schema_version', {}).get('const') == '2.0'
            if expects_json and single_attempt and not versioned_report:
                # The compact report prompt defines each relation's fields. JSON
                # mode avoids providers pinning every item to the first union arm.
                body["response_format"] = {"type": "json_object"}
            elif expects_json:
                body["response_format"] = {"type": "json_schema", "json_schema": {
                    "name": "meeting_report", "strict": True, "schema": response_schema,
                }}
                body["provider"] = {"require_parameters": True}
        elif expects_json and lm_studio:
            body["response_format"] = {"type": "json_schema", "json_schema": {
                "name": "meeting_report", "strict": True, "schema": response_schema,
            }}
        elif expects_json:
            body["response_format"] = {"type": "json_object"}

        if single_attempt:
            return self._post(url, body, expects_json=expects_json)

        fallback_used = False
        attempt = 0
        while True:
            attempt += 1
            try:
                return self._post(url, body, expects_json=expects_json)
            except LLMResponseError as exc:
                if exc.structured_unsupported:
                    if not fallback_used:
                        fallback_used = True
                        # A provider may reject strict JSON Schema even though it
                        # accepts ordinary chat completions. Retry once with the
                        # prompt's schema only; never silently drop the request.
                        body.pop("response_format", None)
                        body.pop("provider", None)
                        _LOGGER.info(
                            "LLM structured output unsupported model=%s; retrying without response_format",
                            self._cfg.model,
                        )
                        continue
                    raise LLMResponseError(
                        "provider_error",
                        "The model provider rejected the requested structured output parameters.",
                    ) from exc
                if exc.retryable and attempt < self._cfg.max_attempts:
                    delay = self._cfg.retry_backoff_seconds * (2 ** (attempt - 1))
                    if delay > 0:
                        time.sleep(delay)
                    _LOGGER.info(
                        "Retrying transient LLM failure model=%s code=%s attempt=%s",
                        self._cfg.model, exc.code, attempt,
                    )
                    continue
                raise

    def _post(self, url: str, body: dict[str, Any], *, expects_json: bool) -> str:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._cfg.api_key:
            headers["Authorization"] = f"Bearer {self._cfg.api_key}"
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        start = time.time()
        _LOGGER.debug("LLM request start model=%s url=%s", self._cfg.model, url)
        try:
            open_request = self._open_request
            if open_request is None:
                open_request = (_open_lm_studio if uses_lm_studio(self._cfg.base_url, self._cfg.provider)
                                else urllib.request.urlopen)
            with open_request(req, timeout=self._cfg.timeout_seconds) as resp:
                raw = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            detail = self._error_body(exc)
            status = exc.code
            marker = re.search(
                r"response[ _-]?format|json[ _-]?schema|structured|require_parameters|no endpoints|unsupported",
                detail,
                re.IGNORECASE,
            )
            structured_unsupported = bool(
                expects_json and status in {400, 404, 422} and
                (marker or (urlparse(url).hostname == "openrouter.ai" and status == 404))
            )
            retryable = status in {408, 429, 500, 502, 503, 504}
            if status in {401, 403}:
                code, message = "model_authentication", f"The summary model service returned HTTP {status}."
            elif status == 429:
                code, message = "model_rate_limited", "The summary model service is rate limiting requests."
            elif status in {408, 504}:
                code, message = "model_timeout", "The summary model service timed out."
            elif structured_unsupported:
                code, message = "structured_output_unsupported", "The provider rejected structured output parameters."
            else:
                code, message = "provider_error", f"The summary model service returned HTTP {status}."
            _LOGGER.warning(
                "LLM HTTP error model=%s url=%s code=%s retryable=%s fallback=%s",
                self._cfg.model, url, status, retryable, structured_unsupported,
            )
            raise LLMResponseError(code, message, retryable=retryable,
                                   structured_unsupported=structured_unsupported) from exc
        except TimeoutError as exc:
            raise LLMResponseError("model_timeout", "The summary model request timed out.", retryable=True) from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise LLMResponseError("model_timeout", "The summary model request timed out.", retryable=True) from exc
            raise LLMResponseError("model_connection", "The summary model service could not be reached.", retryable=True) from exc
        except UnicodeDecodeError as exc:
            raise LLMResponseError("invalid_response", "The model provider returned an unreadable response.") from exc
        except OSError as exc:
            raise LLMResponseError("model_connection", "The summary model service could not be reached.", retryable=True) from exc
        finally:
            duration = time.time() - start
            _LOGGER.debug("LLM request finished model=%s duration=%.3fs", self._cfg.model, duration)

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            _LOGGER.warning("LLM returned non-JSON data model=%s", self._cfg.model)
            raise LLMResponseError("invalid_response", "The model provider returned invalid JSON.") from exc
        if not isinstance(data, dict):
            raise LLMResponseError("invalid_response", "The model provider returned an invalid response.")
        if data.get("error"):
            raise LLMResponseError("provider_error", "The model provider returned an error instead of an answer.")
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise LLMResponseError("empty_response", "The model provider returned no completed answer.")
        if expects_json and len(choices) > 1:
            raise LLMResponseError("ambiguous_response", "The provider returned multiple candidate answers.")
        choice = choices[0]
        finish_reason = choice.get("finish_reason")
        if finish_reason in {"error", "content_filter"}:
            raise LLMResponseError("incomplete_response", "The model provider did not complete the answer.")
        message = choice.get("message", {})
        content: Any = ""
        # Primary: standard OpenAI-style chat message content
        if isinstance(message, dict):
            if message.get("refusal"):
                raise LLMResponseError("refusal", "The model declined to generate an answer.")
            # Reasoning is not the final answer, even if it contains JSON.
            content = message.get("content") or message.get("text") or ""
        # Fallbacks for other provider shapes
        if not content:
            content = choice.get("text") or ""
        if isinstance(content, list):
            content = "".join(
                part.get("text", "") for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            )
        elif isinstance(content, dict):
            content = content.get("text") or content.get("content") or ""
        content = content.strip() if isinstance(content, str) else ""
        if finish_reason == "length":
            usage = data.get('usage')
            used = usage.get('completion_tokens') if isinstance(usage, dict) else None
            _LOGGER.warning('Model reached reply limit model=%s completion_tokens=%s requested_max=%s final_chars=%d',
                            self._cfg.model, used if type(used) is int else None, body.get('max_tokens'), len(content))
        if not content:
            if finish_reason == "length":
                raise LLMResponseError(
                    "output_truncated",
                    "The model reached its output token limit before completing the answer. Reduce reasoning or increase the output limit.",
                )
            raise LLMResponseError(
                "empty_response",
                "The model returned no final answer. Reasoning text cannot be used as a summary.",
            )
        if finish_reason == "length":
            # Providers sometimes report "length" even when the JSON object is
            # complete. Accept only structurally complete JSON; truncated JSON
            # still fails with an accurate diagnosis.
            if expects_json:
                try:
                    extract_json_object(content)
                except json.JSONDecodeError as exc:
                    error = LLMResponseError(
                        "output_truncated",
                        "The model reached its output token limit before completing the answer. Reduce reasoning or increase the output limit.",
                    )
                    error.partial_content = content
                    raise error from exc
            else:
                raise LLMResponseError(
                    "output_truncated",
                    "The model reached its output token limit before completing the answer. Reduce reasoning or increase the output limit.",
                )
        return content

    @staticmethod
    def _error_body(exc: urllib.error.HTTPError) -> str:
        try:
            body = exc.read(4096)
            return body.decode("utf-8", errors="replace") if isinstance(body, bytes) else str(body)
        except Exception:
            return ""
