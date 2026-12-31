from bisect import bisect_left, insort
from datetime import datetime, timedelta

import frappe
import requests
from frappe.query_builder import Order
from frappe.utils import cint, get_datetime, getdate, now_datetime
from hrms.hr.doctype.shift_assignment.shift_assignment import get_employee_shift_timings

COMMIT_BATCH_SIZE = 200
MAX_LOGGED_ROW_IDS = 20
MAX_CATCHUP_DAYS = 7
BIOMETRIC_SYNC_JOB_ID = "gke_biometric_sync"


def _log_error(title, message):
    frappe.log_error(title=title, message=message)


def enqueue_biometric_sync():
    """Queue the biometric sync on the long queue. A run that is already queued
    or running is not queued a second time."""
    job = frappe.enqueue(
        "gke_customization.gke_hrms.sync_checkin.sync_biometric_checkins",
        queue="long",
        job_id=BIOMETRIC_SYNC_JOB_ID,
        deduplicate=True,
    )
    if not job:
        frappe.logger("biometric_sync").info(
            "Biometric sync not queued, a previous run is still queued or running"
        )


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------
@frappe.whitelist()
def sync_biometric_checkins():
    """Fetch biometric check-in logs from the Biomatrix API and sync them
    into the Employee Checkin DocType.

    * Window is the last `day_threshold` days (default 1) unless manual dates are set.
      When `last_successful_sync_till` is older, the window starts from it,
      going back at most MAX_CATCHUP_DAYS days
    * Scheduled runs move `last_successful_sync_till` to the start of the run, or
      to the earliest failed row so it is retried (see `_get_sync_watermark`)
    * Duplicate prevention via (employee, punch time to the minute)
    * Time-threshold filtering to ignore rapid successive punches
    * Session pairing computed once per employee, in memory, for the whole batch
    * Commits every COMMIT_BATCH_SIZE inserts, one savepoint per row

    Scheduled through `enqueue_biometric_sync`.
    """
    settings = frappe.get_cached_doc("Biometric Settings", "Biometric Settings")
    sync_started_at = now_datetime()

    from_date, to_date = _resolve_date_range(settings, sync_started_at.date())
    formatted_from = from_date.strftime("%d%m%Y")
    formatted_to = to_date.strftime("%d%m%Y")

    employee_map = _build_employee_map()
    time_threshold = float(settings.time_threshold or 0)

    # ── Fetch from API ────────────────────────────────────────────────
    url = f"{settings.biometric_api};date-range={formatted_from}-{formatted_to}"

    try:
        api_key = settings.get_password("biometric_api_key")
    except Exception:
        _log_error(
            title="Biometric Sync - API Key Missing",
            message="Set the Biometric API Key in Biometric Settings.\n\n{0}".format(
                frappe.get_traceback()
            ),
        )
        return {"status": "error", "message": "Biometric API Key is not set"}

    try:
        response = requests.get(url, headers={"Authorization": api_key}, timeout=60)
    except requests.exceptions.RequestException as exc:
        _log_error(
            title="Biometric Sync - API Request Failed",
            message="{0}: {1}".format(type(exc).__name__, _get_safe_url(settings)),
        )
        return {"status": "error", "message": type(exc).__name__}

    if response.status_code != 200:
        _log_error(
            title="Biometric Sync - HTTP Error",
            message=_describe_response(response, settings),
        )
        return {"status": "error", "message": f"HTTP {response.status_code}"}

    try:
        data = response.json().get("event-ta", [])
    except Exception:
        _log_error(
            title="Biometric Sync - Invalid JSON",
            message=_describe_response(response, settings),
        )
        return {"status": "error", "message": "Invalid JSON response"}

    employees_in_batch = {
        employee_map[str(log.get("userid", ""))]
        for log in data
        if str(log.get("userid", "")) in employee_map
    }
    existing_punch_keys, last_punch_map = _build_checkin_lookups(
        from_date, to_date, employees_in_batch
    )

    # ── Sort chronologically (critical for correct IN/OUT toggle) ──────
    data = sorted(
        data, key=lambda r: _parse_datetime_for_sort(r.get("edatetime_e", ""))
    )

    stats = frappe._dict(
        created=0,
        skipped=0,
        errors=0,
        error_ids=[],
        failed_times=[],
        first_traceback=None,
    )

    candidates_by_employee = _collect_candidates(
        data,
        existing_punch_keys,
        last_punch_map,
        time_threshold,
        employee_map,
        stats,
    )
    _insert_candidates(candidates_by_employee, stats)

    if stats.errors:
        _log_row_errors(stats)

    status = "partial" if stats.errors else "ok"
    if not cint(settings.manual):
        frappe.db.set_single_value(
            "Biometric Settings",
            "last_successful_sync_till",
            _get_sync_watermark(stats.failed_times, sync_started_at),
            update_modified=False,
        )

    frappe.db.commit()

    return {
        "status": status,
        "created": stats.created,
        "skipped": stats.skipped,
        "errors": stats.errors,
    }


