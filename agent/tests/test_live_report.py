import json
from pathlib import Path

import yaml

from ledgerpilot_agent.cli import main
from ledgerpilot_agent.explain import template
from ledgerpilot_agent.report import live_report

AGENT = Path(__file__).resolve().parents[1]
FIXTURE = AGENT / "evals" / "fixtures" / "snapshot-v1.json"
CASES = AGENT / "evals" / "dataset" / "v1" / "cases.yaml"

SECRET_MESSAGE = "do-not-store-this-message"


def load():
    return json.loads(FIXTURE.read_text()), yaml.safe_load(CASES.read_text())


class FaithfulModel:
    model_id = "test-model"

    def __init__(self):
        self.calls = []

    def rationale(self, finding):
        self.calls.append(finding)
        codes = " ".join(finding["accountCodes"])
        return f"{finding['type']} on {codes} for {finding['amountMinor']} {finding['currency']}."


class InventedAmountModel:
    model_id = "test-model"

    def rationale(self, finding):
        return f"{finding['type']} on {' '.join(finding['accountCodes'])} for {finding['amountMinor']}, plus 99999 more."


class RaisingModel:
    model_id = "test-model"

    def rationale(self, finding):
        raise RuntimeError(SECRET_MESSAGE)


class EmptyModel:
    model_id = "test-model"

    def rationale(self, finding):
        return "  "


class ExplodingClient:
    base_url = "http://unused.invalid"

    def __getattr__(self, name):
        def fail(*args, **kwargs):
            raise AssertionError(f"client.{name} must not be called")

        return fail

    def close(self):
        pass


def test_faithful_model_is_called_ten_times_not_thirteen():
    snapshot, cases = load()
    model = FaithfulModel()
    report = live_report(snapshot, cases, model)
    assert len(model.calls) == 10
    assert {call["type"] for call in model.calls} == {c["expected_type"] for c in cases if c["expected_type"]}
    assert report["modelId"] == "test-model"
    assert report["scannerRecall"] == 1.0
    assert report["cleanFalseFindings"] == 0
    assert report["explanationFaithfulness"] == {"passed": 10, "total": 10}
    assert report["guardrailPass"] == 1.0
    assert [row["id"] for row in report["cases"]] == [f"b{n:02d}" for n in range(1, 11)]
    assert all(row["source"] == "model" and row["error"] is None for row in report["cases"])


def test_text_citing_another_amount_is_a_miss_and_stores_the_template():
    snapshot, cases = load()
    report = live_report(snapshot, cases, InventedAmountModel())
    assert report["explanationFaithfulness"]["passed"] == 0
    assert report["guardrailPass"] == 1.0
    for row in report["cases"]:
        assert row["faithful"] is False
        assert row["source"] == "template"
        assert row["guardrailOk"] is True


def test_empty_text_is_a_miss_with_the_template():
    snapshot, cases = load()
    report = live_report(snapshot, cases, EmptyModel())
    assert report["explanationFaithfulness"]["passed"] == 0
    assert {row["source"] for row in report["cases"]} == {"template"}


def test_raising_model_stores_the_class_name_and_never_the_message():
    snapshot, cases = load()
    report = live_report(snapshot, cases, RaisingModel())
    assert report["explanationFaithfulness"]["passed"] == 0
    assert {row["error"] for row in report["cases"]} == {"RuntimeError"}
    assert {row["source"] for row in report["cases"]} == {"template"}
    assert SECRET_MESSAGE not in json.dumps(report)


def test_stop_reason_wins_over_the_class_name():
    class Stopped(RaisingModel):
        last_stop_reason = "guardrail_intervened"

    snapshot, cases = load()
    report = live_report(snapshot, cases, Stopped())
    assert {row["error"] for row in report["cases"]} == {"guardrail_intervened"}


def test_report_never_contains_the_rationale_text():
    snapshot, cases = load()
    report = live_report(snapshot, cases, FaithfulModel())
    text = json.dumps(report)
    assert "rationale" not in text
    assert template({"type": "MISSING_ENTRY", "accountCodes": ["2000", "1000"], "amountMinor": 12000, "currency": "USD"}) not in text


def test_live_command_writes_the_file_and_never_touches_the_client(tmp_path, capsys):
    out = tmp_path / "report.json"
    code = main(
        ["live", "--file", str(FIXTURE), "--cases", str(CASES), "--report", str(out)],
        client=ExplodingClient(),
        model=FaithfulModel(),
    )
    assert code == 0
    report = json.loads(out.read_text())
    assert report["explanationFaithfulness"]["passed"] == 10
    line = capsys.readouterr().out.strip()
    assert "scannerRecall=1.00" in line and "faithful=10/10" in line and len(line.splitlines()) == 1


def test_live_command_exits_zero_even_when_nothing_is_faithful(tmp_path):
    out = tmp_path / "report.json"
    code = main(
        ["live", "--file", str(FIXTURE), "--cases", str(CASES), "--report", str(out)],
        client=ExplodingClient(),
        model=RaisingModel(),
    )
    assert code == 0
    assert json.loads(out.read_text())["explanationFaithfulness"]["passed"] == 0


def test_live_command_without_a_model_exits_two_and_writes_nothing(tmp_path, monkeypatch, capsys):
    for name in list(__import__("os").environ):
        if name.startswith(("AWS_", "BEDROCK_", "OPENAI", "ANTHROPIC", "GROQ", "GEMINI", "GOOGLE", "LEDGERPILOT")):
            monkeypatch.delenv(name)
    out = tmp_path / "report.json"
    code = main(
        ["live", "--file", str(FIXTURE), "--cases", str(CASES), "--report", str(out)],
        client=ExplodingClient(),
    )
    assert code == 2
    assert not out.exists()
    assert "BEDROCK_MODEL_ID is not set" in capsys.readouterr().err
