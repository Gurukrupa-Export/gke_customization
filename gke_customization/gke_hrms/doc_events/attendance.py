import frappe
from frappe.utils import getdate

MONTHLY_IN_OUT_LOG_SAVEPOINT = "monthly_in_out_log"


def create_monthly_in_out_log(doc, method=None):
    if not (doc.employee and doc.attendance_date):
        return

    attendance_date = getdate(doc.attendance_date)
    if frappe.db.exists(
        "Monthly In-Out Log",
        {
            "attendance": doc.name,
            "attendance_date": attendance_date,
            "docstatus": ["in", [0, 1]],
        },
    ):
        return

    # A failed insert or submit must not leave partial writes in the Attendance transaction
    frappe.db.savepoint(MONTHLY_IN_OUT_LOG_SAVEPOINT)
    try:
        monthly_log = frappe.new_doc("Monthly In-Out Log")
        monthly_log.employee = doc.employee
        monthly_log.attendance_date = attendance_date
        monthly_log.attendance = doc.name
        monthly_log.company = doc.company
        monthly_log.status = doc.status
        monthly_log.insert()
        monthly_log.submit()
    except Exception:
        frappe.db.rollback(save_point=MONTHLY_IN_OUT_LOG_SAVEPOINT)
        frappe.log_error(
            title="Monthly In-Out Log Creation Error",
            message="Attendance: {0}\n\n{1}".format(doc.name, frappe.get_traceback()),
        )


def cancel_monthly_in_out_log(doc, method=None):
    if not (doc.employee and doc.attendance_date):
        return

    try:
        monthly_log_name = frappe.db.get_value(
            "Monthly In-Out Log",
            {
                "attendance": doc.name,
                "attendance_date": getdate(doc.attendance_date),
                "docstatus": 1,
            },
            "name",
        )
        if monthly_log_name:
            frappe.db.set_value("Monthly In-Out Log", monthly_log_name, "docstatus", 2)
    except Exception:
        frappe.log_error(
            title="Monthly In-Out Log Cancellation Error",
            message="Attendance: {0}\n\n{1}".format(doc.name, frappe.get_traceback()),
        )
