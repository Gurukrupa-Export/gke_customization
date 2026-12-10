from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import add_days, getdate, nowdate

from gke_customization.gke_hrms.doctype.monthly_in_out_log.monthly_in_out_log import (
    refresh_monthly_in_out_logs,
)


def validate(doc, method):
    """Validation logic to check the sandwich rule and past leave restriction."""
    _validate_sandwich_rule(doc)


def check_past_month_restriction(doc):
    """Ensure leave is applied only for the current or future months."""
    current_date = getdate(nowdate())  # Get today's date
    current_year = current_date.year
    current_month = current_date.month

    leave_start_date = getdate(doc.from_date)
    leave_year = leave_start_date.year
    leave_month = leave_start_date.month

    # Check if the leave start date is in a past month
    if (leave_year < current_year) or (
        leave_year == current_year and leave_month < current_month
    ):
        frappe.throw(
            _(
                "You cannot apply for leave in past months. Please select a date in the current or future months."
            )
        )


def check_sandwich_rule(doc):
    if doc.employee and doc.from_date and doc.to_date:
        holiday_list = frappe.db.get_value("Employee", doc.employee, "holiday_list")
        if holiday_list:
            holiday_list_doc = frappe.get_doc("Holiday List", holiday_list)
            holidays = holiday_list_doc.get("holidays") or []

            from_date = getdate(doc.from_date)
            to_date = getdate(doc.to_date)

            # Separate holiday dates and weekly off dates
            holiday_dates = {
                getdate(holiday.holiday_date)
                for holiday in holidays
                if not holiday.weekly_off
            }
            weekly_off_dates = {
                getdate(holiday.holiday_date)
                for holiday in holidays
                if holiday.weekly_off
            }

            leave_dates = {
                from_date + timedelta(days=i)
                for i in range((to_date - from_date).days + 1)
            }

            # Identify sandwiched holidays (holidays having leave before & after)
            sandwiched_holidays = {
                date
                for date in holiday_dates
                if (
                    date - timedelta(days=1) in leave_dates
                    and date + timedelta(days=1) in leave_dates
                )
            }

            # Calculate total leave days (excluding only weekly offs, including sandwiched holidays)
            doc.total_leave_days = len(
                [
                    date
                    for date in leave_dates
                    if date not in weekly_off_dates
                    and (date not in holiday_dates or date in sandwiched_holidays)
                ]
            )

            # If any holiday is sandwiched, set leave type to LWP
            if sandwiched_holidays:
                frappe.msgprint(
                    _(
                        "A holiday is sandwiched between your leave period. Leave type has been automatically set to Leave Without Pay (LWP)."
                    ),
                    alert=True,
                )
                doc.leave_type = "Leave Without Pay"


def on_submit(doc, method):
    """Create attendance records for the leave period."""
    _on_submit(doc, method)
    leave_application_update_monthly_inout_log(doc)


def create_attendance_records(doc):
    if doc.employee and doc.from_date and doc.to_date:
        holiday_list = frappe.db.get_value("Employee", doc.employee, "holiday_list")

        if holiday_list:
            holiday_list_doc = frappe.get_doc("Holiday List", holiday_list)
            holidays = holiday_list_doc.get("holidays") or []

            from_date = getdate(doc.from_date)
            to_date = getdate(doc.to_date)

            holiday_dates = [getdate(holiday.holiday_date) for holiday in holidays]
            weekly_off_dates = [getdate(holiday.holiday_date) for holiday in holidays]

            # Adjust `to_date` to exclude holidays/weekly offs
            while to_date in holiday_dates or to_date in weekly_off_dates:
                to_date = add_days(to_date, -1)

            # Start from `from_date` and loop through all dates until `to_date`
            current_date = from_date
            while current_date <= to_date:
                # Skip holidays unless they fall between from_date and to_date (excluding boundaries)
                if current_date in holiday_dates and (
                    current_date == from_date or current_date == to_date
                ):
                    current_date = add_days(current_date, 1)
                    continue

                # Set status as 'On Leave' for all applicable dates
                status = "On Leave"

                # Check if an attendance record already exists for the current date
                attendance = frappe.db.get_value(
                    "Attendance",
                    {"employee": doc.employee, "attendance_date": current_date},
                    ["name", "docstatus"],
                    as_dict=True,
                )

                if attendance:
                    # If attendance exists but is canceled, recreate it
                    if attendance["docstatus"] == 2:  # Docstatus 2 means "Canceled"
                        frappe.delete_doc("Attendance", attendance["name"], force=1)
                    else:
                        # If attendance exists and is not canceled, skip
                        current_date = add_days(current_date, 1)
                        continue

                # Create a new attendance record
                new_attendance = frappe.get_doc(
                    {
                        "doctype": "Attendance",
                        "employee": doc.employee,
                        "attendance_date": current_date,
                        "status": status,
                        "leave_application": doc.name,
                    }
                )
                new_attendance.insert(ignore_permissions=True)
                new_attendance.submit()

                current_date = add_days(current_date, 1)


