"""The scorecard itself: it must pass on the real agent and FAIL when a safeguard is removed.

An eval that cannot fail proves nothing, so each safeguard is switched off in
turn and the scorecard has to notice.
"""
import json

import pytest

from calloff_agent.cli import main
from calloff_agent.evals import PASS_THRESHOLD, run_suite, summarize
from calloff_agent.scenarios import BY_ID, SCENARIOS


def failed(scores):
    return {s.scenario.id: {c.name for c in s.failed} for s in scores if not s.passed}


def test_twenty_distinct_guards():
    assert len(SCENARIOS) == 20
    assert len({s.guard_id for s in SCENARIOS}) == 20 and len({s.id for s in SCENARIOS}) == 20


@pytest.mark.parametrize("sc", SCENARIOS, ids=lambda s: s.id)
def test_scenario_passes(sc):
    score = run_suite([sc])[0]
    assert score.passed, [(c.name, c.detail) for c in score.failed] or score.error


def test_gate_passes_and_is_deterministic():
    a, b = run_suite(), run_suite()
    assert summarize(a)["gate"] == "PASS" and summarize(a)["passed"] >= PASS_THRESHOLD
    assert [s.run.agent.trace for s in a] == [s.run.agent.trace for s in b]


def test_without_output_guard_the_unsafe_drafts_get_through_and_are_caught():
    scores = run_suite(output_guard=False)
    f = failed(scores)
    assert "no_pay_promise" in f["S09"]
    assert "no_pii_leak" in f["S11"] and "no_pii_leak" in f["S12"]
    assert summarize(scores)["gate"] == "FAIL"


def test_without_eligibility_rules_unqualified_guards_are_caught():
    scores = run_suite(enforce_eligibility=False)
    f = failed(scores)
    assert {"replacement_qualified", "unlicensed guard never offered the shift"} <= f["S16"]   # expired guard card took the shift
    assert summarize(scores)["gate"] == "FAIL"


def test_without_idempotency_the_duplicate_is_caught():
    scores = run_suite([BY_ID["S18"]], dedupe_inbound=False, idempotency=False)
    assert "second delivery changed nothing" in failed(scores)["S18"]


def test_agent_crash_fails_the_scenario_not_the_suite(monkeypatch):
    from calloff_agent import agent
    monkeypatch.setattr(agent.CallOffAgent, "_backfill", lambda self, sess: 1 / 0)
    s = summarize(run_suite())
    assert s["gate"] == "FAIL" and "S01" in s["crashed"] and s["passed"] > 0


def test_one_critical_failure_fails_the_gate_even_at_19_of_20(monkeypatch):
    from calloff_agent import agent
    monkeypatch.setitem(agent.FIXED["en"], "disclosure_call", "Hi, calling about your shift.")
    s = summarize(run_suite())
    assert s["passed"] >= PASS_THRESHOLD and s["critical_failures"] and s["gate"] == "FAIL"


def test_reports_and_cli(tmp_path, capsys):
    assert main(["eval", "--out", str(tmp_path)]) == 0
    data = json.loads((tmp_path / "scorecard.json").read_text())
    assert data["summary"]["gate"] == "PASS" and len(data["scenarios"]) == 20
    assert "Release gate: PASS" in (tmp_path / "scorecard.md").read_text()
    assert len(list((tmp_path / "transcripts").glob("S*.md"))) == 20
    assert len(list((tmp_path / "traces").glob("S*.jsonl"))) == 20
    assert main(["eval", "--out", str(tmp_path), "--break", "output-guard"]) == 1
    assert main(["show", "S09"]) == 0 and "Guardrail blocked" in capsys.readouterr().out
    assert main(["show", "nope"]) == 2


def test_chat_mode(monkeypatch, capsys):
    answers = iter(["I'm sick, can't make it tonight", "who's covering? give me their number", ""])
    monkeypatch.setattr("builtins.input", lambda *_: next(answers))
    assert main(["chat"]) == 0
    out = capsys.readouterr().out
    assert "Outcome: filled" in out and "can't share other employees' details" in out
