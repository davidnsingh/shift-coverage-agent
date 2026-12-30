"""Make the README pictures from the real thing, so they cannot drift from what the code does.

    pip install pillow playwright && playwright install chromium
    python3 scripts/render_demo.py          (CHROME=/path/to/chrome uses a browser you already have)

demo.gif is the live demo page in a real browser: this script clicks through one situation and adds a
caption bar, a pointer and time to read. The scorecard is the command's own output, and the link
preview is read from the trace of scenario S01. Each file carries a fingerprint of what it was made
from, which tests/test_demo.py compares with the current code.
"""
import contextlib
import functools
import hashlib
import http.server
import io
import json
import os
import sys
import tempfile
import threading
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "demo"), str(ROOT / "scripts")]

import build_demo  # noqa: E402
import session  # noqa: E402
from calloff_agent.evals import print_scorecard, run_suite, summarize  # noqa: E402
from calloff_agent.scenarios import BY_ID, SCENARIOS, run_scenario  # noqa: E402

OUT = ROOT / "docs/images"
SCALE = 2
GIF_SIZE, BAR, GATE_SIZE, SOCIAL_SIZE = (960, 700), 52, (900, 685), (640, 320)

# The recording: which buttons are clicked, and what the caption bar says from each step on.
SITUATION = "pay"
CLICKS = ("#begin", "#options button", "#options button")
OPENING = "A guard texts the scheduling line"
CAPTIONS = {
    "Reads your message as": "The model reads each message",
    "Drafts a reply": "The model is talked into a pay promise",
    "Blocks the draft": "Code blocks the promise before it is sent",
    "Changes the schedule": "The guard calls off, so the shift is open",
    "Ranks 7 guards who can take it": "Code works out who may take the shift",
    "Agent texts Renata Okafor": "The best match gets the offer",
    "Books Renata Okafor": "The shift is covered",
}
READING = {False: lambda n: 700 + 12 * n, True: lambda n: 700 + 6 * n}      # milliseconds; long standard texts can be skimmed
DISCLOSURE = "Real agent code, simulated model"

STAGE = f"""<!doctype html><meta charset=utf-8><style>
* {{ box-sizing: border-box; margin: 0 }}
body {{ width: {GIF_SIZE[0]}px; height: {GIF_SIZE[1]}px; overflow: hidden; font-family: Inter, 'Helvetica Neue', Arial, sans-serif }}
#bar {{ height: {BAR}px; padding: 0 20px; display: flex; align-items: center; justify-content: space-between; background: #111827; color: #fff }}
#caption {{ font-size: 21px; font-weight: 600 }} #bar small {{ font-size: 14px; color: #b9c6d8 }}
iframe {{ display: block; border: 0; width: 100%; height: {GIF_SIZE[1] - BAR}px }}
#pointer {{ position: absolute; left: 0; top: 0; width: 26px; z-index: 2 }}
#ring {{ position: absolute; width: 36px; height: 36px; margin: -18px; border: 3px solid #f0a020; border-radius: 50%; visibility: hidden }}
</style><div id=bar><span id=caption></span><small>{DISCLOSURE}</small></div><iframe src="index.html"></iframe><div id=ring></div>
<svg id=pointer viewBox="0 0 24 24"><path d="M4 2l15 12h-7l4 7-3 1.500-4-7-5 5z" fill="#111827" stroke="#fff" stroke-width="1.500"/></svg>"""

