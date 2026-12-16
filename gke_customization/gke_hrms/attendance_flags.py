# Copyright (c) 2026, Gurukrupa Export
"""
Punch-error detection on Attendance.

Case 2 (odd punches / forgotten IN or OUT): the flagger inspects the
checkins linked to a submitted attendance. When the IN/OUT sequence is
not a clean alternating chain starting with IN and ending with OUT,
the attendance is flagged (`punch_error`).

Resolution flow: the attendance is flagged and an HR ToDo is created for
regularization through the Monthly In-Out Log or Manual Punch. The OT Log
is created only after HR sets the OUT time there.

Timing note: hrms links checkins to the attendance AFTER submitting it
(query-builder UPDATE, no doc events), so the on_submit hook cannot see the
punches. The check therefore runs in batch where the punches get linked: the
hourly auto attendance run, the nightly punch reconciliation, and the screens
that link punches to an attendance.
"""

import frappe
from frappe import _
from frappe.utils import getdate

from gke_customization.gke_hrms.ot_resolver import (
    _close_todos,
    ensure_monthly_in_out_log,
)
from gke_customization.gke_hrms.punch_pairing import (
    get_attendance_review_user,
    get_attendance_reviewers,
    is_session_pairing_enabled,
)
from gke_customization.gke_hrms.utils import _log_exc

MISSING_OUT = "Missing OUT"
MISSING_IN = "Missing IN"
UNPAIRED = "Unpaired punch"

ATTENDANCE_FIELDS_FOR_PUNCH_CHECK = [
    "name",
    "employee",
    "employee_name",
    "attendance_date",
    "docstatus",
    "in_time",
    "punch_error",
]


def flag_punch_errors_for_attendances(attendance_names, refresh_cards=True):
    """Flag the punch errors of the given attendances in one batch.

    Only submitted attendances with an IN time and no existing punch error are
    checked. Each flagged attendance gets its punch error, an open HR ToDo and a
    Monthly In-Out Log card. When `refresh_cards` is set, the cards of all checked
    attendances are refreshed once at the end, clean ones included, because their
    card was built at submit time before the punches were linked.

    The caller owns the transaction. Returns the number of flagged attendances.
    """
    if not attendance_names or not is_session_pairing_enabled():
        return 0

    attendances = frappe.get_all(
        "Attendance",
        filters={
            "name": ["in", list(set(attendance_names))],
            "docstatus": 1,
            "in_time": ["is", "set"],
            "punch_error": ["is", "not set"],
        },
        fields=["name", "employee", "employee_name", "attendance_date"],
    )
    return _check_and_flag_attendances(attendances, refresh_cards)


def flag_punch_errors_for_attendance_rows(attendances, refresh_cards=True):
    """Same as `flag_punch_errors_for_attendances`, for attendances the caller
    already holds, so they are not fetched again.

    Each item can be an Attendance doc or a row with the fields in
    `ATTENDANCE_FIELDS_FOR_PUNCH_CHECK`, and must hold the current database
    values. Rows that are not submitted, have no IN time or are already flagged
    are skipped.
    """
    if not attendances or not is_session_pairing_enabled():
        return 0

    rows_to_check = {}
    for attendance in attendances:
        if (
            attendance.docstatus != 1
            or not attendance.in_time
            or attendance.punch_error
        ):
            continue

        rows_to_check[attendance.name] = frappe._dict(
            name=attendance.name,
            employee=attendance.employee,
            employee_name=attendance.employee_name,
            attendance_date=getdate(attendance.attendance_date),
        )

    return _check_and_flag_attendances(list(rows_to_check.values()), refresh_cards)


def _check_and_flag_attendances(attendances, refresh_cards):
    if not attendances:
        return 0

    # Read from the database, since other punches may already be linked to the attendance.
    log_types_by_attendance = get_log_types_by_attendance(
        [row.name for row in attendances]
    )

    rows_to_flag = []
    for row in attendances:
        log_types = log_types_by_attendance.get(row.name)
        if not log_types:
            continue

        error = _detect_punch_error(log_types)
        if error:
            row.punch_error = error
            rows_to_flag.append(row)

    flagged = 0
    if rows_to_flag:
        flagged = _flag_attendances(rows_to_flag)

    if refresh_cards:
        from gke_customization.gke_hrms.doctype.monthly_in_out_log.monthly_in_out_log import (
            refresh_monthly_in_out_logs,
        )

        try:
            refresh_monthly_in_out_logs([row.name for row in attendances])
        except Exception:
            _log_exc("Monthly In-Out Log refresh failed after punch flagging")

    return flagged


