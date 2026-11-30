"""Auto-create OT Logs for attendance days that qualify for OT.

OT is computed through the OT Allowance Entry rules (`get_ot_details`) so the
30 minute minimum, Personal Out Log deduction and weekly-off checkins stay in
one place. Logs created here are flagged `is_system_generated` and are kept in
sync on every run; OT Logs created by HR are never touched.
"""

from datetime import timedelta

import frappe
from frappe.utils import add_days, get_timedelta, getdate, today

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


def queue_ot_log_sync(doc, method=None):
    """Attendance on_submit: build the OT Log after the attendance is committed."""
    if not doc.out_time:
        return
    if not frappe.db.get_value(
        "Employee", doc.employee, "product_incentive_applicable"
    ):
        return

    frappe.enqueue(
        "gke_customization.gke_hrms.ot_log_auto.sync_ot_logs",
        company=doc.company,
        attendance_date=doc.attendance_date,
        employee=doc.employee,
        queue="short",
        enqueue_after_commit=True,
        job_id=f"otlog::{doc.employee}::{doc.attendance_date}",
        deduplicate=True,
    )


def cancel_auto_ot_logs(doc, method=None):
    """Attendance on_cancel: cancel system OT Logs so a re-marked attendance
    gets a fresh log from its own on_submit."""
    ot_logs = frappe.get_all(
        "OT Log",
        filters={
            "employee": doc.employee,
            "attendance_date": doc.attendance_date,
            "is_system_generated": 1,
            "is_cancelled": 0,
        },
        pluck="name",
    )
    for ot_log in ot_logs:
        cancel_ot_log(ot_log)


def rebuild_previous_day_ot_logs():
    """Daily job: pick up Personal Out Log deductions and weekly-off checkins."""
    attendance_date = getdate(add_days(today(), -1))
    companies = set(
        frappe.get_all(
            "Attendance",
            filters={"attendance_date": attendance_date, "docstatus": 1},
            pluck="company",
            distinct=True,
        )
    )
    checkin_employees = frappe.get_all(
        "Employee Checkin",
        filters={"time": ["between", [attendance_date, attendance_date]]},
        pluck="employee",
        distinct=True,
    )
    if checkin_employees:
        companies.update(
            frappe.get_all(
                "Employee",
                filters={
                    "name": ["in", checkin_employees],
                    "product_incentive_applicable": 1,
                },
                pluck="company",
                distinct=True,
            )
        )

    for company in companies:
        if not company:
            continue
        try:
            sync_ot_logs(company, attendance_date)
            frappe.db.commit()
        except Exception:
            frappe.db.rollback()
            frappe.log_error(title="OT Log auto sync failed for {0}".format(company))
