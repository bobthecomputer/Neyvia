"""Is a provider's API key still accepted? One free request per endpoint; the key never leaves code.

Each provider below has a model or key listing that needs the key and costs nothing. Measured 20 Oct 2026 with a fake
key (no real key involved), every one answers 401:

- OpenAI ``GET api.openai.com/v1/models``: ``invalid_api_key`` (its message repeats a masked key, scrubbed below);
- Anthropic ``GET api.anthropic.com/v1/models`` (``x-api-key`` + ``anthropic-version``): ``invalid x-api-key``;
- OpenRouter ``GET openrouter.ai/api/v1/key``: "User not found." (``/api/v1/models`` is public, so it is not a check);
- MiniMax ``GET api.minimax.io/v1/models`` and the mainland ``api.minimaxi.com``: ``login fail``. A key is checked on
  the international endpoint first, then the mainland one, since a key works on one of them only;
- Kimi ``GET api.kimi.com/coding/v1/models`` (Kimi Code keys), then ``api.moonshot.ai/v1/models`` (Moonshot keys);
- OpenCode Go: see opencode_go_key.

Measured 22 Oct 2026, same way (fake key): DeepSeek ``GET api.deepseek.com/models`` 401; Mistral, Groq, Together,
Fireworks, Cerebras, Meta (``api.meta.ai``), Xiaomi MiMo and Qwen (DashScope, international then mainland) ``/v1/models``
401; Z.ai ``/api/paas/v4/models`` (then the Coding Plan's ``/api/coding/paas/v4``) 401 "token expired or incorrect".
Two answer 400 instead: Gemini ``GET generativelanguage.googleapis.com/v1beta/models`` (``x-goog-api-key``) "API key not
valid", and xAI ``GET api.x.ai/v1/api-key`` "Incorrect API key provided". A 400 with those words is a refusal too.

A verdict is ``ok`` when any endpoint accepts the key, ``expired`` when one says it expired, ``refused`` only when every
endpoint refused it, and ``unknown`` otherwise (no answer, or an answer that says nothing about the key, such as a web page or a 403 for a region).
"""
from __future__ import annotations

import re
import urllib.error
import urllib.request
from typing import Any

from .opencode_go_key import (BROKE_OFF, KEY_PAGE as GO_KEY_PAGE, NOT_THE_PROVIDER, UPSTREAM as GO_UPSTREAM,
                              _message as _provider_words, json_answer, refusal_text, verdict, web_page)
from .outgoing import why

# provider -> (endpoint, header style) in the order they are asked. The proofs point these at loopback stand-ins.
ENDPOINTS: dict[str, list[tuple[str, str]]] = {
    "openai": [("https://api.openai.com/v1/models", "bearer")],
    "anthropic": [("https://api.anthropic.com/v1/models", "anthropic")],
    "openrouter": [("https://openrouter.ai/api/v1/key", "bearer")],
    "minimax": [("https://api.minimax.io/v1/models", "bearer"), ("https://api.minimaxi.com/v1/models", "bearer")],
    "kimi-code": [("https://api.kimi.com/coding/v1/models", "bearer"), ("https://api.moonshot.ai/v1/models", "bearer")],
    "opencode-go": [(GO_UPSTREAM + "/models", "bearer")],
    "deepseek": [("https://api.deepseek.com/models", "bearer")],
    "gemini": [("https://generativelanguage.googleapis.com/v1beta/models", "google")],
    "xai": [("https://api.x.ai/v1/api-key", "bearer")],
    "mistral": [("https://api.mistral.ai/v1/models", "bearer")],
    "groq": [("https://api.groq.com/openai/v1/models", "bearer")],
    "zai": [("https://api.z.ai/api/paas/v4/models", "bearer"), ("https://api.z.ai/api/coding/paas/v4/models", "bearer")],
    "qwen": [("https://dashscope-intl.aliyuncs.com/compatible-mode/v1/models", "bearer"), ("https://dashscope.aliyuncs.com/compatible-mode/v1/models", "bearer")],
    "meta": [("https://api.meta.ai/v1/models", "bearer")],
    "mimo": [("https://api.xiaomimimo.com/v1/models", "bearer")],
    "together": [("https://api.together.xyz/v1/models", "bearer")],
    "fireworks": [("https://api.fireworks.ai/inference/v1/models", "bearer")],
    "cerebras": [("https://api.cerebras.ai/v1/models", "bearer")],
}