def _get_safe_url(settings):
    """API url without the query string, safe to write to the Error Log."""
    return (settings.biometric_api or "").split("?")[0]


def _describe_response(response, settings):
    """Status code, body length and url of a response. The body itself is
    never logged."""
    return "status={0}, content_length={1}, url={2}".format(
        response.status_code, len(response.content or b""), _get_safe_url(settings)
    )


def _get_sync_watermark(failed_times, sync_started_at):
    """Return the value for `last_successful_sync_till` after a scheduled run.

    A failed row holds the watermark at its punch time, so the next runs fetch
    it again. A row that is still failing after MAX_CATCHUP_DAYS - 1 days is
    treated as a permanent failure and no longer holds the watermark, so one
    bad row cannot pin the sync to the capped catch-up window.
    """
    retry_from_date = sync_started_at.date() - timedelta(days=MAX_CATCHUP_DAYS - 1)
    retryable_times = [
        failed_time
        for failed_time in failed_times
        if failed_time.date() >= retry_from_date
    ]
    if not retryable_times:
        return sync_started_at
    return min(retryable_times)


def _log_row_errors(stats):
    """Log all rows that failed to insert as one Error Log per run."""
    message = "Failed rows: {0}\nFirst indexnos: {1}\n\nFirst traceback:\n{2}".format(
        stats.errors,
        ", ".join(stats.error_ids[:MAX_LOGGED_ROW_IDS]),
        stats.first_traceback,
    )
    _log_error(
        title="Biometric Sync - Rows Failed",
        message=message,
    )


# ---------------------------------------------------------------------------
# Per-record processing
# ---------------------------------------------------------------------------
def _collect_candidates(
    data,
    existing_punch_keys,
    last_punch_map,
    time_threshold,
    employee_map,
    stats,
):
    """Filter the API rows down to the punches that must be inserted.

    Returns { employee: [candidate, ...] } in chronological order. Accepted
    punches are added to the lookups right away, so later rows of the same
    batch are checked against them too.
    """
    candidates_by_employee = {}

    for log in data:
        raw_dt = log.get("edatetime_e", "")
        userid = str(log.get("userid", ""))
        unique_id = str(log.get("indexno") or "")

        log_dt = _parse_datetime(raw_dt)
        if log_dt is None:
            stats.skipped += 1
            continue

        employee = employee_map.get(userid)
        if not employee:
            stats.skipped += 1
            continue

        punch_key = _get_punch_key(employee, log_dt)
        if punch_key in existing_punch_keys:
            stats.skipped += 1
            continue

        # Skip this punch if ANY checkin of the employee is within
        # `time_threshold` seconds of it, before OR after.
        if time_threshold > 0 and _has_punch_within_threshold(
            last_punch_map.get(employee), log_dt, time_threshold
        ):
            stats.skipped += 1
            continue

        existing_punch_keys.add(punch_key)
        insort(last_punch_map.setdefault(employee, []), log_dt)

        candidates_by_employee.setdefault(employee, []).append(
            frappe._dict(
                employee=employee,
                time=log_dt,
                device_id=log.get("device_name", ""),
                unique_id=unique_id,
            )
        )

    return candidates_by_employee


