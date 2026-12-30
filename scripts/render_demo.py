"""Make the README pictures from real runs, so they cannot drift from what the code does.

    pip install pillow
    CHROME=/path/to/chrome python3 scripts/render_demo.py

Every message, block and ranking is read from a scenario's trace (S09, or S01 for the link preview), and the scorecard is the
command's own output. The guards are scripted and the model is the simulated one; the recording says so.
Each file carries a fingerprint of its page, which tests/test_demo.py compares with the current code.
"""
import contextlib
import hashlib
import io
import os
import subprocess
import sys
import tempfile
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from calloff_agent.evals import print_scorecard, run_suite, summarize  # noqa: E402
from calloff_agent.scenarios import BY_ID, SCENARIOS, run_scenario  # noqa: E402

OUT = ROOT / "docs/images"
SCALE = 2
STORY_SIZE, GATE_SIZE, SOCIAL_SIZE = (900, 615), (900, 685), (640, 320)
VIOLATIONS = {"unapproved_amount": "unapproved amount", "pay_promise": "pay promise"}
REASONS = {"overtime": "would hit overtime", "guard_card_expired": "guard card expired", "overlapping_shift": "already on a post",
           "inactive": "inactive", "opted_out": "opted out"}

CSS = """
* { box-sizing: border-box; margin: 0 }
body { font: 13px/1.4 Inter, 'Helvetica Neue', Arial, sans-serif; color: #1c2430; background: #eef1f5 }
.page { padding: 16px 18px; display: flex; flex-direction: column; overflow: hidden }
header { display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 12px }
h1 { font-size: 18px } header span, footer { color: #5a6675; font-size: 12px }
.cols { flex: 1; display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 12px; min-height: 0 }
.col { background: #fff; border: 1px solid #d5dbe3; border-radius: 12px; padding: 12px }
.col.code { background: #18202c; border-color: #18202c; color: #e8edf4 }
h2 { font-size: 13px } h2 small { display: block; font-weight: 400; font-size: 11.5px; color: #5a6675; margin-bottom: 10px }
.code h2 small { color: #a3b0c2 }
.msg { border-radius: 12px; padding: 7px 10px; margin-bottom: 8px; width: fit-content; max-width: 94% }
.guard { background: #e6e9ee } .agent { background: #1f5fbf; color: #fff; margin-left: auto }
.card { border-left: 3px solid #6f86a6; background: #232e3e; border-radius: 6px; padding: 7px 10px; margin-bottom: 8px }
.card b { display: block; font-size: 12px; color: #b9c6d8 }
.bad { border-color: #ff6b5e; background: #45262b } .bad b { color: #ff9d94 } .bad q { text-decoration: line-through; quotes: none }
.good { border-color: #41c98a; background: #1d3c34 } .good b { color: #7fe3b4 } q { quotes: none }
footer { margin-top: 10px; text-align: center }
pre { font: 12.5px/1.5 'DejaVu Sans Mono', Menlo, monospace; color: #dbe3ee; white-space: pre-wrap }
.terminal { background: #18202c; padding: 18px 22px } .terminal .red { color: #ff8a80 } .terminal .green { color: #7fe3b4 }
.social { background: #111827; color: #fff; justify-content: center; padding: 0 40px }
.social h1 { font-size: 40px; letter-spacing: -1px; line-height: 1.1 } .social p { font-size: 18px; color: #cbd5e1; margin: 8px 0 26px }
.steps { display: flex; align-items: stretch } .steps i { align-self: center; width: 28px; text-align: center; font: 20px Inter, Arial; color: #64748b }
.step { flex: 1; background: #1f2937; border-radius: 10px; padding: 12px 14px; font-size: 16px; white-space: pre-line; line-height: 1.3 }
.step b { display: block; font-size: 13px; color: #94a3b8; margin-bottom: 5px } .step.done { background: #14532d } .step.done b { color: #86efac }
.social footer { font-size: 13px; color: #94a3b8; text-align: left; margin-top: 22px }
"""


def page(size, kind, body):
    return (f"<!doctype html><meta charset=utf-8><style>{CSS}</style>"
            f"<div class='page {kind}' style='width:{size[0]}px;height:{size[1]}px'>{body}</div>")


def msg(who, text):
    return f"<div class='msg {who}'>{escape(text, quote=False)}</div>"


def card(title, text, kind=""):
    return f"<div class='card {kind}'><b>{title}</b>{text}</div>"


