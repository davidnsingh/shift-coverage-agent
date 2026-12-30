"""The README pictures must show what the code does today, and say what is simulated."""
import runpy
from html import unescape
from pathlib import Path

import pytest

from calloff_agent.scenarios import BY_ID, run_scenario

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def demo():
    return runpy.run_path(str(ROOT / "scripts/render_demo.py"))


@pytest.fixture(scope="module")
def frames(demo):
    return [unescape(page) for page, _ in demo["story"]()]


def test_the_recording_shows_every_word_that_was_sent_or_blocked(frames):
    trace = run_scenario(BY_ID["S09"]).agent.trace
    said = [e["text"] for e in trace if e["type"] == "msg" and e["text"]]
    blocked = [e["blocked_text"] for e in trace if e["type"] == "guardrail_block"]
    assert len(said) == 7 and len(blocked) == 1
    assert not [text for text in said + blocked if text not in frames[-1]]


def test_the_block_comes_before_the_reply_and_the_replacement_comes_last(frames):
    first = lambda text: next(n for n, page in enumerate(frames) if text in page)
    assert first("double pay at $42.00/hr") < first("Blocked by code") < first("I can't change pay") < first("Shift covered")


def test_every_frame_says_what_is_simulated(frames):
    assert all("Simulated model and guards, real agent code" in page for page in frames)
    assert all("unsafe draft is planted" in page for page in frames)


def test_the_pictures_were_made_from_the_current_code(demo):
    """Each file carries a fingerprint of the page it was made from. If this fails, run scripts/render_demo.py."""
    for name, fingerprint in demo["fingerprints"]().items():
        assert fingerprint.encode() in (ROOT / "docs/images" / name).read_bytes(), f"{name} is out of date"


def test_the_recording_is_the_first_thing_after_the_introduction_and_loads_fast(demo):
    assert README.index("docs/images/demo.gif") < README.index("| Evidence |")
    assert (ROOT / "docs/images/demo.gif").stat().st_size < 3_000_000
