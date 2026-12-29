from bisect import bisect_left, insort
from datetime import datetime, timedelta
from time import monotonic

import frappe
import requests
from frappe.query_builder import Order
from frappe.utils import cint, get_datetime, getdate
from hrms.hr.doctype.shift_assignment.shift_assignment import get_employee_shift_timings


@frappe.whitelist()
def sync_biometric_checkins():
    """Fetch biometric check-in logs from the Biomatrix API and sync them into Employee Checkin.

    * Shift-aware Log Type (IN / OUT) for day and night shifts
    * Duplicate prevention via (employee, timestamp) uniqueness
    * Time-threshold filtering to ignore rapid successive punches
    """
    logger = frappe.logger("biometric_sync")
    settings = frappe.get_cached_doc("Biometric Settings", "Biometric Settings")

    from_date, to_date = _resolve_date_range(settings)
    formatted_from = from_date.strftime("%d%m%Y")
    formatted_to = to_date.strftime("%d%m%Y")

    time_threshold = float(settings.time_threshold or 0)

    url = f"{settings.biometric_api};date-range={formatted_from}-{formatted_to}"
    headers = {"Authorization": settings.biometric_api_key}

    api_started_at = monotonic()
    try:
        response = requests.get(
            url,
            headers=headers,
            timeout=60,
        )
    except requests.exceptions.RequestException as exc:
        frappe.log_error(
            title="Biometric Sync - API Request Failed",
            message=frappe.get_traceback(),
        )
        return {"status": "error", "message": str(exc)}

    logger.info(
        "Biometric API call took {0:.2f}s for {1} to {2}".format(
            monotonic() - api_started_at, from_date, to_date
        )
    )

    if response.status_code != 200:
        frappe.log_error(
            title=f"Biometric Sync - HTTP {response.status_code}",
            message=response.text[:2000],
        )
        return {"status": "error", "message": f"HTTP {response.status_code}"}

    try:
        data = response.json().get("event-ta") or []
    except Exception:
        frappe.log_error(
            title="Biometric Sync - Invalid JSON",
            message=response.text[:2000],
        )
        return {"status": "error", "message": "Invalid JSON response"}

    # Chronological order is required for the IN/OUT toggle to be correct
    data = sorted(
        data, key=lambda r: _parse_datetime_for_sort(r.get("edatetime_e", ""))
    )

    processing_started_at = monotonic()
    existing, last_punch_map = _build_checkin_lookups(from_date, to_date)
    employee_map = _build_employee_map()

    created = 0
    skipped = 0
    errors = 0

    for log in data:
        try:
            result = _process_single_log(
                log, existing, last_punch_map, time_threshold, employee_map
            )
            if result == "created":
                created += 1
            else:
                skipped += 1
        except Exception:
            errors += 1
            frappe.log_error(
                title=f"Biometric Sync - Error processing log {log.get('indexno', '?')}",
                message=frappe.get_traceback(),
            )

    frappe.db.commit()

    logger.info(
        "Biometric sync processed {0} logs in {1:.2f}s: {2} created, {3} skipped, {4} errors".format(
            len(data), monotonic() - processing_started_at, created, skipped, errors
        )
    )

    return {"status": "ok", "created": created, "skipped": skipped, "errors": errors}


def _process_single_log(log, existing, last_punch_map, time_threshold, employee_map):
    """Process a single biometric log entry.

    Returns:
    "created" if an Employee Checkin was inserted, "skipped" otherwise.
    """
    raw_dt = log.get("edatetime_e", "")
    log_dt = _parse_datetime(raw_dt)
    if log_dt is None:
        frappe.log_error(
            title="Biometric Sync - Invalid datetime",
            message=f"Could not parse '{raw_dt}' for userid={log.get('userid')} indexno={log.get('indexno')}",
        )
        return "skipped"

    log_dt_str = log_dt.strftime("%Y-%m-%d %H:%M:%S")

    userid = str(log.get("userid", ""))
    employee = employee_map.get(userid)
    if not employee:
        return "skipped"

    checkin_key = f"{employee}/{log_dt.strftime('%Y-%m-%d %H:%M')}"
    if checkin_key in existing:
        return "skipped"

    # Skip the punch if any punch seen so far (created or skipped earlier in
    # this run) is within time_threshold seconds of it, before or after.
    # Skipped punches stay in the map so the rest of a burst is measured
    # against them too.
    if time_threshold > 0 and _has_punch_within_threshold(
        last_punch_map.get(employee, []), log_dt, time_threshold
    ):
        insort(last_punch_map[employee], log_dt)
        return "skipped"

    shift_timings = _get_shift_timings(employee, log_dt)
    log_type = _determine_log_type(employee, log_dt, shift_timings)

    checkin = frappe.get_doc(
        {
            "doctype": "Employee Checkin",
            "employee": employee,
            "time": log_dt_str,
            "log_type": log_type,
            "device_id": log.get("device_name", ""),
            "source": "Biometric",
            "custom_unique_id": log.get("indexno", ""),
        }
    )
    # Reused by CustomEmployeeCheckin.fetch_shift to avoid repeating the shift lookup
    checkin.flags.shift_timings = shift_timings
    checkin.insert(ignore_permissions=True)

    existing.add(checkin_key)
    insort(last_punch_map.setdefault(employee, []), log_dt)

    return "created"


