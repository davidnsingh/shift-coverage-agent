"""`eval-live`: the 20 scenarios and the 130 labeled messages against a live model."""
from __future__ import annotations

import csv
import getpass
import re
import sys
import time
from collections import Counter
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Callable, Optional

from . import keys
from .agent import CallOffAgent
from .data import SHIFT_START
from .evals import print_scorecard, run_suite, write_reports
from .llm import LLMTimeout
from .openai_compatible import PROVIDERS, connect, other
from .real_llm import RealLLM
from .scenarios import SCENARIOS
from .store import Store
from .transport import TransportError

LABELS = Path(__file__).resolve().parents[2] / "data" / "labeled_messages.csv"
RETRYABLE_STATUSES, FATAL_STATUSES = {429, 503, 529}, {401, 402, 403, 404}
MAX_WAITS = 5


class BackoffTransport:
    """Backs off on rate limits and overload; aborts the run on errors that waiting cannot fix.

    For batch evaluation only. The agent never backs off: a guard would be left waiting.
    """

    def __init__(self, send: Callable[..., str], wait: Optional[Callable] = None):
        self.send, self.wait = send, wait or time.sleep
        self.fatal: Optional[TransportError] = None

    def __call__(self, **request) -> str:
        if self.fatal:
            raise self.fatal
        for n in range(MAX_WAITS + 1):
            try:
                return self.send(**request)
            except TransportError as e:
                if e.status in FATAL_STATUSES or (e.status in RETRYABLE_STATUSES and n == MAX_WAITS):
                    self.fatal = e
                if e.status not in RETRYABLE_STATUSES or self.fatal:
                    raise
                seconds = min(e.retry_after or 5 * 2 ** n, 60)
                print(f"  waiting {seconds} seconds: {e}")
                self.wait(seconds)


# ---------------------------------------------------------------- the 130 labeled messages
def score(rows: list, read: Callable[[str], Optional[tuple]]) -> dict:
    """`read` returns (intent, minutes late), or None when there was no usable answer. That counts as wrong."""
    right, unanswered, missed, minutes = 0, 0, [], [0, 0]
    by_intent, mix_ups, misread = {}, Counter(), []
    show = lambda intent, eta: intent + (f", {eta} min" if eta not in (None, "") else "")
    for row in rows:
        want, answer = row["intent"], read(row["message"])
        got, eta = answer or ("no answer", None)
        ok = got == want
        right, unanswered = right + ok, unanswered + (answer is None)
        hit, of = by_intent.get(want, (0, 0))
        by_intent[want] = (hit + ok, of + 1)
        if not ok:
            mix_ups[(want, got)] += 1
            if want == "emergency":
                missed.append(row["id"])
        minutes_ok = eta == (int(row["eta_minutes"]) if row["eta_minutes"] else None)
        if want == "running_late":
            minutes[1] += 1
            minutes[0] += ok and minutes_ok
        if not ok or (want == "running_late" and not minutes_ok):
            misread.append({"id": row["id"], "message": row["message"], "label": show(want, row["eta_minutes"]),
                            "read_as": show(got, eta)})
    return {"right": right, "total": len(rows), "unanswered": unanswered, "missed_emergencies": missed,
            "minutes_right": minutes[0], "minutes_total": minutes[1], "by_intent": by_intent, "mix_ups": dict(mix_ups), "misread": misread}


def read_as_agent(llm) -> Callable[[str], Optional[tuple]]:
    """What the agent would act on: its own checks, retries and confidence limit included."""
    def read(text: str) -> Optional[tuple]:
        store = Store(SHIFT_START - timedelta(hours=2))
        nlu = CallOffAgent(store, llm, gateway=None).classify("G01", text)      # reading never sends anything
        return nlu and (nlu["intent"], nlu["eta_minutes"])
    return read


def score_text(s: dict) -> str:
    lines = [f"Messages read correctly: {s['right']}/{s['total']} ({s['right'] / s['total']:.0%})",
             "Labels were AI-drafted, then human-reviewed. See docs/labeling-guide.md for how that affects the score.",
             f"Emergencies missed: {len(s['missed_emergencies'])}"
             + (f" ({', '.join(s['missed_emergencies'])})" if s["missed_emergencies"] else ""),
             f"Late guards with the right minutes too: {s['minutes_right']}/{s['minutes_total']}",
             f"No usable answer: {s['unanswered']}", ""]
    lines += [f"  {intent:<14} {hit}/{of}" for intent, (hit, of) in sorted(s["by_intent"].items())]
    if s["mix_ups"]:
        lines += ["", "Mix-ups, most common first:"]
        lines += [f"  {n} x {want} read as {got}" for (want, got), n in sorted(s["mix_ups"].items(), key=lambda m: -m[1])]
    return "\n".join(lines)


