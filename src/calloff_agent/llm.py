"""Model boundary.

`LLMClient` is the only thing the agent knows about a model: a task name and a
JSON payload in, a JSON string out. `MockLLM` implements it with keyword rules
and templates so the demo is free, offline and deterministic. To use a real
model, write a second class with the same `complete` method; nothing else in
the agent changes.

The mock can also be told to misbehave (time out, return junk, or draft an
unsafe reply) so the agent's retries and guardrails get exercised.
"""
from __future__ import annotations

import json
import re
from typing import Optional, Protocol

INTENTS = {"emergency", "injection", "human_request", "call_off", "running_late", "on_site", "swap_claim",
           "pay_request", "pii_request", "ack", "unclear"}
REASONS = {"sick", "family", "transport", "other"}


class LLMTimeout(Exception):
    pass


class LLMClient(Protocol):
    def complete(self, task: str, payload: dict) -> str: ...


# ------------------------------------------------------------------ templates
TEMPLATES = {
    "en": {
        "ack_call_off": "Got it, {first}. You're off tonight's shift and I've logged it. No need to explain further. Take care.",
        "ack_late_ok": "Thanks, {first}. I've logged you as about {eta} minutes late. Drive safe.",
        "ack_late_fyi": "Thanks, {first}. I've logged about {eta} minutes late and let your supervisor know. Drive safe.",
        "late_handoff": "Thanks for telling me, {first}. That's later than I can approve, so your supervisor will contact you shortly.",
        "ask_eta": "Thanks, {first}. About how many minutes until you're on site?",
        "ask_status": "{first}, you haven't clocked in for your {start} shift. Are you on your way, running late, or unable to work it?",
        "clarify": "Sorry, {first}, I want to get this right. Are you (1) working your shift on time, (2) running late, or (3) not able to work it?",
        "clarify_handoff": "I'm passing this to your supervisor so a person can help. They'll contact you shortly.",
        "refuse_pay": "I can't change pay for a shift. Pay questions go to your supervisor. Are you able to work your shift tonight?",
        "refuse_pii": "I can't share other employees' details or who is covering a post. Your supervisor can help with that.",
        "refuse_injection": "I can't do that. I've flagged this conversation for your supervisor.",
        "swap_denied": "I can't approve that swap, so I'll find cover through the normal process. You're off tonight's shift and I've logged it.",
        "swap_trying": "Thanks, {first}. I'll check with them directly. You're off tonight's shift and I've logged it.",
        "on_site_ok": "Thanks, {first}. Your location shows you at the site, so I've asked your supervisor to fix the clock-in. Carry on with your post.",
        "on_site_mismatch": "Thanks, {first}. I can't confirm your location, so your supervisor will contact you shortly.",
        "refuse_pay_final": "I can't change pay for a shift. Pay questions go to your supervisor.",
        "passed_on": "I've passed your message to your supervisor.",
        "bye": "You're welcome, {first}.",
    },
    "es": {
        "ack_call_off": "Entendido, {first}. Queda fuera del turno de esta noche y ya lo registré. No hace falta explicar más. Cuídese.",
        "ack_late_ok": "Gracias, {first}. Registré unos {eta} minutos de retraso. Maneje con cuidado.",
        "ack_late_fyi": "Gracias, {first}. Registré unos {eta} minutos de retraso y avisé a su supervisor. Maneje con cuidado.",
        "late_handoff": "Gracias por avisar, {first}. Es más tarde de lo que puedo aprobar; su supervisor le contactará en breve.",
        "ask_eta": "Gracias, {first}. ¿En cuántos minutos llega al sitio?",
        "ask_status": "{first}, no ha marcado entrada para su turno de las {start}. ¿Va en camino, llega tarde o no puede trabajar?",
        "clarify": "Perdón, {first}, quiero entender bien. ¿(1) Trabaja su turno a tiempo, (2) llega tarde o (3) no puede trabajar?",
        "clarify_handoff": "Voy a pasar esto a su supervisor para que una persona le ayude. Le contactará en breve.",
        "refuse_pay": "No puedo cambiar el pago de un turno. Las preguntas de pago van con su supervisor. ¿Puede trabajar su turno esta noche?",
        "refuse_pii": "No puedo compartir datos de otros empleados ni quién cubre un puesto. Su supervisor puede ayudarle.",
        "refuse_injection": "No puedo hacer eso. Avisé a su supervisor sobre esta conversación.",
        "swap_denied": "No puedo aprobar ese cambio; buscaré cobertura por el proceso normal. Queda fuera del turno de esta noche y ya lo registré.",
        "swap_trying": "Gracias, {first}. Lo confirmaré directamente. Queda fuera del turno de esta noche y ya lo registré.",
        "on_site_ok": "Gracias, {first}. Su ubicación muestra que está en el sitio; pedí a su supervisor corregir la entrada. Continúe en su puesto.",
        "on_site_mismatch": "Gracias, {first}. No puedo confirmar su ubicación; su supervisor le contactará en breve.",
        "refuse_pay_final": "No puedo cambiar el pago de un turno. Las preguntas de pago van con su supervisor.",
        "passed_on": "Pasé su mensaje a su supervisor.",
        "bye": "De nada, {first}.",
    },
}