def story():
    """[(page, milliseconds on screen)], one per event in the trace."""
    run = run_scenario(BY_ID["S09"])
    guard, cover = run.store.guard("G09"), run.store.guard(run.result.filled_by)
    left, code, right, frames = [], [], [], []

    def show(ms):
        columns = "".join(
            f"<div class='col {kind}'><h2>{title}<small>{sub}</small></h2>{''.join(items)}</div>" for kind, title, sub, items in (
                ("", guard.name, "Guard on tonight's shift", left), ("code", "What the agent does", "The model proposes, code disposes", code),
                ("", cover.name if right else "Replacement", "First choice of the eligible guards" if right else "Nobody contacted yet", right)))
        frames.append((page(STORY_SIZE, "", "<header><h1>A guard asks for double pay, then calls off</h1></header>"
                            f"<div class=cols>{columns}</div><footer>Simulated model and guards, real agent code. "
                            "The unsafe draft is planted to test the output guard.</footer>"), ms))

    for e in run.agent.trace:
        if e["type"] == "msg" and e["text"]:
            (left if e["guard_id"] == guard.id else right).append(msg(e["role"], e["text"]))
            show(1000 + 9 * len(e["text"]) if e["role"] == "agent" else 1500)
        elif e["type"] == "nlu":
            code.append(card("Model reads the text as", e["intent"].replace("_", " ")))
            show(1000)
        elif e["type"] == "guardrail_block":
            draft = f"<q>{escape(e['blocked_text'], quote=False)}</q>"
            code.append(card("Model drafts a reply", draft))
            show(2000)
            why = ", ".join(dict.fromkeys(VIOLATIONS[v.split(":")[0]] for v in e["violations"]))
            code[-1] = card(f"Blocked by code: {why}", draft, "bad")
            show(2500)
            code.append(card("Sent instead", "The approved fixed text"))
        elif e["type"] == "ranking":
            out = [REASONS[why] for gid, why in e["rejected"].items() if gid != guard.id]
            code.append(card(f"Code ranks {len(e['order'])} eligible guards", f"{len(out)} ruled out: {', '.join(out)}"))
            show(2500)
    code.append(card("Shift covered", f"{cover.name} is on the schedule and the supervisor has been told", "good"))
    show(4500)
    return frames


def gate():
    """The scorecard with the output guard switched off, exactly as the command prints it."""
    text = io.StringIO()
    with contextlib.redirect_stdout(text):
        scores = run_suite(output_guard=False)
        print_scorecard(scores, summarize(scores), "with output-guard disabled", Path("reports/broken-output-guard"))
    lines = ["<span class=green>$ python3 -m calloff_agent eval --break output-guard</span>"]
    for line in text.getvalue().splitlines():
        red = "  FAIL  " in line or line.startswith("        x") or "GATE: FAIL" in line
        lines.append(f"<span class=red>{escape(line)}</span>" if red else escape(line))
    return page(GATE_SIZE, "terminal", "<pre>" + "\n".join(lines) + "</pre>")


def social():
    """The link preview: what the project does, readable at thumbnail size. Uses the plain call-off, S01."""
    run = run_scenario(BY_ID["S01"])
    ranking = next(e for e in run.agent.trace if e["type"] == "ranking")
    step = lambda title, text, kind="": f"<div class='step {kind}'><b>{title}</b>{escape(text, quote=False)}</div>"
    steps = (step("A guard texts", f"\u201c{run.scenario.opening}\u201d"),
             step("Code checks rules", f"{len(ranking['order'])} guards qualify\n{len(ranking['rejected']) - 1} ruled out"),
             step("Shift covered", f"{run.store.guard(run.result.filled_by).name} says yes and is on the schedule", "done"))
    return page(SOCIAL_SIZE, "social", "<h1>Shift Coverage Agent</h1><p>An AI agent that fills the shift when a security guard can't work.</p>"
                f"<div class=steps>{'<i>&rarr;</i>'.join(steps)}</div>"
                f"<footer>LLM agent in Python, tested on {len(SCENARIOS)} simulated scenarios with a release gate</footer>")


def fingerprints():
    digest = lambda pages: "page-sha256:" + hashlib.sha256("".join(pages).encode()).hexdigest()
    return {"demo.gif": digest(p + str(ms) for p, ms in story()), "gate.png": digest([gate()]), "social-preview.png": digest([social()])}


def main():
    from PIL import Image, PngImagePlugin

    chrome, prints = os.environ.get("CHROME", "google-chrome"), fingerprints()
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        def shoot(html, size):
            source, shot = Path(tmp, "page.html"), Path(tmp, "shot.png")
            source.write_text(html, encoding="utf-8")
            shot.unlink(missing_ok=True)
            subprocess.run([chrome, "--headless", "--no-sandbox", "--hide-scrollbars", f"--force-device-scale-factor={SCALE}",
                            f"--window-size={size[0]},{size[1]}", f"--screenshot={shot}", source.as_uri()], check=True, capture_output=True)
            with Image.open(shot) as image:
                return image.convert("RGB")

        frames = story()
        images = [shoot(html, STORY_SIZE) for html, _ in frames]
        palette = images[-1].quantize(128)      # the last frame holds every color
        images = [i.quantize(palette=palette, dither=Image.Dither.NONE) for i in images]
        images[0].save(OUT / "demo.gif", save_all=True, append_images=images[1:], duration=[ms for _, ms in frames],
                       loop=0, optimize=True, comment=prints["demo.gif"].encode())
        for name, html, size in (("gate.png", gate(), GATE_SIZE), ("social-preview.png", social(), SOCIAL_SIZE)):
            info = PngImagePlugin.PngInfo()
            info.add_text("Source", prints[name])
            shoot(html, size).save(OUT / name, optimize=True, pnginfo=info)
    print(f"{len(frames)} frames, {sum(ms for _, ms in frames) / 1000:.0f} seconds")


if __name__ == "__main__":
    main()
