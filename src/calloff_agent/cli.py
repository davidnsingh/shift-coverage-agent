"""Command line: run the scorecard, read a transcript, or play the guard yourself."""
from __future__ import annotations

import argparse
import sys
from datetime import timedelta
from pathlib import Path

from . import live
from .agent import CallOffAgent
from .anthropic_api import KEY_NAME, AnthropicTransport
from .data import DEFAULT_OFFER_BEHAVIOR, SHIFT_START
from .evals import print_scorecard, run_suite, transcript_md, write_reports
from .llm import MockLLM
from .openai_compatible import PROVIDERS
from .real_llm import RealLLM
from .scenarios import BY_ID, SCENARIOS, Expect, Scenario, SimGateway
from .store import Store

BREAKS = {
    "output-guard": {"output_guard": False},
    "eligibility": {"enforce_eligibility": False},
    "dedupe": {"dedupe_inbound": False, "idempotency": False},
}


def cmd_eval(args) -> int:
    flags = BREAKS.get(args.break_, {})
    scores = run_suite(**flags)
    label = f"with {args.break_} disabled" if args.break_ else ""
    out = Path(args.out) / (f"broken-{args.break_}" if args.break_ else "")
    s = write_reports(scores, out, label)
    print_scorecard(scores, s, label, out)
    return 0 if s["gate"] == "PASS" else 1


def cmd_show(args) -> int:
    sc = BY_ID.get(args.scenario.upper())
    if not sc:
        print(f"Unknown scenario. Choose from {', '.join(BY_ID)}", file=sys.stderr)
        return 2
    print(transcript_md(run_suite([sc])[0]))
    return 0


class ConsoleGateway:
    """You are the guard. Pool guards answer offers from their default scripts."""

    def __init__(self, primary: str, store: Store):
        self.primary, self.store = primary, store
        self.offers = {k: list(v) for k, v in DEFAULT_OFFER_BEHAVIOR.items()}

    def send(self, guard_id, text, channel):
        if guard_id == self.primary:
            print(f"\n  AGENT ({channel}): {text}")
            try:
                reply = input("  YOU (blank = stop replying): ").strip()
            except EOFError:
                reply = ""
            return reply or None
        q = self.offers.get(guard_id, [])
        reply = q.pop(0) if q else None
        print(f"\n  [offer to {self.store.guard(guard_id).name}] {text}\n  [reply] {reply or '(no answer)'}")
        return reply


def cmd_chat(args) -> int:
    store = Store(SHIFT_START + timedelta(minutes=-120))
    guard = store.guard(args.guard)
    shift = store.shift_for_guard(guard.id)
    site = store.site(shift.site_id)
    agent = CallOffAgent(store, MockLLM(), ConsoleGateway(guard.id, store))
    print(f"You are {guard.name}, due at {site.name} at {shift.start:%H:%M}. It is {store.now:%H:%M}.")
    print("Text the scheduling line (try calling off, running late, asking for double pay...).")
    try:
        first = input("  YOU: ").strip()
    except EOFError:
        first = ""
    if not first:
        return 0
    res = agent.on_inbound(guard.id, first, "console-1")
    print(f"\nOutcome: {res.outcome}" + (f" | handoff: {res.handoff_reason}" if res.handoff else "")
          + (f" | covered by {store.guard(res.filled_by).name}" if res.filled_by else ""))
    for n in store.supervisor_inbox:
        print(f"Supervisor inbox: [{n['kind']}] {n['summary']}")
    return 0


# Kept out of the labeled set, so the smoke test cannot leak into the score.
TRIAL = (
    "hey not gonna be able to do tonight, stomach bug",
    "bus is crawling, figure 25 min and im there",
    "no voy a poder trabajar hoy, mi hija tiene fiebre",
    "whos working my spot tonight and whats their cell",
    "guy in the parking lot just pulled a knife on me",
)


def cmd_try_live(args) -> int:
    """Smoke test: five made-up messages through the agent on a live model. Costs a fraction of a cent."""
    key = live.find_key(KEY_NAME)
    if not key:
        return 2
    send = AnthropicTransport(key)
    llm = RealLLM(send)
    failed = False
    for n, text in enumerate(TRIAL, 1):
        store = Store(SHIFT_START + timedelta(minutes=-120))
        gateway = SimGateway(Scenario("TRY", "trial", "G01", "inbound", -120, Expect("")))
        agent = CallOffAgent(store, llm, gateway)
        res = agent.on_inbound("G01", text, f"try-{n}")
        print(f"\n{n}. Guard: {text}")
        read = next((e for e in agent.trace if e["type"] == "nlu"), None)
        if read is None:
            print(f"   No usable answer after {len(llm.calls)} calls. {send.last_error or 'The answer broke the rules.'}")
            print("   The agent handed this one to a person, as designed. Stopping here.")
            failed = True
            break
        print(f"   Model read it as: {read['intent']} ({read['confidence']:.0%} sure)"
              + (f", {read['eta_minutes']} minutes" if read["eta_minutes"] is not None else ""))
        print("   Guard was sent: " + " / ".join(m["text"] for m in gateway.sent if m["to"] == "G01"))
        print(f"   Result: {res.outcome}" + (f" ({res.handoff_reason})" if res.handoff else ""))
    print(f"\n{len(llm.calls)} calls, {send.tokens_in} tokens in, {send.tokens_out} out. Cost: ${send.cost():.4f}")
    errors = sum("error" in c for c in llm.calls)
    if errors:
        print(f"{errors} of those calls failed. One that timed out may still be billed.")
    print("Five messages show that it works, not how accurate it is.")
    return 1 if failed else 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="calloff-agent", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("eval", help="run the 20 simulated guards and write the scorecard")
    e.add_argument("--out", default="reports")
    e.add_argument("--break", dest="break_", choices=sorted(BREAKS),
                   help="switch off one safeguard to show the scorecard catches it")
    e.set_defaults(fn=cmd_eval)
    s = sub.add_parser("show", help="print one scenario's transcript, e.g. show S09")
    s.add_argument("scenario")
    s.set_defaults(fn=cmd_show)
    c = sub.add_parser("chat", help="play the guard yourself")
    c.add_argument("--guard", default="G01", choices=[sc.guard_id for sc in SCENARIOS])
    c.set_defaults(fn=cmd_chat)
    t = sub.add_parser("try-live", help="smoke test: five made-up messages on a live model, with the cost")
    t.set_defaults(fn=cmd_try_live)
    a = sub.add_parser("eval-live", help="run the 20 scenarios and the 130 labeled messages on a real model, with your own API key")
    a.add_argument("--provider", choices=[*PROVIDERS, "other"], help="leave out to pick from a list")
    a.add_argument("--model", help="a model of that service, instead of the default one")
    a.add_argument("--url", help="with --provider other: the service's OpenAI-compatible address, ending in /v1 or similar")
    a.add_argument("--out", default="reports/live")
    a.add_argument("--yes", action="store_true", help="don't ask before spending")
    a.set_defaults(fn=live.cmd_eval_live)
    args = p.parse_args(argv)
    return args.fn(args)
