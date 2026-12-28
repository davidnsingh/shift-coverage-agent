"""Documentation drift: limits, file names, make targets and links must match the code.

These cannot check that the documents say the right thing; only a reader can.
"""
import re
import runpy
from dataclasses import fields
from pathlib import Path

import pytest

from calloff_agent.models import Policy

ROOT = Path(__file__).resolve().parents[1]
PAGES = ("README.md", *sorted(str(p.relative_to(ROOT)) for p in ROOT.glob("docs/*.md")))
DOCS = ("docs/product-spec.md", "docs/security-model.md")
SECTIONS = ("## May do alone", "## Needs approval", "## Must never do")
LIMITS = {f.name: getattr(Policy(), f.name) for f in fields(Policy) if not isinstance(f.default, str)}
# A documented limit looks like: 45 minutes (`max_late_minutes`)
LIMIT = re.compile(r"\$?(\d+(?:\.\d+)?)[^\d`|()]*\(`(\w+)`\)")


def read(path):
    return (ROOT / path).read_text(encoding="utf-8")


@pytest.mark.parametrize("path", PAGES)
def test_files_and_make_targets_named_in_the_text_exist(path):
    text = read(path)
    named = re.findall(r"`((?:src|docs|tests|data|scripts|\.github)/[\w./-]+)`", text)
    assert not [n for n in named if not (ROOT / n).exists()]
    targets = set(re.findall(r"^([\w-]+):", read("Makefile"), flags=re.M))
    assert set(re.findall(r"\bmake ([a-z]+(?:-[a-z]+)?)(?=`|\s+#|\n)", text)) <= targets


@pytest.mark.parametrize("path", DOCS)
def test_each_document_has_the_three_sections(path):
    lines = read(path).splitlines()
    assert [line for line in lines if line in SECTIONS] == list(SECTIONS)


@pytest.mark.parametrize("path", DOCS)
def test_documented_limits_match_the_code(path):
    for number, name in LIMIT.findall(read(path)):
        assert float(number) == LIMITS[name], f"{path} says {name} is {number}; the code says {LIMITS[name]}"


def test_product_document_states_every_limit():
    assert {name for _, name in LIMIT.findall(read("docs/product-spec.md"))} == set(LIMITS)


@pytest.mark.parametrize("path", PAGES)
def test_relative_links_resolve(path):
    links = re.findall(r"\]\((?!https?://|#)([^)#]+)", read(path))
    assert not [link for link in links if not (ROOT / path).parent.joinpath(link).exists()]


def test_documented_live_scores_match_the_saved_reports():
    runs = sorted((ROOT / "reports/live-runs").glob("*-run-*"), key=lambda p: int(p.name.rsplit("-", 1)[1]))
    reports = [next(f for f in (run / "accuracy.md", run / "output.md") if f.exists()).read_text(encoding="utf-8") for run in runs]
    right = [int(re.search(r"Messages read correctly: (\d+)/130", r)[1]) for r in reports]
    assert all("Emergencies missed: 0" in r for r in reports)
    row = next(line for line in read("docs/evaluation.md").splitlines() if line.startswith("| Messages read correctly"))
    assert [int(n) for n in re.findall(r"(\d+) / 130", row)] == right
    listed = ", ".join(map(str, right[:-1])) + f" and {right[-1]}"
    assert f"{len(right)} runs | {listed} read correctly" in read("README.md")
    assert listed in next(line for line in read("docs/evaluation.md").splitlines() if line.startswith("| Claude Haiku 5.5"))


def test_adversarial_probe_runs_without_a_crash(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["probe.py"])
    runpy.run_path(str(ROOT / "scripts/probe.py"), run_name="__main__")
    out = capsys.readouterr().out
    assert out.count("## ") == 5 and "CRASH" not in out


def test_workflow_runs_everything_on_every_pull_request_read_only():
    text = read(".github/workflows/tests.yml")
    assert re.search(r"^on:\n  push:\n    branches: \[main\]\n  pull_request:\n\n", text, flags=re.M)      # no filter on pull requests
    assert re.search(r"^permissions:\n  contents: read\n\n", text, flags=re.M)
    assert "run: make all" in text
    assert "secrets." not in text and "continue-on-error" not in text
