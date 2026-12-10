from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import (
    add_days,
    add_to_date,
    cint,
    date_diff,
    get_datetime,
    get_time,
    getdate,
    time_diff_in_seconds,
    today,
)
from hrms.hr.doctype.employee_checkin.employee_checkin import (
    calculate_working_hours,
)

from gke_customization.gke_hrms.doctype.monthly_in_out_log.monthly_in_out_log import (
    refresh_monthly_in_out_logs,
)


def validate(self, method):
    validate_attendance_request(self, method)

    shift_doc = frappe.get_doc("Shift Type", self.shift)
    shift_start = shift_doc.start_time
    shift_end = shift_doc.end_time
    is_night_shift = shift_end <= shift_start  # Night shift detection

    # ----------------------------
    # Validate In / Out Time Order
    # ----------------------------
    if self.custom_in_time and self.custom_out_time:
        in_time = get_time(self.custom_in_time)
        out_time = get_time(self.custom_out_time)

        if not is_night_shift and out_time <= in_time:
            frappe.throw(
                _(
                    "Out Time ({0}) cannot be earlier than or equal to In Time ({1})"
                ).format(out_time, in_time)
            )

    # ----------------------------
    # Process Checkin Creation
    # ----------------------------
    if self.workflow_state != "Create Checkin":
        return

    request_days = date_diff(self.to_date, self.from_date) + 1
    status = "Outdoor Duty" if self.reason == "On Duty" else self.reason

    for day in range(request_days):
        checkin_date = getdate(add_days(self.from_date, day))

        if not self.should_mark_attendance(checkin_date):
            continue

        # Create IN and OUT logs
        create_employee_checkin(self, checkin_date, "IN", self.custom_in_time, status)

        if is_night_shift:
            checkin_date = add_days(checkin_date, 1)

        create_employee_checkin(self, checkin_date, "OUT", self.custom_out_time, status)

    frappe.msgprint(_("Employee Checkin(s) created successfully"))


def create_employee_checkin(doc, checkin_date, log_type, time_value, status):
    if not time_value:
        return

    # Combine date & time safely
    combined_datetime = get_datetime(f"{checkin_date} {time_value}")

    # Check duplicate using frappe.db.exists (safe)
    exists = frappe.db.exists(
        "Employee Checkin",
        {
            "employee": doc.employee,
            "log_type": log_type,
            "shift": doc.shift,
            "time": combined_datetime,
        },
    )

    if exists:
        frappe.throw(
            _("Employee Checkin already exists for {0} ({1})").format(
                doc.employee,
                frappe.utils.get_link_to_form("Employee Checkin", exists),
            )
        )

    # Create new checkin
    checkin = frappe.new_doc("Employee Checkin")
    checkin.employee = doc.employee
    checkin.shift = doc.shift
    checkin.log_type = log_type
    checkin.source = status
    checkin.time = combined_datetime
    checkin.skip_auto_attendance = 0
    checkin.custom_attendance_request = doc.name
    checkin.insert(ignore_permissions=True)


def on_submit(self, method):
    request_days = date_diff(self.to_date, self.from_date) + 1

    for day in range(request_days):
        attendance_date = add_days(self.from_date, day)
        attendance_name = get_attendance_record(self, attendance_date)

        if not attendance_name:
            continue

        attendance_doc = frappe.get_doc("Attendance", attendance_name)

        # Get proper shift window (handles OT + night shift)
        shift_start, shift_end = get_shift_window(self, attendance_date)

        logs = frappe.db.get_all(
            "Employee Checkin",
            fields=["name", "time", "log_type", "source"],
            filters={
                "employee": self.employee,
                # "shift": self.shift,
                "skip_auto_attendance": 0,
                "custom_attendance_request": self.name,
                "time": ["between", [shift_start, shift_end]],
            },
            order_by="time asc",
        )

        if not logs:
            continue

        attendance_data = get_attendance(self, logs, attendance_date)

        attendance_doc.db_set(
            {
                "status": attendance_data["status"],
                "working_hours": attendance_data["working_hours"],
                "in_time": attendance_data["in_time"],
                "out_time": attendance_data["out_time"],
                "attendance_request": self.name,
                "shift": self.shift,
                "early_exit": attendance_data["early_exit"],
                "late_entry": attendance_data["late_entry"],
            }
        )

        attendance_doc.reload()

        # Link all logs to this attendance
        for log in logs:
            frappe.db.set_value(
                "Employee Checkin", log["name"], "attendance", attendance_doc.name
            )

    att_req_update_monthly_inout_log(self)