def _insert_candidates(candidates_by_employee, stats):
    """Insert the candidate punches, one savepoint per row and a commit every
    COMMIT_BATCH_SIZE inserts."""
    pairing_results = _get_pairing_results(candidates_by_employee)

    for employee, candidates in candidates_by_employee.items():
        results = pairing_results.get(employee)
        for position, candidate in enumerate(candidates):
            result = results[position] if results else None
            frappe.db.savepoint("biometric_checkin")
            try:
                _insert_checkin(candidate, result)
            except Exception:
                frappe.db.rollback(save_point="biometric_checkin")
                stats.errors += 1
                stats.error_ids.append(candidate.unique_id or "?")
                stats.failed_times.append(candidate.time)
                if not stats.first_traceback:
                    stats.first_traceback = frappe.get_traceback()
                continue

            stats.created += 1
            if stats.created % COMMIT_BATCH_SIZE == 0:
                frappe.db.commit()


def _insert_checkin(candidate, result):
    """Insert one Employee Checkin. With a session pairing result the result is
    applied here and the recompute in `fetch_shift` is skipped."""
    from gke_customization.gke_hrms.punch_pairing import apply_punch_result_to_checkin

    checkin = frappe.get_doc(
        {
            "doctype": "Employee Checkin",
            "employee": candidate.employee,
            "time": candidate.time.strftime("%Y-%m-%d %H:%M:%S"),
            "device_id": candidate.device_id,
            "source": "Biometric",
            "custom_unique_id": candidate.unique_id,
        }
    )

    if result is None:
        checkin.log_type = _determine_log_type_legacy(
            candidate.employee, candidate.time
        )
    else:
        checkin.log_type = result.get("log_type") or "IN"
        apply_punch_result_to_checkin(checkin, result)
        checkin.flags.punch_pairing_done = True

    checkin.insert(ignore_permissions=True)


# ---------------------------------------------------------------------------
# Log Type determination (shift-aware, supports day + night shifts)
# ---------------------------------------------------------------------------
def _get_pairing_results(candidates_by_employee):
    """Run the session pairing engine once per employee over the checkin
    history plus all new punches of the batch.

    Returns { employee: [result per candidate] }. Employees are missing from
    the result when pairing is disabled or failed for them; their punches use
    the legacy log type.
    """
    from gke_customization.gke_hrms.punch_pairing import (
        HISTORY_WINDOW_HOURS,
        determine_in_out_for_punches,
        get_shift_instances_for_datetime,
        is_session_pairing_enabled,
    )

    if not candidates_by_employee or not is_session_pairing_enabled():
        return {}

    history_by_employee = _get_checkin_history_by_employee(
        candidates_by_employee, HISTORY_WINDOW_HOURS
    )

    pairing_results = {}
    for employee, candidates in candidates_by_employee.items():
        stream = list(history_by_employee.get(employee, []))
        for position, candidate in enumerate(candidates):
            stream.append(
                {
                    "name": None,
                    "employee": employee,
                    "time": candidate.time,
                    "log_type": None,
                    "candidate_position": position,
                }
            )
        stream.sort(key=lambda punch: punch["time"])

        try:
            paired = determine_in_out_for_punches(
                stream, get_shift_instances_for_datetime
            )
        except Exception:
            _log_error(
                title="Biometric Sync - session pairing failed, using legacy",
                message="employee={0}\n{1}".format(employee, frappe.get_traceback()),
            )
            continue

        results = [None] * len(candidates)
        for punch in paired:
            if punch.get("candidate_position") is not None:
                results[punch["candidate_position"]] = punch["result"]
        pairing_results[employee] = results

    return pairing_results


def _get_checkin_history_by_employee(candidates_by_employee, history_window_hours):
    """Existing checkins of each candidate employee, from history_window_hours
    before their first new punch up to their last one.

    Employees are grouped by the date of their first new punch and fetched with
    one query per group, so a catch-up run does not load days of history for
    employees whose new punches are all recent.
    """
    window = timedelta(hours=history_window_hours)
    employees_by_first_date = {}
    for employee, candidates in candidates_by_employee.items():
        first_date = candidates[0].time.date()
        employees_by_first_date.setdefault(first_date, []).append(employee)

    history_by_employee = {}
    for employees in employees_by_first_date.values():
        rows = frappe.get_all(
            "Employee Checkin",
            filters=[
                ["employee", "in", employees],
                [
                    "time",
                    ">",
                    min(candidates_by_employee[e][0].time for e in employees) - window,
                ],
                [
                    "time",
                    "<",
                    max(candidates_by_employee[e][-1].time for e in employees),
                ],
                ["skip_auto_attendance", "=", 0],
            ],
            fields=["name", "employee", "time", "log_type", "punch_rule"],
            order_by="time asc",
        )

        for row in rows:
            # Same exclusion as punch_pairing.get_employee_checkin_history
            if row.punch_rule in ("DUP", "OVERRIDE"):
                continue
            candidates = candidates_by_employee[row.employee]
            if candidates[0].time - window < row.time < candidates[-1].time:
                history_by_employee.setdefault(row.employee, []).append(row)

    return history_by_employee