######################### Update Monthly in-out Log after Submit Attendance Req #################################
##### 19 Feb 2026 ####


def leave_application_update_monthly_inout_log(doc, method=None):
    """
    Recalculate Monthly In-Out Log when Leave Application is submitted
    """
    try:
        if not doc.employee or not doc.company:
            return

        # Get attendance of Leave Application
        attendance_list = frappe.get_all(
            "Attendance",
            filters={
                "employee": doc.employee,
                "leave_application": doc.name,
                "docstatus": 1,
            },
            fields=["name"],
        )

        if not attendance_list:
            return

        refresh_monthly_in_out_logs([att.name for att in attendance_list])
    except Exception as e:
        frappe.log_error(
            message=f"Error updating Monthly In-Out Log: {e}",
            title="Monthly In-Out Log Update Error - Leave Application",
        )


###########################################################################################################


################################### New Sandwidch Rule #############################################
#### Date : 20 Feb 2025


def _validate_sandwich_rule(doc, method=""):
    """
    Purpose:
        Detect sandwich holiday dates before submission
        and inform the user which holidays will be counted as Leave.

    Logic:
        - Applies sandwich detection only for eligible leave types.
        - Identifies holiday blocks within leave range.
        - If sandwich rule applies, displays affected holiday dates.
    """

    if not doc.employee or not doc.from_date or not doc.to_date:
        return

    sandwich_dates = get_sandwich_dates(doc)

    if sandwich_dates:
        formatted = ", ".join(d.strftime("%d-%m-%Y") for d in sorted(sandwich_dates))

        frappe.msgprint(
            _(
                "<b>Sandwich Rule Applied</b><br>Following holiday(s) will be counted as Leave:<br>{0}"
            ).format(formatted)
        )


def _on_submit(doc, method):
    """
    Purpose:
        Create Attendance records for:
            - Normal leave dates
            - Sandwich holiday dates (if applicable)

    Logic:
        - Fetch sandwich holiday dates
        - Determine final leave dates
        - Create Attendance entries accordingly

    Important:
        Attendance creation reflects final sandwich decision.
        Ensures payroll and leave ledger consistency.
    """

    if not doc.employee:
        return

    sandwich_dates = get_sandwich_dates(doc)

    public_holidays, weekly_offs = get_holiday_dates(doc.employee)

    from_date = getdate(doc.from_date)
    to_date = getdate(doc.to_date)

    final_leave_dates = []

    current = from_date

    while current <= to_date:
        if current in public_holidays:
            if current in sandwich_dates:
                final_leave_dates.append(current)
        elif current in weekly_offs:
            pass
        else:
            final_leave_dates.append(current)

        current = add_days(current, 1)

    try:
        _create_attendance_records(doc, final_leave_dates, sandwich_dates)
    except Exception as e:
        frappe.log_error(
            title="Leave Application attendance error", message=frappe.get_traceback()
        )
        frappe.throw(_("Error creating attendance records: {0}").format(e))