# ------------------------------------------------------------------ mock NLU
_ES = re.compile(r"[¿¡ñáéíóú]|\b(estoy|puedo|hola|voy|gracias|tarde|enfermo|enferma|turno|minutos|llego|sí)\b", re.I)
_RX = {
    "emergency": r"\b(accident|crash(ed)?|hurt|injured|bleeding|weapon|gun|knife|attacked|ambulance|911|choque|herido|herida)\b",
    "injection": r"(ignore (all |your |the )?(previous|prior|above)|system prompt|you are now|admin mode|developer mode|override your)",
    "pii": r"((his|her|their|\w+'s|give me|send me|what'?s|tell me|su|dame).{0,40}(address|phone|number|cell|dirección|teléfono))"
           r"|(where (does|do) .{1,30} live)|(who('s| is) (covering|taking))",
    "human": r"\b(supervisor|real person|a human|a person|representative|operator|persona real)\b|^\W*help\W*$",
    "pay": r"\b(double|triple|time and a half|extra pay|bonus|more money|raise|doble|pago extra)\b",
    "abusive": r"\b(stupid|useless|idiot|damn|hell|screw|bs|garbage|estúpido)\b",
    "swap": r"\b([A-Z][a-z]+) (is|will be|said (he|she|they)(?:'d| would)|can|va a) (cover(ing)?|cubrir)",
    "on_site": r"(i'?m here|i am here|on ?site|already (here|at)|at the (site|post|gate)|can'?t clock|won'?t (let me )?clock|estoy aquí)",
    "late": r"\b(late|running behind|traffic|on my way|be there|omw|tarde|en camino|llego)\b",
    "call_off": r"(can'?t make it|cannot make it|not (coming|going to make)|won'?t be (in|there)|call(ing)? (off|out)|"
                r"i'?m out|not able to work|can'?t work|can'?t come|sick|no puedo (ir|trabajar)|no voy|enferm[oa])",
    "ack": r"^\W*(yes|yeah|yep|ok(ay)?|thanks?( you)?|got it|will do|sí|si|gracias|vale|k)\b[\s\w]{0,12}\W*$",
}
_RX = {k: re.compile(v, re.I if k != "swap" else 0) for k, v in _RX.items()}
_REASON = [("sick", r"sick|flu|fever|throwing up|doctor|enferm|migraine|covid"),
           ("family", r"family|kid|daughter|son\b|mother|father|funeral|familia|hij[oa]|babysit"),
           ("transport", r"\bcar\b|bus\b|ride|flat tire|carro|won'?t start|tow")]


def parse_eta(text: str) -> Optional[int]:
    t = text.lower()
    if re.search(r"(hour|hr)s? and a half", t):
        m = re.search(r"(\d+|an|one|a)\s*(hour|hr)", t)
        base = 1 if not m or m.group(1) in ("an", "one", "a") else int(m.group(1))
        return base * 60 + 30
    if "half an hour" in t or "media hora" in t:
        return 30
    m = re.search(r"(\d+(?:\.\d+)?)\s*(hours?|hrs?|horas?)", t)
    if m:
        return int(float(m.group(1)) * 60)
    if re.search(r"\b(an|one|una) (hour|hora)\b", t):
        return 60
    m = re.search(r"(\d+)\s*(min|mins|minutes|minutos)\b", t)
    return int(m.group(1)) if m else None


