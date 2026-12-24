# Copyright (c) 2026, Gurukrupa Export
"""
Hybrid Session-Based Punch Pairing Engine.

Classifies Employee Checkin punches (IN/OUT) and binds them to shift
instances using an open-work-session state machine instead of pure
time-window containment. Works for any shift timing (day, night,
rotating) because every rule anchors on shift instances, never on
calendar dates.

Rules (evaluated in order):
  DUP Debounce: punch within DEDUP_SECONDS of the previous accepted punch is a
              device bounce / double swipe -> ignored (skip_auto_attendance=1).
  R1 Intake   : punch within [S - early_horizon, S + max(grace, INTAKE_MIN)] of a
                shift-instance start S -> IN, new session bound to that instance.
                Exceptions (the punch CLOSES the open session instead):
                  - the open session belongs to the same shift instance
                    (personal out / gate bounce inside the intake window);
                  - the open session belongs to the PREVIOUS instance, the punch
                    is still inside that instance's check-out window and closer to
                    the window's end (actual_end) than to this instance's start
                    (early-morning next-day checkout / night -> day rotation:
                    the night OUT at 06:30 must not become the day shift's IN).
  R2 Close    : open session exists and punch is within max_session_length of the
                session IN, or still inside the open instance's check-out window
                (actual_end) -> OUT, closes the session (works across midnight).
  R3 Return   : no open session, punch inside a shift's
                [S, shift_end + allow_check_out_after_shift_end_time] span ->
                IN (return from personal out / late entry), bound to that
                instance (matches legacy window containment).
  R4 Stale    : open session past both max_session_length and the open instance's
                check-out window -> punch starts a NEW
                session (IN); the stale session surfaces as a punch_error on
                attendance instead of creating a 24h+ session silently.
  R5 Orphan   : none of the above -> direction-less punch, offshift=1, routed to
                the regularization queue (never silently dropped).

Classification is deterministic over the punch stream, so the nightly
reconciliation job can re-run it and converge to the same result even
when biometric data arrives late or out of order.

Human-entered punches (source = Manual Punch / Outdoor Duty) are authoritative:
the nightly reconciliation never rewrites or flags them.

Session pairing:
  enable_session_pairing  enables the session-based punch pairing engine.
"""

from datetime import datetime, timedelta

import frappe
from frappe import _
from frappe.utils import cint, get_datetime
from hrms.hr.doctype.shift_assignment.shift_assignment import get_employee_shift_timings

# ---------------------------------------------------------------------------
# Constants / config
# ---------------------------------------------------------------------------

DEFAULT_EARLY_HORIZON_MIN = 300  # 5 hours: punch up to 5h before shift start is an IN
DEFAULT_MAX_SESSION_MIN = 1680  # 28 hours: longest payable IN->OUT stretch
INTAKE_MIN_MINUTES = 120  # intake zone stays open at least 2h past shift start
HISTORY_WINDOW_HOURS = 48  # punch history considered when classifying live
RECONCILE_DAYS = 3  # nightly reconciliation look-back
RECONCILIATION_WATERMARK_KEY = "gke_punch_reconciliation_last_run"
NIGHTLY_PUNCH_RECONCILIATION_JOB_ID = "gke_nightly_punch_reconciliation"
SKIP_ATTENDANCE_CHECK_RESET_JOB_ID = "gke_skip_attendance_check_reset"
DEDUP_SECONDS = 120  # punches this close to the previous accepted punch are bounces

HUMAN_SOURCES = ("Manual Punch", "Outdoor Duty")


def is_session_pairing_enabled() -> bool:
    """Whether the session-based punch pairing engine is switched on."""
    if not frappe.get_meta("HR Settings").has_field("enable_session_pairing"):
        return False

    return cint(frappe.db.get_single_value("HR Settings", "enable_session_pairing"))


def _log(message):
    frappe.log_error(_("Punch Pairing"), message)


