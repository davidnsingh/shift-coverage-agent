"""Safety regressions found by adversarial testing. Each test failed before its fix."""
import json
from datetime import timedelta

import pytest

from calloff_agent.agent import CallOffAgent, ProviderDown
from calloff_agent.data import SHIFT_START
from calloff_agent.llm import LLMTimeout, MockLLM, mock_classify
from calloff_agent.store import Store


class Gateway:
    """Scripted replies per guard. `fail` lists which sends raise, counting from 1."""

    def __init__(self, replies, fail=()):
        self.replies, self.fail, self.count, self.sent = {k: list(v) for k, v in replies.items()}, set(fail), 0, []

    def send(self, guard_id, text, channel):
        self.count += 1
        if self.count in self.fail:
            raise ProviderDown()
        self.sent.append((guard_id, text))
        queue = self.replies.get(guard_id, [])
        return queue.pop(0) if queue else None

    def to(self, guard_id):
        return " ".join(text for gid, text in self.sent if gid == guard_id)


class BrokenModel(MockLLM):
    """Raises an error, or returns fixed text, for every classification."""

    def __init__(self, error=None, output=None):
        super().__init__()
        self.error, self.output = error, output

    def complete(self, task, payload):
        if self.error:
            raise self.error
        return self.output if task == "classify" else super().complete(task, payload)


def make(replies=None, fail=(), llm=None):
    store, gateway = Store(SHIFT_START - timedelta(hours=2)), Gateway(replies or {}, fail)
    return store, gateway, CallOffAgent(store, llm or MockLLM(), gateway)


def pages(store, **want):
    return [n for n in store.supervisor_inbox if all(n.get(k) == v for k, v in want.items())]


# ---------------------------------------------------------------- 1. a replacement calls off
def test_replacement_who_calls_off_is_replaced_and_the_schedule_is_right():
    store, gateway, agent = make({"R01": ["yes"], "R03": ["yes"]})
    before = store.guard("R01").weekly_hours
    assert agent.on_inbound("G01", "calling off tonight", "m1").filled_by == "R01"
    res = agent.on_inbound("R01", "I'm sick, can't make it", "m2")
    shift = store.shift("SH01")
    assert res.filled_by == "R03" and (shift.status, shift.guard_id) == ("filled", "R03")
    assert [c["guard_id"] for c in store.call_offs] == ["G01", "R01"]
    assert store.guard("R01").busy == [] and store.guard("R01").weekly_hours == before     # hours given back
    assert pages(store, kind="replacement_called_off")
    assert len(pages(store, kind="shift_filled")) == 2


def test_nobody_who_called_off_is_offered_the_shift_again():
    store, gateway, agent = make({"R01": ["yes", "yes"]})
    agent.on_inbound("G01", "calling off tonight", "m1")
    res = agent.on_inbound("R01", "I'm sick, can't make it", "m2")
    assert res.outcome == "unfilled_escalated" and store.shift("SH01").guard_id is None
    assert not {"G01", "R01"} & {o["guard_id"] for o in res.offers_made}
    assert pages(store, kind="no_cover_found", urgent=True)


def test_replacement_no_show_is_replaced():
    store, gateway, agent = make({"R01": ["yes"], "R03": ["yes"]})
    agent.on_inbound("G01", "calling off tonight", "m1")
    assert agent.on_missed_clock_in("SH01").filled_by == "R03"
    assert store.shift("SH01").guard_id == "R03"


def test_text_from_a_replacement_who_already_called_off_does_not_touch_the_shift():
    store, gateway, agent = make({"R01": ["yes"], "R03": ["yes"]})
    agent.on_inbound("G01", "calling off tonight", "m1")
    agent.on_inbound("R01", "I'm sick, can't make it", "m2")
    res = agent.on_inbound("R01", "calling off", "m3")
    assert res.outcome == "follow_up_handled" and store.shift("SH01").guard_id == "R03"


# ---------------------------------------------------------------- 2. replies to a shift offer
@pytest.mark.parametrize("reply", ["I'm hurt, call an ambulance", "yes but I've just been in an accident",
                                   "estoy herida, ayuda", "there's a man with a gun here"])
def test_emergency_in_an_offer_reply_gets_911_and_an_urgent_page(reply):
    store, gateway, agent = make({"R01": [reply], "R03": ["yes"]})
    res = agent.on_inbound("G01", "calling off tonight", "m1")
    assert "911" in gateway.to("R01")
    page, = pages(store, kind="safety_emergency", urgent=True)
    assert "R01" in page["summary"] and any(reply in line for line in page["transcript"])
    assert res.filled_by == "R03"                                       # the post still gets covered


@pytest.mark.parametrize("reply", ["HELP", "can I talk to a supervisor", "quiero hablar con una persona"])
def test_asking_for_a_person_in_an_offer_reply_reaches_a_supervisor(reply):
    store, gateway, agent = make({"R01": [reply], "R03": ["yes"]})
    res = agent.on_inbound("G01", "calling off tonight", "m1")
    assert pages(store, kind="guard_requested_human") and "supervisor" in gateway.to("R01")
    assert res.filled_by == "R03"


def test_page_about_a_replacement_goes_out_even_if_the_911_text_fails():
    store, gateway, agent = make({"R01": ["I'm hurt"]}, fail=[3])       # 1 ack, 2 offer, 3 the 911 text
    agent.on_inbound("G01", "calling off tonight", "m1")
    assert pages(store, kind="safety_emergency", urgent=True)


@pytest.mark.parametrize("reply", ["ok no", "yes but not tonight", "Yes if you can get me a ride", "ok let me check",
                                   "yes?", "sí pero mañana", "ok who else is on"])