def _determine_log_type_legacy(employee, log_dt):
    """Decide whether a punch is IN or OUT based on the employee's shift
    assignment and prior checkins within the same shift window.

    Handles:
      - Day shifts (e.g. 09:00 to 18:00)
      - Night shifts (e.g. 21:00 to 06:00)
      - After-midnight punches for previous-day night shifts
      - Multiple punches, toggling IN, OUT, IN, OUT
      - Missing OUT: the next shift window starts fresh with IN
      - Late entry / early exit within the grace window
    """
    try:
        _prev_shift, curr_shift, _next_shift = get_employee_shift_timings(
            employee, get_datetime(log_dt), True
        )
    except Exception:
        # If shift lookup fails, default to IN
        _log_error(
            title="Biometric Sync - Shift lookup failed",
            message=f"employee={employee}, time={log_dt}\n{frappe.get_traceback()}",
        )
        return "IN"

    if not curr_shift:
        return "IN"

    # Check if the punch falls within the shift's actual window
    actual_start = curr_shift.get("actual_start")
    actual_end = curr_shift.get("actual_end")

    # actual_start/actual_end include the grace period, so early-arrival
    # punches (e.g. 20:59 for a 21:00 shift) are part of the lookup window.
    punch_dt = get_datetime(log_dt)

    # Do not force IN for outside-shift punches.
    # Night shifts crossing midnight can legitimately
    # have punches near boundary times.
    outside_shift = False

    if actual_start and actual_end:
        outside_shift = not (actual_start <= punch_dt <= actual_end)

    query_start = actual_start or curr_shift.get("start_datetime")
    query_end = actual_end or curr_shift.get("end_datetime")

    last_log = []
    EmployeeCheckin = frappe.qb.DocType("Employee Checkin")

    # First try current shift window
    if not outside_shift and query_start and query_end:
        last_log = (
            frappe.qb.from_(EmployeeCheckin)
            .select(EmployeeCheckin.log_type, EmployeeCheckin.time)
            .where(EmployeeCheckin.employee == employee)
            .where(EmployeeCheckin.time >= query_start)
            .where(EmployeeCheckin.time <= query_end)
            .where(EmployeeCheckin.time < log_dt)
            .orderby(EmployeeCheckin.time, order=Order.desc)
            .limit(1)
        ).run(as_dict=True)
    # Detect night shift
    is_night_shift = False

    shift_start = curr_shift.get("start_datetime")
    shift_end = curr_shift.get("end_datetime")

    if shift_start and shift_end:
        is_night_shift = shift_end.date() > shift_start.date()

    # Fallback to latest punch globally
    if not last_log and is_night_shift:
        last_log = (
            frappe.qb.from_(EmployeeCheckin)
            .select(EmployeeCheckin.log_type, EmployeeCheckin.time)
            .where(EmployeeCheckin.employee == employee)
            .where(EmployeeCheckin.time < log_dt)
            .orderby(EmployeeCheckin.time, order=Order.desc)
            .limit(1)
        ).run(as_dict=True)

    if not last_log:
        return "IN"

    # Toggle: IN→OUT, OUT→IN
    return "OUT" if last_log[0]["log_type"] == "IN" else "IN"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _resolve_date_range(settings, today):
    """Return (from_date, to_date) as `datetime.date` objects."""
    if cint(settings.manual):
        from_date = getdate(settings.from_date) if settings.from_date else today
        to_date = getdate(settings.to_date) if settings.to_date else today
        return from_date, to_date

    day_threshold = cint(settings.day_threshold) or 1
    from_date = today - timedelta(days=day_threshold)

    if settings.get("last_successful_sync_till"):
        checkpoint_date = getdate(settings.last_successful_sync_till)
        if checkpoint_date < from_date:
            earliest_date = today - timedelta(days=max(MAX_CATCHUP_DAYS, day_threshold))
            if checkpoint_date < earliest_date:
                _log_error(
                    title="Biometric Sync - catch-up window capped",
                    message=(
                        "Last successful sync was on {0}. Punches from {0} to {1} were "
                        "not fetched. Sync them with Manual dates in Biometric Settings."
                    ).format(checkpoint_date, earliest_date - timedelta(days=1)),
                )
            from_date = max(checkpoint_date, earliest_date)

    return from_date, today