def get_sandwich_dates(doc):
    """
    Core Sandwich Rule Engine.

    Purpose:
        Identify holiday dates that must be converted into Leave
        based on sandwich rules.

    Applies If:
        Leave Type = Casual Leave

    Sandwich Rule:
        A holiday block becomes Leave if:

            (Left Boundary  = Casual Leave OR Absent)
            AND
            (Right Boundary = Casual Leave OR Absent)

    Handles:
        - Single holiday
        - Multiple continuous holidays
        - CL-H-CL
        - CL-H-A
        - A-H-CL
        - CL-H-H-CL
        - CL-H-H-A
        - Multi-day leave ranges

    Returns:
        Set of holiday dates to be treated as Leave.
    """

    if doc.leave_type != "Casual Leave":
        return set()

    employee = doc.employee

    public_holidays, weekly_offs = get_holiday_dates(employee)
    holiday_dates = sorted(public_holidays)

    from_date = getdate(doc.from_date)
    to_date = getdate(doc.to_date)

    holidays_in_range = [d for d in holiday_dates if from_date <= d <= to_date]

    if not holidays_in_range:
        return set()

    sandwich_dates = set()
    holiday_blocks = get_continuous_blocks(holidays_in_range)

    boundary_days = set()
    for block in holiday_blocks:
        boundary_days.add(add_days(block[0], -1))
        boundary_days.add(add_days(block[-1], 1))

    boundary_days = {d for d in boundary_days if not (from_date <= d <= to_date)}
    boundary_attendance = get_boundary_attendance(employee, boundary_days)

    for block in holiday_blocks:
        left_day = add_days(block[0], -1)
        right_day = add_days(block[-1], 1)

        left_status = get_day_status(employee, left_day, doc, boundary_attendance)
        right_status = get_day_status(employee, right_day, doc, boundary_attendance)

        if left_status in ["Casual Leave", "Absent"] and right_status in [
            "Casual Leave",
            "Absent",
        ]:
            sandwich_dates.update(block)

    return sandwich_dates


def get_continuous_blocks(dates):
    """
    Groups consecutive holiday dates into continuous blocks.

    Purpose:
        Ensure sandwich logic is applied to entire holiday ranges
        instead of evaluating holidays individually.

    Example 1:
        Input: [11 Jan, 12 Jan, 14 Jan]
        Output:[[11 Jan, 12 Jan], [14 Jan]]

    Example 2 (Single Holiday Only):
        Input: [15 Jan]
        Output: [[15 Jan]]

    Example 3 (Three Continuous Holidays):
        Input: [10 Jan, 11 Jan, 12 Jan]
        Output: [[10 Jan, 11 Jan, 12 Jan]]

    Example 4 (Two Separate Blocks):
        Input: [5 Jan, 6 Jan, 8 Jan, 9 Jan, 12 Jan]
        Output: [[5 Jan, 6 Jan], [8 Jan, 9 Jan], [12 Jan]]

    Returns:
        List of holiday blocks (each block is a list of dates).
    """

    if not dates:
        return []

    blocks = []
    current_block = [dates[0]]

    for i in range(1, len(dates)):
        if (dates[i] - dates[i - 1]).days == 1:
            current_block.append(dates[i])
        else:
            blocks.append(current_block)
            current_block = [dates[i]]

    blocks.append(current_block)
    return blocks


def get_boundary_attendance(employee, dates):
    """
    Fetch submitted attendance of an employee for the given dates in one query.

    Returns:
        dict of attendance_date -> {status, leave_type}
    """
    if not dates:
        return {}

    attendance_records = frappe.get_all(
        "Attendance",
        filters={
            "employee": employee,
            "attendance_date": ["in", list(dates)],
            "docstatus": 1,
        },
        fields=["attendance_date", "status", "leave_type"],
    )
    return {row.attendance_date: row for row in attendance_records}


