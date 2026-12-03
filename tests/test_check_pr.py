"""scripts/check_pr.py (the rules about the pull request itself, run by the hook before `gh pr create`) on made-up commands."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("check_pr", ROOT / "scripts" / "check_pr.py")
cp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cp)

RISK = "## Risk\n\nWhat changed: x. How it was checked: check.sh: all passed (abc).\n"


def test_reading_the_command():
    assert cp.parse("gh pr create --base dev --title 'T' --body-file /tmp/b.md") == ("dev", None, "/tmp/b.md")
    assert cp.parse("cd /repo && gh pr create -B dev -t T -b 'Risk: none' && echo ok") == ("dev", "Risk: none", None)
    assert cp.parse("gh pr create --base=main --body=x") == ("main", "x", None)
    heredoc = "gh pr create --base dev --title T --body \"$(cat <<'EOF'\n## Risk\nsmall\nEOF\n)\""
    assert cp.parse(heredoc) == ("dev", "## Risk\nsmall", None)
    assert cp.parse("gh pr create --fill") == (None, None, None)


def test_a_good_pull_request_passes():
    assert cp.problems("chore/x", "dev", RISK, ["quantlab/engine/loop.py"], pushed=True, merged=False) == []
    assert cp.problems("dev", "main", None, [], pushed=True, merged=False) == []           # the release


def test_each_rule():
    def one(**kw):
        args = {"branch": "fix/y", "base": "dev", "body": RISK, "changed": [], "pushed": True, "merged": False} | kw
        got = cp.problems(**args)
        assert len(got) == 1, got
        return got[0]
    assert "--base dev" in one(base=None)
    assert "--base dev" in one(base="main")
    assert "feature/<topic>" in one(branch="my-work")
    assert "start with Risk" in one(body="Summary\n\nRisk: none")
    assert "no body" in one(body=None)
    assert "not pushed" in one(pushed=False)
    assert "already merged" in one(merged=True)
    assert "outputs.py" in one(changed=["quantlab/live/outputs.py"])
    assert "budget" in one(changed=["tests/perf_budget.json"])
    assert "golden" in one(changed=["tests/engine/golden/long_12m.json"])
    assert "migration" in one(changed=["sql/049_x.sql"])
    assert cp.problems("fix/y", "dev", RISK + "Adds migration 049.", ["sql/049_x.sql"], True, False) == []
    assert cp.problems("fix/y", "dev", "**Risk**\n" + "budget raised: why", ["tests/perf_budget.json"], True, False) == []