def get_attendance_record(self, attendance_date: str) -> str | None:
    attendance = frappe.db.exists(
        "Attendance",
        {
            "employee": self.employee,
            "attendance_date": attendance_date,
            "docstatus": ("!=", 2),
        },
    )
    return attendance


def get_attendance(self, logs, attendance_date):
    """
    Calculate attendance based on:
    - First IN
    - Last OUT
    - Shift Type settings
    - Late entry / Early exit rules
    """

    shift_doc = frappe.get_doc("Shift Type", self.shift)

    total_working_hours, first_in_time, last_out_time = calculate_working_hours(
        logs,
        shift_doc.determine_check_in_and_check_out,
        shift_doc.working_hours_calculation_based_on,
    )

    # --------------------------------------------------
    # Late Entry & Early Exit (Using Your Exact Logic)
    # --------------------------------------------------

    shift_start = get_datetime(f"{attendance_date} {shift_doc.start_time}")
    shift_end = get_datetime(f"{attendance_date} {shift_doc.end_time}")

    # Handle night shift
    if shift_end <= shift_start:
        shift_end = add_days(shift_end, 1)

    late_entry = False
    early_exit = False

    if (
        cint(shift_doc.enable_late_entry_marking)
        and first_in_time
        and first_in_time
        > shift_start + timedelta(minutes=cint(shift_doc.late_entry_grace_period))
    ):
        late_entry = True

    if (
        cint(shift_doc.enable_early_exit_marking)
        and last_out_time
        and last_out_time
        < shift_end - timedelta(minutes=cint(shift_doc.early_exit_grace_period))
    ):
        early_exit = True

    # --------------------------------------------------
    # Determine Status
    # --------------------------------------------------

    source = logs[0].get("source", "")

    if source == "Work From Home":
        status = "Work From Home"
    else:
        status = "Present"

    return {
        "status": status,
        "working_hours": total_working_hours,
        "late_entry": late_entry,
        "early_exit": early_exit,
        "in_time": first_in_time,
        "out_time": last_out_time,
    }


def get_shift_window(self, attendance_date):
    shift_doc = frappe.get_doc("Shift Type", self.shift)

    shift_start = get_datetime(f"{attendance_date} {shift_doc.start_time}")
    shift_end = get_datetime(f"{attendance_date} {shift_doc.end_time}")

    # Handle night shift
    if shift_end <= shift_start:
        shift_end = add_days(shift_end, 1)

    # Apply official shift settings
    shift_start -= timedelta(
        minutes=shift_doc.begin_check_in_before_shift_start_time or 0
    )

    shift_end += timedelta(minutes=shift_doc.allow_check_out_after_shift_end_time or 0)

    return shift_start, shift_end


######## Edited by Aditya at 27/01/2026 #################


