import frappe
from frappe import _
from frappe.utils import add_days, date_diff, getdate


def update_leave_on_early_return(doc, method=None):
    """Shorten or cancel the approved Leave Application when the employee checks in during the leave."""
    if not doc.employee or not doc.time:
        return

    checkin_date = getdate(doc.time)
    leave = get_approved_leave_for_date(doc.employee, checkin_date)
    if not leave:
        return

    if checkin_date == leave.from_date:
        cancel_leave_on_same_day_return(doc.employee, leave, checkin_date)
    else:
        shorten_leave_on_early_return(doc.employee, leave, checkin_date)


def get_approved_leave_for_date(employee, date):
    leaves = frappe.get_all(
        "Leave Application",
        filters={
            "employee": employee,
            "from_date": ["<=", date],
            "to_date": [">=", date],
            "docstatus": 1,
            "status": "Approved",
        },
        fields=["name", "from_date", "to_date"],
        limit=1,
    )
    return leaves[0] if leaves else None


def cancel_submitted_attendance(employee, from_date, to_date):
    attendance_names = frappe.get_all(
        "Attendance",
        filters={
            "employee": employee,
            "attendance_date": ["between", [from_date, to_date]],
            "docstatus": 1,
        },
        pluck="name",
    )
    for attendance_name in attendance_names:
        frappe.get_doc("Attendance", attendance_name).cancel()


def cancel_leave_on_same_day_return(employee, leave, checkin_date):
    cancel_submitted_attendance(employee, checkin_date, leave.to_date)

    leave_doc = frappe.get_doc("Leave Application", leave.name)
    leave_doc.cancel()
    frappe.db.set_value(
        "Leave Application", leave.name, {"workflow_state": "Cancelled"}
    )

    leave_doc.add_comment(
        "Comment",
        _("Employee returned on same date {0}. Leave cancelled.").format(checkin_date),
    )
    frappe.msgprint(_("Leave Application {0} Updated").format(leave.name))


def get_public_holiday_dates(holiday_list, up_to_date):
    if not holiday_list:
        return set()

    holiday_dates = frappe.get_all(
        "Holiday",
        filters={
            "parent": holiday_list,
            "weekly_off": 0,
            "holiday_date": ["<=", up_to_date],
        },
        pluck="holiday_date",
    )
    return {getdate(holiday_date) for holiday_date in holiday_dates}


def shorten_leave_on_early_return(employee, leave, checkin_date):
    original_to_date = leave.to_date
    new_to_date = add_days(checkin_date, -1)
    total_days = date_diff(new_to_date, leave.from_date) + 1

    holiday_list = frappe.db.get_value("Employee", employee, "holiday_list")
    public_holiday_dates = get_public_holiday_dates(holiday_list, new_to_date)
    while getdate(new_to_date) in public_holiday_dates:
        new_to_date = add_days(new_to_date, -1)
        total_days -= 1

    has_weekly_off = frappe.db.exists(
        "Holiday",
        {
            "parent": holiday_list,
            "weekly_off": 1,
            "holiday_date": ["between", [leave.from_date, new_to_date]],
        },
    )
    if has_weekly_off:
        total_days -= 1

    cancel_submitted_attendance(employee, checkin_date, original_to_date)

    frappe.db.set_value(
        "Leave Application",
        leave.name,
        {"to_date": new_to_date, "total_leave_days": total_days},
    )

    ledger_name = frappe.db.get_value(
        "Leave Ledger Entry", {"transaction_name": leave.name}, "name"
    )
    leaves_total = date_diff(leave.from_date, new_to_date) - 1
    if has_weekly_off:
        leaves_total = leaves_total + 1
    frappe.db.set_value(
        "Leave Ledger Entry",
        ledger_name,
        {"to_date": new_to_date, "leaves": leaves_total},
    )

    leave_doc = frappe.get_doc("Leave Application", leave.name)
    leave_doc.add_comment(
        "Comment",
        _("Employee returned early on {0}. to_date updated from {1} to {2}.").format(
            checkin_date, original_to_date, new_to_date
        ),
    )
    frappe.msgprint(
        _("Leave Application {0} updated: to_date={1}, total_leave_days={2}").format(
            leave.name, new_to_date, total_days
        )
    )