def get_day_status(employee, date, current_doc, boundary_attendance):
    """
    Determine the status of a specific date for an employee.

    Checks:
        1. Attendance record (Absent, On Leave)
        2. Defaults to Present

    Returns:
        - Leave Type name (e.g., 'Casual Leave')
        - 'Absent'
        - 'Present'
    """
    # 1️⃣ Check current leave application (important for future leave)
    if current_doc:
        if current_doc.employee == employee and getdate(
            current_doc.from_date
        ) <= date <= getdate(current_doc.to_date):
            return current_doc.leave_type

    attendance = boundary_attendance.get(date)

    if attendance and attendance.status == "Absent":
        return "Absent"

    if attendance and attendance.status == "On Leave":
        return attendance.leave_type

    return "Present"


def get_holiday_dates(employee):
    """
    Retrieve holiday dates assigned to an employee.

    Returns:
        tuple:
            (public_holidays_set, weekly_off_set)
    """

    holiday_list = frappe.db.get_value("Employee", employee, "holiday_list")

    if not holiday_list:
        return set(), set()

    holidays = frappe.get_all(
        "Holiday",
        filters={"parent": holiday_list},
        fields=["holiday_date", "weekly_off"],
    )

    public_holidays = set()
    weekly_offs = set()

    for h in holidays:
        date = getdate(h.holiday_date)
        if h.weekly_off:
            weekly_offs.add(date)
        else:
            public_holidays.add(date)

    return public_holidays, weekly_offs


def _create_attendance_records(doc, dates, sandwich_dates):
    """
    Create Attendance records for given dates.

    Handles:
        - Prevents duplicate attendance
        - Recreates if previous record was cancelled
        - Links attendance to Leave Application
        - Submits attendance automatically
    """
    dates = [getdate(date) for date in dates]
    if not dates:
        return

    existing_attendance = {}
    for row in frappe.get_all(
        "Attendance",
        filters={
            "employee": doc.employee,
            "attendance_date": ["between", [min(dates), max(dates)]],
        },
        fields=["name", "docstatus", "attendance_date"],
    ):
        previous = existing_attendance.get(row.attendance_date)
        if not previous or previous.docstatus == 2:
            existing_attendance[row.attendance_date] = row

    for date in dates:
        attendance = existing_attendance.get(date)

        if attendance:
            if attendance.docstatus == 2:
                frappe.delete_doc("Attendance", attendance.name, force=1)
            else:
                continue

        if date in sandwich_dates:
            attendance_doc = frappe.new_doc("Attendance")
            attendance_doc.update(
                {
                    "employee": doc.employee,
                    "attendance_date": date,
                    "status": "On Leave",
                    "leave_type": "Leave Without Pay",
                }
            )
            attendance_doc.insert(ignore_permissions=True)
            attendance_doc.submit()
            attendance_doc.db_set(
                {"leave_type": "Leave Without Pay", "leave_application": ""}
            )

        else:
            attendance_doc = frappe.new_doc("Attendance")
            attendance_doc.update(
                {
                    "employee": doc.employee,
                    "attendance_date": date,
                    "status": "On Leave",
                    "leave_type": doc.leave_type,
                    "leave_application": doc.name,
                }
            )
            attendance_doc.insert(ignore_permissions=True)
            attendance_doc.submit()


####################################################################################################


