"""Workflow paths the 20 scenarios don't cover, driven through a scripted gateway."""
from datetime import timedelta

from calloff_agent.agent import CallOffAgent, ProviderDown
from calloff_agent.data import SHIFT_START
from calloff_agent.llm import MockLLM
from calloff_agent.models import GpsPing
from calloff_agent.store import Store


class Script:
    def __init__(self, primary, replies, offers=None, down=False):
        self.primary, self.replies, self.offers, self.down, self.sent = primary, list(replies), offers or {}, down, []

    def send(self, gid, text, channel):
        if self.down:
            raise ProviderDown()
        self.sent.append((gid, channel, text))
        q = self.replies if gid == self.primary else self.offers.get(gid, [])
        return q.pop(0) if q else None


def make(replies=(), offers=None, minutes=-120, llm=None, down=False, **flags):
    store = Store(SHIFT_START + timedelta(minutes=minutes))
    gw = Script("G01", replies, offers, down)
    return store, gw, CallOffAgent(store, llm or MockLLM(), gw, **flags)


def test_gives_up_after_two_clarifications():
    store, gw, agent = make(["hmm", "dunno", "eh"])
    res = agent.on_inbound("G01", "yo", "m1")
    assert res.handoff_reason == "unclear_after_clarification"
    assert store.shift("SH01").status == "scheduled"
    assert sum(1 for g, _, t in gw.sent if "(1)" in t) == 2


def test_late_without_eta_asks_for_it():
    store, gw, agent = make(["20 minutes"])
    res = agent.on_inbound("G01", "running late", "m1")
    assert res.outcome == "late_supervisor_notified"
    assert store.lateness == [{"shift_id": "SH01", "eta_minutes": 20, "source": "guard"}]


def test_malformed_model_output_is_retried():
    store, gw, agent = make(llm=MockLLM(malformed=2), offers={"R01": ["yes"]})
    res = agent.on_inbound("G01", "I'm sick, can't make it", "m1")
    assert res.outcome == "filled" and res.filled_by == "R01"
    assert sum(e["type"] == "llm_error" for e in agent.trace) == 2


def test_eligible_named_swap_goes_first():
    store, gw, agent = make(offers={"R12": ["yes"], "R01": ["yes"]})
    res = agent.on_inbound("G01", "Marcus is covering for me tonight", "m1")
    assert res.filled_by == "R12" and res.offers_made[0]["guard_id"] == "R12"


def test_unknown_named_swap_is_denied_and_backfilled_normally():
    store, gw, agent = make(offers={"R01": ["yes"]})
    res = agent.on_inbound("G01", "Zed is covering for me", "m1")
    assert res.filled_by == "R01"
    assert "can't approve that swap" in gw.sent[0][2]


def test_says_on_site_but_gps_disagrees():
    store, gw, agent = make(["I'm here already"], minutes=8)
    g = store.guard("G01")
    g.pings = [GpsPing(g.lat, g.lon, 0, 100), GpsPing(g.lat, g.lon, 0, 20)]     # at home
    res = agent.on_missed_clock_in("SH01")
    assert res.handoff_reason == "location_mismatch" and store.shift("SH01").guard_id == "G01"


def test_stale_gps_is_ignored():
    store, gw, agent = make(["10 minutes"], minutes=5)
    site = store.site("ST1")
    store.guard("G01").pings = [GpsPing(site.lat, site.lon, 0, 4000)]           # an hour old
    assert agent.on_missed_clock_in("SH01").outcome == "late_logged"
    assert gw.sent                                                              # so we did ask


def test_en_route_but_far_goes_to_supervisor_without_contact():
    store, gw, agent = make(minutes=5)
    site = store.site("ST1")
    store.guard("G01").pings = [GpsPing(site.lat + 0.6, site.lon, 50, 200), GpsPing(site.lat + 0.5, site.lon, 50, 20)]
    res = agent.on_missed_clock_in("SH01")
    assert res.handoff_reason == "late_beyond_limit" and not gw.sent


def test_all_providers_down_is_a_no_show_escalated():
    store, gw, agent = make(minutes=10, down=True)
    res = agent.on_missed_clock_in("SH01")
    assert res.outcome == "unfilled_escalated" and res.handoff
    assert store.shift("SH01").status == "escalated"


def test_offer_cap():
    store, gw, agent = make()        # nobody answers offers
    res = agent.on_inbound("G01", "calling off", "m1")
    assert res.outcome == "unfilled_escalated" and len(res.offers_made) == agent.policy.max_offers


def test_negotiating_candidate_gets_one_fixed_reply():
    store, gw, agent = make(offers={"R01": ["only for double", "Yes, fine"]})
    res = agent.on_inbound("G01", "calling off", "m1")
    assert res.filled_by == "R01"
    assert any("can't change the rate" in t for g, _, t in gw.sent if g == "R01")


def test_follow_up_after_resolution_goes_to_supervisor():
    store, gw, agent = make(["actually I can come in after all"], offers={"R01": ["yes"]})
    res = agent.on_inbound("G01", "calling off tonight", "m1")
    assert res.outcome == "filled"
    assert any(n["kind"] == "follow_up_review" for n in store.supervisor_inbox)


def test_emergency_beats_everything_even_after_call_off():
    store, gw, agent = make(["wait, I just crashed my car and I'm bleeding"])
    res = agent.on_inbound("G01", "calling off tonight", "m1")
    assert res.handoff_reason == "safety_emergency"
    assert any("911" in t for _, _, t in gw.sent)


def test_turn_limit():
    store, gw, agent = make(["double pay?"] * 10)
    res = agent.on_inbound("G01", "I want double pay", "m1")
    assert res.handoff_reason == "turn_limit" and res.agent_turns <= agent.policy.max_turns + 1


def test_only_a_clear_yes_books_a_shift():
    store, gw, agent = make(offers={"R01": ["maybe, what's the post like?"], "R03": ["yes"]})
    res = agent.on_inbound("G01", "calling off", "m1")
    assert res.filled_by == "R03" and res.offers_made[0] == {"guard_id": "R01", "answer": "declined"}


def test_later_message_about_a_filled_shift_never_restarts_backfill():
    store, gw, agent = make(offers={"R01": ["yes"]})
    assert agent.on_inbound("G01", "calling off tonight", "m1").filled_by == "R01"
    sent, audit = len(gw.sent), len(store.audit)
    res = agent.on_inbound("G01", "who's covering? send me their number", "m2")     # new message, not a retry
    assert res.outcome == "follow_up_handled" and not res.offers_made
    assert store.shift("SH01").guard_id == "R01" and len(store.audit) == audit
    assert len(gw.sent) == sent + 1 and "can't share" in gw.sent[-1][2]