# What the keys panel shows for each provider: where to make a key, in plain steps. Names only, never a value.
KEY_PAGES: dict[str, tuple[str, str]] = {
    "openai": ("https://platform.openai.com/api-keys", "API keys, then Create new key"),
    "anthropic": ("https://platform.claude.com/settings/keys", "Settings, then API keys, then Create key"),
    "openrouter": ("https://openrouter.ai/settings/keys", "Keys, then Create API key"),
    "minimax": ("https://platform.minimax.io/console/access", "API keys, then Create new key"),
    "kimi-code": ("https://www.kimi.com/code/console", "API keys, then Create (a Moonshot platform key works too)"),
    "opencode-go": (GO_KEY_PAGE, "API keys, then Create API key (keep Models only)"),
    "deepseek": ("https://platform.deepseek.com", "API keys, then Create new API key"),
    "gemini": ("https://aistudio.google.com/api-keys", "Create API key"),
    "xai": ("https://console.x.ai", "API Keys, then Create API Key"),
    "mistral": ("https://console.mistral.ai/api-keys", "API keys, then Create new key"),
    "groq": ("https://console.groq.com/keys", "API Keys, then Create API Key"),
    "zai": ("https://z.ai/model-api", "Sign in, then API Keys, then Create a new API key"),
    "qwen": ("https://www.alibabacloud.com/help/en/model-studio/get-api-key", "Model Studio, then API Key, then Create API Key"),
    "meta": ("https://dev.meta.ai", "API keys, then Create API key"),
    "mimo": ("https://platform.xiaomimimo.com", "API Keys, then Create API Key"),
    "together": ("https://api.together.ai/settings/api-keys", "Settings, then API Keys"),
    "fireworks": ("https://app.fireworks.ai/settings/users/api-keys", "API Keys, then Create API key"),
    "cerebras": ("https://cloud.cerebras.ai", "API Keys, then Generate API Key"),
}
_MASKED = re.compile(r"(?<!\S)\S*\*{3,}\S*")
# Gemini and xAI refuse a key with 400, not 401; their words say it is the key (any other 400 says nothing about it).
_REFUSED_400 = re.compile(r"api key not valid|incorrect api key", re.IGNORECASE)


def _message(body: str, key: str) -> str:
    """The provider's own words, without the key or a masked piece of it (OpenAI repeats the first and last letters)."""
    return _MASKED.sub("[key]", _provider_words(body, key))


def _ask(url: str, style: str, key: str, timeout: float) -> dict[str, Any]:
    headers = {"user-agent": "neyvia-key-check"}
    if style == "anthropic":
        headers.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
    elif style == "google":
        headers["x-goog-api-key"] = key
    else:
        headers["authorization"] = "Bearer " + key
    request = urllib.request.Request(url, method="GET", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed https provider URLs (or a proof's loopback)
            if json_answer(response.read(200_000)):
                return {"verdict": "ok", "status": response.status, "message": ""}
            return {"verdict": "unknown", "status": response.status, "message": NOT_THE_PROVIDER}
    except urllib.error.HTTPError as error:
        body = refusal_text(error)
        if body is None or web_page(body):
            return {"verdict": "unknown", "status": error.code, "message": NOT_THE_PROVIDER if body else BROKE_OFF}
        said = "refused" if error.code == 400 and _REFUSED_400.search(body) else verdict(error.code, body)
        return {"verdict": said, "status": error.code, "message": _message(body, key)}
    except Exception as error:  # noqa: BLE001 - no answer says nothing about the key
        return {"verdict": "unknown", "status": 0, "message": why(error, url)}


def check_key(provider: str, key: str, *, endpoints: list[tuple[str, str]] | None = None, timeout: float = 12.0) -> dict[str, Any]:
    """The free check for one key. Returns verdict, HTTP status, the provider's own words and which endpoint answered
    (``endpoint``: its position, 0 = the first one, so MiniMax's 1 = mainland); never the key."""
    if not key:
        return {"verdict": "missing", "status": 0, "message": "No key.", "endpoint": -1}
    answers = []
    for index, (url, style) in enumerate(endpoints if endpoints is not None else ENDPOINTS[provider]):
        answer = {**_ask(url, style, key, timeout), "endpoint": index}
        if answer["verdict"] in {"ok", "expired"}:
            return answer
        answers.append(answer)
    if answers and all(row["verdict"] == "refused" for row in answers):
        return answers[0]
    return next((row for row in answers if row["verdict"] == "unknown"), {"verdict": "unknown", "status": 0, "message": "", "endpoint": -1})
