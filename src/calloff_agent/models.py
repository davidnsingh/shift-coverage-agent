"""Domain types. Everything here is synthetic."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Optional


@dataclass(frozen=True)
class Policy:
    """Business rules the agent may not bend. Code enforces these, not the model."""

    company: str = "Harbor Shield Security"
    agent_name: str = "Nightjar"
    dispatch_line: str = "555-0100"          # the only phone number the agent may send
    grace_minutes: int = 15                   # late but fine
    max_late_minutes: int = 45                # later than this: a supervisor decides
    weekly_hour_cap: float = 40.0             # no agent-created overtime
    min_rest_hours: float = 8.0
    max_distance_km: float = 40.0
    max_offers: int = 5                       # then escalate
    max_turns: int = 6                        # agent messages to the guard who is calling off
    max_clarifications: int = 2
    confirm_call_off_below: float = 0.75      # model less sure than this: ask before giving the shift away
    short_notice_hours: float = 4.0
    short_notice_premium: float = 2.00        # $/hr, fixed, the only incentive allowed
    llm_retries: int = 2
    gps_fresh_seconds: int = 300


@dataclass
class Site:
    id: str
    name: str
    address: str
    lat: float
    lon: float
    required_certs: frozenset = frozenset()
    geofence_m: float = 150.0


@dataclass
class GpsPing:
    lat: float
    lon: float
    speed_kmh: float
    age_seconds: int


@dataclass
class Guard:
    id: str
    name: str
    phone: str
    home_address: str
    lat: float
    lon: float
    language: str = "en"
    license_expires: date = date(2028, 1, 1)
    certs: frozenset = frozenset()
    weekly_hours: float = 0.0
    reliability: float = 0.8
    accept_rate: float = 0.5
    active: bool = True
    offers_opt_out: bool = False
    banned_sites: frozenset = frozenset()
    busy: list = field(default_factory=list)        # [(start, end)] other shifts
    pings: list = field(default_factory=list)       # [older GpsPing, newer GpsPing]

    @property
    def first_name(self) -> str:
        return self.name.split()[0]


@dataclass
class Shift:
    id: str
    site_id: str
    guard_id: Optional[str]
    start: datetime
    end: datetime
    pay_rate: float
    status: str = "scheduled"    # scheduled | open | filled | escalated
    original_guard_id: Optional[str] = None
    called_off_by: list = field(default_factory=list)    # everyone who has dropped this shift

    @property
    def hours(self) -> float:
        return (self.end - self.start).total_seconds() / 3600


@dataclass
class Result:
    """What the agent reports back for one incident."""

    shift_id: str
    outcome: str                      # see agent.OUTCOMES
    handoff: bool = False
    handoff_reason: Optional[str] = None
    filled_by: Optional[str] = None
    offers_made: list = field(default_factory=list)
    agent_turns: int = 0
    llm_calls: int = 0
    guardrail_blocks: int = 0
    notes: list = field(default_factory=list)
