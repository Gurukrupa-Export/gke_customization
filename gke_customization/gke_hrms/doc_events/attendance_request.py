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

from gke_customization.gke_hrms.attendance_flags import (
    flag_punch_errors_for_attendance_rows,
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
    shift_doc = frappe.get_doc("Shift Type", self.shift)
    request_days = date_diff(self.to_date, self.from_date) + 1
    attendance_dates = [
        getdate(add_days(self.from_date, day)) for day in range(request_days)
    ]

    attendance_by_date = get_attendance_rows_by_date(self, attendance_dates)
    if not attendance_by_date:
        att_req_update_monthly_inout_log(self)
        return

    shift_windows = {
        attendance_date: get_shift_window(shift_doc, attendance_date)
        for attendance_date in attendance_by_date
    }
    request_checkins = get_request_checkins(
        self,
        min(window[0] for window in shift_windows.values()),
        max(window[1] for window in shift_windows.values()),
    )

    linked_attendances = []
    for attendance_date, attendance in attendance_by_date.items():
        shift_start, shift_end = shift_windows[attendance_date]
        logs = [log for log in request_checkins if shift_start <= log.time <= shift_end]

        if not logs:
            continue

        attendance_data = get_attendance(shift_doc, logs, attendance_date)

        frappe.db.set_value(
            "Attendance",
            attendance.name,
            {
                "status": attendance_data["status"],
                "working_hours": attendance_data["working_hours"],
                "in_time": attendance_data["in_time"],
                "out_time": attendance_data["out_time"],
                "attendance_request": self.name,
                "shift": self.shift,
                "early_exit": attendance_data["early_exit"],
                "late_entry": attendance_data["late_entry"],
            },
        )

        frappe.db.set_value(
            "Employee Checkin",
            {"name": ["in", [log.name for log in logs]]},
            "attendance",
            attendance.name,
        )

        attendance.in_time = attendance_data["in_time"]
        linked_attendances.append(attendance)

    flag_punch_errors_for_attendance_rows(linked_attendances, refresh_cards=False)
    att_req_update_monthly_inout_log(self)


def get_attendance_rows_by_date(self, attendance_dates):
    """Return the first non-cancelled attendance of the employee for each date."""
    attendance_rows = frappe.get_all(
        "Attendance",
        filters={
            "employee": self.employee,
            "attendance_date": ["in", attendance_dates],
            "docstatus": ["!=", 2],
        },
        fields=[
            "name",
            "employee",
            "employee_name",
            "attendance_date",
            "docstatus",
            "in_time",
            "punch_error",
        ],
        order_by="creation asc",
    )

    attendance_by_date = {}
    for row in attendance_rows:
        attendance_by_date.setdefault(getdate(row.attendance_date), row)
    return attendance_by_date


def get_request_checkins(self, window_start, window_end):
    return frappe.get_all(
        "Employee Checkin",
        fields=["name", "time", "log_type", "source"],
        filters={
            "employee": self.employee,
            "skip_auto_attendance": 0,
            "custom_attendance_request": self.name,
            "time": ["between", [window_start, window_end]],
        },
        order_by="time asc",
    )


def get_attendance(shift_doc, logs, attendance_date):
    """
    Calculate attendance based on:
    - First IN
    - Last OUT
    - Shift Type settings
    - Late entry / Early exit rules
    """
    total_working_hours, first_in_time, last_out_time = calculate_working_hours(
        logs,
        shift_doc.determine_check_in_and_check_out,
        shift_doc.working_hours_calculation_based_on,
    )

    shift_start = get_datetime(f"{attendance_date} {shift_doc.start_time}")
    shift_end = get_datetime(f"{attendance_date} {shift_doc.end_time}")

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

    source = logs[0].get("source", "")
    status = "Work From Home" if source == "Work From Home" else "Present"

    return {
        "status": status,
        "working_hours": total_working_hours,
        "late_entry": late_entry,
        "early_exit": early_exit,
        "in_time": first_in_time,
        "out_time": last_out_time,
    }


def get_shift_window(shift_doc, attendance_date):
    shift_start = get_datetime(f"{attendance_date} {shift_doc.start_time}")
    shift_end = get_datetime(f"{attendance_date} {shift_doc.end_time}")

    if shift_end <= shift_start:
        shift_end = add_days(shift_end, 1)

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
        attendance_names = frappe.get_all(
            "Attendance",
            filters={
                "employee": doc.employee,
                "attendance_request": doc.name,
                "docstatus": 1,
            },
            pluck="name",
        )

        if not attendance_names:
            return

        refresh_monthly_in_out_logs(attendance_names)
    except Exception:
        frappe.log_error(
            title="Monthly In-Out Log Update Error - Att Req",
        )


##############################################################################################