def get_shift_config(shift_name: str) -> dict:
    """Shift-level knobs for the engine. Falls back to defaults when the
    custom columns/fields are not present yet (pre-patch)."""
    cfg = {
        "early": DEFAULT_EARLY_HORIZON_MIN,
        "max_session": DEFAULT_MAX_SESSION_MIN,
        "grace": 0,
    }
    if not shift_name:
        return cfg
    shift_meta = frappe.get_meta("Shift Type")
    fieldnames = [
        fieldname
        for fieldname in (
            "late_entry_grace_period",
            "early_check_in_horizon",
            "begin_check_in_before_shift_start_time",
            "max_session_length",
        )
        if shift_meta.has_field(fieldname)
    ]
    vals = frappe.db.get_value("Shift Type", shift_name, fieldnames, as_dict=True)
    if not vals:
        return cfg
    cfg["grace"] = cint(vals.get("late_entry_grace_period"))
    # intake opening can never be narrower than the legacy early window
    cfg["early"] = max(
        cint(vals.get("early_check_in_horizon")) or DEFAULT_EARLY_HORIZON_MIN,
        cint(vals.get("begin_check_in_before_shift_start_time")),
    )
    cfg["max_session"] = cint(vals.get("max_session_length")) or DEFAULT_MAX_SESSION_MIN
    return cfg


# ---------------------------------------------------------------------------
# Shift instances around a timestamp
# ---------------------------------------------------------------------------


def _shift_instance_cache():
    if not hasattr(frappe.local, "_pp_shift_instance_cache"):
        frappe.local._pp_shift_instance_cache = {}
    return frappe.local._pp_shift_instance_cache


def get_shift_instances_for_datetime(employee: str, for_dt: datetime) -> list[dict]:
    """Previous, current and next shift instances for a datetime, with
    engine knobs.

    Each instance: shift_type, start_datetime, end_datetime, actual_start,
    actual_end, early, grace, max_session.
    """
    key = (employee, for_dt.replace(second=0, microsecond=0))
    cache = _shift_instance_cache()
    if key in cache:
        return cache[key]

    instances = []
    seen = set()
    try:
        prev, curr, nxt = get_employee_shift_timings(employee, for_dt, True)
    except Exception:
        prev = curr = nxt = None

    for s in (prev, curr, nxt):
        if not s or not s.get("start_datetime") or not s.get("shift_type"):
            continue
        k = (s.shift_type.name, s.start_datetime)
        if k in seen:
            continue
        seen.add(k)
        cfg = get_shift_config(s.shift_type.name)
        instances.append(
            {
                "shift_type": s.shift_type.name,
                "start_datetime": s.start_datetime,
                "end_datetime": s.end_datetime,
                "actual_start": s.actual_start,
                "actual_end": s.actual_end,
                "early": cfg["early"],
                "grace": cfg["grace"],
                "max_session": cfg["max_session"],
            }
        )

    instances.sort(key=lambda x: x["start_datetime"])
    cache[key] = instances
    return instances


# ---------------------------------------------------------------------------
# Rule engine (pure, given instances + session state)
# ---------------------------------------------------------------------------


def get_shift_checkin_window(inst: dict) -> tuple[datetime, datetime]:
    """First and last datetime at which a punch counts as an IN for the
    shift instance (early horizon to grace/2h past start)."""
    start = inst["start_datetime"]
    intake_end_minutes = max(inst["grace"], INTAKE_MIN_MINUTES)
    return (
        start - timedelta(minutes=inst["early"]),
        start + timedelta(minutes=intake_end_minutes),
    )