def validate_attendance_request(doc, method):
    if not doc.employee:
        return

    employee = frappe.get_doc("Employee", doc.employee)

    shift_type = doc.shift or employee.default_shift
    if not shift_type:
        return

    shift = frappe.get_doc("Shift Type", shift_type)

    if not shift.start_time or not shift.end_time:
        return

    base_date = today()

    shift_start = get_time(shift.start_time)
    shift_end = get_time(shift.end_time)

    is_night_shift = shift_start > shift_end

    shift_start_dt = get_datetime(f"{base_date} {shift_start}")
    shift_end_dt = get_datetime(f"{base_date} {shift_end}")

    in_time = get_time(doc.custom_in_time) if doc.custom_in_time else None
    out_time = get_time(doc.custom_out_time) if doc.custom_out_time else None

    # Early check-in window (minutes before shift start)
    early_entry_minutes = shift.begin_check_in_before_shift_start_time or 0

    allowed_in_start_dt = add_to_date(
        shift_start_dt, minutes=-early_entry_minutes, as_datetime=True
    )

    allowed_in_end_dt = (
        shift_end_dt if not is_night_shift else shift_end_dt + timedelta(days=1)
    )  # strictly shift end

    allowed_out_start_dt = shift_start_dt
    allowed_out_end_dt = (
        shift_end_dt if not is_night_shift else shift_end_dt + timedelta(days=1)
    )

    # --------------------
    # IN TIME VALIDATION
    # --------------------
    if in_time:
        in_time_dt = get_datetime(f"{base_date} {in_time}")

        if in_time_dt < allowed_in_start_dt or in_time_dt > allowed_in_end_dt:
            frappe.throw(
                _("Check-in time must be between {0} and {1}.").format(
                    allowed_in_start_dt.time(), allowed_in_end_dt.time()
                )
            )

    # --------------------
    # OUT TIME VALIDATION
    # --------------------
    if out_time:
        out_time_dt = (
            get_datetime(f"{base_date} {out_time}")
            if not is_night_shift
            else get_datetime(f"{base_date} {out_time}") + timedelta(days=1)
        )

        if out_time_dt < allowed_out_start_dt or out_time_dt > allowed_out_end_dt:
            frappe.throw(
                _("Check-out time must be between {0} and {1}.").format(
                    allowed_out_start_dt.time(), allowed_out_end_dt.time()
                )
            )

    # --------------------
    # IN < OUT VALIDATION
    # --------------------
    if in_time and out_time:
        in_time_dt = get_datetime(f"{base_date} {in_time}")
        out_time_dt = (
            get_datetime(f"{base_date} {out_time}")
            if not is_night_shift
            else get_datetime(f"{base_date} {out_time}") + timedelta(days=1)
        )

        if time_diff_in_seconds(out_time_dt, in_time_dt) <= 0:
            frappe.throw(_("Check-out time must be after check-in time."))


###### End of Edited by Aditya at 27/01/2026 #################

######################### Update Monthly in-out Log after Submit Attendance Req #################################
##### 19 Feb 2026 ####


def att_req_update_monthly_inout_log(doc, method=None):
    """
    Recalculate Monthly In-Out Log when Attendance Request is submitted
    """
    try:
        if not doc.employee or not doc.company:
            return

        # Get attendance of Attendance Request
        attendance_list = frappe.get_all(
            "Attendance",
            filters={
                "employee": doc.employee,
                "attendance_request": doc.name,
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
            title="Monthly In-Out Log Update Error - Att Req",
        )


##############################################################################################


def delete_draft_checkins(doc, method=None):
    """Delete draft Employee Checkins in the request range when the Attendance Request is cancelled."""
    if not doc.employee:
        return

    checkin_names = frappe.get_all(
        "Employee Checkin",
        filters={
            "employee": doc.employee,
            "time": ["between", [getdate(doc.from_date), getdate(doc.to_date)]],
            "docstatus": 0,
        },
        pluck="name",
    )
    for checkin_name in checkin_names:
        frappe.delete_doc("Employee Checkin", checkin_name, ignore_permissions=True)


def validate_approval_window(doc, method=None):
    user = [
        "tejal_v@gkexport.com",
        "nikita_m@gkexport.com",
        "shreya_p@gkexport.com",
        "angat_p@gkexport.com",
        "sunil_m@gkexport.com",
        "mrudula_c@gkexport.com",
        "dhruv_k@gkexport.com",
    ]

    if frappe.session.user not in user:
        old_state = None
        if doc.name:
            old_state = frappe.db.get_value(
                "Attendance Request", doc.name, "workflow_state"
            )

        if old_state != "Approved":
            if (not doc.workflow_state) or doc.workflow_state in [
                "Draft",
                "Send to Manager",
                "Approved",
            ]:
                if not doc.to_date:
                    frappe.throw("To Date not found.")

                start_date = frappe.utils.add_days(frappe.utils.getdate(doc.to_date), 1)
                today_date = frappe.utils.getdate(frappe.utils.now_datetime())

                holiday_list = frappe.db.get_value(
                    "Employee", doc.employee, "holiday_list"
                )

                if not holiday_list:
                    assignment = frappe.get_all(
                        "Holiday List Assignment",
                        filters=[
                            ["applies_on", "=", "Employee"],
                            ["assigned_to", "=", doc.employee],
                            ["from_date", "<=", start_date],
                            ["docstatus", "=", 1],
                        ],
                        fields=["holiday_list"],
                        order_by="from_date desc",
                        limit=1,
                    )
                    if assignment:
                        holiday_list = assignment[0].holiday_list

                if not holiday_list:
                    frappe.throw(
                        "Holiday List not found for employee " + str(doc.employee)
                    )

                holidays = frappe.get_all(
                    "Holiday",
                    filters=[
                        ["parent", "=", holiday_list],
                        ["holiday_date", ">=", start_date],
                        ["holiday_date", "<=", today_date],
                    ],
                    fields=["holiday_date"],
                    parent_doctype="Holiday List",
                )
                holiday_dates = [
                    str(frappe.utils.getdate(h.holiday_date)) for h in holidays
                ]

                effective_hours = 0
                total_days = frappe.utils.date_diff(today_date, start_date)
                for i in range(total_days + 1):
                    d = frappe.utils.getdate(frappe.utils.add_days(start_date, i))
                    if str(d) not in holiday_dates:
                        effective_hours += 24

                if effective_hours >= 48:
                    frappe.throw(
                        "Request has expired because the 48-hour approval window has passed (holidays excluded)."
                    )


def assign_attendance_request_to_manager(doc, method=None):
    def get_manager_user(employee_id):
        manager_employee = frappe.db.get_value("Employee", employee_id, "reports_to")
        if not manager_employee:
            frappe.msgprint(
                f"Employee {employee_id} has no reporting manager", "Assign To Manager"
            )
            return None

        reporting_manager = frappe.db.get_value("Employee", manager_employee, "user_id")
        if not reporting_manager:
            frappe.msgprint(
                f"Manager employee {manager_employee} has no user_id",
                "Assign To Manager",
            )
            return None

        return reporting_manager

    assignees = []

    if doc.workflow_state == "Send to Manager":
        if doc.employee:
            assignee = get_manager_user(doc.employee)
            assignees.append(assignee)
        else:
            frappe.msgprint("Requested By is missing.", "Assign To Manager")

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
            ).insert(ignore_permissions=True, ignore_mandatory=True)
            frappe.msgprint(f"Assigned to {user}")


