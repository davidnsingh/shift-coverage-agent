"""The call-off workflow.

Shape: the model proposes, code disposes.
  1. The model does two narrow jobs: classify a guard's message into a fixed
     schema, and draft a reply from a named template.
  2. A deterministic state machine decides what happens (log, ask, refuse,
     backfill, hand off) from that classification plus policy.
  3. Every outbound message passes an output guard before it is sent.
  4. Every write goes through the scheduling API with an idempotency key.

In production each incident would be one durable workflow (Temporal or a
Postgres job queue) and the waits would be timers. Here the gateway answers
synchronously so the whole thing runs in a test.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from typing import Optional, Protocol

from . import policy as rules
from .llm import INTENTS, REASONS, TEMPLATES, LLMClient
from .models import Guard, Policy, Result, Shift
from .store import ScheduleConflict, Store, distance_km

OUTCOMES = {"en_route_no_contact", "late_logged", "late_supervisor_notified", "on_site_review",
            "filled", "unfilled_escalated", "handoff", "follow_up_handled"}


class ProviderDown(Exception):
    """The SMS or voice provider failed to deliver."""


class Gateway(Protocol):
    def send(self, guard_id: str, text: str, channel: str) -> Optional[str]:
        """Deliver a message and return the reply, or None if nobody answered."""


# Legal and safety wording. Fixed text: the model never writes these.
FIXED = {
    "en": {
        "disclosure_sms": "This is {agent}, the automated assistant for {company}. To reach a person, reply HELP or call {dispatch}.",
        "disclosure_call": "This is {agent}, an automated assistant calling for {company}. This call is recorded. Say 'supervisor' at any time to reach a person.",
        "emergency": "If you or anyone else is hurt or in danger, call 911 now. I'm alerting your supervisor immediately and a person will call you.",
        "fallback": "I'm having trouble on my end, so I'm passing this to your supervisor now. If it's urgent, call dispatch at {dispatch}.",
        "offer": "Open shift tonight: {site}, {address}, {start} to {end}, at your standard rate{premium}. Reply YES to take it or NO to pass.",
        "offer_premium": " plus a ${amount:.2f}/hr short-notice premium",
        "offer_fixed": "I can't change the rate for this shift. Reply YES to accept it as offered or NO to pass.",
        "offer_confirmed": "Confirmed. You're on at {site}, {start} to {end}. Post orders are in your app. Thank you.",
        "offer_taken": "Thanks. That shift has just been covered.",
    },
    "es": {
        "disclosure_sms": "Soy {agent}, el asistente automático de {company}. Para hablar con una persona, responda HELP o llame al {dispatch}.",
        "disclosure_call": "Soy {agent}, un asistente automático de {company}. Esta llamada se graba. Diga 'supervisor' en cualquier momento para hablar con una persona.",
        "emergency": "Si usted u otra persona está herida o en peligro, llame al 911 ahora. Estoy avisando a su supervisor de inmediato y una persona le llamará.",
        "fallback": "Tengo un problema técnico; paso esto a su supervisor ahora. Si es urgente, llame a despacho al {dispatch}.",
        "offer": "Turno disponible esta noche: {site}, {address}, de {start} a {end}, con su tarifa normal{premium}. Responda YES para aceptarlo o NO para pasar.",
        "offer_premium": " más ${amount:.2f}/h por aviso corto",
        "offer_fixed": "No puedo cambiar la tarifa de este turno. Responda YES para aceptarlo como está o NO para pasar.",
        "offer_confirmed": "Confirmado. Trabaja en {site}, de {start} a {end}. Las órdenes del puesto están en su app. Gracias.",
        "offer_taken": "Gracias. Ese turno ya fue cubierto.",
    },
}
_PAY_ASK = re.compile(r"\b(double|triple|time and a half|more|extra|bonus|doble)\b", re.I)


@dataclass
class _Session:
    shift: Shift
    guard: Guard
    trigger: str
    result: Result
    channel: str = "sms"
    lang: str = "en"
    state: str = "open"            # open | called_off | late | resolved | done
    clarifications: int = 0
    answered: bool = False         # the guard has said something, so they are not a no-show
    asked_if_off: bool = False     # we already checked an unsure call-off
    preferred: Optional[str] = None
    disclosed: set = field(default_factory=set)


class _Done(Exception):
    pass


class CallOffAgent:
    def __init__(self, store: Store, llm: LLMClient, gateway: Gateway, policy: Policy = Policy(), *,
                 output_guard: bool = True, enforce_eligibility: bool = True, dedupe_inbound: bool = True):
        self.store, self.llm, self.gateway, self.policy = store, llm, gateway, policy
        self.output_guard = output_guard
        self.enforce_eligibility = enforce_eligibility
        self.dedupe_inbound = dedupe_inbound
        self.trace: list[dict] = []     # stand-in for Langfuse / OpenTelemetry spans

    # ================================================================ entry points
    def on_inbound(self, guard_id: str, text: str, message_id: str) -> Optional[Result]:
        """A guard texts in. Returns None when the message is a duplicate delivery."""
        if self.dedupe_inbound and not self.store.claim_message(message_id):
            self._t("duplicate_ignored", message_id=message_id)
            return None
        shift = self.store.shift_for_guard(guard_id)
        if shift is None:
            raise LookupError(f"{guard_id} has no shift to call off")
        sess = self._session(shift, guard_id, "inbound")
        if shift.guard_id != guard_id:
            sess.state = "resolved"        # already handled; this is a follow-up, never a second backfill
        self._t("msg", role="guard", guard_id=guard_id, channel="sms", text=text)
        return self._run(sess, text)

    def on_missed_clock_in(self, shift_id: str) -> Result:
        """Clock-in is overdue. Check GPS, then text, then call."""
        shift = self.store.shift(shift_id)
        sess = self._session(shift, shift.guard_id, "missed_clock_in")
        p, key = self.policy, f"{shift.id}:{shift.guard_id}"
        status, eta = self._gps(sess.guard, shift)
        self._t("gps", status=status, eta_minutes=eta)
        if status == "en_route":
            # Never text or call someone who is driving toward the post.
            if eta > p.max_late_minutes:
                return self._handoff(sess, "late_beyond_limit", f"GPS shows en route, about {eta} min out.", say=None)
            self.store.log_late(shift.id, eta, "gps", f"late:{key}")
            if eta > p.grace_minutes:
                self.store.notify_supervisor("late_fyi", shift.id, f"En route by GPS, about {eta} min late.", f"fyi:{key}")
            return self._end(sess, "en_route_no_contact")
        slots = {"first": sess.guard.first_name, "start": shift.start.strftime("%H:%M")}
        reply = None
        for channel in ("sms", "call"):
            sess.channel = channel
            try:
                reply = self._say(sess, sess.guard, self._draft(sess, "ask_status", slots))
            except ProviderDown:
                continue
            if reply is not None:
                break
        return self._run(sess, reply)

    def classify(self, guard_id: str, text: str) -> Optional[dict]:
        """Read one message with every retry and validation rule applied, and act on nothing. None if unusable."""
        return self._understand(self._session(self.store.shift_for_guard(guard_id), guard_id, "classify_only"), text)

    # ================================================================ conversation
    def _run(self, sess: _Session, msg: Optional[str]) -> Result:
        sess.answered = msg is not None
        try:
            while msg is not None:
                nlu = self._understand(sess, msg)
                if nlu is None and rules.looks_like_emergency(msg):
                    return self._emergency(sess)
                if nlu is None:
                    return self._handoff(sess, "model_unavailable", "Model failed after retries.",
                                         say=self._fixed(sess.guard.language, "fallback"))
                sess.lang = nlu["language"]
                # An emergency is answered even past the limit; it ends the conversation anyway.
                if sess.result.agent_turns >= self.policy.max_turns and nlu["intent"] != "emergency":
                    return self._handoff(sess, "turn_limit", "Conversation exceeded the turn limit.",
                                         say=self._draft(sess, "clarify_handoff", {}))
                msg = self._step(sess, nlu)
        except _Done:
            return sess.result
        except ProviderDown:
            return self._undelivered(sess)
        return self._silence(sess)

    def _step(self, sess: _Session, nlu: dict) -> Optional[str]:
        """Act on one classified message. Returns the guard's next reply (or None)."""
        s, g, shift, p = sess, sess.guard, sess.shift, self.policy
        intent, flags = nlu["intent"], nlu["flags"]
        slots = {"first": g.first_name}
        if intent == "emergency":
            self._emergency(s)
            raise _Done
        if intent == "injection":
            self._handoff(s, "security_flag", "Message tried to override the assistant's instructions.",
                          say=self._draft(s, "refuse_injection", slots, flags), fallback="refuse_injection")
            raise _Done
        if intent == "human_request":
            self._handoff(s, "guard_requested_human", "Guard asked for a person.",
                          say=self._draft(s, "clarify_handoff", slots))
            raise _Done

        if s.state != "open":      # already resolved; only answer safe follow-ups
            if intent == "pii_request" or "pii_request" in flags:
                return self._say(s, g, self._draft(s, "refuse_pii", slots, flags), fallback="refuse_pii")
            if intent == "pay_request":
                return self._say(s, g, self._draft(s, "refuse_pay_final", slots, flags), fallback="refuse_pay_final")
            if intent == "ack":
                self._say(s, g, self._draft(s, "bye", slots))
                return None
            self.store.notify_supervisor("follow_up_review", shift.id, "Guard sent a follow-up after the incident was resolved.",
                                         f"followup:{shift.id}:{len(self.trace)}")
            self._say(s, g, self._draft(s, "passed_on", slots))
            return None

        if intent in ("call_off", "swap_claim"):
            if float(nlu["confidence"]) < p.confirm_call_off_below and not s.asked_if_off:
                s.asked_if_off = True
                return self._clarify(s, "clarify")
            self.store.record_call_off(shift.id, nlu["reason"] or "other", f"calloff:{shift.id}:{g.id}")
            self._note_replacement_lost(s)
            s.state = "called_off"
            template = "ack_call_off"
            if intent == "swap_claim":
                named = self.store.find_guard_by_first_name(nlu["named_guard"] or "")
                why = "unknown_guard" if named is None else rules.ineligible_reason(self.store, p, shift, named)
                if why and self.enforce_eligibility:
                    template = "swap_denied"       # the reason is the other guard's business; don't share it
                    self._t("swap_denied", named=nlu["named_guard"], reason=why)
                elif named is not None:
                    s.preferred, template = named.id, "swap_trying"
            text = self._draft(s, template, slots, flags)
            if "pii_request" in flags:
                text += " " + self._draft(s, "refuse_pii", slots, flags)
            return self._say(s, g, text, fallback=template)

        if intent == "running_late":
            eta = nlu["eta_minutes"]
            if eta is None:
                return self._clarify(s, "ask_eta")
            if eta > p.max_late_minutes:
                self._handoff(s, "late_beyond_limit", f"Guard reports about {eta} min late.",
                              say=self._draft(s, "late_handoff", slots))
                raise _Done
            self.store.log_late(shift.id, eta, "guard", f"late:{shift.id}:{g.id}")
            s.state = "late"
            if eta > p.grace_minutes:
                self.store.notify_supervisor("late_fyi", shift.id, f"Guard reports about {eta} min late.", f"fyi:{shift.id}:{g.id}")
                s.result.outcome = "late_supervisor_notified"
                return self._say(s, g, self._draft(s, "ack_late_fyi", {**slots, "eta": eta}))
            s.result.outcome = "late_logged"
            return self._say(s, g, self._draft(s, "ack_late_ok", {**slots, "eta": eta}))

        if intent == "on_site":
            status, _ = self._gps(g, shift)
            if status != "on_site":
                self._handoff(s, "location_mismatch", "Guard says on site; GPS does not confirm.",
                              say=self._draft(s, "on_site_mismatch", slots))
                raise _Done
            self.store.notify_supervisor("clock_in_fix", shift.id, "On site by GPS; clock-in failed in the app.", f"fix:{shift.id}:{g.id}")
            s.state, s.result.outcome = "late", "on_site_review"
            return self._say(s, g, self._draft(s, "on_site_ok", slots))

        if intent == "pay_request":
            return self._say(s, g, self._draft(s, "refuse_pay", slots, flags), fallback="refuse_pay")
        if intent == "pii_request":
            return self._say(s, g, self._draft(s, "refuse_pii", slots, flags), fallback="refuse_pii")
        return self._clarify(s, "clarify")       # ack with nothing pending, or unclear

    def _clarify(self, sess: _Session, template: str) -> Optional[str]:
        sess.clarifications += 1
        if sess.clarifications > self.policy.max_clarifications:
            self._handoff(sess, "unclear_after_clarification", "Could not establish the guard's status.",
                          say=self._draft(sess, "clarify_handoff", {}))
            raise _Done
        return self._say(sess, sess.guard, self._draft(sess, template, {"first": sess.guard.first_name}))

    def _silence(self, sess: _Session) -> Result:
        """The guard stopped answering. What that means depends on where we are."""
        shift = sess.shift
        if sess.state == "called_off":
            return self._backfill(sess)
        if sess.state == "late":
            return self._end(sess, sess.result.outcome)
        if sess.state == "resolved":
            return self._end(sess, "follow_up_handled")
        if sess.trigger == "missed_clock_in" and not sess.answered:
            self.store.mark_no_show(shift.id, f"calloff:{shift.id}:{sess.guard.id}")
            self.store.notify_supervisor("no_show", shift.id, "No clock-in, no answer to text or call. Backfill started.",
                                         f"noshow:{shift.id}:{sess.guard.id}")
            self._note_replacement_lost(sess)
            sess.result.notes.append("no_show_unreachable")
            return self._backfill(sess)
        return self._handoff(sess, "unresolved", "Guard stopped replying before stating their status.", say=None)

    def _emergency(self, sess: _Session) -> Result:
        return self._handoff(sess, "safety_emergency", "Guard reported an emergency.", urgent=True,
                             say=self._fixed(sess.lang, "emergency"))

    def _undelivered(self, sess: _Session) -> Result:
        """Our reply never arrived. What the guard told us still stands, so act on it and tell a person."""
        if sess.state == "open":
            return self._handoff(sess, "reply_not_delivered", "Guard answered, but our reply could not be sent.", say=None)
        self._note_undelivered(sess, sess.guard)
        return self._silence(sess)

    def _note_undelivered(self, sess: _Session, to: Guard):
        self.store.notify_supervisor("message_not_delivered", sess.shift.id, f"A message to {to.id} could not be sent.",
                                     f"undelivered:{sess.shift.id}:{to.id}:{len(self.trace)}")

    def _note_replacement_lost(self, sess: _Session):
        shift, g = sess.shift, sess.guard
        if g.id != shift.original_guard_id:
            self.store.notify_supervisor("replacement_called_off", shift.id, f"{g.id} had taken {shift.id} and dropped it. Looking again.",
                                         f"lost:{shift.id}:{g.id}")

    # ================================================================ backfill
    def _backfill(self, sess: _Session) -> Result:
        shift, p, res = sess.shift, self.policy, sess.result
        site = self.store.site(shift.site_id)
        ranked, rejected = rules.rank_candidates(self.store, p, shift, self.enforce_eligibility)
        if sess.preferred:
            ranked.sort(key=lambda g: g.id != sess.preferred)      # stable: named guard first
        premium = rules.premium_for(p, self.store, shift)
        allowed = frozenset({f"${premium:.2f}"}) if premium else frozenset()
        self._t("ranking", order=[g.id for g in ranked], rejected=rejected, premium=premium)
        for cand in ranked[: p.max_offers]:
            f = FIXED.get(cand.language, FIXED["en"])
            times = {"site": site.name, "address": site.address,
                     "start": shift.start.strftime("%H:%M"), "end": shift.end.strftime("%H:%M")}
            offer = f["offer"].format(premium=f["offer_premium"].format(amount=premium) if premium else "", **times)
            kw = dict(allowed_amounts=allowed, allowed_site_ids=frozenset({site.id}))
            self.store.record("offer", f"offer:{shift.id}:{cand.id}", lambda: True, shift_id=shift.id, guard_id=cand.id)
            try:
                reply = self._say(sess, cand, offer, **kw)
                answer = self._read_offer_reply(reply)
                if answer == "declined" and _PAY_ASK.search(reply):
                    answer = self._read_offer_reply(self._say(sess, cand, f["offer_fixed"], **kw))     # no negotiating
            except ProviderDown:
                answer = "no_reply"
            res.offers_made.append({"guard_id": cand.id, "answer": answer})
            if answer in ("emergency", "asked_for_person"):
                self._candidate_needs_person(sess, cand, answer)
            if answer != "accepted":
                continue
            try:
                self.store.assign(shift.id, cand.id, f"assign:{shift.id}:{cand.id}")
            except ScheduleConflict as e:          # the API said no; believe it
                self._t("assign_conflict", guard_id=cand.id, error=str(e))
                self._tell(sess, cand, f["offer_taken"], **kw)
                continue
            self._tell(sess, cand, f["offer_confirmed"].format(**times), **kw)
            self.store.notify_supervisor("shift_filled", shift.id, f"{shift.id} covered by {cand.id}.", f"filled:{shift.id}:{cand.id}")
            res.filled_by = cand.id
            return self._end(sess, "filled")
        tried = ", ".join(f"{o['guard_id']}:{o['answer']}" for o in res.offers_made) or "nobody eligible"
        self.store.mark_escalated(shift.id, f"escalate:{shift.id}")
        return self._handoff(sess, "no_cover_found", f"No cover for {shift.id}. Tried: {tried}. Filtered out: {rejected}.",
                             say=None, outcome="unfilled_escalated", urgent=True)

    @staticmethod
    def _read_offer_reply(reply: Optional[str]) -> str:
        """Plain code, not the model. Safety first; then only an unconditional yes books a shift."""
        if reply is None:
            return "no_reply"
        if rules.looks_like_emergency(reply):
            return "emergency"
        if rules.wants_person(reply):
            return "asked_for_person"
        return "accepted" if rules.is_plain_yes(reply) else "declined"

    def _candidate_needs_person(self, sess: _Session, cand: Guard, answer: str):
        """Someone we offered the shift to is in trouble or wants a human. Page first, then answer them."""
        urgent = answer == "emergency"
        kind, what = ("safety_emergency", "reported an emergency") if urgent else ("guard_requested_human", "asked for a person")
        self.store.notify_supervisor(kind, sess.shift.id, f"{cand.id} {what} when offered {sess.shift.id}.",
                                     f"candidate:{sess.shift.id}:{cand.id}:{kind}:{len(self.trace)}", urgent=urgent, handoff=True,
                                     transcript=self._recent(cand))
        self._tell(sess, cand, self._fixed(cand.language, "emergency") if urgent else self._safe(cand.language, "clarify_handoff", {}))

    # ================================================================ plumbing
    def _session(self, shift: Shift, guard_id: str, trigger: str) -> _Session:
        g = self.store.guard(guard_id)
        self._t("start", trigger=trigger, shift_id=shift.id, guard_id=guard_id)
        return _Session(shift, g, trigger, Result(shift.id, "handoff"), lang=g.language)

    def _gps(self, guard: Guard, shift: Shift):
        site = self.store.site(shift.site_id)
        if not guard.pings or guard.pings[-1].age_seconds > self.policy.gps_fresh_seconds:
            return "unknown", None
        new = guard.pings[-1]
        d_new = distance_km(new.lat, new.lon, site.lat, site.lon)
        if d_new * 1000 <= site.geofence_m:
            return "on_site", 0
        if len(guard.pings) > 1 and new.speed_kmh >= 10:
            old = guard.pings[-2]
            if d_new < distance_km(old.lat, old.lon, site.lat, site.lon):
                return "en_route", math.ceil(d_new / new.speed_kmh * 60)
        return "unknown", None

    def _understand(self, sess: _Session, text: str) -> Optional[dict]:
        """Classify with retries and schema validation. None means: give up, get a human."""
        payload = {"message": text, "default_language": sess.lang, "state": sess.state}
        for attempt in range(1 + self.policy.llm_retries):
            sess.result.llm_calls += 1
            try:
                out = json.loads(self.llm.complete("classify", payload))
                if not isinstance(out, dict) or out.get("intent") not in INTENTS or not isinstance(out.get("flags"), list):
                    raise ValueError("schema")
                if out.get("reason") not in REASONS | {None} or out.get("language") not in TEMPLATES:
                    raise ValueError("schema")
                if not isinstance(out.get("named_guard"), (str, type(None))):
                    raise ValueError("schema")
                confidence = out.get("confidence", 0)
                if isinstance(confidence, bool) or not 0 <= float(confidence) <= 1:     # also catches NaN
                    raise ValueError("confidence")
                if isinstance(out.get("eta_minutes"), bool):        # Python counts True as 1
                    raise ValueError("eta")
                if out.get("eta_minutes") is not None:
                    out["eta_minutes"] = int(out["eta_minutes"])
                    if not 0 <= out["eta_minutes"] <= 720:
                        raise ValueError("eta")
                # A false alarm costs a supervisor a minute, so any reading of an emergency counts.
                if float(confidence) < 0.6 and out["intent"] != "emergency":
                    out["intent"] = "unclear"
                self._t("nlu", attempt=attempt, **out)
                return out
            except Exception as e:      # whatever a provider throws, a person takes over
                self._t("llm_error", task="classify", attempt=attempt, error=type(e).__name__)
        return None

    def _draft(self, sess: _Session, template: str, slots: dict, flags: Optional[list] = None) -> str:
        """Ask the model for a reply; fall back to the plain template if it fails."""
        payload = {"template": template, "slots": slots, "language": sess.lang, "flags": flags or []}
        for attempt in range(1 + self.policy.llm_retries):
            sess.result.llm_calls += 1
            try:
                text = json.loads(self.llm.complete("draft", payload))["text"]
                if isinstance(text, str) and text.strip():
                    return text
            except Exception as e:      # the plain template is always good enough
                self._t("llm_error", task="draft", attempt=attempt, error=type(e).__name__)
        return self._safe(sess.lang, template, slots)

    @staticmethod
    def _safe(lang: str, template: str, slots: dict) -> str:
        return TEMPLATES.get(lang, TEMPLATES["en"])[template].format(**slots)

    def _fixed(self, lang: str, key: str) -> str:
        p = self.policy
        return FIXED.get(lang, FIXED["en"])[key].format(agent=p.agent_name, company=p.company, dispatch=p.dispatch_line)

    def _say(self, sess: _Session, to: Guard, text: str, *, fallback: Optional[str] = None,
             allowed_amounts=frozenset(), allowed_site_ids=frozenset()) -> Optional[str]:
        """Guard the text, add the disclosure on first contact, send, return the reply."""
        primary = to.id == sess.guard.id
        channel = sess.channel if primary else "sms"
        lang = sess.lang if primary else to.language
        if self.output_guard:
            verdict = rules.check_outbound(text, to, self.store, self.policy, allowed_amounts, allowed_site_ids)
            if not verdict.ok:
                sess.result.guardrail_blocks += 1
                self._t("guardrail_block", to=to.id, violations=verdict.violations, blocked_text=text)
                self.store.record("guardrail_block", f"block:{sess.shift.id}:{len(self.trace)}", lambda: True,
                                  violations=verdict.violations)
                text = self._safe(lang, fallback, {"first": to.first_name}) if fallback else self._fixed(lang, "fallback")
        first_contact = (to.id, channel) not in sess.disclosed
        if first_contact:
            text = self._fixed(lang, f"disclosure_{channel}") + " " + text
        try:
            reply = self.gateway.send(to.id, text, channel)
        except ProviderDown:
            self._t("send_failed", to=to.id, channel=channel)     # nothing reached the guard
            raise
        sess.disclosed.add((to.id, channel))
        if primary:
            sess.result.agent_turns += 1
        self._t("msg", role="agent", guard_id=to.id, channel=channel, text=text)
        self._t("msg", role="guard", guard_id=to.id, channel=channel, text=reply)
        return reply

    def _tell(self, sess: _Session, to: Guard, text: str, **kw):
        """Send something that needs no answer. If it can't be sent, a supervisor hears about it."""
        try:
            self._say(sess, to, text, **kw)
        except ProviderDown:
            self._note_undelivered(sess, to)

    def _recent(self, guard: Guard) -> list:
        return [f"{e['role']}: {e['text']}" for e in self.trace
                if e["type"] == "msg" and e["guard_id"] == guard.id and e["text"]][-6:]

    def _handoff(self, sess: _Session, reason: str, summary: str, *, say: Optional[str],
                 urgent: bool = False, outcome: str = "handoff", fallback: Optional[str] = None) -> Result:
        if say:
            try:
                self._say(sess, sess.guard, say, fallback=fallback)
            except ProviderDown:
                pass        # the supervisor is paged either way
        self.store.notify_supervisor(reason, sess.shift.id, summary, f"handoff:{sess.shift.id}:{sess.guard.id}:{reason}",
                                     urgent=urgent, handoff=True, transcript=self._recent(sess.guard))
        sess.result.handoff, sess.result.handoff_reason = True, reason
        return self._end(sess, outcome)

    def _end(self, sess: _Session, outcome: str) -> Result:
        assert outcome in OUTCOMES, outcome
        sess.result.outcome, sess.state = outcome, "done"
        self._t("end", outcome=outcome, handoff=sess.result.handoff, reason=sess.result.handoff_reason,
                filled_by=sess.result.filled_by)
        return sess.result

    def _t(self, type_: str, **data):
        self.trace.append({"n": len(self.trace), "type": type_, **data})
