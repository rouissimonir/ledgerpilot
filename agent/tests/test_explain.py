import json
from pathlib import Path

import httpx
import pytest

from ledgerpilot_agent import cli
from ledgerpilot_agent.explain import Explanation, explain, explain_finding, template
from ledgerpilot_agent.model import HttpRationaleModel, StubModel, finding_prompt, model_from_env

FIXTURE = Path(__file__).resolve().parents[1] / "evals" / "fixtures" / "snapshot-v1.json"

FINDING = {
    "type": "MISSING_ENTRY",
    "accountCodes": ["2000", "1000"],
    "amountMinor": 12000,
    "currency": "USD",
    "evidence": {"transactionIds": [], "sourceDocumentIds": ["20000000-0000-4000-8000-000000000010"]},
    "description": "should never reach a prompt",
}


def http_model(handler, provider="openai"):
    urls = {"openai": "https://model.test/chat", "anthropic": "https://model.test/messages",
            "gemini": "https://model.test/{model}:generateContent", "groq": "https://model.test/chat"}
    http = httpx.Client(transport=httpx.MockTransport(handler))
    return HttpRationaleModel(provider, "sk-secret-123", "test-model", urls[provider], http=http)


def test_no_key_means_no_model():
    assert model_from_env({}) is None
    assert model_from_env({"OPENAI_API_KEY": "  "}) is None


def test_first_key_wins_and_repr_hides_it():
    model = model_from_env({"ANTHROPIC_API_KEY": "ak-secret", "OPENAI_API_KEY": "sk-secret"})
    assert model.provider == "openai"
    assert "sk-secret" not in repr(model)
    assert "ak-secret" not in repr(model)
    assert model_from_env({"GOOGLE_API_KEY": "g", "GROQ_API_KEY": "q"}).provider == "gemini"
    assert model_from_env({"GROQ_API_KEY": "q"}).provider == "groq"


def test_prompt_carries_only_the_finding_fields():
    prompt = finding_prompt(FINDING)
    assert "MISSING_ENTRY" in prompt and "2000" in prompt and "1000" in prompt and "12000" in prompt
    assert "USD" in prompt and "20000000-0000-4000-8000-000000000010" in prompt
    assert "should never reach a prompt" not in prompt
    assert "description" not in prompt
    assert "one sentence" in prompt.lower()


def test_openai_200_is_parsed_and_the_key_is_sent_as_a_header():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": " MISSING_ENTRY on 2000 and 1000 for 12000 USD. "}}]})

    result = explain_finding(FINDING, http_model(handler))
    assert result == Explanation("MISSING_ENTRY on 2000 and 1000 for 12000 USD.", "model")
    assert seen[0].headers["authorization"] == "Bearer sk-secret-123"
    assert "should never reach a prompt" not in seen[0].content.decode()


@pytest.mark.parametrize("provider,body", [
    ("anthropic", {"content": [{"type": "text", "text": "MISSING_ENTRY on 2000 and 1000."}]}),
    ("gemini", {"candidates": [{"content": {"parts": [{"text": "MISSING_ENTRY on 2000 and 1000."}]}}]}),
])
def test_other_providers_are_parsed(provider, body):
    model = http_model(lambda request: httpx.Response(200, json=body), provider)
    assert explain(FINDING, model) == "MISSING_ENTRY on 2000 and 1000."


def test_server_error_falls_back_without_leaking_the_key():
    model = http_model(lambda request: httpx.Response(500, text="boom sk-secret-123"))
    with pytest.raises(RuntimeError) as error:
        model.rationale(FINDING)
    assert str(error.value) == "openai returned 500"
    result = explain_finding(FINDING, model)
    assert result.text == template(FINDING) and result.source == "template"


def test_connect_error_and_blank_text_fall_back():
    def refuse(request):
        raise httpx.ConnectError("refused", request=request)

    assert explain_finding(FINDING, http_model(refuse)).source == "template"
    blank = http_model(lambda request: httpx.Response(200, json={"choices": [{"message": {"content": "  "}}]}))
    assert explain_finding(FINDING, blank) == Explanation(template(FINDING), "template")


def test_cli_explain_with_a_model(capsys):
    code = cli.main(["explain", "--type", "MISSING_ENTRY", "--file", str(FIXTURE)], model=StubModel())
    assert code == 0
    row = json.loads(capsys.readouterr().out)
    assert row == {"type": "MISSING_ENTRY", "accountCodes": ["2000", "1000"], "amountMinor": 12000,
                   "currency": "USD", "rationale": "MISSING_ENTRY flagged by the scanner rule.", "source": "model"}


def test_cli_explain_without_a_key_uses_the_template(capsys, monkeypatch):
    monkeypatch.setattr(cli, "model_from_env", lambda: None)
    code = cli.main(["explain", "--type", "MISSING_ENTRY", "--file", str(FIXTURE)])
    out = capsys.readouterr()
    assert code == 0
    row = json.loads(out.out)
    assert row["source"] == "template"
    assert row["rationale"] == "MISSING_ENTRY on 2000, 1000 for 12000 USD"


def test_cli_explain_reports_a_failed_call(capsys):
    class Broken:
        def rationale(self, finding):
            raise RuntimeError("down")

    assert cli.main(["explain", "--type", "MISSING_ENTRY", "--file", str(FIXTURE)], model=Broken()) == 0
    out = capsys.readouterr()
    assert json.loads(out.out)["source"] == "template"
    assert "model call failed; using template (RuntimeError)" in out.err