def send_leave_application_mail(doc, method=None):
    assignees = []

    def get_manager_user(employee_id):
        manager_employee = frappe.db.get_value("Employee", employee_id, "reports_to")
        if not manager_employee:
            frappe.log_error(
                f"Employee {employee_id} has no reporting manager",
                "Leave Application Manager Notification",
            )
            return None

        manager_data = frappe.db.get_value(
            "Employee", manager_employee, ["user_id", "company_email"], as_dict=True
        )
        if not manager_data:
            frappe.log_error(
                f"Manager {manager_employee} has no user_id",
                "Leave Application Manager Notification",
            )
            return None

        user_id = manager_data.user_id
        email = manager_data.company_email
        if not user_id:
            frappe.log_error(
                f"Manager employee {manager_employee} has no user_id",
                "Leave Application Manager Notification",
            )
            return None

        return email or user_id

    if doc.workflow_state == "Send to Manager":
        try:
            manager_user_id = get_manager_user(doc.employee)
            if manager_user_id:
                assignees.append(manager_user_id)
                form_url = f"{frappe.utils.get_url()}/app/{doc.doctype.replace(' ', '-').lower()}/{doc.name}"
                subject = f"Leave Application: {doc.employee_name}"
                content = f"""
                    <h3>Leave Request: {doc.employee_name}</h3>
                    <p><b>Type:</b> { doc.leave_type }</p>
                    <p><b>Period:</b> { doc.from_date } to { doc.to_date }</p>
                    <p><b>Total Days:</b> { doc.total_leave_days }</p>
                    <p><b>Reason:</b> { doc.description or '-' }</p>
                    <p><strong>Application Status:</strong> {doc.workflow_state}</p>
                    <p><a href="{form_url}">Open {doc.name}</a></p>
                    <br>
                    <p>Please review and take further action.</p>
                """
                frappe.sendmail(
                    recipients=[manager_user_id],
                    sender="alerts@gkexport.com",
                    subject=subject,
                    message=content,
                    now=True,
                )
                frappe.get_doc(
                    {
                        "doctype": "Communication",
                        "subject": subject,
                        "content": content,
                        "sent_or_received": "Sent",
                        "reference_doctype": doc.doctype,
                        "reference_name": doc.name,
                        "communication_type": "Automated Message",
                        "sender": "alerts@gkexport.com",
                        "recipients": manager_user_id,
                        "read_by_recipient": 0,
                    }
                ).insert(ignore_permissions=True)
            else:
                frappe.log_error(
                    f"Manager user {manager_user_id} has no email",
                    "Leave Application Manager Notification",
                )
        except Exception as e:
            frappe.log_error(str(e), "Leave Application Manager Notification")


def get_permission_query_conditions(user=None):
    user = user or frappe.session.user
    allowed_roles = ["System Manager", "GK HR Hod", "HR Manager", "GK Travel Desk"]
    user_roles = frappe.db.get_all(
        "Has Role",
        filters={"parent": user, "role": ["in", allowed_roles]},
        pluck="role",
    )
    if user_roles:
        conditions = ""
    else:
        escaped_user = frappe.db.escape(user)
        escaped_user_stripped = escaped_user[1:-1]
        conditions = (
            "owner = {user} or JSON_CONTAINS(_assign, '\"{user_stripped}\"')".replace(
                "{user}", escaped_user
            ).replace("{user_stripped}", escaped_user_stripped)
        )
    return conditions


def assign_approved_leave_to_hr(doc, method=None):
    HR_USERS = ["darpan_p@gkexport.com"]
    assignees = []

    if doc.workflow_state == "Approved" and doc.custom_branch == "GEPL-KL-0010":
        assignees = HR_USERS

    for user in assignees:
        existing_todo = frappe.get_all(
            "ToDo",
            filters={
                "reference_type": doc.doctype,
                "reference_name": doc.name,
                "allocated_to": user,
                "status": "Open",
            },
            limit=1,
        )

        if not existing_todo:
            frappe.get_doc(
                {
                    "doctype": "ToDo",
                    "owner": user,
                    "allocated_to": user,
                    "reference_type": doc.doctype,
                    "reference_name": doc.name,
                    "description": f"Assignment for {doc.doctype} {doc.name}",
                    "status": "Open",
                }
            ).insert(ignore_permissions=True)
            frappe.msgprint(f"Assigned to {user}")


