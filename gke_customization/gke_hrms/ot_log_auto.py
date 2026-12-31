"""Auto-create OT Logs for attendance days that qualify for OT.

OT is computed through the OT Allowance Entry rules (`get_ot_details`) so the
30 minute minimum, Personal Out Log deduction and weekly-off checkins stay in
one place. Logs created here are flagged `is_system_generated` and are kept in
sync whenever the day is synced again. OT Logs created by HR are not changed by
the sync, but they are cancelled along with the system ones when the Attendance
is cancelled. OT Logs created from an OT Request are kept and linked to the new
Attendance of the day, since their hours are already approved.
"""

from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import get_datetime, get_timedelta, getdate

MIN_OT = timedelta(minutes=30)
MAX_OT_SECONDS = 86399
OT_LOG_FIELDS = (
    "employee",
    "employee_name",
    "attendance_date",
    "first_in",
    "last_out",
    "attendance",
    "company",
    "department",
    "branch",
    "designation",
    "weekly_off",
)


def sync_ot_logs(company, attendance_date, employee=None):
    """Create, refresh or cancel system OT Logs for the day.

    Returns {employee: {"ot_log", "ot_hours", "is_new"}} for logs that were
    created or updated.
    """
    attendance_date = getdate(attendance_date)
    ot_rows = get_eligible_ot_rows(company, attendance_date, employee)

    log_filters = {"attendance_date": attendance_date, "is_cancelled": 0}
    if employee:
        log_filters["employee"] = employee
    else:
        log_filters["company"] = company
    active_logs = frappe.get_all(
        "OT Log",
        filters=log_filters,
        fields=["name", "employee", "attn_ot_hrs", "is_system_generated"],
    )
    logs_by_employee = {log.employee: log for log in active_logs}

    result = {}
    for emp, row in ot_rows.items():
        existing_log = logs_by_employee.get(emp)
        if not existing_log:
            ot_log = create_system_ot_log(row)
            result[emp] = {
                "ot_log": ot_log,
                "ot_hours": row.get("attn_ot_hrs"),
                "is_new": True,
            }
        elif existing_log.is_system_generated and get_timedelta(
            existing_log.attn_ot_hrs
        ) != row.get("attn_ot_hrs"):
            update_system_ot_log(existing_log.name, row)
            result[emp] = {
                "ot_log": existing_log.name,
                "ot_hours": row.get("attn_ot_hrs"),
                "is_new": False,
            }

    for log in active_logs:
        if log.is_system_generated and log.employee not in ot_rows:
            cancel_ot_log(log.name)

    return result


def get_eligible_ot_rows(company, attendance_date, employee=None):
    """First OT row per employee whose OT is between 30 minutes and 23:59:59."""
    entry = frappe.new_doc("OT Allowance Entry")
    entry.company = company
    entry.from_date = attendance_date
    entry.to_date = attendance_date
    entry.employee = employee

    frappe.flags.in_ot_auto_sync = True
    try:
        entry.get_ot_details()
    finally:
        frappe.flags.in_ot_auto_sync = False

    rows = {}
    for row in entry.ot_details or []:
        attn_ot_hrs = get_timedelta(row.get("attn_ot_hrs"))
        if (
            not attn_ot_hrs
            or attn_ot_hrs < MIN_OT
            or attn_ot_hrs.total_seconds() > MAX_OT_SECONDS
        ):
            continue
        if row.get("employee") in rows:
            continue
        row_data = {field: row.get(field) for field in OT_LOG_FIELDS}
        row_data["attn_ot_hrs"] = attn_ot_hrs
        rows[row.get("employee")] = row_data

    if not rows:
        return {}

    # weekly-off rows are not filtered on product_incentive_applicable upstream
    applicable_employees = set(
        frappe.get_all(
            "Employee",
            filters={"name": ["in", list(rows)], "product_incentive_applicable": 1},
            pluck="name",
        )
    )
    return {emp: row for emp, row in rows.items() if emp in applicable_employees}


def create_system_ot_log(row):
    doc = frappe.new_doc("OT Log")
    doc.update(row)
    doc.allow = 1
    doc.allowed_ot = row.get("attn_ot_hrs")
    doc.is_system_generated = 1
    if not doc.employee_name:
        doc.employee_name = frappe.db.get_value(
            "Employee", row.get("employee"), "employee_name"
        )
    doc.insert(ignore_permissions=True)
    return doc.name


