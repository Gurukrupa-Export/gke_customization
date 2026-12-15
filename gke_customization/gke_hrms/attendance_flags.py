# Copyright (c) 2026, Gurukrupa Export
"""
Punch-error detection on Attendance.

Case 2 (odd punches / forgotten IN or OUT): the flagger inspects the
checkins linked to a submitted attendance. When the IN/OUT sequence is
not a clean alternating chain starting with IN and ending with OUT,
the attendance is flagged (`punch_error`).

Resolution flow:
  1. Approved OT Log exists for the day -> auto-resolve the missing OUT.
     (Retried on every flag run: OT Logs are often approved 1-2 days later.)
  2. Otherwise -> flag the attendance and create an HR ToDo for
     regularization through the Monthly In-Out Log or Manual Punch.

Timing note: hrms links checkins to the attendance AFTER submitting it
(query-builder UPDATE, no doc events), so the on_submit hook cannot see the
punches. It therefore enqueues the check to run after the transaction commits.
"""

import frappe
from frappe import _
from frappe.utils import add_days, now_datetime

from gke_customization.gke_hrms.ot_resolver import (
    MIL_DOCTYPE,
    RES_REJECTED,
    _close_todos,
    ensure_monthly_in_out_log,
    try_resolve_with_approved_ot,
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

FLAG_RECENT_ATTENDANCES_JOB_ID = "gke_flag_recent_attendances"
FLAG_RECENT_ATTENDANCES_WATERMARK_KEY = "gke_flag_recent_attendances_last_run"
COMMIT_BATCH_SIZE = 100


def flag_attendance_punch_errors(doc, method=None):
    """Attendance on_submit hook.

    Auto-attendance links checkins AFTER submit, so re-check once the
    surrounding transaction has committed (checkins linked by then).
    flag_recent_attendances() remains the safety net.
    """
    if not is_session_pairing_enabled() or frappe.flags.in_punch_pairing_reconcile:
        return

    if doc.get("punch_error") or not doc.get("in_time"):
        return  # already flagged, or a leave/absent row with no punches

    frappe.enqueue(
        "gke_customization.gke_hrms.attendance_flags.flag_attendance_by_name",
        attendance=doc.name,
        queue="short",
        enqueue_after_commit=True,
        job_id=f"flag_att_{doc.name}",
        deduplicate=True,
    )


def flag_attendance_by_name(attendance):
    """Background job: detect the punch error, then refresh the MIL card."""
    doc = frappe.get_doc("Attendance", attendance)
    if doc.docstatus != 1:  # cancelled / draft since enqueue
        return
    if doc.get("punch_error"):  # already flagged
        return

    try:
        result = detect_and_flag_punch_error(
            doc
        )  # flagged path already refreshes the card
        if not result:
            _refresh_monthly_in_out_log_card(
                doc
            )  # clean day: card ledger was built before linking
    except Exception:
        _log_exc("punch flag failed: {0}".format(attendance))
    frappe.db.commit()


def detect_and_flag_punch_error(
    doc, reviewer_map=None, default_reviewer=None
) -> str | None:
    """Detect a broken punch chain and resolve it using approved OT.

    If approved OT cannot resolve the missing OUT, the attendance is
    flagged for HR regularization.
    """
    checkins = frappe.get_all(
        "Employee Checkin",
        filters={"attendance": doc.name},
        pluck="log_type",
        order_by="time asc",
    )
    if not checkins:
        return None

    error = _detect_punch_error(checkins)
    if not error:
        return None

    # Approved OT is the only automatic resolution.
    if error == MISSING_OUT:
        try:
            result = try_resolve_with_approved_ot(doc, error_hint=error)
            if result.get("status") == "resolved":
                return "resolved-via-approved-ot"
        except Exception:
            _log_exc("OT resolution failed")

    # No approved OT or OT resolution failed.
    # Send the attendance to HR for regularization.
    doc.db_set("punch_error", error)
    _create_todo(doc, error, reviewer_map, default_reviewer)

    ensure_monthly_in_out_log(doc.employee, doc.attendance_date)

    # The card usually exists already (created on attendance submit, before the
    # punches were linked). Repopulate it now that the error is on the attendance.
    _refresh_monthly_in_out_log_card(doc)

    return error


def enqueue_flag_recent_attendances():
    """Cron entry: run the recent attendance flagging on the long queue."""
    job = frappe.enqueue(
        "gke_customization.gke_hrms.attendance_flags.flag_recent_attendances",
        queue="long",
        job_id=FLAG_RECENT_ATTENDANCES_JOB_ID,
        deduplicate=True,
    )
    if not job:
        frappe.logger("flag_recent_attendances").info(
            "Previous flag_recent_attendances run is still active. Skipping this run."
        )


def flag_recent_attendances(days: int = 3):
    """Flag recent attendances whose linked punch sequence is broken.

    This is the authoritative pass because auto-attendance links checkins
    to Attendance after submission. The Monthly In-Out Log is refreshed only
    for attendances that are flagged, newly broken, or modified since the last
    fully successful run.
    """
    if not is_session_pairing_enabled():
        return

    run_started_at = now_datetime()
    last_run = frappe.db.get_global(FLAG_RECENT_ATTENDANCES_WATERMARK_KEY)
    from_date = add_days(run_started_at.date(), -days)

    attendances = frappe.get_all(
        "Attendance",
        filters={
            "attendance_date": [">=", from_date],
            "docstatus": 1,
        },
        fields=["name", "punch_error", "modified"],
    )
    names = [row.name for row in attendances]
    log_types_by_attendance = get_log_types_by_attendance(names)

    broken_names = set()
    names_to_refresh = []
    for row in attendances:
        is_broken = bool(_detect_punch_error(log_types_by_attendance.get(row.name, [])))
        if is_broken:
            broken_names.add(row.name)
        if (
            row.punch_error
            or is_broken
            or not last_run
            or str(row.modified) >= last_run
        ):
            names_to_refresh.append(row.name)

    failed = 0
    flagged = 0

    from gke_customization.gke_hrms.doctype.monthly_in_out_log.monthly_in_out_log import (
        refresh_monthly_in_out_logs,
    )

    try:
        refresh_monthly_in_out_logs(names_to_refresh)
    except Exception:
        failed += 1
        _log_exc("Monthly In-Out Log refresh failed for recent attendances")

    flagged_names = {row.name for row in attendances if row.punch_error}
    names_to_process = [
        name for name in names if name in flagged_names or name in broken_names
    ]
    docs_by_name = {
        row.name: row
        for row in frappe.get_all(
            "Attendance",
            filters={"name": ["in", names_to_process]},
            fields=["name", "employee"],
        )
    }
    rejected_keys = _get_rejected_resolution_keys(names_to_process)
    reviewer_map, default_reviewer = get_attendance_reviewers(
        {row.employee for row in docs_by_name.values()}
    )

    for index, name in enumerate(names_to_process, start=1):
        save_point = "flag_recent_attendance"
        frappe.db.savepoint(save_point)
        try:
            doc = frappe.get_doc("Attendance", name)

            if doc.get("punch_error"):
                # Already flagged: OT may have been approved since. Retry.
                _retry_ot_resolution(doc, rejected_keys)
            else:
                result = detect_and_flag_punch_error(
                    doc, reviewer_map, default_reviewer
                )
                if result and result != "resolved-via-approved-ot":
                    flagged += 1
        except Exception:
            failed += 1
            frappe.db.rollback(save_point=save_point)
            _log_exc("punch flag failed: {0}".format(name))

        if index % COMMIT_BATCH_SIZE == 0:
            frappe.db.commit()

    if not failed:
        frappe.db.set_global(FLAG_RECENT_ATTENDANCES_WATERMARK_KEY, str(run_started_at))
    frappe.db.commit()

    return {
        "checked": len(names),
        "flagged": flagged,
        "failed": failed,
    }


def _get_rejected_resolution_keys(attendance_names):
    """Return {(employee, attendance_date)} whose Monthly In-Out Log was
    rejected by HR, in one query."""
    if not attendance_names:
        return set()

    attendances = frappe.get_all(
        "Attendance",
        filters={"name": ["in", attendance_names]},
        fields=["employee", "attendance_date"],
    )
    rejected_logs = frappe.get_all(
        MIL_DOCTYPE,
        filters={
            "employee": ["in", list({row.employee for row in attendances})],
            "attendance_date": [
                "in",
                list({row.attendance_date for row in attendances}),
            ],
            "docstatus": ["<", 2],
            "resolution_status": RES_REJECTED,
        },
        fields=["employee", "attendance_date"],
    )
    return {(row.employee, row.attendance_date) for row in rejected_logs}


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


def _retry_ot_resolution(doc, rejected_keys):
    """OT Logs are often approved 1-2 days after the day itself: give an
    already-flagged Missing OUT another chance to auto-resolve.

    An explicit HR rejection is never overridden.
    """
    if doc.get("punch_error") != MISSING_OUT:
        return

    if (doc.employee, doc.attendance_date) in rejected_keys:
        return

    # on success: OUT checkin created, ToDo closed, card updated
    try_resolve_with_approved_ot(doc)


def _refresh_monthly_in_out_log_card(attendance_doc):
    """Refresh the employee-date Monthly In-Out Log card if it exists."""
    try:
        mil_name = frappe.db.exists(
            "Monthly In-Out Log",
            {
                "employee": attendance_doc.employee,
                "attendance_date": attendance_doc.attendance_date,
                "docstatus": ["<", 2],
            },
        )

        if mil_name:
            frappe.get_doc(
                "Monthly In-Out Log",
                mil_name,
            ).populate_from_attendance()

    except Exception:
        _log_exc(
            f"MIL refresh failed for "
            f"{attendance_doc.employee}/{attendance_doc.attendance_date}"
        )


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


def _create_todo(doc, error, reviewer_map=None, default_reviewer=None):
    """Create one open HR ToDo for the attendance error."""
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