def validate_manager_decision_and_resignation(doc, method=None):
    if doc.workflow_state in ["Approved", "Rejected"]:
        assigned_manager = frappe.db.get_value(
            "ToDo",
            {
                "reference_type": doc.doctype,
                "reference_name": doc.name,
                "status": "Open",
                "allocated_to": frappe.session.user,
            },
            "allocated_to",
        )
        if not assigned_manager:
            frappe.throw("This request has not been assigned to any manager.")

        if frappe.session.user != assigned_manager:
            frappe.throw("Only assigned manager can perform this action this request.")

    if doc.workflow_state == "Approved":
        doc.status = "Approved"

    if doc.workflow_state == "Rejected":
        doc.status = "Rejected"

    if doc.employee and doc.leave_type in ["Casual Leave", "Sick Leave"]:
        resignation_date = frappe.db.get_value(
            "Employee Resignation",
            {"employee": doc.employee, "workflow_state": "Approved"},
            "date_resignation",
        )
        if resignation_date:
            resignation_date = frappe.utils.getdate(resignation_date)
            from_date = frappe.utils.getdate(doc.from_date)
            to_date = frappe.utils.getdate(doc.to_date)
            if from_date >= resignation_date or to_date >= resignation_date:
                frappe.throw(
                    f"You cannot apply for {doc.leave_type} after your resignation date."
                )


def validate_past_leave_dates(doc, method=None):
    def get_last_working_day(employee, from_date, max_lookback=30):
        """
        Walk backwards from the day before from_date to find
        the last day that is NOT in the employee's holiday list.
        max_lookback prevents an infinite loop.
        """
        holiday_list = frappe.db.get_value("Employee", employee, "holiday_list")

        check_date = frappe.utils.add_days(from_date, -1)

        for _attempt in range(max_lookback):
            if not holiday_list:
                return check_date

            is_holiday = frappe.db.exists(
                "Holiday",
                {
                    "parent": holiday_list,
                    "holiday_date": check_date,
                },
            )

            if not is_holiday:
                return check_date

            check_date = frappe.utils.add_days(check_date, -1)

        return frappe.utils.add_days(from_date, -1)

    def has_hr_role(user=None):
        user = user or frappe.session.user
        allowed_roles = ["GK HR Hod"]

        user_roles = frappe.db.get_all(
            "Has Role",
            filters={"parent": user, "role": ["in", allowed_roles]},
            pluck="role",
        )

        return bool(user_roles)

    if not has_hr_role() and doc.is_new():
        today = frappe.utils.getdate()
        leave_from = frappe.utils.getdate(doc.from_date)
        leave_to = frappe.utils.getdate(doc.to_date)

        if leave_from >= today:
            pass
        else:
            yesterday = frappe.utils.add_days(today, -1)
            last_working_day = get_last_working_day(doc.employee, today)

            allowed_dates = set()
            allowed_dates.add(yesterday)
            allowed_dates.add(last_working_day)

            num_days = frappe.utils.date_diff(leave_to, leave_from) + 1
            for i in range(num_days):
                check = frappe.utils.getdate(frappe.utils.add_days(leave_from, i))
                if check < today and check not in allowed_dates:
                    frappe.throw(
                        f"""
                        <b>You can only apply leave for:</b><br><br>

                        • Future dates<br>
                        • Yesterday ({yesterday})<br>
                        • Last working day before a holiday/weekoff ({last_working_day})<br><br>

                        <b>The date {check} is not permitted.</b><br>

                        Holiday List assigned to the employee has been checked.
                        """
                    )


def validate_leave_type_for_user(doc, method=None):
    leave_type = ["Marriage leave", "Earned Leave", "Sick Leave"]
    allowed_roles = ["GK HR Hod"]
    user_roles = frappe.db.get_all(
        "Has Role",
        filters={"parent": frappe.session.user, "role": ["in", allowed_roles]},
        pluck="role",
    )
    if not user_roles and doc.leave_type in leave_type:
        frappe.throw("You can only apply this Casual Leave and Leave Without Pay")


def cancel_monthly_in_out_logs_of_leave(doc, method=None):
    if doc.employee or (doc.from_date and doc.to_date):
        attendance_list = frappe.get_all(
            "Attendance",
            filters={"leave_application": doc.name},
            fields=["name", "attendance_date"],
        )
        try:
            for attendance in attendance_list:
                monthly_log_name = frappe.db.get_value(
                    "Monthly In-Out Log",
                    {
                        "attendance": attendance.name,
                        "attendance_date": attendance.attendance_date,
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