def _flag_attendances(rows_to_flag):
    """Set the punch error, HR ToDo and Monthly In-Out Log card for each row.

    A failure on one attendance is rolled back and logged without stopping the rest.
    """
    reviewer_map, default_reviewer = get_attendance_reviewers(
        {row.employee for row in rows_to_flag}
    )
    existing_todo_names = set(
        frappe.get_all(
            "ToDo",
            filters={
                "reference_type": "Attendance",
                "reference_name": ["in", [row.name for row in rows_to_flag]],
                "status": "Open",
            },
            pluck="reference_name",
        )
    )

    flagged = 0
    save_point = "flag_attendance_punch_error"
    for row in rows_to_flag:
        frappe.db.savepoint(save_point)
        try:
            # db_set would reload the doc with FOR UPDATE, holding a row lock on Attendance.
            frappe.db.set_value(
                "Attendance",
                row.name,
                "punch_error",
                row.punch_error,
                update_modified=False,
            )
            _create_todo(
                row,
                row.punch_error,
                reviewer_map,
                default_reviewer,
                existing_todo_names,
            )
            ensure_monthly_in_out_log(row.employee, row.attendance_date)
            flagged += 1
        except Exception:
            frappe.db.rollback(save_point=save_point)
            _log_exc("punch flag failed: {0}".format(row.name))

    return flagged


def get_log_types_by_attendance(attendance_names):
    """Return {attendance: [log_type, ...]} ordered by punch time, in one query."""
    if not attendance_names:
        return {}

    checkins = frappe.get_all(
        "Employee Checkin",
        filters={"attendance": ["in", attendance_names]},
        fields=["attendance", "log_type"],
        order_by="time asc",
    )
    log_types_by_attendance = {}
    for checkin in checkins:
        log_types_by_attendance.setdefault(checkin.attendance, []).append(
            checkin.log_type
        )
    return log_types_by_attendance


def _detect_punch_error(checkins) -> str | None:
    """Return the punch error for the ordered log types, or None if the
    chain is a clean IN/OUT alternation ending with OUT."""
    # Unknown direction.
    if any(t not in ("IN", "OUT") for t in checkins):
        return UNPAIRED

    # Clean chain: IN, OUT, IN, OUT, ...
    n = len(checkins)
    expected = ["IN", "OUT"] * (n // 2)
    clean = n % 2 == 0 and checkins == expected

    if clean:
        return None

    if checkins[0] == "OUT":
        return MISSING_IN

    if checkins[0] == "IN":
        return MISSING_OUT

    return UNPAIRED


def _create_todo(
    doc, error, reviewer_map=None, default_reviewer=None, existing_todo_names=None
):
    """Create one open HR ToDo for the attendance error.

    Batch callers pass `existing_todo_names` (attendances that already have an
    open ToDo) to skip the per-attendance existence query.
    """
    if existing_todo_names is not None:
        exists = doc.name in existing_todo_names
    else:
        exists = frappe.db.exists(
            {
                "doctype": "ToDo",
                "reference_type": "Attendance",
                "reference_name": doc.name,
                "status": "Open",
            }
        )

    if exists:
        return

    frappe.get_doc(
        {
            "doctype": "ToDo",
            "allocated_to": get_attendance_review_user(
                doc, reviewer_map, default_reviewer
            ),
            "reference_type": "Attendance",
            "reference_name": doc.name,
            "description": _(
                "Attendance {0} for {1} on {2} flagged: {3}. "
                "Please review in the Monthly In-Out Log or correct via Manual Punch."
            ).format(doc.name, doc.employee_name, doc.attendance_date, error),
            "priority": "High",
            "status": "Open",
        }
    ).insert(ignore_permissions=True)


def close_todos_on_attendance_cancel(doc, method=None):
    """Attendance on_cancel / on_trash hook.

    A direct cancel or delete bypasses the resolver, so the open HR ToDo
    raised for the punch error is closed here, and the Monthly In-Out Log
    linked to this attendance is cancelled so its resolution status reflects
    the cancellation (previously done by a Server Script).
    """
    _close_todos(doc.name, "Cancelled")

    from gke_customization.gke_hrms.doctype.monthly_in_out_log.monthly_in_out_log import (
        cancel_monthly_in_out_log,
    )

    try:
        cancel_monthly_in_out_log(doc)
    except Exception:
        _log_exc(f"Monthly In-Out Log cancel failed for attendance {doc.name}")
