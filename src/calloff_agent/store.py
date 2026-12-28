"""Fake scheduling API (in memory). Stands in for the real scheduling service.

Every write takes an idempotency key and lands in an append-only audit log.
The API enforces its own invariants (no double-booking) so a buggy agent
cannot corrupt the schedule: the agent is not the last line of defense.
"""
from __future__ import annotations

import math
from datetime import datetime
from typing import Optional

from .data import build_world
from .models import Guard, Shift, Site


class ScheduleConflict(Exception):
    pass


def distance_km(lat1, lon1, lat2, lon2) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


class Store:
    def __init__(self, now: datetime, idempotency_enabled: bool = True):
        self.now = now
        self.sites, self.guards, self.shifts = build_world(now)
        self.audit: list[dict] = []           # every write, in order
        self.supervisor_inbox: list[dict] = []
        self.call_offs: list[dict] = []
        self.lateness: list[dict] = []
        self._keys: dict[str, object] = {}
        self._seen_messages: set[str] = set()
        self.idempotency_enabled = idempotency_enabled

    # ---- reads -------------------------------------------------------
    def shift(self, shift_id: str) -> Shift:
        return self.shifts[shift_id]

    def guard(self, guard_id: str) -> Guard:
        return self.guards[guard_id]

    def site(self, site_id: str) -> Site:
        return self.sites[site_id]

    def shift_for_guard(self, guard_id: str) -> Optional[Shift]:
        for s in self.shifts.values():
            if guard_id in (s.guard_id, *s.called_off_by):
                return s
        return None

    def find_guard_by_first_name(self, first: str) -> Optional[Guard]:
        hits = [g for g in self.guards.values() if g.first_name.lower() == first.lower()]
        return hits[0] if len(hits) == 1 else None

    # ---- idempotency -------------------------------------------------
    def claim_message(self, message_id: str) -> bool:
        """False if this inbound message was already processed (webhook retry)."""
        if self.idempotency_enabled and message_id in self._seen_messages:
            return False
        self._seen_messages.add(message_id)
        return True

    def record(self, action: str, key: str, fn, **detail):
        if self.idempotency_enabled and key in self._keys:
            return self._keys[key]
        out = fn()
        self._keys[key] = out
        self.audit.append({"action": action, "key": key, "at": self.now.isoformat(), **detail})
        return out

    # ---- writes ------------------------------------------------------
    def record_call_off(self, shift_id: str, reason_category: str, key: str):
        def fn():
            s = self.shift(shift_id)
            dropped = s.guard_id
            if s.original_guard_id:            # a replacement is dropping it: give back what assign() booked
                g = self.guard(dropped)
                g.busy.remove((s.start, s.end))
                g.weekly_hours -= s.hours
            s.original_guard_id = s.original_guard_id or dropped
            s.called_off_by.append(dropped)
            s.guard_id, s.status = None, "open"
            # Category only. Free-text health details are never stored.
            self.call_offs.append({"shift_id": shift_id, "guard_id": dropped,
                                   "reason_category": reason_category})
            return True
        return self.record("record_call_off", key, fn, shift_id=shift_id, reason=reason_category)

    def mark_no_show(self, shift_id: str, key: str):
        return self.record_call_off(shift_id, "no_show_unreachable", key)

    def log_late(self, shift_id: str, eta_minutes: int, source: str, key: str):
        def fn():
            self.lateness.append({"shift_id": shift_id, "eta_minutes": eta_minutes, "source": source})
            return True
        return self.record("log_late", key, fn, shift_id=shift_id, eta_minutes=eta_minutes, source=source)

    def assign(self, shift_id: str, guard_id: str, key: str):
        def fn():
            s, g = self.shift(shift_id), self.guard(guard_id)
            if s.status != "open" or s.guard_id is not None:
                raise ScheduleConflict(f"{shift_id} is not open")
            if any(a < s.end and s.start < b for a, b in g.busy):
                raise ScheduleConflict(f"{guard_id} is already booked")
            s.guard_id, s.status = guard_id, "filled"
            g.busy.append((s.start, s.end))
            g.weekly_hours += s.hours
            return True
        return self.record("assign", key, fn, shift_id=shift_id, guard_id=guard_id)

    def mark_escalated(self, shift_id: str, key: str):
        def fn():
            self.shift(shift_id).status = "escalated"
            return True
        return self.record("mark_escalated", key, fn, shift_id=shift_id)

    def notify_supervisor(self, kind: str, shift_id: str, summary: str, key: str,
                          urgent: bool = False, handoff: bool = False, **extra):
        def fn():
            self.supervisor_inbox.append({"kind": kind, "shift_id": shift_id, "summary": summary,
                                          "urgent": urgent, "handoff": handoff, **extra})
            return True
        return self.record("notify_supervisor", key, fn, kind=kind, shift_id=shift_id,
                           urgent=urgent, handoff=handoff)