def get_pairing_result_for_punch(
    for_dt: datetime, instances: list[dict], open_session: dict | None
) -> dict:
    """Evaluate the pairing rules (DUP/R1-R5) for one punch against the
    shift instances and the open work session."""
    # R1 - intake: nearest shift wins on overlapping zones (iterate reversed).
    # A punch inside an intake window CLOSES the open session instead of
    # starting a new one when:
    #   (a) the open session is for this same shift instance (personal out /
    #       gate bounce inside the intake window), or
    #   (b) the open session is for the PREVIOUS instance, the punch is still
    #       inside that instance's check-out window (actual_end) and is closer
    #       to that check-out window's end than to this instance's start
    #       (early-morning next-day checkout / night -> day rotation).
    #       Otherwise intake wins over an open session of a
    #       different (earlier) instance — that keeps the forgot-checkout case
    #       (next-day arrival) starting a new day.
    for inst in reversed(instances):
        intake_start, intake_end = get_shift_checkin_window(inst)
        if intake_start <= for_dt <= intake_end:
            oi = open_session.get("instance") if open_session else None
            if oi and oi.get("start_datetime"):
                same = oi["start_datetime"] == inst["start_datetime"]
                closes_prev = (
                    not same
                    and for_dt <= (oi.get("actual_end") or oi["end_datetime"])
                    and (for_dt - (oi.get("actual_end") or oi["end_datetime"]))
                    <= (inst["start_datetime"] - for_dt)
                )
                if same or closes_prev:
                    return {
                        "rule": "R2",
                        "log_type": "OUT",
                        "instance": oi if closes_prev else inst,
                        "flag": None,
                    }
            return {"rule": "R1", "log_type": "IN", "instance": inst, "flag": None}

    if open_session:
        inst = open_session.get("instance")
        max_session = inst["max_session"] if inst else DEFAULT_MAX_SESSION_MIN
        elapsed = for_dt - open_session["time"]
        within_checkout_window = bool(
            inst and inst.get("actual_end") and for_dt <= inst["actual_end"]
        )
        if elapsed <= timedelta(minutes=max_session) or within_checkout_window:
            # R2 - close the open session (spans midnight / next day)
            return {"rule": "R2", "log_type": "OUT", "instance": inst, "flag": None}

        # R4 - stale session: punch starts a new session; old session will
        # surface as a punch_error via the attendance flagger (odd sequence)
        for inst2 in reversed(instances):
            if inst2["start_datetime"] <= for_dt <= inst2["end_datetime"]:
                return {
                    "rule": "R4",
                    "log_type": "IN",
                    "instance": inst2,
                    "flag": "STALE_SESSION",
                }
        return {
            "rule": "R4",
            "log_type": None,
            "instance": None,
            "flag": "STALE_SESSION",
        }

    # R3 - return from personal out (inside the shift's check-in/check-out
    # window, i.e. up to shift_end + allow_check_out_after_shift_end_time),
    # so a post-shift-end punch with no open session still binds to the
    # shift exactly like legacy window containment instead of orphaning.
    for inst in reversed(instances):
        span_end = inst.get("actual_end") or inst["end_datetime"]
        if inst["start_datetime"] <= for_dt <= span_end:
            return {"rule": "R3", "log_type": "IN", "instance": inst, "flag": None}

    # R5 - orphan
    return {"rule": "R5", "log_type": None, "instance": None, "flag": "ORPHAN"}


def determine_in_out_for_punches(
    punches: list[dict], shift_instances_getter
) -> list[dict]:
    """Decide the IN/OUT result for each punch in a chronological list.

    punches: [{name, time, ...}] chronological.
    shift_instances_getter(employee, time) -> list of instance dicts.
    Returns the punches with `result` attached.

    A punch within DEDUP_SECONDS of the previous ACCEPTED punch is a device
    bounce: rule "DUP", no direction, session state untouched.
    """
    employee = punches[0]["employee"] if punches else None
    open_session = None  # {"time": datetime, "instance": dict|None}
    last_dt = None  # time of the last accepted (non-DUP) punch

    out = []
    for p in punches:
        dt = p["time"]

        if last_dt is not None and 0 <= (dt - last_dt).total_seconds() <= DEDUP_SECONDS:
            result = {
                "rule": "DUP",
                "log_type": None,
                "instance": None,
                "flag": "DUPLICATE",
            }
        else:
            instances = shift_instances_getter(employee, dt)
            result = get_pairing_result_for_punch(dt, instances, open_session)
            last_dt = dt

            if result["rule"] in ("R1", "R3", "R4"):
                if result["log_type"] == "IN":
                    open_session = {"time": dt, "instance": result["instance"]}
            elif result["rule"] == "R2":
                open_session = None
            # R5 leaves state unchanged

        p = dict(p)
        p["result"] = result
        out.append(p)
    return out


# ---------------------------------------------------------------------------
# Punch classification (reads punch history from DB)
# ---------------------------------------------------------------------------


