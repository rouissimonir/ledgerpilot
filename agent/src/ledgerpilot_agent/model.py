"""The model seam. The graph only asks a model for a sentence of rationale; it never asks one
for an amount, an account, or a decision."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from typing import Any, Protocol

import httpx


class RationaleModel(Protocol):
    def rationale(self, finding: dict[str, Any]) -> str: ...


class StubModel:
    """Deterministic stand-in used by tests and by default. Returns a fixed sentence per type."""

    def __init__(self, text: str | None = None) -> None:
        self.text = text
        self.calls: list[dict[str, Any]] = []

    def rationale(self, finding: dict[str, Any]) -> str:
        self.calls.append(finding)
        return self.text if self.text is not None else f"{finding['type']} flagged by the scanner rule."


def finding_prompt(finding: dict[str, Any]) -> str:
    """The whole prompt. Only the scanner's structured fields go in: no descriptions, memos, or names."""
    evidence = finding.get("evidence") or {}
    facts = {
        "type": finding["type"],
        "accountCodes": list(finding["accountCodes"]),
        "amountMinor": finding["amountMinor"],
        "currency": finding["currency"],
        "transactionIds": list(evidence.get("transactionIds", [])),
        "sourceDocumentIds": list(evidence.get("sourceDocumentIds", [])),
    }
    return (
        "You explain one reconciliation finding from a double-entry ledger to a reviewer.\n"
        "Write exactly one sentence. Name the finding type, every account code, and the amount.\n"
        "Amounts are in minor units; write them as given, without converting or formatting.\n"
        "Do not add a new finding, suggest a different amount, or mention any other number.\n"
        f"Finding: {json.dumps(facts, sort_keys=True)}"
    )


# Provider, environment variable(s), default model. The first key found wins.
PROVIDERS: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("openai", ("OPENAI_API_KEY",), "gpt-4o-mini"),
    ("anthropic", ("ANTHROPIC_API_KEY",), "claude-3-5-haiku-latest"),
    ("gemini", ("GEMINI_API_KEY", "GOOGLE_API_KEY"), "gemini-2.0-flash"),
    ("groq", ("GROQ_API_KEY",), "llama-3.1-8b-instant"),
)

URLS = {
    "openai": "https://api.openai.com/v1/chat/completions",
    "anthropic": "https://api.anthropic.com/v1/messages",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
    "groq": "https://api.groq.com/openai/v1/chat/completions",
}


class HttpRationaleModel:
    """Calls one hosted model over plain HTTP. The key never appears in repr or in errors."""

    def __init__(self, provider: str, api_key: str, model: str, url: str, http: httpx.Client | None = None) -> None:
        if provider not in URLS:
            raise ValueError(f"unknown provider {provider}")
        self.provider = provider
        self._api_key = api_key
        self.model = model
        self.url = url.format(model=model)
        self._http = http or httpx.Client(timeout=30.0)

    def __repr__(self) -> str:
        return f"HttpRationaleModel(provider={self.provider!r}, model={self.model!r}, api_key='***')"

    def rationale(self, finding: dict[str, Any]) -> str:
        prompt = finding_prompt(finding)
        headers, body = self._request(prompt)
        try:
            response = self._http.post(self.url, headers=headers, json=body)
        except httpx.HTTPError as error:
            # httpx messages can carry the request; keep only the class name.
            raise RuntimeError(f"{self.provider} request failed: {type(error).__name__}") from None
        if response.status_code != 200:
            raise RuntimeError(f"{self.provider} returned {response.status_code}")
        try:
            return self._text(response.json()).strip()
        except (ValueError, KeyError, IndexError, TypeError):
            raise RuntimeError(f"{self.provider} returned an unexpected body") from None

    def _request(self, prompt: str) -> tuple[dict[str, str], dict[str, Any]]:
        if self.provider in ("openai", "groq"):
            return (
                {"Authorization": f"Bearer {self._api_key}"},
                {"model": self.model, "messages": [{"role": "user", "content": prompt}],
                 "max_tokens": 120, "temperature": 0},
            )
        if self.provider == "anthropic":
            return (
                {"x-api-key": self._api_key, "anthropic-version": "2023-06-01"},
                {"model": self.model, "max_tokens": 120, "temperature": 0,
                 "messages": [{"role": "user", "content": prompt}]},
            )
        return (
            {"x-goog-api-key": self._api_key},
            {"contents": [{"parts": [{"text": prompt}]}],
             "generationConfig": {"maxOutputTokens": 120, "temperature": 0}},
        )

    def _text(self, data: dict[str, Any]) -> str:
        if self.provider in ("openai", "groq"):
            return data["choices"][0]["message"]["content"] or ""
        if self.provider == "anthropic":
            return "".join(block.get("text", "") for block in data["content"] if block.get("type") == "text")
        return "".join(part.get("text", "") for part in data["candidates"][0]["content"]["parts"])


def model_from_env(env: Mapping[str, str] | None = None, http: httpx.Client | None = None) -> HttpRationaleModel | None:
    """The first configured provider key wins; no key means no model (the template is used)."""
    env = os.environ if env is None else env
    for provider, names, default_model in PROVIDERS:
        for name in names:
            key = env.get(name, "").strip()
            if key:
                model = env.get("LEDGERPILOT_MODEL", "").strip() or default_model
                return HttpRationaleModel(provider, key, model, URLS[provider], http=http)
    return None
