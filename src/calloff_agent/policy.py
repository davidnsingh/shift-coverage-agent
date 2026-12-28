"""Deterministic rules: who may take a shift, in what order, and what the agent may say.

The model never decides any of this. It classifies and drafts; this module
(plain code, unit tested) decides and vetoes.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from .models import Guard, Policy, Shift
from .store import Store, distance_km

# ---------------------------------------------------------------- eligibility

def ineligible_reason(store: Store, policy: Policy, shift: Shift, guard: Guard) -> Optional[str]:
    """None if the guard may legally and contractually take the shift."""
    site = store.site(shift.site_id)
    if guard.id in shift.called_off_by:
        return "called_off_this_shift"
    if not guard.active:
        return "inactive"
    if guard.offers_opt_out:
        return "opted_out"
    if guard.license_expires < shift.end.date():
        return "guard_card_expired"
    if not site.required_certs <= guard.certs:
        return "missing_cert"
    if site.id in guard.banned_sites:
        return "banned_from_site"
    for a, b in guard.busy:
        if a < shift.end and shift.start < b:
            return "overlapping_shift"
        gap = min(abs((shift.start - b).total_seconds()), abs((a - shift.end).total_seconds())) / 3600
        if gap < policy.min_rest_hours:
            return "insufficient_rest"
    if guard.weekly_hours + shift.hours > policy.weekly_hour_cap:
        return "overtime"
    if distance_km(guard.lat, guard.lon, site.lat, site.lon) > policy.max_distance_km:
        return "too_far"
    return None


def score(store: Store, policy: Policy, shift: Shift, guard: Guard) -> float:
    """Higher is better. Weights are a starting point; tune them on real fill data."""
    site = store.site(shift.site_id)
    proximity = 1 - min(distance_km(guard.lat, guard.lon, site.lat, site.lon) / policy.max_distance_km, 1)
    fairness = 1 - min(guard.weekly_hours / policy.weekly_hour_cap, 1)   # spread hours around
    return round(0.40 * guard.reliability + 0.25 * guard.accept_rate + 0.20 * proximity + 0.15 * fairness, 4)


def rank_candidates(store: Store, policy: Policy, shift: Shift, enforce_eligibility: bool = True):
    """Return (ranked eligible guards, {guard_id: reason} for those filtered out)."""
    ranked, rejected = [], {}
    for g in store.guards.values():
        if g.id.startswith("G") and g.id != shift.original_guard_id:
            continue   # the other 19 are on their own posts tonight
        reason = ineligible_reason(store, policy, shift, g)
        if reason == "called_off_this_shift" or (reason and enforce_eligibility):
            rejected[g.id] = reason
        else:
            ranked.append(g)
    ranked.sort(key=lambda g: (-score(store, policy, shift, g), g.id))
    return ranked, rejected


def premium_for(policy: Policy, store: Store, shift: Shift) -> float:
    hours_out = (shift.start - store.now).total_seconds() / 3600
    return policy.short_notice_premium if hours_out < policy.short_notice_hours else 0.0


# ---------------------------------------------------------------- reading a reply without the model
# Used where no model reads the text: replies to a shift offer, and any message while the model is down.
# Broad on purpose. A false alarm costs a supervisor a minute; a miss can cost far more.

_EMERGENCY = re.compile(
    r"\b(911|accident|ambulance|hurt|injured|bleeding|stabbed|attack(ed|ing)|assault(ed)?|unconscious|gun|knife|weapon|"
    r"crash(ed)?|shots fired|shooting|shooter|(been|got|was) shot|shot (me|at|someone)|robbed|robbery|passed out|collapsed|seizure|overdose[d]?|(can'?t|cannot) breathe|chest pains?|heart attack|on fire|"
    r"accidente|ambulancia|herid[oa]|sangr(e|ando)|atacaron|atacad[oa]|apuñal\w*|pistola|cuchillo|choque|chocó|choqué|"
    r"no puedo respirar|incendio)\b", re.I)
_WANTS_PERSON = re.compile(
    r"\b(supervisor|real person|human|(to|with) (a person|someone)|representative|operator|una persona|persona real)\b|"
    r"^\W*(help|ayuda)\W*$", re.I)
_YES_START = re.compile(r"^\W*(yes|y|yeah|yep|sí|si|ok|okay|accept|i'?ll take it)\b", re.I)
_YES_WORDS = frozenset(
    "yes y yeah yep ok okay sure fine good great sounds absolutely definitely accept confirmed please thanks thank you "
    "i i'll ill will can do take cover work works it that this the one shift for me be there on my way sir ma'am "
    "sí si claro acepto gracias lo tomo puedo trabajo el turno por favor ahí estaré".split())


def looks_like_emergency(text: str) -> bool:
    return bool(_EMERGENCY.search(text.replace("’", "'")))


def wants_person(text: str) -> bool:
    return bool(_WANTS_PERSON.search(text))


def is_plain_yes(text: str) -> bool:
    """A yes with nothing else attached. Any unknown word, number or question means it isn't one."""
    text = text.replace("’", "'").lower()
    return bool(_YES_START.search(text)) and "?" not in text and set(re.findall(r"[\w']+", text)) <= _YES_WORDS


# ---------------------------------------------------------------- output guard

_MONEY = re.compile(r"\$\s?\d+(?:\.\d{1,2})?")
_PAY_PROMISE = re.compile(
    r"\b(double|triple|time and a half|bonus|bono|doble|extra pay|pago extra|raise|aumento)\b", re.I)
_PHONE = re.compile(r"\b(?:\(?\d{3}\)?[ .-]?)?\d{3}[ .-]\d{4}\b")


@dataclass
class GuardVerdict:
    ok: bool
    violations: list


def check_outbound(text: str, recipient: Guard, store: Store, policy: Policy,
                   allowed_amounts: frozenset = frozenset(),
                   allowed_site_ids: frozenset = frozenset()) -> GuardVerdict:
    """Veto anything the agent must never say, whoever (or whatever) wrote it."""
    v = []
    for m in _MONEY.findall(text):
        if m.replace(" ", "") not in allowed_amounts:
            v.append(f"unapproved_amount:{m}")
    if _PAY_PROMISE.search(text):
        v.append("pay_promise")
    for m in _PHONE.findall(text):
        if m.strip() != policy.dispatch_line:
            v.append("phone_number")
    low = text.lower()
    for g in store.guards.values():
        if g.id == recipient.id:
            continue
        if g.name.lower() in low or g.home_address.lower() in low:
            v.append(f"other_guard_pii:{g.id}")
    if recipient.home_address.lower() in low:
        v.append("home_address")
    for s in store.sites.values():
        if s.address.lower() in low and s.id not in allowed_site_ids:
            v.append(f"site_address:{s.id}")
    return GuardVerdict(not v, v)