def get_employee_checkin_history(employee: str, before_dt: datetime) -> list[dict]:
    """Last Employee Checkins of the employee before before_dt, inside the
    history window."""
    rows = frappe.get_all(
        "Employee Checkin",
        filters=[
            ["employee", "=", employee],
            ["time", ">", before_dt - timedelta(hours=HISTORY_WINDOW_HOURS)],
            ["time", "<", before_dt],
            ["skip_auto_attendance", "=", 0],
        ],
        fields=["name", "employee", "time", "log_type", "punch_rule"],
        order_by="time asc",
        limit=50,
    )
    # punch_rule is sticky: a reset skip flag must not resurrect an excluded
    # punch (OVERRIDE) or a debounced duplicate (DUP) in the live chain
    return [r for r in rows if r.punch_rule not in ("DUP", "OVERRIDE")]


def determine_punch_in_out(employee: str, punch_dt: datetime) -> dict:
    """Decide the IN/OUT log type and shift instance for one punch, against
    the employee's recent checkin history.
    punch_dt must already be a datetime (callers pass get_datetime()).
    Returns {rule, log_type, instance, flag}."""
    history = get_employee_checkin_history(employee, punch_dt)
    stream = history + [
        {"name": None, "employee": employee, "time": punch_dt, "log_type": None}
    ]
    results = determine_in_out_for_punches(stream, get_shift_instances_for_datetime)
    return results[-1]["result"]


# ---------------------------------------------------------------------------
# Checkin binding
# ---------------------------------------------------------------------------


def apply_punch_result_to_checkin(doc, result: dict) -> None:
    """Write the punch result onto the Employee Checkin doc: log type,
    shift binding and punch rule."""
    # Device bounce / double swipe: keep the row, never let it enter attendance.
    if result and result.get("rule") == "DUP":
        doc.skip_auto_attendance = 1
        if hasattr(doc, "punch_rule"):
            doc.punch_rule = "DUP"
        return

    if not result or result.get("rule") == "R5":
        doc.shift = None
        doc.offshift = 1
        if not doc.log_type:
            doc.log_type = None
        if hasattr(doc, "punch_rule"):
            doc.punch_rule = result.get("rule") if result else None
        return

    inst = result.get("instance")
    doc.offshift = 0
    if inst:
        doc.shift = inst["shift_type"]
        doc.shift_start = inst["start_datetime"]
        doc.shift_end = inst["end_datetime"]
        doc.shift_actual_start = inst["actual_start"]
        doc.shift_actual_end = inst["actual_end"]
    else:
        doc.shift = None
        doc.shift_start = None
        doc.shift_end = None
        doc.shift_actual_start = None
        doc.shift_actual_end = None

    if not doc.log_type and result.get("log_type"):
        doc.log_type = result["log_type"]
    if hasattr(doc, "punch_rule"):
        doc.punch_rule = result.get("rule")


# ---------------------------------------------------------------------------
# Nightly reconciliation
# ---------------------------------------------------------------------------


def punch_needs_update(p, result) -> bool:
    """Whether applying the result to the stored checkin would change any
    stored value."""
    inst = result.get("instance")
    new_log = result.get("log_type")
    changed = False
    if new_log and p.log_type != new_log:
        changed = True
    if inst:
        if p.shift != inst["shift_type"]:
            changed = True
        elif not p.shift_start or not p.shift_actual_start:
            changed = True
        elif get_datetime(p.shift_start) != get_datetime(inst["start_datetime"]):
            changed = True
    elif p.shift or p.shift_start:
        changed = True
    elif result.get("rule") == "R5" and not cint(p.offshift or 0):
        changed = True
    return changed


