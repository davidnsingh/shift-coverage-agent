"""The keyword-rules baseline: what the documents claim must be what the rules score today.

Scored the way a live model is: the agent's own checks and confidence limit are applied first.
"""
import csv
import re
from pathlib import Path

import pytest

from calloff_agent import live
from calloff_agent.llm import MockLLM

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def baseline():
    with live.LABELS.open(encoding="utf-8-sig", newline="") as f:
        return live.score(list(csv.DictReader(f)), live.read_as_agent(MockLLM()))


@pytest.mark.parametrize("path", ["README.md", "docs/evaluation.md"])
def test_documents_state_the_keyword_score_and_its_caveat(path, baseline):
    text = (ROOT / path).read_text(encoding="utf-8")
    rows = [line for line in text.splitlines() if line.startswith("| Keyword rules")]
    assert len(rows) == 1, f"{path} needs one 'Keyword rules' table row"
    right, total = baseline["right"], baseline["total"]
    missed, emergencies = len(baseline["missed_emergencies"]), baseline["by_intent"]["emergency"][1]
    assert re.findall(r"(\d+) of (\d+)", rows[0]) == [(str(right), str(total)), (str(missed), str(emergencies))]
    assert f"({right / total:.0%})" in rows[0]
    assert "written to avoid" in text and "exaggerates the gap" in text      # never the score without its caveat


def test_documents_state_how_often_the_rules_give_up(baseline):
    text = (ROOT / "docs/evaluation.md").read_text(encoding="utf-8")
    right_unclear, labeled_unclear = baseline["by_intent"]["unclear"]
    read_unclear = right_unclear + sum(n for (_, got), n in baseline["mix_ups"].items() if got == "unclear")
    assert f'"unclear" for {read_unclear} of the {baseline["total"]}' in text
    assert f"{right_unclear} of their {baseline['right']} correct" in text
    assert f"{labeled_unclear} messages are labeled unclear" in text


def test_the_license_is_mit():
    text = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert text.startswith("MIT License\n\nCopyright (c) 2026 David Singh\n")
    assert "[MIT](LICENSE)" in (ROOT / "README.md").read_text(encoding="utf-8")