def _get_range_bounds(from_date, to_date):
    """Return (start, end) datetimes covering from_date 00:00 up to the end
    of to_date. Querying `time >= start AND time < end` lets MySQL use an
    index on `time`; `DATE(time) BETWEEN ...` cannot."""
    start = datetime.combine(from_date, datetime.min.time())
    end = datetime.combine(to_date, datetime.min.time()) + timedelta(days=1)
    return start, end


def _get_checkins_in_range(from_date, to_date, employees):
    """Return [{employee, time}, ...] for the given employees in the date range."""
    if not employees:
        return []

    start, end = _get_range_bounds(from_date, to_date)
    EmployeeCheckin = frappe.qb.DocType("Employee Checkin")

    return (
        frappe.qb.from_(EmployeeCheckin)
        .select(EmployeeCheckin.employee, EmployeeCheckin.time)
        .where(EmployeeCheckin.employee.isin(list(employees)))
        .where(EmployeeCheckin.time >= start)
        .where(EmployeeCheckin.time < end)
    ).run(as_dict=True)


def _build_employee_map():
    """Return { attendance_device_id: employee } for all active employees.
    One query, instead of one query per punch."""
    rows = frappe.get_all(
        "Employee",
        filters={"status": "Active", "attendance_device_id": ["is", "set"]},
        fields=["name", "attendance_device_id"],
    )
    result = {}
    for r in rows:
        # keep the first employee if two share a device id
        result.setdefault(str(r.attendance_device_id), r.name)
    return result


def _build_checkin_lookups(from_date, to_date, employees):
    """Return (existing_punch_keys, punch_map) from a single range query.

    existing_punch_keys: set of (employee, punch time to the minute) for
    duplicate checks. The device indexno is not used, it is not unique.
    punch_map: { employee: [punch_datetime, ...] } sorted ascending, holding ALL
    checkin times per employee in the range (not only the latest) so a punch can
    be compared with the checkins around it."""
    existing_punch_keys = set()
    punch_map = {}
    for r in _get_checkins_in_range(from_date, to_date, employees):
        punch_time = get_datetime(r["time"])
        existing_punch_keys.add(_get_punch_key(r["employee"], punch_time))
        punch_map.setdefault(r["employee"], []).append(punch_time)

    for punch_times in punch_map.values():
        punch_times.sort()

    return existing_punch_keys, punch_map


def _get_punch_key(employee, punch_time):
    """Duplicate key of a punch: the employee and the punch time to the minute."""
    return (employee, punch_time.replace(second=0, microsecond=0))


def _has_punch_within_threshold(sorted_punch_times, log_dt, time_threshold):
    """True if any punch in the ascending list is within `time_threshold`
    seconds (inclusive) of log_dt, before or after. Only the two nearest
    neighbours need to be compared."""
    if not sorted_punch_times:
        return False

    position = bisect_left(sorted_punch_times, log_dt)
    if position < len(sorted_punch_times):
        if (sorted_punch_times[position] - log_dt).total_seconds() <= time_threshold:
            return True
    if position > 0:
        if (
            log_dt - sorted_punch_times[position - 1]
        ).total_seconds() <= time_threshold:
            return True
    return False


def _parse_datetime(raw):
    """Parse 'DD/MM/YYYY HH:MM' → datetime, or return None."""
    if not raw:
        return None
    try:
        return datetime.strptime(raw.strip(), "%d/%m/%Y %H:%M")
    except (ValueError, TypeError):
        return None


def _parse_datetime_for_sort(raw):
    """Parse for sorting. Returns a very old date on failure so bad
    records don't crash the sort."""
    dt = _parse_datetime(raw)
    return dt if dt else datetime(1970, 1, 1)