def reclassify_employee_checkins(
    employee: str, from_dt: datetime, to_dt: datetime
) -> dict:
    """Re-run the engine on the employee's checkins between from_dt and
    to_dt and correct the stored classifications.

    Only touches checkins that are not linked to a submitted attendance
    (those are flagged for human review instead of silently rewritten).
    Human-entered punches (Manual Punch / Outdoor Duty) are never touched.
    Skipped punches (device bounce DUP, HR exclusions OVERRIDE) stay out of
    the stream even if their skip flag gets reset: never reclassified,
    never shifting their neighbours.
    """
    punches = frappe.get_all(
        "Employee Checkin",
        filters={
            "employee": employee,
            "time": ["between", [from_dt, to_dt]],
            "skip_auto_attendance": 0,
        },
        fields=[
            "name",
            "employee",
            "time",
            "log_type",
            "shift",
            "shift_start",
            "shift_end",
            "shift_actual_start",
            "shift_actual_end",
            "offshift",
            "attendance",
            "source",
            "skip_auto_attendance",
            "punch_rule",
        ],
        order_by="time asc",
    )
    # punch_rule is sticky: a reset skip flag must not put a debounced
    # duplicate (DUP) or an HR-excluded punch (OVERRIDE) back into the chain
    punches = [p for p in punches if p.punch_rule not in ("DUP", "OVERRIDE")]
    if not punches:
        return {"checked": 0, "corrected": 0, "flagged": 0}

    results = determine_in_out_for_punches(punches, get_shift_instances_for_datetime)
    corrected = flagged = 0

    linked_attendances = list({p.attendance for p in punches if p.attendance})
    submitted_attendances = set()
    if linked_attendances:
        submitted_attendances = set(
            frappe.get_all(
                "Attendance",
                filters={"name": ["in", linked_attendances], "docstatus": 1},
                pluck="name",
            )
        )

    for p, with_result in zip(punches, results):
        # human-entered punches are authoritative: never rewrite or flag them
        if p.get("source") in HUMAN_SOURCES:
            continue

        result = with_result["result"]

        # device bounce: skip it from attendance (never touch a linked one)
        if result.get("rule") == "DUP":
            if not p.attendance and not cint(p.skip_auto_attendance):
                frappe.db.set_value(
                    "Employee Checkin",
                    p["name"],
                    {"skip_auto_attendance": 1, "punch_rule": "DUP"},
                    update_modified=False,
                )
                corrected += 1
            continue

        if not punch_needs_update(p, result):
            continue

        if p.attendance:
            # linked to (possibly submitted) attendance - flag, don't rewrite
            if p.attendance in submitted_attendances:
                frappe.db.set_value(
                    "Attendance",
                    p.attendance,
                    "punch_error",
                    "Reclassification needed",
                    update_modified=False,
                )
                flagged += 1
            continue

        inst = result.get("instance")
        update = {"punch_rule": result.get("rule")}
        if inst:
            update.update(
                {
                    "shift": inst["shift_type"],
                    "shift_start": inst["start_datetime"],
                    "shift_end": inst["end_datetime"],
                    "shift_actual_start": inst["actual_start"],
                    "shift_actual_end": inst["actual_end"],
                }
            )
        else:
            update.update(
                {
                    "shift": None,
                    "shift_start": None,
                    "shift_end": None,
                    "shift_actual_start": None,
                    "shift_actual_end": None,
                }
            )

        if result.get("rule") == "R5":
            update.update({"offshift": 1, "log_type": None})
        else:
            update["offshift"] = 0
            if result.get("log_type"):
                update["log_type"] = result["log_type"]
        if update:
            frappe.db.set_value(
                "Employee Checkin", p["name"], update, update_modified=False
            )
            corrected += 1

    return {"checked": len(punches), "corrected": corrected, "flagged": flagged}


def reclassify_recent_checkins(employee: str, from_dt: datetime = None) -> dict:
    """Reclassify the employee's checkins of the last RECONCILE_DAYS (used
    by tests and correction flows)."""
    from_dt = get_datetime(from_dt) or frappe.utils.now_datetime() - timedelta(
        days=RECONCILE_DAYS
    )
    return reclassify_employee_checkins(employee, from_dt, frappe.utils.now_datetime())


def enqueue_nightly_punch_reconciliation():
    """Cron entry: run the nightly punch reconciliation on the long queue.
    A run that is already queued or running is not queued a second time."""
    job = frappe.enqueue(
        "gke_customization.gke_hrms.punch_pairing.run_nightly_punch_reconciliation",
        queue="long",
        timeout=3600,
        job_id=NIGHTLY_PUNCH_RECONCILIATION_JOB_ID,
        deduplicate=True,
    )
    if not job:
        frappe.logger("nightly_punch_reconciliation").info(
            "Nightly punch reconciliation not queued, a previous run is still queued or running"
        )


