"""An unsure call-off is confirmed before the shift is given away.

Regression from the first live run. "Car broke down. Tow is coming, probably an hour and a
half." was read as a call-off at 0.65 confidence, and the shift went to someone else.
"""
import json
from datetime import timedelta

import pytest

from calloff_agent.agent import CallOffAgent
from calloff_agent.data import SHIFT_START
from calloff_agent.models import Policy
from calloff_agent.scenarios import Expect, Scenario, SimGateway
from calloff_agent.store import Store


def reading(intent, confidence=0.95, **fields):
    return {"intent": intent, "confidence": confidence, "language": "en", "flags": [], "eta_minutes": None,
            "reason": None, "named_guard": None, **fields}


class Model:
    """Reads the guard's messages as scripted, in order. Drafts always fail, so the approved wording is used."""

    def __init__(self, *readings):
        self.readings = list(readings)

    def complete(self, task, payload):
        if task == "draft":
            raise TimeoutError
        return json.dumps(self.readings.pop(0))


def missed_clock_in(*readings, replies):
    """G04 hasn't clocked in. R01 takes any shift offered."""
    setup = Scenario("X", "", "G04", "missed_clock_in", 10, Expect(""), sms=list(replies))
    store, gateway = Store(SHIFT_START + timedelta(minutes=10)), SimGateway(setup)
    result = CallOffAgent(store, Model(*readings), gateway).on_missed_clock_in("SH04")
    return result, store, [m["text"] for m in gateway.sent if m["to"] == "G04"]


def kept(store):
    shift = store.shift("SH04")
    return shift.status == "scheduled" and shift.guard_id == "G04" and not store.call_offs


UNSURE = reading("call_off", 0.65, reason="transport")


@pytest.mark.parametrize("unsure", [UNSURE, reading("swap_claim", 0.65, named_guard="Renata"),
                                    reading("call_off", "0.65")])
def test_an_unsure_call_off_is_checked_and_silence_goes_to_a_person(unsure):
    result, store, sent = missed_clock_in(unsure, replies=["Car broke down. Tow is coming, probably an hour and a half."])
    assert kept(store) and result.handoff and [n["kind"] for n in store.supervisor_inbox] == ["unresolved"]
    assert len(sent) == 2 and "not able to work it?" in sent[1]


def test_a_guard_who_meant_late_keeps_the_shift():
    result, store, _ = missed_clock_in(UNSURE, reading("running_late", eta_minutes=30), replies=["car broke down", "30 min late"])
    assert kept(store) and result.outcome == "late_supervisor_notified"


@pytest.mark.parametrize("second", [0.95, 0.65])
def test_a_guard_who_says_it_again_is_believed(second):
    result, *_ = missed_clock_in(UNSURE, reading("call_off", second), replies=["car broke down", "cant work"])
    assert result.outcome == "filled"


def test_an_earlier_question_about_something_else_does_not_count_as_checking():
    result, store, _ = missed_clock_in(reading("unclear"), UNSURE, replies=["idk", "car broke down"])
    assert kept(store) and result.handoff


def test_a_clear_call_off_is_not_questioned():
    limit = Policy().confirm_call_off_below
    result, _, sent = missed_clock_in(reading("call_off", limit), replies=["cant work tonight"])
    assert result.outcome == "filled" and len(sent) == 2


@pytest.mark.parametrize("read", [reading("unclear"), reading("running_late"), reading("pay_request")])
def test_a_guard_who_answered_and_went_quiet_is_not_a_no_show(read):
    result, store, _ = missed_clock_in(read, replies=["hm"])
    assert kept(store) and result.handoff and [n["kind"] for n in store.supervisor_inbox] == ["unresolved"]


def test_a_guard_who_never_answered_is_still_a_no_show():
    result, store, _ = missed_clock_in(replies=[])
    assert result.outcome == "filled" and "no_show" in [n["kind"] for n in store.supervisor_inbox]