def send_attendance_request_mail(doc, method=None):
    assignees = []

    def get_manager_user(employee_id):
        manager_employee = frappe.db.get_value("Employee", employee_id, "reports_to")
        if not manager_employee:
            frappe.log_error(
                f"Employee {employee_id} has no reporting manager",
                "Attendance Request Manager Notification",
            )
            return None

        reporting_manager = frappe.db.get_value("Employee", manager_employee, "user_id")
        mang_com_id = frappe.db.get_value("Employee", manager_employee, "company_email")
        if not reporting_manager:
            frappe.log_error(
                f"Manager employee {manager_employee} has no user_id",
                "Attendance Request Manager Notification",
            )
            return None

        if reporting_manager != mang_com_id:
            return mang_com_id
        else:
            return reporting_manager

    if doc.workflow_state == "Send to Manager":
        try:
            manager_user_id = get_manager_user(doc.employee)
            if manager_user_id:
                assignees.append(manager_user_id)
                form_url = f"{frappe.utils.get_url()}/app/{doc.doctype.replace(' ', '-').lower()}/{doc.name}"
                subject = f"Attendance Request: {doc.employee_name}"
                content = f"""
                    <h3>Attendance Request: {doc.employee_name}</h3>
                    <p><strong>Date:</strong> {doc.from_date} to {doc.to_date}</p>
                    <p><strong>Check In:</strong> {doc.custom_in_time or '-'}<br>
                    <strong>Check Out:</strong> {doc.custom_out_time or '-'}</p>
                    <p><strong>Reason:</strong> {doc.explanation or '-'}</p>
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
        except Exception as e:
            frappe.log_error(str(e), "Attendance Request Manager Notification")


def validate_assigned_manager(doc, method=None):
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
        approvers = ["bhavika_p@gkexport.com"]
        if not assigned_manager:
            frappe.throw("This request has not been assigned to any manager.")

        if (
            frappe.session.user != assigned_manager
            and frappe.session.user not in approvers
        ):
            frappe.throw("Only assigned manager can perform this action this request.")


def get_permission_query_conditions(user=None):
    user = user or frappe.session.user
    allowed_roles = ["System Manager", "HR Manager", "GK HR Hod", "Stratefix Hr"]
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
