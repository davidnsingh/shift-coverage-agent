"""The README pictures must show what the code does today, and say what is simulated."""
import re
import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def demo():
    return runpy.run_path(str(ROOT / "scripts/render_demo.py"))


def test_the_recording_plays_the_live_demo_from_the_promise_to_the_replacement(demo):
    """The GIF is the demo page itself. These are the steps it clicks through, in the order the page shows them."""
    view = demo["recorded"]()
    titles = [i["title"] for i in view["items"]]
    order = [titles.index(t) for t in ("Drafts a reply", "Blocks the draft", "Changes the schedule", "Agent texts Renata Okafor", "Books Renata Okafor")]
    assert order == sorted(order) and view["over"]
    assert "$42.00" in view["items"][order[0]]["text"]
    assert not [i for i in view["items"] if i["kind"] == "agent" and "$42.00" in i["text"]]


def test_every_caption_belongs_to_a_step_that_happens(demo):
    titles = {i["title"] for i in demo["recorded"]()["items"]}
    assert set(demo["CAPTIONS"]) <= titles


def test_the_recording_and_the_readme_say_what_is_simulated(demo):
    assert "simulated model" in demo["DISCLOSURE"]
    caption = README[README.index("docs/images/demo.gif"):README.index("| Evidence |")]
    assert "simulated model" in caption and "planted" in caption


def test_the_diagram_shows_the_replacement_and_checks_every_text():
    diagram = README[README.index("```mermaid"):README.index("```", README.index("```mermaid") + 3)]
    node = dict(re.findall(r"(\w+)[\[{]([^\]}]+)[\]}]", diagram))
    find = lambda words: next(k for k, label in node.items() if words in label)
    edges = {(a, b) for a, b in re.findall(r"^\s*(\w+)\S*.*?-+\.?->(?:\|[^|]*\|)?\s*(\w+)", diagram, flags=re.M)}
    ranks, guard, sent, schedule = find("ranks"), find("Output guard"), find("replacement"), find("Scheduling API")
    assert (ranks, guard) in edges and (find("drafts"), guard) in edges and (sent, schedule) in edges
    assert not [a for a, b in edges if b == sent and a not in (guard, find("fixed text"))]


def test_the_pictures_were_made_from_the_current_code(demo):
    """Each file carries a fingerprint of the page it was made from. If this fails, run scripts/render_demo.py."""
    for name, fingerprint in demo["fingerprints"]().items():
        assert fingerprint.encode() in (ROOT / "docs/images" / name).read_bytes(), f"{name} is out of date"


def test_the_recording_is_the_first_thing_after_the_introduction_and_loads_fast(demo):
    assert README.index("docs/images/demo.gif") < README.index("| Evidence |")
    assert (ROOT / "docs/images/demo.gif").stat().st_size < 3_000_000