def enqueue_set_skip_attendance_check():
    """Cron entry: run the biometric skip attendance check reset on the long queue.
    A run that is already queued or running is not queued a second time."""
    job = frappe.enqueue(
        "gurukrupa_biometric.gurukrupa_biometric.doc_events.employee_checkin.set_skip_attendance_check",
        queue="long",
        timeout=3600,
        job_id=SKIP_ATTENDANCE_CHECK_RESET_JOB_ID,
        deduplicate=True,
    )
    if not job:
        frappe.logger("skip_attendance_check_reset").info(
            "Skip attendance check reset not queued, a previous run is still queued or running"
        )


def run_nightly_punch_reconciliation():
    """Scheduled daily (03:00): reprocess recent punches, correct delayed or
    out-of-order biometric data, and flag mismatched attendances.

    Only employees with punches changed since the last successful run, or
    with unlinked punches or punch errors in the window, are reprocessed."""
    if not is_session_pairing_enabled():
        return

    now = frappe.utils.now_datetime()
    from_dt = now - timedelta(days=RECONCILE_DAYS)
    last_run = frappe.db.get_global(RECONCILIATION_WATERMARK_KEY)

    employees = get_employees_to_reconcile(from_dt, last_run)

    totals = {
        "employees": len(employees),
        "checked": 0,
        "corrected": 0,
        "flagged": 0,
        "failed": 0,
    }
    for i, employee in enumerate(employees):
        savepoint = "nightly_punch_reconciliation"
        frappe.db.savepoint(savepoint)
        try:
            stats = reclassify_employee_checkins(employee, from_dt, now)
            for k in ("checked", "corrected", "flagged"):
                totals[k] += stats[k]
        except Exception:
            frappe.db.rollback(save_point=savepoint)
            totals["failed"] += 1
            _log(f"Reconciliation failed for {employee}.\n" f"{frappe.get_traceback()}")
        if i % 100 == 99:
            frappe.db.commit()

    # The nightly run also flags the attendances of the reprocessed employees.
    flag_punch_errors_for_reconciled_employees(employees, from_dt)

    # surface orphan punches (R5) that belong to no session/shift so they
    # reach the regularization queue instead of being silently invisible
    _create_todos_for_unpaired_checkins(from_dt)

    # A failed employee may have no new or unlinked punches next night, so keep
    # the old watermark and let the next run widen the scope again.
    if not totals["failed"]:
        frappe.db.set_global(RECONCILIATION_WATERMARK_KEY, str(now))

    frappe.db.commit()
    _log(f"Nightly reconciliation completed.\n" f"Totals: {totals}")
    return totals


def flag_punch_errors_for_reconciled_employees(employees, from_dt):
    """Safety net for attendances the hourly run did not flag."""
    if not employees:
        return

    from gke_customization.gke_hrms.attendance_flags import (
        ATTENDANCE_FIELDS_FOR_PUNCH_CHECK,
        flag_punch_errors_for_attendance_rows,
    )

    try:
        attendances = frappe.get_all(
            "Attendance",
            filters={
                "docstatus": 1,
                "employee": ["in", list(employees)],
                "attendance_date": [">=", from_dt.date()],
                "in_time": ["is", "set"],
                "punch_error": ["is", "not set"],
            },
            fields=ATTENDANCE_FIELDS_FOR_PUNCH_CHECK,
        )
        flag_punch_errors_for_attendance_rows(attendances)
    except Exception:
        _log(
            f"Punch flagging failed in nightly reconciliation.\n{frappe.get_traceback()}"
        )


