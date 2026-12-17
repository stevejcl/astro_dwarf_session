"""Time already taken on each Dwarf, for the catalog page's "Program
session to the Dwarf" panel (several targets shared between several
Dwarfs, one spot each - user-requested Dec 2026):

  - the tasks of a Dwarf still to come: the ones on the device (last
    read of its native schedule, native_schedule.py) and the ones of the
    schedule waiting to be synced (pending_schedules.py);
  - no new task may overlap a task on the device: api_routes.py refuses
    such a schedule, the page places its slots around them;
  - a schedule that does not overlap the waiting one is added to it
    instead of replacing it, so two batches sent to the same Dwarf both
    reach it.

Times are epoch milliseconds, as the catalog page sends them."""
from __future__ import annotations

import time
from typing import Iterable, Optional

import pending_schedules
from components import native_schedule


def _ms(value) -> Optional[int]:
    """Epoch milliseconds from seconds or milliseconds."""
    if not value:
        return None
    try:
        value = int(value)
    except (TypeError, ValueError):
        return None
    return value if value > 10_000_000_000 else value * 1000


def _task(name, ra, dec, start, end, source: str) -> Optional[dict]:
    start, end = _ms(start), _ms(end)
    if start is None or end is None or end <= start:
        return None
    return {"name": name or "", "ra": ra, "dec": dec, "start": start, "end": end, "source": source}


def schedule_tasks(schedule: Optional[dict], source: str = "new") -> list[dict]:
    """The tasks of a schedule dict (the page's shape) with a time slot."""
    out = []
    for t in (schedule or {}).get("shooting_tasks") or []:
        if isinstance(t, dict):
            item = _task(t.get("name"), t.get("ra"), t.get("dec"), t.get("startTime"), t.get("endTime"), source)
            if item:
                out.append(item)
    return out


def device_tasks(dwarf_uid: str, now: Optional[float] = None) -> list[dict]:
    """Tasks still to come on the device itself (last read of its schedule)."""
    out = []
    for t in native_schedule.upcoming_tasks(dwarf_uid, now):
        item = _task(t.get("name"), t.get("ra"), t.get("dec"), t.get("start"), t.get("end"), "device")
        if item:
            out.append(item)
    return out


def pending_tasks(dwarf_uid: str, now: Optional[float] = None) -> list[dict]:
    """Tasks of the schedule waiting to be synced, unless it has ended."""
    pending = pending_schedules.get_pending(dwarf_uid)
    if not pending or pending_schedules.is_expired(pending, now):
        return []
    now_ms = (now if now is not None else time.time()) * 1000
    return [t for t in schedule_tasks(pending, "pending") if t["end"] > now_ms]


def taken(dwarf_uid: str, now: Optional[float] = None) -> list[dict]:
    """Everything still to come on this Dwarf, by start."""
    return sorted(device_tasks(dwarf_uid, now) + pending_tasks(dwarf_uid, now), key=lambda t: t["start"])


def overlaps(new: Iterable[dict], existing: Iterable[dict]) -> list[tuple[dict, dict]]:
    """(new task, existing task) pairs whose slots overlap (touching ends
    do not count)."""
    existing = list(existing)
    return [(a, b) for a in new for b in existing if a["start"] < b["end"] and b["start"] < a["end"]]


def merge_into_pending(pending: dict, schedule: dict) -> dict:
    """The waiting schedule with the new one's tasks added (its id and
    name kept), start / end widened to cover both."""
    merged = dict(pending)
    merged["shooting_tasks"] = list(pending.get("shooting_tasks") or []) + list(schedule.get("shooting_tasks") or [])
    starts = [s for s in (pending.get("startTime"), schedule.get("startTime")) if s]
    ends = [e for e in (pending.get("endTime"), schedule.get("endTime")) if e]
    merged["startTime"] = min(starts) if starts else None
    merged["endTime"] = max(ends) if ends else None
    if pending.get("autoSync") or schedule.get("autoSync"):
        merged["autoSync"] = True
    return merged


def queue(dwarf_uid: str, schedule: dict, now: Optional[float] = None) -> bool:
    """Stores `schedule` as this Dwarf's waiting schedule: added to the
    one already waiting when their tasks do not overlap, else in its
    place (re-sending the same plan replaces it). True when merged."""
    pending = pending_schedules.get_pending(dwarf_uid)
    if pending and not pending_schedules.is_expired(pending, now):
        if not overlaps(schedule_tasks(schedule), schedule_tasks(pending, "pending")):
            pending_schedules.set_pending(dwarf_uid, merge_into_pending(pending, schedule))
            return True
    pending_schedules.set_pending(dwarf_uid, schedule)
    return False
