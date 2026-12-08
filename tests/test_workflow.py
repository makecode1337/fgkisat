"""Static checks of the publish workflow. It handles the Integration code, so the parts that
keep the code safe are guarded here against later edits.

Needs PyYAML, which comes with the server group (uvicorn[standard]); skipped without it.
"""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "publish.yml"
TEXT = WORKFLOW.read_text(encoding="utf-8")
WF = yaml.safe_load(TEXT)
TRIGGERS = WF.get("on", WF.get(True))  # YAML 1.1 reads the key "on" as true
BUILD = WF["jobs"]["build"]["steps"]
NAMES = [s.get("name") for s in BUILD]
needs_bash = pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not installed")


def bash(script: str, cwd: Path, **env: str) -> subprocess.CompletedProcess:
    """Run a step's script as the runner does (bash -e), with only these variables set."""
    return subprocess.run(
        ["bash", "--noprofile", "--norc", "-e", "-c", script],
        cwd=cwd, env={"PATH": os.environ["PATH"], **env}, capture_output=True, text=True, timeout=30,
    )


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


def test_no_expression_is_written_into_a_script():
    """Values reach the scripts through env only, so none can inject shell code."""
    for job in WF["jobs"].values():
        for step in job["steps"]:
            assert "${{" not in step.get("run", ""), step.get("name")


def test_first_run_is_a_switch_that_is_off_by_default():
    first_run = TRIGGERS["workflow_dispatch"]["inputs"]["first_run"]
    assert first_run["type"] == "boolean" and first_run["default"] is False


@needs_bash
def test_the_build_runs_on_the_main_branch_only(tmp_path):
    """The fetch state is cached per branch: a run elsewhere would not know of the main branch's
    last request to Metrix, nor leave its own for the main branch."""
    guard = BUILD[0]
    assert guard["name"] == "Require the main branch" and "env" not in guard
    assert bash(guard["run"], tmp_path, GITHUB_REF="refs/heads/main").returncode == 0
    for ref in ("refs/heads/review", "refs/heads/main-2", "refs/tags/main", "refs/pull/1/merge", ""):
        r = bash(guard["run"], tmp_path, GITHUB_REF=ref)
        assert r.returncode != 0 and r.stdout.startswith("::error::"), ref
    r = bash(guard["run"], tmp_path)  # not set at all
    assert r.returncode != 0


@needs_bash
def test_a_fetch_needs_the_stored_state_or_a_first_run(tmp_path):
    """Without data/app.db the time of the last request is not known: no fetch, unless the run
    was started by hand as the first one."""
    guard = BUILD[NAMES.index("Require the fetch state")]
    assert NAMES.index("Restore fetch state") < BUILD.index(guard) < NAMES.index("Fetch competitions and build the site")
    assert guard["env"] == {"FIRST_RUN": "${{ inputs.first_run }}"}
    script = guard["run"]
    # A scheduled run has no inputs; a run by hand has the switch on or off.
    for env in ({}, {"FIRST_RUN": ""}, {"FIRST_RUN": "false"}, {"FIRST_RUN": "True"}):
        r = bash(script, tmp_path, **env)
        assert r.returncode != 0 and r.stdout.startswith("::error::"), env
    assert bash(script, tmp_path, FIRST_RUN="true").returncode == 0
    # Cached answers alone do not tell when the last request went out.
    (tmp_path / "data" / "cache").mkdir(parents=True)
    (tmp_path / "data" / "cache" / "x.body").write_text("[]")
    assert bash(script, tmp_path).returncode != 0
    (tmp_path / "data" / "app.db").write_bytes(b"")
    for env in ({}, {"FIRST_RUN": "false"}, {"FIRST_RUN": "true"}):
        assert bash(script, tmp_path, **env).returncode == 0, env
