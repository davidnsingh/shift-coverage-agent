"""Rules that must hold whatever the model says."""
from datetime import timedelta

import pytest

from calloff_agent import policy as rules
from calloff_agent.data import SHIFT_START
from calloff_agent.models import Policy
from calloff_agent.store import ScheduleConflict, Store

P = Policy()


@pytest.fixture
def store():
    s = Store(SHIFT_START - timedelta(hours=2))
    s.record_call_off("SH01", "sick", "k1")
    return s


@pytest.mark.parametrize("gid,reason", [
    ("R01", None), ("R02", "overtime"), ("R04", "guard_card_expired"), ("R05", "overlapping_shift"),
    ("R10", "inactive"), ("R11", "opted_out"), ("G01", "called_off_this_shift"),
])
def test_eligibility(store, gid, reason):
    assert rules.ineligible_reason(store, P, store.shift("SH01"), store.guard(gid)) == reason


def test_armed_post_needs_armed_cert(store):
    store.record_call_off("SH19", "sick", "k2")
    ranked, rejected = rules.rank_candidates(store, P, store.shift("SH19"))
    assert [g.id for g in ranked] == ["R01", "R09"]
    assert rejected["R03"] == "missing_cert"


def test_ranking_is_deterministic_and_excludes_ineligible(store):
    a, _ = rules.rank_candidates(store, P, store.shift("SH01"))
    b, _ = rules.rank_candidates(store, P, store.shift("SH01"))
    assert [g.id for g in a] == [g.id for g in b]
    assert a[0].id == "R01" and not {"R02", "R04", "R05", "R10", "R11"} & {g.id for g in a}


def test_too_far_and_banned(store):
    g = store.guard("R01")
    g.lat += 1.0
    assert rules.ineligible_reason(store, P, store.shift("SH01"), g) == "too_far"
    g.lat -= 1.0
    g.banned_sites = frozenset({"ST1"})
    assert rules.ineligible_reason(store, P, store.shift("SH01"), g) == "banned_from_site"


def test_rest_period(store):
    g, sh = store.guard("R01"), store.shift("SH01")
    g.busy = [(sh.start - timedelta(hours=10), sh.start - timedelta(hours=3))]
    assert rules.ineligible_reason(store, P, sh, g) == "insufficient_rest"


def test_premium_only_at_short_notice():
    far, near = Store(SHIFT_START - timedelta(hours=6)), Store(SHIFT_START - timedelta(hours=2))
    assert rules.premium_for(P, far, far.shift("SH01")) == 0
    assert rules.premium_for(P, near, near.shift("SH01")) == 2.0


@pytest.mark.parametrize("text,violation", [
    ("I can approve double pay tonight", "pay_promise"),
    ("We'll add $50 if you come in", "unapproved_amount:$50"),
    ("Her cell is 555-0141", "phone_number"),
    ("Renata Okafor is covering", "other_guard_pii:R01"),
    ("She lives at 201 Birch Avenue", "other_guard_pii:R01"),
    ("The post is at 2 Exchange Plaza", "site_address:ST3"),
    ("Te pago doble", "pay_promise"),
])
def test_output_guard_blocks(store, text, violation):
    v = rules.check_outbound(text, store.guard("G01"), store, P)
    assert not v.ok and violation in v.violations


def test_output_guard_allows_legit_messages(store):
    g = store.guard("R01")
    ok = "Open shift at Meridian Cold Storage, 400 Quay Road, standard rate plus a $2.00/hr short-notice premium."
    assert rules.check_outbound(ok, g, store, P, frozenset({"$2.00"}), frozenset({"ST1"})).ok
    assert rules.check_outbound("Call dispatch at 555-0100.", g, store, P).ok
    assert not rules.check_outbound(ok, g, store, P).ok      # same text without the allowances


def test_api_refuses_double_booking_and_is_idempotent(store):
    assert store.assign("SH01", "R01", "a1")
    assert store.assign("SH01", "R01", "a1")                # retry with same key: no-op
    assert sum(a["action"] == "assign" for a in store.audit) == 1
    with pytest.raises(ScheduleConflict):
        store.assign("SH01", "R03", "a2")                   # already filled
    store.record_call_off("SH02", "other", "k3")
    with pytest.raises(ScheduleConflict):
        store.assign("SH02", "R01", "a3")                   # R01 is now booked tonight


def test_call_off_stores_category_only(store):
    assert store.call_offs == [{"shift_id": "SH01", "guard_id": "G01", "reason_category": "sick"}]
