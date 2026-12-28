"""Integrity of the labeled set and its guide: complete, well formed, and not leaked into other tests.

Whether a label is right is a human judgement; these cannot check that.
"""
import csv
import re
from pathlib import Path

import pytest

from calloff_agent.llm import INTENTS

ROOT = Path(__file__).resolve().parents[1]
CSV_PATH = ROOT / "data" / "labeled_messages.csv"
GUIDE_PATH = ROOT / "docs" / "labeling-guide.md"
COLUMNS = ["id", "message", "intent", "eta_minutes", "notes"]


def norm(text):
    """Lower-case words only, so punctuation or spacing can't hide a copy. Emoji-only text is kept as is."""
    return " ".join(re.findall(r"\w+", text.lower())) or text.strip()


@pytest.fixture(scope="module")
def rows():
    with CSV_PATH.open(encoding="utf-8-sig", newline="") as f:      # -sig: Excel adds a BOM
        reader = csv.DictReader(f)
        assert reader.fieldnames == COLUMNS
        return list(reader)


@pytest.fixture(scope="module")
def guide():
    return GUIDE_PATH.read_text(encoding="utf-8")


def guide_sections(guide):
    """{intent: body} for each '### `intent`' heading."""
    parts = re.split(r"^### `(\w+)`\s*$", guide, flags=re.M)
    return {name: re.split(r"^## ", body, flags=re.M)[0] for name, body in zip(parts[1::2], parts[2::2])}


def test_130_rows_with_sequential_ids(rows):
    assert [r["id"] for r in rows] == [f"m{n:03d}" for n in range(1, 131)]


def test_messages_are_present_and_distinct(rows):
    messages = [norm(r["message"]) for r in rows]
    assert all(messages)
    assert len(set(messages)) == len(messages)


def test_every_row_has_a_valid_label_and_every_intent_is_covered(rows):
    assert not [(r["id"], r["intent"]) for r in rows if r["intent"] not in INTENTS]
    assert {r["intent"] for r in rows} == INTENTS


def test_eta_is_whole_minutes_and_only_for_running_late(rows):
    for r in rows:
        if r["eta_minutes"]:
            assert r["intent"] == "running_late", r["id"]
            assert 0 <= int(r["eta_minutes"]) <= 720, r["id"]


def test_messages_survive_a_spreadsheet(rows):
    """A leading = + - @ would be run as a formula."""
    assert not [r["id"] for r in rows if r["message"][0] in "=+-@"]


def test_messages_are_not_copied_from_the_mock_tests_or_scenarios(rows):
    known = "\n".join((ROOT / p).read_text(encoding="utf-8")
                      for p in ("tests/test_llm.py", "tests/test_agent.py", "src/calloff_agent/scenarios.py"))
    known = {norm(a or b) for a, b in re.findall(r'"([^"\n]+)"|\'([^\'\n]+)\'', known)}
    assert not [r["id"] for r in rows if norm(r["message"]) in known]


def test_guide_defines_every_intent_in_one_sentence_with_two_examples(guide):
    sections = guide_sections(guide)
    assert set(sections) == INTENTS
    for intent, body in sections.items():
        lines = [line for line in body.splitlines() if line.strip()]
        definition, examples = lines[0], [line for line in lines if line.startswith("- ")]
        assert len(re.findall(r"[.?!](?:\s|$)", definition)) == 1, intent
        assert len(examples) == 2, intent
        assert all(re.fullmatch(r'- "[^"]+"', e) for e in examples), intent


def test_no_quoted_guide_example_is_in_the_csv(rows, guide):
    messages = {norm(r["message"]) for r in rows}
    quoted = re.findall(r'"([^"\n]+)"', guide)
    assert len(quoted) >= 2 * len(INTENTS)
    assert not [q for q in quoted if norm(q) in messages]


def test_guide_ranks_every_intent_once(guide):
    ranking = guide.split("## Which intent wins", 1)[1].split("\n## ", 1)[0]
    ranked = [i for line in re.findall(r"^\d+\. .*$", ranking, flags=re.M)
              for i in re.findall(r"`(\w+)`", line.split(":")[0])]
    assert sorted(ranked) == sorted(INTENTS)