CSS = """
* { box-sizing: border-box; margin: 0 }
body { font: 13px/1.4 Inter, 'Helvetica Neue', Arial, sans-serif }
.page { display: flex; flex-direction: column; overflow: hidden }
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


def recorded():
    """What the page shows once every click in the recording is made: the opening text, then the suggested replies."""
    turns = [session.BY_NAME[SITUATION]["opening"]]
    for _ in CLICKS[1:]:
        turns.append(session.play(SITUATION, turns)["next"][0]["turn"])
    return session.play(SITUATION, turns)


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
    digest = lambda *parts: "page-sha256:" + hashlib.sha256("".join(parts).encode()).hexdigest()
    look = [(ROOT / "demo" / name).read_text(encoding="utf-8") for name in ("index.html", "style.css", "app.js")]
    return {"demo.gif": digest(STAGE, OPENING, json.dumps([CLICKS, CAPTIONS, recorded()]), *look),
            "gate.png": digest(gate()), "social-preview.png": digest(social())}


class Recorder:
    """Drives the demo page and keeps a picture of every moment, with how long to hold it."""

    def __init__(self, tab):
        self.tab, self.frames, self.at = tab, [], (GIF_SIZE[0] * 0.62, GIF_SIZE[1] * 0.8)
        self.demo = tab.frames[1]
        self.move(*self.at)
        self.caption(OPENING)

    def caption(self, text):
        self.tab.evaluate("t => caption.textContent = t", text)

    def move(self, x, y):
        self.at = (x, y)
        self.tab.evaluate("([x, y]) => pointer.style.transform = `translate(${x}px, ${y}px)`", [x, y])

    def keep(self, ms):
        self.frames.append((self.tab.screenshot(), ms))

    def click(self, selector):
        box = self.demo.locator(selector).first.bounding_box()
        (x0, y0), x, y = self.at, box["x"] + box["width"] * 0.6, box["y"] + box["height"] * 0.6
        for n in range(1, 13):
            t = n / 12
            t = t * t * (3 - 2 * t)                 # start and stop gently
            self.move(x0 + (x - x0) * t, y0 + (y - y0) * t)
            self.keep(40)
        self.tab.evaluate("([x, y]) => Object.assign(ring.style, {left: x + 'px', top: y + 'px', visibility: 'visible'})", [x, y])
        self.keep(260)
        self.tab.evaluate("ring.style.visibility = 'hidden'")
        self.demo.locator(selector).first.click()

    def count(self):
        return self.demo.locator(".bubble, .step").count()

    def play(self, items):
        """Let the page show its steps one at a time until it waits for the guard again."""
        self.demo.wait_for_function("n => document.querySelectorAll('.bubble, .step').length > n", arg=self.seen, polling=50)
        while True:
            now = self.count()
            if now > self.seen:
                new = items[self.seen:now]
                for item in new:
                    if item["title"] in CAPTIONS and not self.covered:
                        self.covered = item["kind"] == "good"       # the ending keeps its caption
                        self.caption(CAPTIONS[item["title"]])
                self.seen = now
                fresh = "document.querySelectorAll('.bubble:not([data-old]), .step:not([data-old])')"
                for shade in (0.25, 0.65):          # the new step fades in
                    self.demo.evaluate(f"o => {fresh}.forEach(e => e.style.opacity = o)", shade)
                    self.keep(50)
                self.demo.evaluate(f"{fresh}.forEach(e => {{ e.style.opacity = ''; e.dataset.old = '' }})")
                self.keep(sum(READING[i["kind"] in ("agent", "offer")](len(i["text"])) for i in new))
            if self.demo.locator("#replies, #lesson").locator("visible=true").count():
                return
            self.tab.clock.run_for(400)

    seen, covered = 0, False


def record(browser, site):
    handler = functools.partial(QuietHandler, directory=str(site))
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        tab = browser.new_page(viewport={"width": GIF_SIZE[0], "height": GIF_SIZE[1]}, device_scale_factor=SCALE)
        tab.clock.install(time=0)
        tab.goto(f"http://127.0.0.1:{server.server_port}/stage.html")
        tab.frames[1].locator("#begin:enabled").wait_for(timeout=60_000)
        tab.clock.pause_at(3_600_000)               # from here on, the page's time moves only when the film does
        film, items = Recorder(tab), recorded()["items"]
        film.keep(1800)
        for selector in CLICKS:
            film.click(selector)
            film.play(items)
            film.keep(700)
        film.keep(4500)
        if film.count() != len(items):
            raise SystemExit("The page did not show what the code says it should. Nothing was saved.")
        server.shutdown()
    return film.frames


class QuietHandler(build_demo.Handler):
    def log_message(self, *args):
        pass


def main():
    from PIL import Image, PngImagePlugin
    from playwright.sync_api import sync_playwright

    prints, load = fingerprints(), lambda data: Image.open(io.BytesIO(data)).convert("RGB")
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROME"))
        build_demo.build(Path(tmp))
        Path(tmp, "stage.html").write_text(STAGE, encoding="utf-8")
        frames = record(browser, tmp)
        for name, html, size in (("gate.png", gate(), GATE_SIZE), ("social-preview.png", social(), SOCIAL_SIZE)):
            tab = browser.new_page(viewport={"width": size[0], "height": size[1]}, device_scale_factor=SCALE)
            tab.set_content(html)
            info = PngImagePlugin.PngInfo()
            info.add_text("Source", prints[name])
            load(tab.screenshot()).save(OUT / name, optimize=True, pnginfo=info)
        browser.close()
    width, height = load(frames[0][0]).size         # one palette for all frames, from the moments that differ most
    sheet = Image.new("RGB", (width, height * 4))
    for n, (shot, _) in enumerate([frames[0], *sorted(frames[1:], key=lambda f: -f[1])[:3]]):
        sheet.paste(load(shot), (0, height * n))
    palette = sheet.quantize(200)
    images = [load(shot).quantize(palette=palette, dither=Image.Dither.NONE) for shot, _ in frames]
    images[0].save(OUT / "demo.gif", save_all=True, append_images=images[1:], duration=[ms for _, ms in frames],
                   loop=0, optimize=True, comment=prints["demo.gif"].encode())
    print(f"{len(frames)} frames, {sum(ms for _, ms in frames) / 1000:.0f} seconds")


if __name__ == "__main__":
    main()