def update_system_ot_log(ot_log, row):
    doc = frappe.get_doc("OT Log", ot_log)
    doc.attn_ot_hrs = row.get("attn_ot_hrs")
    doc.allowed_ot = row.get("attn_ot_hrs")
    doc.first_in = row.get("first_in")
    doc.last_out = row.get("last_out")
    doc.save(ignore_permissions=True)
    doc.update_monthly_in_out_log()


def cancel_ot_log(ot_log):
    doc = frappe.get_doc("OT Log", ot_log)
    doc.is_cancelled = 1
    doc.save(ignore_permissions=True)
    doc.update_monthly_in_out_log()


def sync_ot_logs_safely(company, attendance_date, employee):
    """Run sync_ot_logs without failing the caller. A failure is rolled back to
    a savepoint and logged, so attendance and punch fixes still go through."""
    frappe.db.savepoint("auto_ot_log")
    try:
        return sync_ot_logs(company, attendance_date, employee)
    except Exception:
        frappe.db.rollback(save_point="auto_ot_log")
        frappe.log_error(
            title=_("Auto OT Log failed for {0} on {1}").format(
                employee, attendance_date
            )
        )
        return {}


def create_ot_log_on_submit(doc, method=None):
    """Attendance on_submit: link the OT Request logs of the day to this
    attendance, then create the OT Log in the same transaction."""
    link_ot_request_logs_safely(doc)

    if not doc.out_time:
        return
    if not frappe.db.get_value(
        "Employee", doc.employee, "product_incentive_applicable"
    ):
        return

    sync_ot_logs_safely(doc.company, doc.attendance_date, doc.employee)


def cancel_auto_ot_logs(doc, method=None):
    """Attendance on_cancel: cancel the active OT Logs of the day, system
    generated or manual, so a re-marked attendance gets a fresh log from its
    own on_submit. OT Request logs are kept and only unlinked."""
    ot_request_logs = []
    for ot_log in get_active_ot_logs(doc.employee, doc.attendance_date):
        if ot_log.ot_request:
            ot_request_logs.append(ot_log.name)
        else:
            cancel_ot_log(ot_log.name)

    # a submitted OT Request row that still links the attendance blocks its cancel
    update_ot_request_logs(ot_request_logs, {"attendance": None})


def link_ot_request_logs_safely(attendance):
    """Link the kept OT Request logs of the day to the attendance. The approved
    hours are not changed. A failure is logged and does not block the submit."""
    frappe.db.savepoint("link_ot_request_log")
    try:
        ot_request_logs = [
            ot_log.name
            for ot_log in get_active_ot_logs(
                attendance.employee, attendance.attendance_date
            )
            if ot_log.ot_request
        ]
        update_ot_request_logs(
            ot_request_logs,
            {
                "attendance": attendance.name,
                "first_in": get_time_of_day(attendance.in_time),
                "last_out": get_time_of_day(attendance.out_time),
            },
        )
    except Exception:
        frappe.db.rollback(save_point="link_ot_request_log")
        frappe.log_error(
            title=_("OT Request log link failed for {0} on {1}").format(
                attendance.employee, attendance.attendance_date
            )
        )


def get_active_ot_logs(employee, attendance_date):
    return frappe.get_all(
        "OT Log",
        filters={
            "employee": employee,
            "attendance_date": attendance_date,
            "is_cancelled": 0,
        },
        fields=["name", "ot_request"],
    )


def update_ot_request_logs(ot_logs, values):
    """Set the values on the OT Logs and on the OT Request rows they came from,
    since a later save of the OT Request copies its rows back to the logs."""
    if not ot_logs:
        return

    frappe.db.set_value("OT Log", {"name": ["in", ot_logs]}, values)
    frappe.db.set_value(
        "OT Details",
        {"ot_log": ["in", ot_logs], "parenttype": "OT Request"},
        values,
    )


def get_time_of_day(datetime_value):
    if not datetime_value:
        return None
    return get_datetime(datetime_value).strftime("%H:%M:%S")