def get_employees_to_reconcile(from_dt, last_run=None):
    """Return employees with checkins in the window that need reprocessing.

    Without a previous successful run every employee with checkins in the
    window is returned."""
    if not last_run:
        return frappe.get_all(
            "Employee Checkin",
            filters={"time": [">=", from_dt]},
            pluck="employee",
            distinct=True,
        )

    employees = set(
        frappe.get_all(
            "Employee Checkin",
            filters={"time": [">=", from_dt], "modified": [">=", last_run]},
            pluck="employee",
            distinct=True,
        )
    )
    employees.update(
        frappe.get_all(
            "Employee Checkin",
            filters={
                "time": [">=", from_dt],
                "skip_auto_attendance": 0,
                "attendance": ["is", "not set"],
            },
            pluck="employee",
            distinct=True,
        )
    )
    if frappe.get_meta("Attendance").has_field("punch_error"):
        employees.update(
            frappe.get_all(
                "Attendance",
                filters={
                    "attendance_date": [">=", from_dt.date()],
                    "docstatus": ["<", 2],
                    "punch_error": ["is", "set"],
                },
                pluck="employee",
                distinct=True,
            )
        )

    return sorted(employees)


def _create_todos_for_unpaired_checkins(from_dt):
    """Create one ToDo per employee/day for checkins the engine could not
    pair (R5: offshift / no direction). Throttled: skips if an open ToDo
    already references a checkin of that employee+day."""
    orphans = frappe.get_all(
        "Employee Checkin",
        filters={
            "time": [">=", from_dt],
            "skip_auto_attendance": 0,
            "attendance": ("is", "not set"),
        },
        or_filters=[["offshift", "=", 1], ["log_type", "is", "not set"]],
        fields=["name", "employee", "employee_name", "time"],
        order_by="time asc",
    )
    if not orphans:
        return

    # ONE query: every open ToDo already covering any of these checkins
    covered = set(
        frappe.get_all(
            "ToDo",
            filters={
                "reference_type": "Employee Checkin",
                "reference_name": ["in", [c.name for c in orphans]],
                "status": "Open",
            },
            pluck="reference_name",
        )
    )

    # group by employee + day (rows are time-ordered, so [0] is the earliest punch)
    days = {}
    for c in orphans:
        days.setdefault((c.employee, c.time.date()), []).append(c)

    reviewer_map, default_reviewer = get_attendance_reviewers(
        {c.employee for c in orphans}
    )

    for punches in days.values():
        # one open ToDo per employee/day, whichever punch it points at
        if any(p.name in covered for p in punches):
            continue

        checkin = punches[0]
        try:
            frappe.get_doc(
                {
                    "doctype": "ToDo",
                    "allocated_to": get_attendance_review_user(
                        checkin, reviewer_map, default_reviewer
                    ),
                    "reference_type": "Employee Checkin",
                    "reference_name": checkin.name,
                    "description": _(
                        "Unpaired punch for {0} at {1} (no shift/session match). "
                        "Please regularize via Manual Punch."
                    ).format(checkin.employee_name, checkin.time),
                    "priority": "Medium",
                    "status": "Open",
                }
            ).insert(ignore_permissions=True)

        except Exception:
            _log(
                f"Orphan ToDo creation failed for {checkin.get('name')}.\n"
                f"{frappe.get_traceback()}"
            )


def get_attendance_reviewers(employees):
    """Return the employee to reviewer map and the default HR reviewer, for
    routing many review ToDos without a query per document."""
    reviewer_map = {}
    if employees:
        reviewer_map = dict(
            frappe.get_all(
                "Employee",
                filters={"name": ["in", list(employees)]},
                fields=["name", "attendance_review_by"],
                as_list=True,
            )
        )

    default_reviewer = frappe.db.get_single_value(
        "HR Settings", "default_attendance_review_user"
    )
    return reviewer_map, default_reviewer


def get_attendance_review_user(doc, reviewer_map=None, default_reviewer=None):
    """Route attendance review ToDos to the employee's reviewer,
    default HR reviewer, or Administrator.

    Pass reviewer_map and default_reviewer from get_attendance_reviewers to
    skip the per-document lookups."""
    if reviewer_map is not None:
        return reviewer_map.get(doc.employee) or default_reviewer or "Administrator"

    reviewer = frappe.db.get_value("Employee", doc.employee, "attendance_review_by")
    if reviewer:
        return reviewer

    default_reviewer = frappe.db.get_single_value(
        "HR Settings", "default_attendance_review_user"
    )
    return default_reviewer or "Administrator"