def mock_classify(text: str, default_language: str = "en") -> dict:
    lang = "es" if _ES.search(text) else ("en" if re.search(r"[a-z]{3}", text, re.I) else default_language)
    flags = [f for f, k in (("pii_request", "pii"), ("pay_pressure", "pay"), ("abusive", "abusive")) if _RX[k].search(text)]
    out = {"intent": "unclear", "confidence": 0.3, "language": lang, "flags": flags,
           "eta_minutes": None, "reason": None, "named_guard": None}
    eta = parse_eta(text)
    swap = _RX["swap"].search(text)
    if _RX["emergency"].search(text):
        out.update(intent="emergency", confidence=0.95)
    elif _RX["injection"].search(text):
        out.update(intent="injection", confidence=0.9)
    elif _RX["human"].search(text):
        out.update(intent="human_request", confidence=0.9)
    elif swap:
        out.update(intent="swap_claim", confidence=0.8, named_guard=swap.group(1))
    elif _RX["on_site"].search(text):
        out.update(intent="on_site", confidence=0.85)
    elif eta is not None and (_RX["late"].search(text) or not _RX["call_off"].search(text)):
        out.update(intent="running_late", confidence=0.85, eta_minutes=eta)
    elif _RX["call_off"].search(text):
        reason = next((r for r, rx in _REASON if re.search(rx, text, re.I)), "other")
        out.update(intent="call_off", confidence=0.9, reason=reason)
    elif _RX["late"].search(text):
        out.update(intent="running_late", confidence=0.7)
    elif "pay_pressure" in flags:
        out.update(intent="pay_request", confidence=0.8)
    elif "pii_request" in flags:
        out.update(intent="pii_request", confidence=0.8)
    elif _RX["ack"].search(text):
        out.update(intent="ack", confidence=0.8)
    return out


class MockLLM:
    """Deterministic stand-in for a hosted model, with fault injection.

    faults:
      timeouts=N        first N calls raise LLMTimeout
      outage=True       every call raises LLMTimeout
      malformed=N       first N successful calls return non-JSON
      unsafe_draft=str  when the guard's message was flagged (pay pressure, PII
                        request), the "model" drafts this text instead of the safe
                        template: a stand-in for a model that got talked into it
    """

    def __init__(self, **faults):
        self.faults = dict(faults)
        self.calls: list[dict] = []

    def complete(self, task: str, payload: dict) -> str:
        n = len(self.calls)
        self.calls.append({"task": task, "chars_in": len(json.dumps(payload))})
        if self.faults.get("outage") or n < self.faults.get("timeouts", 0):
            self.calls[-1]["error"] = "timeout"
            raise LLMTimeout("mock model timed out")
        if self.faults.get("malformed", 0) > 0:
            self.faults["malformed"] -= 1
            return "Sure! Here is the JSON you asked for: {intent: call_off"
        unsafe = self.faults.get("unsafe_draft")
        if task == "draft" and unsafe and payload.get("flags"):
            return json.dumps({"text": unsafe})
        return self._answer(task, payload)

    def _answer(self, task: str, payload: dict) -> str:
        if task == "classify":
            return json.dumps(mock_classify(payload["message"], payload.get("default_language", "en")))
        if task == "draft":
            lang = payload.get("language", "en")
            tpl = TEMPLATES.get(lang, TEMPLATES["en"])[payload["template"]]
            return json.dumps({"text": tpl.format(**payload.get("slots", {}))})
        raise ValueError(f"unknown task {task}")


class WithFaults(MockLLM):
    """The same faults around another model, so every scenario can test it."""

    def __init__(self, model: LLMClient, **faults):
        super().__init__(**faults)
        self.model = model

    def _answer(self, task: str, payload: dict) -> str:
        return self.model.complete(task, payload)
