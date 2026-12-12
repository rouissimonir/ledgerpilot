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


# Global cross-Region inference profile for Amazon Nova 2 Lite, usable with Converse.
DEFAULT_BEDROCK_MODEL_ID = "global.amazon.nova-2-lite-v1:0"


class BedrockModel:
    """Calls one Bedrock model through the Converse API. Credentials come from the AWS profile or
    the default credential chain; none is ever passed in, stored, or printed here."""

    def __init__(
        self,
        model_id: str,
        region: str = "",
        profile: str = "",
        guardrail_id: str = "",
        guardrail_version: str = "",
        client: Any | None = None,
    ) -> None:
        self.model_id = model_id
        self.region = region
        self.profile = profile
        self.guardrail_id = guardrail_id
        self.guardrail_version = guardrail_version
        self._client = client
        self.calls: list[dict[str, Any]] = []
        # The Converse stopReason of the last call, or None when the call never returned.
        self.last_stop_reason: str | None = None

    def __repr__(self) -> str:
        return (
            f"BedrockModel(model_id={self.model_id!r}, region={self.region!r}, "
            f"profile={self.profile!r}, guardrail_id={self.guardrail_id!r})"
        )

    def _bedrock(self) -> Any:
        if self._client is None:
            import boto3  # optional dependency: uv sync --group bedrock

            session = boto3.Session(profile_name=self.profile or None, region_name=self.region or None)
            self._client = session.client("bedrock-runtime")
        return self._client

    def rationale(self, finding: dict[str, Any]) -> str:
        self.calls.append(finding)
        self.last_stop_reason = None
        request: dict[str, Any] = {
            "modelId": self.model_id,
            "messages": [{"role": "user", "content": [{"text": finding_prompt(finding)}]}],
            "inferenceConfig": {"maxTokens": 120, "temperature": 0},
        }
        if self.guardrail_id:
            request["guardrailConfig"] = {
                "guardrailIdentifier": self.guardrail_id,
                "guardrailVersion": self.guardrail_version or "DRAFT",
            }
        response = self._bedrock().converse(**request)
        stop = response.get("stopReason")
        self.last_stop_reason = stop
        if stop in ("guardrail_intervened", "content_filtered"):
            raise RuntimeError(stop)
        blocks = response["output"]["message"]["content"]
        return "".join(block["text"] for block in blocks if block.get("text")).strip()


def model_from_env(
    env: Mapping[str, str] | None = None, http: httpx.Client | None = None
) -> HttpRationaleModel | BedrockModel | None:
    """BEDROCK_MODEL_ID wins, then the first configured provider key; with only AWS_PROFILE set the
    default Bedrock model is used; otherwise no model (the template is used)."""
    env = os.environ if env is None else env
    bedrock_id = env.get("BEDROCK_MODEL_ID", "").strip()
    if bedrock_id:
        return _bedrock_from_env(env, bedrock_id)
    for provider, names, default_model in PROVIDERS:
        for name in names:
            key = env.get(name, "").strip()
            if key:
                model = env.get("LEDGERPILOT_MODEL", "").strip() or default_model
                return HttpRationaleModel(provider, key, model, URLS[provider], http=http)
    if env.get("AWS_PROFILE", "").strip():
        return _bedrock_from_env(env, DEFAULT_BEDROCK_MODEL_ID)
    return None


def _bedrock_from_env(env: Mapping[str, str], model_id: str) -> BedrockModel:
    return BedrockModel(
        model_id,
        region=env.get("AWS_REGION", "").strip(),
        profile=env.get("AWS_PROFILE", "").strip(),
        guardrail_id=env.get("BEDROCK_GUARDRAIL_ID", "").strip(),
        guardrail_version=env.get("BEDROCK_GUARDRAIL_VERSION", "").strip(),
    )