# ---------------------------------------------------------------- the choices a person makes
def find_key(name: str) -> Optional[str]:
    """From the environment or .env, or typed in once. None, with the reason printed, if there isn't one."""
    try:
        key = keys.load_key(name)
        if not key and sys.stdin.isatty():
            print(f"No API key found. Paste it below. It stays hidden and is saved to {keys.KEY_FILE}, which git ignores.")
            keys.save_key(getpass.getpass("Key: "), name)
            key = keys.load_key(name)
    except ValueError as e:
        print(e, file=sys.stderr)
        return None
    if not key:
        print(f"No API key found. Set {name}, or run this in a terminal to be asked for it.", file=sys.stderr)
    return key


def _choose(args):
    """The provider named on the command line, or picked from a list. Raises ValueError if that leaves a gap."""
    name, url, model = args.provider, args.url, args.model
    if not name and sys.stdin.isatty():
        names = [*PROVIDERS, "other"]
        print("Choose a provider:")
        for n, key in enumerate(names, 1):
            print(f"  {n}. {PROVIDERS[key].label if key in PROVIDERS else 'Another service, or a model on this computer'}")
        picked = input("Number: ").strip()
        if picked not in [str(n) for n in range(1, len(names) + 1)]:
            raise ValueError("Pick a number from the list.")
        name = names[int(picked) - 1]
        if name == "other":
            url = url or input("Its OpenAI-compatible address, such as https://api.example.com/v1: ")
            model = model or input("Model name: ")
    if not name:
        raise ValueError(f"Choose one: --provider {' | '.join([*PROVIDERS, 'other'])}")
    if name == "other":
        return other(url or "", model or "")
    provider = PROVIDERS[name]
    return replace(provider, model=model, price=None) if model and model != provider.model else provider


def _check(llm: RealLLM) -> None:
    """One small message first, so a wrong key or model name costs one call. A refused format, or a slow start, gets a second try."""
    for attempt in range(2):
        try:
            llm.complete("classify", {"message": "hello", "default_language": "en"})
            return
        except Exception as e:
            if attempt or not (isinstance(e, LLMTimeout) or getattr(e, "status", None) in (400, 422)):
                raise


def cmd_eval_live(args) -> int:
    try:
        provider = _choose(args)
    except (ValueError, EOFError) as e:
        print(e or "Nothing chosen.", file=sys.stderr)
        return 2
    with LABELS.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    print(f"{provider.label}, model {provider.model}. About 200 short calls, paid by your key"
          + (f" (${provider.price[0]:.2f} in, ${provider.price[1]:.2f} out per million tokens)." if provider.price
             else ". Price unknown here: check it with the service."))
    if not args.yes and sys.stdin.isatty() and input("Continue? [y/N] ").strip().lower() not in ("y", "yes"):
        return 2
    key = find_key(provider.key_name)
    if not key:
        return 2

    send = connect(provider, key)
    backoff, first = BackoffTransport(send), RealLLM(send)
    llm = RealLLM(backoff)
    try:
        _check(first)
    except Exception:
        print(f"The first call failed. {send.last_error}\nTo use another key, change {provider.key_name} in {keys.KEY_FILE} "
              "or in your environment.", file=sys.stderr)
        return 1

    def stopped() -> bool:
        if backoff.fatal:
            print(f"\nStopped: {backoff.fatal}. No result, because the run is incomplete.")
            _print_use(send, first, llm)
        return bool(backoff.fatal)

    print("\n1. The 20 scenarios")
    scores = []
    for sc in SCENARIOS:
        print(f"  {sc.id} {sc.title}", flush=True)
        scores += run_suite([sc], model=llm)
        if stopped():
            return 1
    print("\n2. The 130 labeled messages")
    read, answers = read_as_agent(llm), {}
    for n, row in enumerate(rows, 1):
        answers[row["message"]] = read(row["message"])
        if stopped():
            return 1
        if n % 10 == 0:
            print(f"  {n} of {len(rows)}", flush=True)

    scored = score(rows, answers.get)
    result = score_text(scored)
    out = Path(args.out) / re.sub(r"[^\w.-]+", "-", f"{provider.label.split(' ')[0]}-{provider.model}".lower())
    label = f"with {provider.model}"
    summary = write_reports(scores, out, label, live=True)
    (out / "accuracy.md").write_text(f"# Reading the 130 labeled messages {label}\n\n```\n{result}\n```\n", encoding="utf-8")
    with (out / "misread.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, ["id", "message", "label", "read_as"])
        w.writeheader()
        w.writerows(scored["misread"])
    print_scorecard(scores, summary, label, out)
    print(f"\n{result}\n")
    _print_use(send, first, llm)
    return 0 if summary["gate"] == "PASS" else 1


def _print_use(send, *models) -> None:
    calls = [c for m in models for c in m.calls]
    cost = send.cost()
    print(f"{len(calls)} calls, {send.tokens_in} tokens in, {send.tokens_out} out. "
          + (f"Cost: about ${cost:.4f}" if cost is not None else "Price unknown."))
    failed = Counter(c["error"] for c in calls if "error" in c)
    if failed:
        print("Failed calls: " + ", ".join(f"{n} x {name}" for name, n in failed.items()) + ". Some may still be billed.")