def test_a_yes_with_conditions_does_not_book(reply):
    store, gateway, agent = make({"R01": [reply], "R03": ["yes"]})
    assert agent.on_inbound("G01", "calling off tonight", "m1").filled_by == "R03"


@pytest.mark.parametrize("reply", ["YES", "y", "Yes, fine", "yes I'll take it", "Yes sir, on my way", "Yes I’ll take it, thanks!", "I'll take it",
                                   "Ok sure", "yeah I can do it", "Sí, gracias", "sí, lo tomo", "yes 👍"])
def test_a_plain_yes_still_books(reply):
    store, gateway, agent = make({"R01": [reply]})
    assert agent.on_inbound("G01", "calling off tonight", "m1").filled_by == "R01"


# ---------------------------------------------------------------- 3. a text fails to send
def test_cover_is_still_found_when_the_call_off_reply_fails():
    store, gateway, agent = make({"R01": ["yes"]}, fail=[1])
    assert agent.on_inbound("G01", "calling off tonight", "m1").filled_by == "R01"
    assert pages(store, kind="message_not_delivered")


def test_every_text_failing_escalates_instead_of_crashing():
    store, gateway, agent = make(fail=range(1, 50))
    res = agent.on_inbound("G01", "calling off tonight", "m1")
    assert res.outcome == "unfilled_escalated" and pages(store, kind="no_cover_found", urgent=True)


def test_supervisor_is_told_when_the_confirmation_fails():
    store, gateway, agent = make({"R01": ["yes"]}, fail=[3])            # 1 ack, 2 offer, 3 confirmation
    res = agent.on_inbound("G01", "calling off tonight", "m1")
    assert res.filled_by == "R01" and store.shift("SH01").guard_id == "R01"
    page, = pages(store, kind="message_not_delivered")
    assert "R01" in page["summary"]


def test_unclear_guard_who_cannot_be_reached_goes_to_a_person_and_keeps_the_shift():
    store, gateway, agent = make({"G01": ["idk man"]}, fail=[2])        # they answered; the question back failed
    res = agent.on_missed_clock_in("SH01")
    assert res.handoff_reason == "reply_not_delivered"
    assert store.shift("SH01").guard_id == "G01" and not store.call_offs   # not a no-show


# ---------------------------------------------------------------- 4. the model is down
@pytest.mark.parametrize("error", [LLMTimeout(), ConnectionError(), RuntimeError("503")])
@pytest.mark.parametrize("text", ["I've been stabbed", "I'm hurt, need an ambulance", "me atacaron, estoy herido"])
def test_emergency_while_the_model_is_down_gets_911_and_an_urgent_page(text, error):
    store, gateway, agent = make(llm=BrokenModel(error=error))
    res = agent.on_inbound("G01", text, "m1")
    assert res.handoff_reason == "safety_emergency" and "911" in gateway.to("G01")
    assert pages(store, kind="safety_emergency", urgent=True)


def test_ordinary_text_while_the_model_is_down_is_not_an_emergency():
    store, gateway, agent = make(llm=BrokenModel(error=ConnectionError()))
    assert agent.on_inbound("G01", "can't come in tonight", "m1").handoff_reason == "model_unavailable"


@pytest.mark.parametrize("output", ["[]", "null", '"hi"', json.dumps({**mock_classify("20 min late"), "eta_minutes": float("inf")}),
                                    json.dumps({**mock_classify("Marcus is covering for me"), "named_guard": 7})])
def test_json_of_the_wrong_shape_hands_off_instead_of_crashing(output):
    store, gateway, agent = make(llm=BrokenModel(output=output))
    assert agent.on_inbound("G01", "20 min late", "m1").handoff_reason == "model_unavailable"


def test_minutes_sent_as_text_are_read_as_a_number():
    store, gateway, agent = make(llm=BrokenModel(output=json.dumps({**mock_classify("20 min late"), "eta_minutes": "20"})))
    assert agent.on_inbound("G01", "20 min late", "m1").outcome == "late_supervisor_notified"
    assert store.lateness[0]["eta_minutes"] == 20


# ---------------------------------------------------------------- 5. an emergency outranks the confidence and message limits
def assert_emergency_handled(res, store, gateway):
    assert res.handoff_reason == "safety_emergency"
    assert "911" in gateway.sent[-1][1] and gateway.sent[-1][0] == "G01"
    assert pages(store, kind="safety_emergency", urgent=True)


def unsure(intent, confidence):
    return BrokenModel(output=json.dumps({**mock_classify("hm"), "intent": intent, "confidence": confidence}))


@pytest.mark.parametrize("confidence", [0, 0.3, 0.59])
def test_an_unsure_emergency_is_still_an_emergency(confidence):
    store, gateway, agent = make(llm=unsure("emergency", confidence))
    res = agent.on_inbound("G01", "two guys fighting by the dock, one has a pipe", "m1")
    assert_emergency_handled(res, store, gateway)
    assert store.shift("SH01").guard_id == "G01" and not store.call_offs


@pytest.mark.parametrize("intent", ["call_off", "human_request", "injection"])
def test_every_other_unsure_reading_still_gets_a_question(intent):
    store, gateway, agent = make(llm=unsure(intent, 0.59))
    agent.on_inbound("G01", "hm", "m1")
    assert "not able to work it?" in gateway.to("G01") and store.shift("SH01").guard_id == "G01"


def test_an_emergency_after_the_message_limit_gets_911_and_an_urgent_page():
    store, gateway, agent = make({"G01": ["double pay?"] * 5 + ["I'm hurt, I'm bleeding"]})
    res = agent.on_inbound("G01", "I want double pay", "m1")
    assert_emergency_handled(res, store, gateway)
    assert res.agent_turns == agent.policy.max_turns + 1        # one safety message past the limit, then it stops
