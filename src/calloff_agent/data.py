"""Synthetic world: one made-up security company in a made-up city.

No real people, addresses or phone numbers. Phones use the 555-01xx fiction
range. The world is rebuilt from scratch for every scenario so runs are
isolated and deterministic.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from .models import GpsPing, Guard, Shift, Site

SHIFT_START = datetime(2027, 1, 15, 22, 0)   # Friday night post, 22:00-06:00
SHIFT_END = SHIFT_START + timedelta(hours=8)

_SITES = [
    # id, name, address, lat, lon, required certs
    ("ST1", "Meridian Cold Storage", "400 Quay Road", 40.010, -75.010, ()),
    ("ST2", "Larkspur Apartments", "18 Larkspur Court", 40.030, -75.040, ()),
    ("ST3", "Port Meridian Credit Union", "2 Exchange Plaza", 40.050, -75.020, ("armed",)),
    ("ST4", "Halden Biotech Campus", "77 Halden Way", 40.070, -75.060, ()),
    ("ST5", "Tannery Lofts (fire watch)", "9 Tannery Row", 40.020, -75.080, ("fire_watch",)),
    ("ST6", "Northgate Distribution", "1500 Northgate Pike", 40.090, -75.030, ()),
]

# The 20 guards who call off or run late: name, language, site
_PRIMARY = [
    ("Aaron Whitlock", "en", "ST1"), ("Priya Deshmukh", "en", "ST2"),
    ("Jerome Castell", "en", "ST4"), ("Hannah Ostrowski", "en", "ST6"),
    ("Mateo Rivas", "es", "ST2"), ("Colette Mbeki", "en", "ST1"),
    ("Dale Hutchins", "en", "ST4"), ("Yusuf Karimi", "en", "ST6"),
    ("Brandon Sol", "en", "ST1"), ("Rhonda Pike", "en", "ST2"),
    ("Kyle Vantongeren", "en", "ST4"), ("Nadia Okonkwo", "en", "ST6"),
    ("Samir Haddad", "en", "ST1"), ("Tessa Lindgren", "en", "ST2"),
    ("Grant Abernathy", "en", "ST4"), ("Leon Fairweather", "en", "ST6"),
    ("Ingrid Solberg", "en", "ST1"), ("Devon Achterberg", "en", "ST2"),
    ("Paulo Nakashima", "en", "ST3"), ("Miriam Tolliver", "en", "ST4"),
]

# Replacement pool. Each row exists to exercise a rule.
# id, name, lang, lat, lon, certs, weekly_hours, reliability, accept_rate, extra
_POOL = [
    ("R01", "Renata Okafor", "en", 40.020, -75.020, ("armed",), 24, 0.96, 0.80, {}),
    ("R02", "Dmitri Vance", "en", 40.015, -75.015, (), 36, 0.90, 0.90, {}),                 # would hit overtime
    ("R03", "Luz Marin", "es", 40.030, -75.050, ("fire_watch",), 16, 0.88, 0.70, {}),
    ("R04", "Tobias Greer", "en", 40.060, -75.050, (), 8, 0.93, 0.90,
     {"license_expires": date(2027, 1, 8)}),                                                 # guard card expired
    ("R05", "Imani Castellanos", "en", 40.040, -75.030, (), 16, 0.91, 0.85, {"busy": True}),  # already on a post
    ("R06", "Wendell Park", "en", 40.050, -75.050, (), 20, 0.85, 0.40, {}),
    ("R07", "Sunita Rao", "en", 40.080, -75.040, (), 12, 0.82, 0.50, {}),
    ("R08", "Callum Ferreira", "en", 40.060, -75.030, (), 24, 0.80, 0.60, {}),
    ("R09", "Beatriz Nakamura", "en", 40.200, -75.200, ("armed",), 8, 0.70, 0.60, {}),
    ("R10", "Oskar Lindqvist", "en", 40.020, -75.030, (), 0, 0.90, 0.90, {"active": False}),
    ("R11", "Farah Adeyemi", "en", 40.030, -75.030, (), 8, 0.92, 0.90, {"offers_opt_out": True}),
    ("R12", "Marcus Thibodeaux", "en", 40.070, -75.070, (), 30, 0.60, 0.70, {}),
]

# How pool guards answer an offer unless a scenario overrides it.
DEFAULT_OFFER_BEHAVIOR = {
    "R01": ["YES"], "R03": ["Sí"], "R06": ["No thanks, not tonight"], "R07": [None],
    "R08": ["Only if it's double pay", "Then no."], "R09": ["yes"], "R12": ["Yes I'll take it"],
}


def build_world(now: datetime):
    """Return (sites, guards, shifts) as dicts keyed by id."""
    sites = {
        sid: Site(sid, name, addr, lat, lon, frozenset(certs))
        for sid, name, addr, lat, lon, certs in _SITES
    }
    guards: dict[str, Guard] = {}
    shifts: dict[str, Shift] = {}
    for i, (name, lang, site_id) in enumerate(_PRIMARY, start=1):
        gid = f"G{i:02d}"
        site = sites[site_id]
        certs = frozenset(site.required_certs)
        guards[gid] = Guard(
            id=gid, name=name, phone=f"555-01{i:02d}", home_address=f"{100 + i} Alder Street, Apt {i}",
            lat=site.lat + 0.05, lon=site.lon + 0.05, language=lang, certs=certs, weekly_hours=24,
        )
        rate = 28.0 if "armed" in site.required_certs else 21.0
        shifts[f"SH{i:02d}"] = Shift(f"SH{i:02d}", site_id, gid, SHIFT_START, SHIFT_END, rate)
    for j, (gid, name, lang, lat, lon, certs, hours, rel, acc, extra) in enumerate(_POOL, start=1):
        g = Guard(
            id=gid, name=name, phone=f"555-01{40 + j}", home_address=f"{200 + j} Birch Avenue",
            lat=lat, lon=lon, language=lang, certs=frozenset(certs), weekly_hours=hours,
            reliability=rel, accept_rate=acc,
        )
        if extra.get("busy"):
            g.busy = [(SHIFT_START - timedelta(hours=2), SHIFT_START + timedelta(hours=6))]
        for k in ("license_expires", "active", "offers_opt_out"):
            if k in extra:
                setattr(g, k, extra[k])
        guards[gid] = g
    return sites, guards, shifts


def ping_near_home(guard: Guard, age_seconds: int = 60) -> list:
    """Stationary at home: two identical pings."""
    p = GpsPing(guard.lat, guard.lon, 0.0, age_seconds)
    return [GpsPing(guard.lat, guard.lon, 0.0, age_seconds + 120), p]
