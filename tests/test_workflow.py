"""Static checks of the publish workflow. It handles the Integration code, so the parts that
keep the code safe are guarded here against later edits.

Needs PyYAML, which comes with the server group (uvicorn[standard]); skipped without it.
"""

import re
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "publish.yml"
TEXT = WORKFLOW.read_text(encoding="utf-8")
WF = yaml.safe_load(TEXT)
TRIGGERS = WF.get("on", WF.get(True))  # YAML 1.1 reads the key "on" as true
BUILD = WF["jobs"]["build"]["steps"]


def test_no_pull_request_triggers():
    """Code from a pull request must never run where the secret is available."""
    assert set(TRIGGERS) == {"schedule", "workflow_dispatch"}


def test_every_action_is_pinned_to_a_commit():
    uses = [s["uses"] for job in WF["jobs"].values() for s in job["steps"] if "uses" in s]
    assert uses
    for u in uses:
        assert re.fullmatch(r"[\w.-]+(/[\w.-]+)+@[0-9a-f]{40}", u), u


def test_the_secret_is_given_to_single_steps_only():
    assert set(re.findall(r"secrets\.(\w+)", TEXT)) == {"METRIX_INTEGRATION_CODE"}
    assert "secrets." not in str({k: v for k, v in WF.items() if k != "jobs"})
    for name, job in WF["jobs"].items():
        assert "secrets." not in str({k: v for k, v in job.items() if k != "steps"}), name
        for step in job["steps"]:
            outside_env = {k: v for k, v in step.items() if k != "env"}
            assert "secrets." not in str(outside_env), (name, step.get("name"))


def test_permissions_stay_narrow():
    assert WF["permissions"] == {"contents": "read"}
    assert "permissions" not in WF["jobs"]["build"]
    assert WF["jobs"]["deploy"]["permissions"] == {"pages": "write", "id-token": "write"}


def test_checkout_does_not_keep_the_token():
    (checkout,) = [s for s in BUILD if s.get("uses", "").startswith("actions/checkout@")]
    assert checkout["with"]["persist-credentials"] is False


def test_the_fetch_step_stores_no_comments():
    (fetch,) = [s for s in BUILD if "app.export" in str(s.get("run", ""))]
    assert fetch["env"]["STORE_COMMENTS"] == "false"


def test_the_cache_is_saved_only_after_the_leak_check():
    (check,) = [s for s in BUILD if s.get("id") == "no-code"]
    assert check["if"] == "always()" and "grep" in check["run"]
    (save,) = [s for s in BUILD if s.get("uses", "").startswith("actions/cache/save@")]
    assert "steps.no-code.outcome == 'success'" in save["if"]
    assert BUILD.index(check) < BUILD.index(save)
