from pathlib import Path

import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "eval-live.yml"

BANNED = (
    "pull_request:",
    "push:",
    "schedule:",
    "workflow_call:",
    "workflow_run:",
    "amazon.nova-2-lite-v1:0",
    "AKIA",
    "AWS_PROFILE",
    "id-token:",
)
REQUIRED = (
    "secrets.AWS_ACCESS_KEY_ID",
    "secrets.AWS_SECRET_ACCESS_KEY",
    "vars.BEDROCK_MODEL_ID",
    "vars.AWS_REGION",
    "agent/evals/last-report.json",
)


def test_workflow_dispatch_is_the_only_trigger():
    workflow = yaml.safe_load(WORKFLOW.read_text())
    # PyYAML reads the bare key `on` as True.
    triggers = workflow.get("on", workflow.get(True))
    assert list(triggers) == ["workflow_dispatch"]
    assert not (triggers["workflow_dispatch"] or {}).get("inputs")


def test_permissions_are_read_only():
    workflow = yaml.safe_load(WORKFLOW.read_text())
    assert workflow["permissions"] == {"contents": "read"}


def test_workflow_text_has_no_banned_strings():
    text = WORKFLOW.read_text()
    for banned in BANNED:
        assert banned not in text, banned


def test_workflow_references_the_secrets_and_variables():
    text = WORKFLOW.read_text()
    for required in REQUIRED:
        assert required in text, required
