import frappe
from frappe.utils import getdate


def create_monthly_in_out_log(doc, method=None):
    if doc.employee and doc.attendance_date:
        attendance_date = getdate(doc.attendance_date)
        try:
            # Prevent duplicate Monthly In-Out Log
            if not frappe.db.exists(
                "Monthly In-Out Log",
                {
                    "attendance": doc.name,
                    "attendance_date": attendance_date,
                    "docstatus": ["in", [0, 1]],
                },
            ):
                monthly_log = frappe.new_doc("Monthly In-Out Log")
                monthly_log.employee = doc.employee
                monthly_log.attendance_date = attendance_date
                monthly_log.attendance = doc.name
                monthly_log.company = doc.company
                monthly_log.status = doc.status
                monthly_log.insert()
                monthly_log.submit()
        except Exception as e:
            frappe.log_error(
                message=f"Error creating Monthly In-Out Log:  {str(e)}",
                title=f"Monthly In-Out Log Creation Error {doc.name}",
            )


def cancel_monthly_in_out_log(doc, method=None):
    if doc.employee and doc.attendance_date:
        attendance_date = getdate(doc.attendance_date)
        try:
            monthly_log_name = frappe.db.get_value(
                "Monthly In-Out Log",
                {
                    "attendance": doc.name,
                    "attendance_date": attendance_date,
                    "docstatus": 1,
                },
                "name",
            )
            if monthly_log_name:
                frappe.db.set_value(
                    "Monthly In-Out Log", monthly_log_name, "docstatus", 2
                )
        except Exception as e:
            frappe.log_error(
                message=f"Error cancelling Monthly In-Out Log: \n\n{e}",
                title=f"Monthly In-Out Log Cancellation Error {doc.name}",
            )