def _get_day_attendance(employee, attendance_date):
    return frappe.db.get_value(
        "Attendance",
        {
            "employee": employee,
            "attendance_date": getdate(attendance_date),
            "docstatus": 1,
        },
        ["name", "company", "shift", "in_time", "out_time"],
        as_dict=True,
    )


def _get_ineligible_reason(attendance, out_time=None):
    """Why no OT row came back for the day, checked in the order HR would fix it."""
    from gke_customization.gke_hrms.ot_resolver import _shift_end_datetime

    if not frappe.db.get_value(
        "Employee", attendance.employee, "product_incentive_applicable"
    ):
        return "not_applicable"

    out_time = get_datetime(out_time or attendance.out_time)
    if attendance.shift and attendance.in_time and out_time:
        shift_end = _shift_end_datetime(
            get_datetime(attendance.in_time), attendance.shift
        )
        if out_time <= shift_end:
            return "before_shift_end"
    return "below_minimum"


@frappe.whitelist()
def preview_ot_for_out_time(employee, attendance_date, out_time):
    """OT the day would get if check-out were set to `out_time`.

    The out time is written inside a savepoint and always rolled back, so the
    preview runs the same rules as `sync_ot_logs` without saving anything.
    """
    from gke_customization.gke_hrms.ot_resolver import _hhmm, get_active_ot_logs

    attendance = _get_day_attendance(employee, attendance_date)
    if not attendance:
        return {"eligible": False, "reason": "no_attendance"}
    attendance.employee = employee
    frappe.has_permission("Attendance", "read", doc=attendance.name, throw=True)

    manual_ot_logs = get_active_ot_logs(employee, attendance_date)
    if manual_ot_logs:
        return {
            "eligible": False,
            "reason": "manual_ot_log",
            "ot_log": manual_ot_logs[0],
        }

    out_time = get_datetime(out_time)
    frappe.db.savepoint("ot_preview")
    try:
        frappe.db.set_value(
            "Attendance",
            attendance.name,
            "out_time",
            out_time,
            update_modified=False,
        )
        # OT is counted from linked checkin pairs, so add the OUT punch that
        # Set Check-out would create. Raw insert: no hooks, rolled back below.
        frappe.get_doc(
            {
                "doctype": "Employee Checkin",
                "employee": employee,
                "time": out_time,
                "log_type": "OUT",
                "attendance": attendance.name,
            }
        ).db_insert()
        row = get_eligible_ot_rows(attendance.company, attendance_date, employee).get(
            employee
        )
    finally:
        frappe.db.rollback(save_point="ot_preview")

    if row:
        return {"eligible": True, "ot_hours": _hhmm(row["attn_ot_hrs"])}
    return {"eligible": False, "reason": _get_ineligible_reason(attendance, out_time)}


@frappe.whitelist()
def create_ot_log_for_day(employee, attendance_date):
    """Create the system OT Log for a day that already has a check-out."""
    from gke_customization.gke_hrms.ot_resolver import _hhmm

    frappe.has_permission("OT Log", "create", throw=True)

    attendance = _get_day_attendance(employee, attendance_date)
    if not attendance:
        frappe.throw(
            _("No submitted Attendance found for {0} on {1}.").format(
                employee, frappe.format(getdate(attendance_date), "Date")
            )
        )
    if not attendance.out_time:
        frappe.throw(_("Attendance {0} has no check-out time.").format(attendance.name))
    attendance.employee = employee

    existing_ot_log = frappe.db.get_value(
        "OT Log",
        {
            "employee": employee,
            "attendance_date": getdate(attendance_date),
            "is_cancelled": 0,
        },
        ["name", "attn_ot_hrs"],
        as_dict=True,
    )
    if existing_ot_log:
        return {
            "eligible": True,
            "exists": True,
            "is_new": False,
            "ot_log": existing_ot_log.name,
            "ot_hours": _hhmm(
                get_timedelta(existing_ot_log.attn_ot_hrs) or timedelta()
            ),
        }

    result = sync_ot_logs(attendance.company, attendance_date, employee).get(employee)
    if not result:
        return {"eligible": False, "reason": _get_ineligible_reason(attendance)}

    return {
        "eligible": True,
        "exists": False,
        "is_new": result["is_new"],
        "ot_log": result["ot_log"],
        "ot_hours": _hhmm(result["ot_hours"]),
    }