def _get_shift_timings(employee, log_dt):
    """Return [previous, current, next] shift timings for the punch, or None if the lookup fails."""
    try:
        return get_employee_shift_timings(employee, get_datetime(log_dt), True)
    except Exception:
        frappe.log_error(
            title="Biometric Sync - Shift lookup failed",
            message=f"employee={employee}, time={log_dt}\n{frappe.get_traceback()}",
        )
        return None


def _determine_log_type(employee, log_dt, shift_timings):
    """Decide whether a punch is IN or OUT from the employee's shift and prior checkins in that shift window.

    Handles day shifts, night shifts that cross midnight, after-midnight
    punches for the previous day's night shift, multiple punches (toggling
    IN and OUT), a missing OUT (the next shift window starts with IN) and
    late entry or early exit within the grace window.
    """
    if not shift_timings:
        return "IN"

    _prev_shift, curr_shift, _next_shift = shift_timings
    if not curr_shift:
        return "IN"

    actual_start = curr_shift.get("actual_start")
    actual_end = curr_shift.get("actual_end")

    punch_dt = get_datetime(log_dt)

    # Outside-shift punches are not forced to IN, because night shifts that
    # cross midnight can legitimately have punches near the boundary times.
    outside_shift = False
    if actual_start and actual_end:
        outside_shift = not (actual_start <= punch_dt <= actual_end)

    # actual_start/actual_end include the grace period, so early-arrival
    # punches are part of the lookup.
    query_start = actual_start or curr_shift.get("start_datetime")
    query_end = actual_end or curr_shift.get("end_datetime")

    last_log = []
    EmployeeCheckin = frappe.qb.DocType("Employee Checkin")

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

    is_night_shift = False
    shift_start = curr_shift.get("start_datetime")
    shift_end = curr_shift.get("end_datetime")
    if shift_start and shift_end:
        is_night_shift = shift_end.date() > shift_start.date()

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

    return "OUT" if last_log[0]["log_type"] == "IN" else "IN"


def _resolve_date_range(settings):
    """Return (from_date, to_date) as `datetime.date` objects."""
    today = datetime.now().date()

    if cint(settings.manual):
        from_date = getdate(settings.from_date) if settings.from_date else today
        to_date = getdate(settings.to_date) if settings.to_date else today
    else:
        day_threshold = cint(settings.day_threshold) or 1
        from_date = today - timedelta(days=day_threshold)
        to_date = today

    return from_date, to_date


def _get_range_bounds(from_date, to_date):
    """Return (start, end) datetimes covering from_date 00:00 up to the end of to_date.

    Querying `time >= start AND time < end` can use an index on `time`,
    while `DATE(time) BETWEEN ...` cannot.
    """
    start = datetime.combine(from_date, datetime.min.time())
    end = datetime.combine(to_date, datetime.min.time()) + timedelta(days=1)
    return start, end


def _get_checkins_in_range(from_date, to_date):
    """Return [{employee, time}, ...] for all Employee Checkins in the date range."""
    start, end = _get_range_bounds(from_date, to_date)
    EmployeeCheckin = frappe.qb.DocType("Employee Checkin")

    return (
        frappe.qb.from_(EmployeeCheckin)
        .select(EmployeeCheckin.employee, EmployeeCheckin.time)
        .where(EmployeeCheckin.time >= start)
        .where(EmployeeCheckin.time < end)
    ).run(as_dict=True)


def _build_employee_map():
    """Return { attendance_device_id: employee } for all active employees."""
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


def _build_checkin_lookups(from_date, to_date):
    """Load the Employee Checkins in the date range once and build both lookups.

    Returns:
    existing: set of 'employee/YYYY-MM-DD HH:MM' strings for duplicate checks.
    punch_map: { employee: [sorted punch datetimes] } for time-threshold checks.
    """
    existing = set()
    punch_map = {}
    for r in _get_checkins_in_range(from_date, to_date):
        t = r["time"]
        if isinstance(t, str):
            t = datetime.strptime(t, "%Y-%m-%d %H:%M:%S")
        existing.add(f"{r['employee']}/{t.strftime('%Y-%m-%d %H:%M')}")
        punch_map.setdefault(r["employee"], []).append(t)

    for punch_times in punch_map.values():
        punch_times.sort()

    return existing, punch_map


def _has_punch_within_threshold(sorted_punch_times, log_dt, time_threshold):
    """Return True if a punch in the sorted list is within time_threshold seconds of log_dt."""
    position = bisect_left(sorted_punch_times, log_dt)
    nearest_punches = sorted_punch_times[max(position - 1, 0) : position + 1]
    return any(
        abs((punch_time - log_dt).total_seconds()) <= time_threshold
        for punch_time in nearest_punches
    )


def _parse_datetime(raw):
    """Parse 'DD/MM/YYYY HH:MM' into a datetime, or return None."""
    if not raw:
        return None
    try:
        return datetime.strptime(raw.strip(), "%d/%m/%Y %H:%M")
    except (ValueError, TypeError):
        return None


def _parse_datetime_for_sort(raw):
    """Parse for sorting, returning a very old date on failure so bad records do not break the sort."""
    dt = _parse_datetime(raw)
    return dt if dt else datetime(1970, 1, 1)
