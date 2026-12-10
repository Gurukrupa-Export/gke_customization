import frappe


def clear_shift_for_leave_attendance(doc, method=None):
    if doc.status == "On Leave" and doc.leave_application:
        # Only proceed if BOTH in_time and out_time are empty
        if not doc.in_time and not doc.out_time:
            if doc.shift:
                frappe.db.set_value(
                    "Attendance", doc.name, "shift", "", update_modified=False
                )
                doc.reload()


def create_monthly_in_out_log(doc, method=None):
    if doc.employee and doc.attendance_date:
        attendance_date = frappe.utils.getdate(doc.attendance_date)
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
                monthly_log.save()
                monthly_log.submit()
        except Exception as e:
            frappe.log_error(
                message=f"Error creating Monthly In-Out Log:  {str(e)}",
                title=f"Monthly In-Out Log Creation Error {doc.name}",
            )


def cancel_monthly_in_out_log(doc, method=None):
    if doc.employee and doc.attendance_date:
        attendance_date = frappe.utils.getdate(doc.attendance_date)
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


def create_checkins_from_attendance_tool(doc, method=None):
    if doc.attendance_date and doc.shift and doc.custom_is_employee_attendance_tool:
        frappe.msgprint("Create Checkins From Attendance Tool")
        shift_doc = frappe.db.get_value(
            "Shift Type", doc.shift, ["start_time", "end_time"], as_dict=True
        )
        in_time = frappe.utils.get_time(shift_doc.start_time)
        out_time = frappe.utils.get_time(shift_doc.end_time)
        is_night_shift = in_time > out_time
        attendance_date = doc.attendance_date
        in_datetime = frappe.utils.get_datetime(f"{attendance_date} {in_time}")
        out_datetime = frappe.utils.get_datetime(f"{attendance_date} {out_time}")
        # handle night shift (out time next day)
        if is_night_shift:
            out_datetime = frappe.utils.add_days(out_datetime, 1)

        # function to create checkin
        def create_checkin(employee, log_type, shift, time, attendance_name):
            emp_checkin = frappe.new_doc("Employee Checkin")
            emp_checkin.employee = employee
            emp_checkin.log_type = log_type
            emp_checkin.time = time
            emp_checkin.shift = shift
            emp_checkin.fetch_shift()
            emp_checkin.attendance = attendance_name
            emp_checkin.skip_auto_attendance = 0
            emp_checkin.insert(ignore_permissions=True)

        create_checkin(doc.employee, "IN", doc.shift, in_datetime, doc.name)
        create_checkin(doc.employee, "OUT", doc.shift, out_datetime, doc.name)
