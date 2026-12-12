import json
import sys
from pathlib import Path

import pytest

from ledgerpilot_agent.explain import Explanation, explain_finding, template
from ledgerpilot_agent.model import (
    DEFAULT_BEDROCK_MODEL_ID,
    BedrockModel,
    HttpRationaleModel,
    StubModel,
    finding_prompt,
    model_from_env,
)
from ledgerpilot_agent.scan import scan

FIXTURE = Path(__file__).resolve().parents[1] / "evals" / "fixtures" / "snapshot-v1.json"

FINDING = {
    "type": "MISSING_ENTRY",
    "accountCodes": ["2000", "1000"],
    "amountMinor": 12000,
    "currency": "USD",
    "evidence": {"transactionIds": [], "sourceDocumentIds": ["20000000-0000-4000-8000-000000000010"]},
    "description": "should never reach a prompt",
}


class FakeConverse:
    """Stands in for the bedrock-runtime client. Records requests and returns a canned reply."""

    def __init__(self, text="MISSING_ENTRY on 2000, 1000 for 12000 USD.", stop="end_turn", error=None, content=None):
        self.requests: list[dict] = []
        self.text = text
        self.stop = stop
        self.error = error
        self.content = content

    def converse(self, **request):
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        content = self.content if self.content is not None else [{"text": self.text}]
        return {"output": {"message": {"content": content}}, "stopReason": self.stop}


def test_converse_reply_is_parsed_and_only_the_finding_prompt_is_sent():
    client = FakeConverse(content=[{"reasoningContent": {}}, {"text": " First. "}, {"text": "Second. "}])
    model = BedrockModel("test-model", client=client)
    assert model.rationale(FINDING) == "First. Second."
    assert model.calls == [FINDING]
    (request,) = client.requests
    assert request["modelId"] == "test-model"
    assert request["messages"] == [{"role": "user", "content": [{"text": finding_prompt(FINDING)}]}]
    assert request["inferenceConfig"] == {"maxTokens": 120, "temperature": 0}
    assert "should never reach a prompt" not in json.dumps(request)


def test_guardrail_config_is_sent_only_when_an_id_is_set():
    plain = FakeConverse()
    BedrockModel("m", client=plain).rationale(FINDING)
    assert "guardrailConfig" not in plain.requests[0]

    guarded = FakeConverse()
    BedrockModel("m", guardrail_id="gr-1", client=guarded).rationale(FINDING)
    assert guarded.requests[0]["guardrailConfig"] == {"guardrailIdentifier": "gr-1", "guardrailVersion": "DRAFT"}

    versioned = FakeConverse()
    BedrockModel("m", guardrail_id="gr-1", guardrail_version="3", client=versioned).rationale(FINDING)
    assert versioned.requests[0]["guardrailConfig"]["guardrailVersion"] == "3"


@pytest.mark.parametrize("stop", ["guardrail_intervened", "content_filtered"])
def test_a_blocked_reply_stores_the_template(stop):
    model = BedrockModel("m", client=FakeConverse(stop=stop))
    with pytest.raises(RuntimeError, match=stop):
        model.rationale(FINDING)
    assert explain_finding(FINDING, model) == Explanation(template(FINDING), "template", "RuntimeError")


def test_a_client_error_stores_the_template():
    model = BedrockModel("m", client=FakeConverse(error=ConnectionError("no route")))
    assert explain_finding(FINDING, model) == Explanation(template(FINDING), "template", "ConnectionError")


def test_a_reply_citing_another_amount_stores_the_template():
    model = BedrockModel("m", client=FakeConverse(text="MISSING_ENTRY on 2000, 1000 for 99999 USD."))
    assert explain_finding(FINDING, model) == Explanation(template(FINDING), "template")


def test_a_good_reply_is_stored_as_model_text():
    model = BedrockModel("m", client=FakeConverse())
    assert explain_finding(FINDING, model) == Explanation("MISSING_ENTRY on 2000, 1000 for 12000 USD.", "model")
    assert model.last_stop_reason == "end_turn"


def test_the_stop_reason_is_kept_when_the_guardrail_blocks():
    model = BedrockModel("m", guardrail_id="gr-1", client=FakeConverse(stop="guardrail_intervened"))
    explain_finding(FINDING, model)
    assert model.last_stop_reason == "guardrail_intervened"
    model._client = FakeConverse(error=ConnectionError("no route"))
    explain_finding(FINDING, model)
    assert model.last_stop_reason is None


def test_boto3_is_not_needed_until_the_first_call(monkeypatch):
    monkeypatch.setitem(sys.modules, "boto3", None)  # makes `import boto3` raise ImportError
    model = BedrockModel("m", profile="dev", region="eu-west-1")
    assert "boto3" not in repr(model)
    with pytest.raises(ImportError):
        model.rationale(FINDING)


def test_default_model_is_a_global_inference_profile():
    assert DEFAULT_BEDROCK_MODEL_ID.startswith("global.")


def test_bedrock_model_id_beats_an_api_key():
    env = {"BEDROCK_MODEL_ID": "us.example-model-v1:0", "OPENAI_API_KEY": "sk-secret", "AWS_REGION": "eu-west-1",
           "AWS_PROFILE": "dev", "BEDROCK_GUARDRAIL_ID": "gr-1", "BEDROCK_GUARDRAIL_VERSION": "2"}
    model = model_from_env(env)
    assert isinstance(model, BedrockModel)
    assert (model.model_id, model.region, model.profile) == ("us.example-model-v1:0", "eu-west-1", "dev")
    assert (model.guardrail_id, model.guardrail_version) == ("gr-1", "2")
    assert "sk-secret" not in repr(model)


def test_an_api_key_with_only_a_profile_stays_with_the_api_key():
    model = model_from_env({"OPENAI_API_KEY": "sk-secret", "AWS_PROFILE": "dev"})
    assert isinstance(model, HttpRationaleModel)
    assert model.provider == "openai"


def test_a_profile_alone_selects_the_default_model():
    model = model_from_env({"AWS_PROFILE": "dev", "AWS_REGION": "eu-west-1"})
    assert isinstance(model, BedrockModel)
    assert (model.model_id, model.profile, model.region) == (DEFAULT_BEDROCK_MODEL_ID, "dev", "eu-west-1")
    assert model.guardrail_id == ""


def test_blank_settings_mean_no_bedrock_model():
    assert model_from_env({"BEDROCK_MODEL_ID": "  ", "AWS_PROFILE": " "}) is None
    assert model_from_env({"AWS_REGION": "eu-west-1"}) is None


def test_repr_has_no_credentials():
    env = {"BEDROCK_MODEL_ID": "m", "AWS_ACCESS_KEY_ID": "AKIASECRET", "AWS_SECRET_ACCESS_KEY": "topsecret",
           "AWS_SESSION_TOKEN": "tok-secret"}
    text = repr(model_from_env(env))
    for secret in ("AKIASECRET", "topsecret", "tok-secret"):
        assert secret not in text


def test_scan_output_is_the_same_before_and_after_explaining():
    snapshot = json.loads(FIXTURE.read_text())
    before = [finding.to_dict() for finding in scan(snapshot)]
    assert before
    for model in (StubModel(), BedrockModel("m", client=FakeConverse())):
        for finding in before:
            explain_finding(finding, model)
        assert [finding.to_dict() for finding in scan(snapshot)] == before
