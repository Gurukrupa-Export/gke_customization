# Copyright (c) 2024, Gurukrupa Export and contributors
# For license information, please see license.txt

import datetime

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import (
    add_days,
    cint,
    flt,
    get_datetime,
    get_time,
    get_timedelta,
    getdate,
    time_diff_in_hours,
)
from hrms.hr.doctype.shift_assignment.shift_assignment import get_employee_shift_timings

MANAGER_ROLES = ("GK MFG Department HOD", "Manufacturer HOD")
HR_ROLES = ("GK HR Hod", "HR Manager", "GK HR")
WORK_LOCATION_BY_REASON = {"Work From Home": "WFH", "On Duty": "OD"}
OFFICE_ATTENDANCE_STATUSES = ("Present", "Half Day", "Work From Home")
# Search never changes these on an existing row. OT Logs are linked by link_active_ot_logs_to_rows.
FIELDS_KEPT_ON_SEARCH = (
    "from_time",
    "to_time",
    "allow",
    "remarks",
    "in_checkin",
    "out_checkin",
    "ot_log",
)


def user_has_any_role(roles):
    user_roles = set(frappe.get_roles())
    return "System Manager" in user_roles or bool(user_roles.intersection(roles))


def is_ot_row_allowed(row):
    return bool(row.allow) and get_timedelta(row.allowed_ot) > datetime.timedelta(0)


def is_remote_ot_row_without_attendance(row):
    """OD/WFH rows whose employee had no Attendance on the OT date. They only get checkins, so the whole
    OT time is their working time."""
    return row.work_location in ("OD", "WFH") and not row.attendance


def is_ot_log_created_on_attendance_submit(row):
    """Working day OD/WFH rows without Attendance only get checkins. Their OT Log is created by the
    auto OT Log hook once Attendance is processed from those checkins."""
    return not row.weekly_off and is_remote_ot_row_without_attendance(row)


def get_current_shift_by_employee_date(employee_dates):
    """Return the shift timings that start on each (employee, date) pair, using the default shift when no
    Shift Assignment exists. Shift timings for midnight belong to the previous day's shift when its
    window runs past midnight, so the shift starting on the date is picked from all three."""
    shift_by_employee_date = {}
    for employee, date in employee_dates:
        shift_timings = get_employee_shift_timings(employee, get_datetime(date), True)
        shift_by_employee_date[(employee, date)] = next(
            (
                shift
                for shift in shift_timings
                if shift and getdate(shift.start_datetime) == getdate(date)
            ),
            shift_timings[1],
        )
    return shift_by_employee_date


class OTRequest(Document):
    def autoname(self):
        company_abbr = frappe.db.get_value("Company", self.company, "abbr")
        if company_abbr:
            if self.branch:
                branch_short = self.branch.split("-")[-2]
                series = f"{company_abbr}-{branch_short}-OT-.#####"
            else:
                series = f"{company_abbr}-OT-.#####"

            self.name = frappe.model.naming.make_autoname(series)

    def validate(self):
        for child in self.order_request:
            if child.ot_hours:
                total_hours = self.get_ot_hours_in_hours(child)
                child.food_eligibility = (
                    "Eligible" if total_hours >= 1 else "Not Eligible"
                )

        self.set_max_ot_hrs()
        if self.ot_details:
            self.validate_ot_attendance_details()

    def get_ot_hours_in_hours(self, child):
        ot_value = child.ot_hours
        if isinstance(ot_value, datetime.timedelta):
            return ot_value.total_seconds() / 3600

        if isinstance(ot_value, str):
            try:
                ot_value = datetime.datetime.strptime(ot_value, "%H:%M:%S").time()
            except ValueError:
                frappe.throw(
                    _(
                        "Row {0}: Invalid OT Hours format '{1}'. Please use HH:MM:SS format."
                    ).format(child.idx, ot_value)
                )

        if not isinstance(ot_value, datetime.time):
            frappe.throw(_("Row {0}: Unsupported OT Hours type.").format(child.idx))

        return ot_value.hour + ot_value.minute / 60 + ot_value.second / 3600

    def set_max_ot_hrs(self):
        if self.order_request:
            max_ot = max(
                (get_time(i.ot_hours) for i in self.order_request if i.ot_hours),
                default=None,
            )

            if max_ot:
                self.ot_hours = max_ot

    def _create_employee_checkin(self, employee, checkin_time, log_type):
        """Creates an Employee Checkin record."""
        checkin = frappe.new_doc("Employee Checkin")
        checkin.employee = employee
        checkin.time = checkin_time
        checkin.log_type = log_type
        checkin.source = "Manual Punch"
        checkin.save(ignore_permissions=True)
        return checkin.name

    def _update_existing_attendance(
        self, attendance, in_time, out_time, checkin_ids, ot_duration_hours
    ):
        """Widens the submitted Attendance in/out times, adds the OT duration to working hours, links
        the checkins and returns the attendance name.

        `attendance` is a dict with name, in_time, out_time and working_hours. It is updated in place so
        that several rows for the same Attendance add up correctly.
        """
        in_time = get_datetime(in_time)
        out_time = get_datetime(out_time)

        if attendance.in_time:
            attendance.in_time = min(get_datetime(attendance.in_time), in_time)
        else:
            attendance.in_time = in_time

        if attendance.out_time:
            attendance.out_time = max(get_datetime(attendance.out_time), out_time)
        else:
            attendance.out_time = out_time

        attendance.working_hours = flt(
            (attendance.working_hours or 0) + ot_duration_hours, 2
        )

        frappe.db.set_value(
            "Attendance",
            attendance.name,
            {
                "in_time": attendance.in_time,
                "out_time": attendance.out_time,
                "working_hours": attendance.working_hours,
            },
        )
        return self._link_checkins_to_attendance(checkin_ids, attendance.name)

    def _link_checkins_to_attendance(self, checkin_ids, attendance_name):
        """Links the checkin records to the attendance and returns the attendance name."""
        if not attendance_name:
            return None

        if checkin_ids:
            frappe.db.set_value(
                "Employee Checkin",
                {"name": ["in", checkin_ids]},
                "attendance",
                attendance_name,
            )
        return attendance_name

    def validate_ot_action_allowed(self, roles, action=None):
        if self.docstatus != 1:
            frappe.throw(_("OT Request must be submitted before this action."))

        if self.workflow_state not in ("Approved", "Verify OT", "Update OT"):
            frappe.throw(
                _("{0} is not allowed in the {1} state.").format(
                    action or _("Search"), self.workflow_state
                )
            )

        if not user_has_any_role(roles):
            frappe.throw(
                _("You are not permitted to perform this action."),
                frappe.PermissionError,
            )

    @frappe.whitelist()
    def get_ot_details(self):
        self.validate_ot_action_allowed(MANAGER_ROLES + HR_ROLES)

        if not self.work_location:
            frappe.throw(_("Please select Work Location."))
        if not self.date or not self.company:
            frappe.throw(_("Date and Company are required to fetch OT details."))

        requested_ot_hours = {}
        for row in self.order_request:
            if row.employee_id and row.employee_id not in requested_ot_hours:
                requested_ot_hours[row.employee_id] = row.ot_hours

        if not requested_ot_hours:
            frappe.throw(_("Please add employees in Order Request."))

        self.remove_ot_rows_not_in_order_request(requested_ot_hours)

        remote_attendance_requests = self.get_remote_attendance_requests(
            list(requested_ot_hours)
        )

        if self.work_location in ("Office", "Both"):
            remote_employees = {
                request.employee for request in remote_attendance_requests
            }
            self.add_office_ot_rows(
                {
                    employee: ot_hours
                    for employee, ot_hours in requested_ot_hours.items()
                    if employee not in remote_employees
                }
            )
        if self.work_location in ("OD/WFH", "Both"):
            self.add_remote_ot_rows(requested_ot_hours, remote_attendance_requests)
            self.link_remote_ot_checkins_from_other_requests(list(requested_ot_hours))

        self.flags.from_ot_search = True
        self.save()

        self.show_employees_not_eligible_for_ot(list(requested_ot_hours))

        if not self.ot_details:
            frappe.msgprint(_("No OT records were found for the requested employees."))

    def show_employees_not_eligible_for_ot(self, employees):
        """OT is fetched only for employees with Product Incentive Applicable enabled."""
        not_eligible = frappe.get_all(
            "Employee",
            filters={"name": ["in", employees], "product_incentive_applicable": 0},
            pluck="name",
        )
        if not_eligible:
            frappe.msgprint(
                _(
                    "OT was not fetched for the following employees because Product Incentive Applicable is not enabled in their Employee record: {0}"
                ).format(", ".join(not_eligible)),
                title=_("Employees Not Eligible for OT"),
                indicator="orange",
            )

    def remove_ot_rows_not_in_order_request(self, requested_employees):
        """Remove the OT Details rows of employees taken out of Order Request, along with their OT Logs.
        OT Logs created automatically from attendance are kept, only their link goes with the row.
        Their checkins are removed on save by reverse_checkins_for_changed_ot_rows."""
        rows_to_keep = []
        rows_to_remove = []
        for row in self.ot_details:
            if row.employee and row.employee not in requested_employees:
                rows_to_remove.append(row)
            else:
                rows_to_keep.append(row)

        if not rows_to_remove:
            return

        linked_ot_logs = [row.ot_log for row in rows_to_remove if row.ot_log]
        automatic_ot_logs = (
            frappe.get_all(
                "OT Log",
                filters={"name": ["in", linked_ot_logs], "is_system_generated": 1},
                pluck="name",
            )
            if linked_ot_logs
            else []
        )

        frappe.flags.in_ot_auto_sync = True
        try:
            self.remove_disallowed_ot_logs(
                [
                    row
                    for row in rows_to_remove
                    if row.ot_log and row.ot_log not in automatic_ot_logs
                ]
            )
        finally:
            frappe.flags.in_ot_auto_sync = False

        self.ot_details = rows_to_keep
        for idx, row in enumerate(self.ot_details, start=1):
            row.idx = idx

    def get_ot_rows_by_employee_and_date(self):
        rows_by_key = {}
        for row in self.ot_details:
            if row.employee and row.attendance_date:
                rows_by_key.setdefault(
                    (row.employee, getdate(row.attendance_date)), row
                )
        return rows_by_key

    def fill_missing_ot_row_values(self, row, values):
        """Set only the fields that are still empty on an existing row, so Search keeps what HR entered
        and the checkins and OT Logs already linked to the row."""
        for fieldname, value in values.items():
            if fieldname in FIELDS_KEPT_ON_SEARCH or value in (None, ""):
                continue
            # An Allowed OT of 0:00 is entered by HR, so it does not count as empty.
            if fieldname == "allowed_ot" and row.get(fieldname) not in (None, ""):
                continue
            if not row.get(fieldname):
                row.set(fieldname, value)

    def add_office_ot_rows(self, requested_ot_hours):
        """Add the office OT rows of the requested employees. Rows already in OT Details for the same
        employee and date are kept and only their missing values are filled."""
        existing_rows = self.get_ot_rows_by_employee_and_date()
        entry = frappe.new_doc("OT Allowance Entry")
        entry.company = self.company
        entry.from_date = self.date
        entry.to_date = self.date
        found_ot_logs = []

        frappe.flags.in_ot_auto_sync = True
        try:
            for employee, ot_request_hrs in requested_ot_hours.items():
                entry.employee = employee
                entry.get_ot_details()

                for ot_row in entry.ot_details or []:
                    row_data = ot_row.as_dict(
                        no_default_fields=True, no_child_table_fields=True
                    )
                    row_data.update(
                        {
                            "work_location": "Office",
                            "ot_log": None,
                            "ot_request_hrs": ot_request_hrs,
                        }
                    )

                    existing_row = existing_rows.get(
                        (row_data.employee, getdate(row_data.attendance_date))
                    )
                    if existing_row:
                        self.fill_missing_ot_row_values(existing_row, row_data)
                    else:
                        existing_row = self.append("ot_details", row_data)

                    if ot_row.ot_log:
                        found_ot_logs.append((existing_row, ot_row.ot_log))
        finally:
            frappe.flags.in_ot_auto_sync = False

        self.link_active_ot_logs_to_rows(found_ot_logs)

    def link_active_ot_logs_to_rows(self, found_ot_logs):
        """Link the OT Logs found by Search to the allowed rows that have none. Cancelled logs, manual logs
        and logs of other OT Requests are not linked."""
        rows_to_link = [
            (row, ot_log_name)
            for row, ot_log_name in found_ot_logs
            if not row.ot_log and is_ot_row_allowed(row)
        ]
        if not rows_to_link:
            return

        ot_logs = {
            ot_log.name: ot_log
            for ot_log in frappe.get_all(
                "OT Log",
                filters={
                    "name": ["in", list({name for _row, name in rows_to_link})],
                    "is_cancelled": 0,
                },
                fields=["name", "is_system_generated", "ot_request"],
            )
        }
        for row, ot_log_name in rows_to_link:
            ot_log = ot_logs.get(ot_log_name)
            if not ot_log:
                continue
            if ot_log.ot_request == self.name or (
                ot_log.is_system_generated and not ot_log.ot_request
            ):
                row.ot_log = ot_log.name

    def get_remote_attendance_requests(self, employees):
        """Return the submitted Work From Home and On Duty Attendance Requests covering the OT date."""
        return frappe.get_all(
            "Attendance Request",
            filters=[
                ["employee", "in", employees],
                ["from_date", "<=", self.date],
                ["to_date", ">=", self.date],
                ["docstatus", "=", 1],
                ["reason", "in", list(WORK_LOCATION_BY_REASON)],
            ],
            fields=["employee", "reason", "shift"],
        )

    def add_remote_ot_rows(self, requested_ot_hours, attendance_requests):
        """Add one OD/WFH row for each requested employee not yet in OT Details. The timing and OT hours
        are left blank so HR can enter the OT time. Work Location comes from the Work From Home or On Duty
        Attendance Request when one exists, otherwise HR selects it. Employees without such a request who
        already worked in the office on the OT date are skipped. Rows already in OT Details only get their
        missing Attendance, Shift and Work Location filled."""
        employees = list(requested_ot_hours)
        employee_details = self.get_ot_eligible_employee_details(employees)

        request_by_employee = {}
        for request in attendance_requests:
            request_by_employee.setdefault(request.employee, request)

        attendance_by_employee = {
            attendance.employee: attendance
            for attendance in frappe.get_all(
                "Attendance",
                filters={
                    "employee": ["in", employees],
                    "attendance_date": self.date,
                    "docstatus": 1,
                },
                fields=["name", "employee", "shift", "status"],
            )
        }

        existing_rows = self.get_ot_rows_by_employee_and_date()
        ot_date = getdate(self.date)
        for employee in employees:
            employee_detail = employee_details.get(employee)
            if not employee_detail:
                continue

            request = request_by_employee.get(employee)
            attendance = attendance_by_employee.get(employee)
            work_location = WORK_LOCATION_BY_REASON[request.reason] if request else None

            existing_row = existing_rows.get((employee, ot_date))
            if existing_row:
                if attendance and not existing_row.attendance:
                    existing_row.attendance = attendance.name
                    if attendance.shift:
                        existing_row.shift = attendance.shift

                self.fill_missing_ot_row_values(
                    existing_row,
                    {
                        "shift": request.shift if request else None,
                        "work_location": work_location,
                        "ot_request_hrs": requested_ot_hours.get(employee),
                    },
                )
                continue

            if (
                not request
                and attendance
                and attendance.status in OFFICE_ATTENDANCE_STATUSES
            ):
                continue

            row = self.append_remote_ot_row(
                employee_detail,
                requested_ot_hours.get(employee),
                shift=request.shift if request else None,
                work_location=work_location,
            )
            if attendance:
                row.attendance = attendance.name
                if attendance.shift:
                    row.shift = attendance.shift

    def get_ot_eligible_employee_details(self, employees):
        return {
            employee.name: employee
            for employee in frappe.get_all(
                "Employee",
                filters={
                    "name": ["in", employees],
                    "product_incentive_applicable": 1,
                },
                fields=[
                    "name",
                    "employee_name",
                    "company",
                    "designation",
                    "department",
                    "branch",
                    "old_employee_code",
                    "default_shift",
                ],
            )
        }

    def link_remote_ot_checkins_from_other_requests(self, employees):
        """Link the checkins that another submitted OT Request created for OD/WFH rows without
        Attendance on the same date, so this request reuses them instead of creating new ones."""
        source_rows = frappe.get_all(
            "OT Details",
            filters=[
                ["parenttype", "=", self.doctype],
                ["parent", "!=", self.name or ""],
                ["docstatus", "=", 1],
                ["employee", "in", employees],
                ["attendance_date", "=", self.date],
                ["work_location", "in", ("OD", "WFH")],
                ["attendance", "is", "not set"],
                ["in_checkin", "is", "set"],
                ["out_checkin", "is", "set"],
            ],
            fields=[
                "employee",
                "work_location",
                "weekly_off",
                "from_time",
                "to_time",
                "first_in",
                "last_out",
                "allow",
                "allowed_ot",
                "in_checkin",
                "out_checkin",
            ],
            order_by="modified desc",
        )
        if not source_rows:
            return

        rows_by_key = self.get_ot_rows_by_employee_and_date()
        linked_checkins = {
            checkin
            for row in self.ot_details
            for checkin in (row.in_checkin, row.out_checkin)
            if checkin
        }

        for source_row in source_rows:
            if (
                source_row.in_checkin in linked_checkins
                or source_row.out_checkin in linked_checkins
            ):
                continue

            row = rows_by_key.get((source_row.employee, getdate(self.date)))
            if not row:
                continue
            if row.from_time or row.to_time or row.in_checkin or row.out_checkin:
                continue

            row.update(
                {
                    "work_location": row.work_location or source_row.work_location,
                    "weekly_off": source_row.weekly_off,
                    "from_time": source_row.from_time,
                    "to_time": source_row.to_time,
                    "first_in": source_row.first_in,
                    "last_out": source_row.last_out,
                    "allow": source_row.allow,
                    "allowed_ot": source_row.allowed_ot,
                    "in_checkin": source_row.in_checkin,
                    "out_checkin": source_row.out_checkin,
                }
            )
            linked_checkins.update((source_row.in_checkin, source_row.out_checkin))

    def append_remote_ot_row(
        self, employee, ot_request_hrs, shift=None, work_location=None
    ):
        return self.append(
            "ot_details",
            {
                "employee": employee.name,
                "employee_name": employee.employee_name,
                "company": employee.company,
                "designation": employee.designation,
                "department": employee.department,
                "branch": employee.branch,
                "old_employee_code": employee.old_employee_code,
                "attendance_date": self.date,
                "shift": shift or employee.default_shift,
                "work_location": work_location,
                "ot_request_hrs": ot_request_hrs,
            },
        )

    def validate_ot_attendance_details(self):
        self.validate_employees_eligible_for_ot()

        for row in self.ot_details:
            has_time_range = row.from_time or row.to_time
            if (row.attendance or row.attn_ot_hrs) and not has_time_range:
                if get_timedelta(row.allowed_ot) > get_timedelta(row.attn_ot_hrs):
                    frappe.throw(
                        _(
                            "Row {0}: Allowed OT cannot be greater than Attendance OT Hours."
                        ).format(row.idx)
                    )

        self.set_holiday_ot_for_ot_rows()
        self.validate_ot_time_window(self.ot_details)

    def set_holiday_ot_for_ot_rows(self):
        """Mark OT Details rows that fall on a holiday as Weekly Off and set their Allowed OT as a full or
        half day of the shift, based on the Shift Type working hours thresholds."""
        rows = [row for row in self.ot_details if row.employee]
        if not rows:
            return

        holiday_details = self.get_holiday_details_for_ot_rows(rows)
        holiday_dates = holiday_details["holiday_dates"]
        default_shift_by_employee = holiday_details["default_shift_by_employee"]
        shift_type_by_name = holiday_details["shift_type_by_name"]

        errors = []
        for row in rows:
            is_holiday = (
                row.employee,
                self.get_ot_row_attendance_date(row),
            ) in holiday_dates
            row.weekly_off = 1 if is_holiday else 0
            if not is_holiday or not (row.from_time and row.to_time):
                continue

            from_time = get_datetime(row.from_time)
            to_time = get_datetime(row.to_time)
            if to_time <= from_time:
                continue

            shift_name = row.shift or default_shift_by_employee.get(row.employee)
            shift_type = shift_type_by_name.get(shift_name)
            if not shift_type:
                errors.append(
                    _(
                        "Row {0}: No Shift Type found for Employee {1} to calculate Holiday OT."
                    ).format(row.idx, row.employee)
                )
                continue

            error = self.set_holiday_allowed_ot(row, shift_type, from_time, to_time)
            if error:
                errors.append(error)

        if errors:
            frappe.throw("<br>".join(errors), title=_("Invalid Holiday OT"))

    def set_holiday_allowed_ot(self, row, shift_type, from_time, to_time):
        shift_duration = get_timedelta(shift_type.end_time) - get_timedelta(
            shift_type.start_time
        )
        if shift_duration <= datetime.timedelta(0):
            shift_duration += datetime.timedelta(days=1)

        shift_hours = shift_duration.total_seconds() / 3600
        ot_hours = time_diff_in_hours(to_time, from_time)
        # Same meaning as attendance marking: below the half day threshold is a half day,
        # below the absent threshold is absent, so each threshold is the minimum for the level above.
        full_day_threshold = (
            flt(shift_type.working_hours_threshold_for_half_day) or shift_hours
        )
        half_day_threshold = flt(shift_type.working_hours_threshold_for_absent)

        if ot_hours >= full_day_threshold:
            row.allowed_ot = str(shift_duration)
            row.remarks = _("Holiday OT: Full Day")
            return

        if ot_hours >= half_day_threshold:
            half_day_seconds = int(shift_duration.total_seconds() // 2)
            row.allowed_ot = str(datetime.timedelta(seconds=half_day_seconds))
            row.remarks = _("Holiday OT: Half Day")
            return

        return _(
            "Row {0}: Holiday OT time of {1} hours is below the absent threshold of {2} hours for Shift Type {3}."
        ).format(row.idx, flt(ot_hours, 2), flt(half_day_threshold, 2), shift_type.name)

    def get_holiday_details_for_ot_rows(self, rows):
        """Return the (employee, date) pairs of the given rows that fall on a holiday, along with the
        default shift of each employee and the Shift Type details needed for Holiday OT. The holiday list
        is taken from the Employee, or from the employee's default Shift Type when not set."""
        employees = list({row.employee for row in rows})
        employee_details = frappe.get_all(
            "Employee",
            filters=[["name", "in", employees]],
            fields=["name", "holiday_list", "default_shift"],
        )
        default_shift_by_employee = {
            employee.name: employee.default_shift for employee in employee_details
        }

        shift_names = {row.shift for row in rows if row.shift}
        shift_names.update(
            shift for shift in default_shift_by_employee.values() if shift
        )
        shift_type_by_name = {}
        if shift_names:
            shift_type_by_name = {
                shift_type.name: shift_type
                for shift_type in frappe.get_all(
                    "Shift Type",
                    filters=[["name", "in", list(shift_names)]],
                    fields=[
                        "name",
                        "holiday_list",
                        "start_time",
                        "end_time",
                        "working_hours_threshold_for_half_day",
                        "working_hours_threshold_for_absent",
                    ],
                )
            }

        holiday_list_by_employee = {}
        for employee in employee_details:
            default_shift = shift_type_by_name.get(employee.default_shift)
            holiday_list = employee.holiday_list or (
                default_shift.holiday_list if default_shift else None
            )
            if holiday_list:
                holiday_list_by_employee[employee.name] = holiday_list

        holiday_dates = set()
        if holiday_list_by_employee:
            dates = list({self.get_ot_row_attendance_date(row) for row in rows})
            holidays = frappe.get_all(
                "Holiday",
                filters=[
                    ["parent", "in", list(set(holiday_list_by_employee.values()))],
                    ["parenttype", "=", "Holiday List"],
                    ["holiday_date", "in", dates],
                ],
                fields=["parent", "holiday_date"],
            )
            holiday_dates_by_list = {
                (holiday.parent, getdate(holiday.holiday_date)) for holiday in holidays
            }
            for row in rows:
                attendance_date = self.get_ot_row_attendance_date(row)
                holiday_list = holiday_list_by_employee.get(row.employee)
                if (holiday_list, attendance_date) in holiday_dates_by_list:
                    holiday_dates.add((row.employee, attendance_date))

        return {
            "holiday_dates": holiday_dates,
            "default_shift_by_employee": default_shift_by_employee,
            "shift_type_by_name": shift_type_by_name,
        }

    def validate_ot_time_window(self, rows):
        """Validate the From Time and To Time of the given OT Details rows and throw all errors together."""
        rows = [row for row in rows if row.from_time or row.to_time]
        if not rows:
            return

        errors_by_row = {}
        valid_rows = []
        for row in rows:
            error = self.get_ot_time_range_error(row)
            if error:
                errors_by_row[row.idx] = error
            else:
                valid_rows.append(row)

        shift_by_employee_date = get_current_shift_by_employee_date(
            {
                (row.employee, self.get_ot_row_attendance_date(row))
                for row in valid_rows
                if row.employee
            }
        )
        checkin_times_by_employee = self.get_checkin_times_inside_ot_rows(
            [row for row in valid_rows if row.work_location == "Office"]
        )

        for row in valid_rows:
            error = self.get_ot_time_conflict_error(
                row,
                shift_by_employee_date.get(
                    (row.employee, self.get_ot_row_attendance_date(row))
                ),
                checkin_times_by_employee,
            )
            if error:
                errors_by_row[row.idx] = error

        errors = [errors_by_row[idx] for idx in sorted(errors_by_row)]
        errors.extend(self.get_overlapping_ot_row_errors(valid_rows))
        if errors:
            frappe.throw("<br>".join(errors), title=_("Invalid OT Time"))

    def get_ot_row_attendance_date(self, row):
        return getdate(row.attendance_date or self.date)

    def get_ot_time_range_error(self, row):
        if not row.work_location:
            return _("Row {0}: Please select Work Location.").format(row.idx)

        if not (row.from_time and row.to_time):
            return _("Row {0}: Enter both From Time and To Time").format(row.idx)

        from_time = get_datetime(row.from_time)
        to_time = get_datetime(row.to_time)
        attendance_date = self.get_ot_row_attendance_date(row)

        if to_time <= from_time:
            return _("Row {0}: To Time must be after From Time.").format(row.idx)

        if getdate(from_time) != attendance_date:
            return _("Row {0}: From Time must be on the Attendance Date {1}.").format(
                row.idx, frappe.format(attendance_date, "Date")
            )

        if getdate(to_time) not in (
            attendance_date,
            getdate(add_days(attendance_date, 1)),
        ):
            return _(
                "Row {0}: To Time must be on the Attendance Date {1} or the next day."
            ).format(row.idx, frappe.format(attendance_date, "Date"))

        duration = to_time - from_time
        if duration < datetime.timedelta(minutes=30):
            return _("Row {0}: OT time must be at least 30 minutes").format(row.idx)

        if duration >= datetime.timedelta(hours=24):
            return _("Row {0}: OT time must be less than 24 hours").format(row.idx)

    def get_ot_time_conflict_error(self, row, shift, checkin_times_by_employee):
        from_time = get_datetime(row.from_time)
        to_time = get_datetime(row.to_time)

        ot_duration = to_time - from_time
        if not row.weekly_off and is_remote_ot_row_without_attendance(row):
            if get_timedelta(row.allowed_ot) > ot_duration:
                return _(
                    "Row {0}: Allowed OT cannot be greater than the OT time entered ({1})"
                ).format(row.idx, str(ot_duration))
            return

        is_shift_overlap = (
            shift and to_time > shift.start_datetime and from_time < shift.end_datetime
        )
        if is_shift_overlap and not row.weekly_off:
            return _(
                "Row {0}: OT time must be before the shift starts ({1}) or after it ends ({2})"
            ).format(
                row.idx,
                frappe.format(shift.start_datetime, "Datetime"),
                frappe.format(shift.end_datetime, "Datetime"),
            )

        punches_inside_ot_time = sorted(
            checkin_time
            for checkin_time in checkin_times_by_employee.get(row.employee, [])
            if from_time < checkin_time < to_time
        )
        if row.work_location == "Office" and punches_inside_ot_time:
            return _(
                "Row {0}: Employee {1} already has punches at {2}, which fall inside the OT time {3} to {4}. OT is taken from those punches, so leave From Time and To Time empty."
            ).format(
                row.idx,
                row.employee,
                ", ".join(
                    frappe.format(punch_time, "Datetime")
                    for punch_time in punches_inside_ot_time
                ),
                frappe.format(from_time, "Datetime"),
                frappe.format(to_time, "Datetime"),
            )

        # Holiday OT is a full or half day of the shift, so Allowed OT is not limited by the OT time.
        if row.weekly_off:
            return

        if row.in_checkin or row.out_checkin:
            # The window is already added to the Attendance, so Attn OT Hrs includes it along with punch OT.
            if get_timedelta(row.allowed_ot) > max(
                ot_duration, get_timedelta(row.attn_ot_hrs)
            ):
                return _(
                    "Row {0}: Allowed OT cannot be greater than Attendance OT Hours."
                ).format(row.idx)
            return

        eligible_ot_end = self.get_eligible_ot_end_datetime(row, shift)
        if (
            eligible_ot_end
            and to_time > shift.end_datetime
            and from_time < eligible_ot_end
        ):
            return _(
                "Row {0}: OT time must not overlap the existing eligible OT from {1} to {2}"
            ).format(
                row.idx,
                frappe.format(shift.end_datetime, "Datetime"),
                frappe.format(eligible_ot_end, "Datetime"),
            )

        max_allowed_ot = ot_duration
        if row.allow:
            max_allowed_ot += get_timedelta(row.attn_ot_hrs) or datetime.timedelta(0)

        if get_timedelta(row.allowed_ot) > max_allowed_ot:
            return _(
                "Row {0}: Allowed OT cannot be greater than the OT time entered plus Attendance OT Hours ({1})"
            ).format(row.idx, str(max_allowed_ot))

    def get_eligible_ot_end_datetime(self, row, shift):
        """Return the Last Out datetime of the punch OT after the shift, or None when the row has no
        eligible OT."""
        if not (shift and row.last_out and get_timedelta(row.attn_ot_hrs)):
            return None

        last_out = datetime.datetime.combine(
            getdate(shift.end_datetime), get_time(row.last_out)
        )
        if last_out < shift.end_datetime:
            last_out += datetime.timedelta(days=1)

        # A Last Out more than 12 hours after the shift end means the employee left before the shift ended.
        if last_out - shift.end_datetime > datetime.timedelta(hours=12):
            return None

        return last_out

    def get_checkin_times_inside_ot_rows(self, rows):
        """Return the checkin times of each employee between the earliest From Time and the latest To Time
        of the given rows, leaving out the checkins created by this OT Request."""
        rows = [row for row in rows if row.employee]
        if not rows:
            return {}

        own_checkins = {
            name
            for row in self.ot_details
            for name in (row.in_checkin, row.out_checkin)
            if name
        }
        checkin_times_by_employee = {}
        for checkin in frappe.get_all(
            "Employee Checkin",
            filters=[
                ["employee", "in", list({row.employee for row in rows})],
                ["time", ">", min(get_datetime(row.from_time) for row in rows)],
                ["time", "<", max(get_datetime(row.to_time) for row in rows)],
            ],
            fields=["name", "employee", "time"],
        ):
            if checkin.name not in own_checkins:
                checkin_times_by_employee.setdefault(checkin.employee, []).append(
                    get_datetime(checkin.time)
                )

        return checkin_times_by_employee

    def get_overlapping_ot_row_errors(self, rows):
        rows_by_employee = {}
        for row in rows:
            if row.employee:
                rows_by_employee.setdefault(row.employee, []).append(row)

        errors = []
        for employee_rows in rows_by_employee.values():
            for index, row in enumerate(employee_rows):
                for other_row in employee_rows[index + 1 :]:
                    if self.is_time_overlapping(row, other_row):
                        errors.append(
                            _(
                                "Row {0} and Row {1}: OT time overlaps for Employee {2}."
                            ).format(row.idx, other_row.idx, row.employee)
                        )
        return errors

    def validate_employees_eligible_for_ot(self):
        allowed_employees = {
            row.employee for row in self.ot_details if row.employee and row.allow
        }
        if not allowed_employees:
            return

        not_eligible = frappe.get_all(
            "Employee",
            filters={
                "name": ["in", list(allowed_employees)],
                "product_incentive_applicable": 0,
            },
            pluck="name",
        )
        if not_eligible:
            frappe.throw(
                _(
                    "OT cannot be allowed for the following employees because Product Incentive Applicable is not enabled in their Employee record: {0}"
                ).format(", ".join(not_eligible)),
                title=_("Employees Not Eligible for OT"),
            )

    def is_time_overlapping(self, row, other_row):
        return get_datetime(row.from_time) < get_datetime(
            other_row.to_time
        ) and get_datetime(other_row.from_time) < get_datetime(row.to_time)

    def before_update_after_submit(self):
        if self.ot_details:
            self.validate_ot_attendance_details()
        self.validate_order_request_rows_after_submit()

        doc_before_save = self.get_doc_before_save()
        state_changed = (
            not doc_before_save
            or doc_before_save.get("workflow_state") != self.workflow_state
        )

        if self.workflow_state == "Verify OT" and state_changed and not self.ot_details:
            frappe.throw(_("Please run Search to fetch OT details before verifying."))

        self.reverse_checkins_for_changed_ot_rows()

        if self.workflow_state == "Create OT":
            self.create_checkins_from_ot_details()
            self.create_ot_logs()
            frappe.msgprint(_("Records Updated"))

    def validate_order_request_rows_after_submit(self):
        if self.flags.from_ot_search:
            return

        doc_before_save = self.get_doc_before_save()
        if not doc_before_save:
            return

        existing_rows = {row.name for row in doc_before_save.order_request}
        has_new_rows = any(row.name not in existing_rows for row in self.order_request)

        if has_new_rows and not user_has_any_role(HR_ROLES):
            frappe.throw(_("Only HR can add employees after approval."))

    def create_checkins_from_ot_details(self):
        """Create IN/OUT checkins from the OT Details From/To Time.

        Working day rows also update the employee's Attendance. OD/WFH rows of employees without
        Attendance, and weekly off and holiday rows, only get checkins, since their OT is paid through
        the OT Log without Attendance.
        """
        from gke_customization.gke_hrms.attendance_flags import (
            flag_punch_errors_for_attendances,
        )

        self.flags.absent_ot_row_indexes = set()
        rows = [
            row
            for row in self.ot_details
            if row.from_time
            and row.to_time
            and is_ot_row_allowed(row)
            and not (row.in_checkin or row.out_checkin)
        ]
        if not rows:
            return

        self.validate_ot_time_window(rows)
        holiday_rows = [row for row in rows if row.weekly_off]
        working_day_rows = [row for row in rows if not row.weekly_off]

        attendance_by_employee_date = {}
        rows_without_attendance = []
        if working_day_rows:
            attendance_by_employee_date = self.get_attendance_for_ot_rows(
                working_day_rows
            )
            rows_without_attendance = [
                row
                for row in working_day_rows
                if (row.employee, getdate(row.attendance_date))
                not in attendance_by_employee_date
            ]
            working_day_rows = self.skip_absent_ot_rows(
                [row for row in working_day_rows if row not in rows_without_attendance],
                attendance_by_employee_date,
            )

        if not (holiday_rows or working_day_rows or rows_without_attendance):
            return

        existing_checkins = self.get_existing_checkins_for_ot_rows(
            holiday_rows + working_day_rows + rows_without_attendance
        )

        save_point = "ot_details_checkin"
        frappe.db.savepoint(save_point)

        try:
            for row in holiday_rows:
                self.create_checkins_only_for_ot_row(row, existing_checkins)

            updated_attendance_names = set()
            for row in working_day_rows:
                updated_attendance = self.create_checkins_for_working_day_ot_row(
                    row, existing_checkins, attendance_by_employee_date
                )
                if updated_attendance:
                    updated_attendance_names.add(updated_attendance)

            for row in rows_without_attendance:
                self.create_checkins_only_for_ot_row(row, existing_checkins)

            if working_day_rows:
                self.recalculate_ot_hours_for_ot_rows(
                    working_day_rows, attendance_by_employee_date
                )

            if updated_attendance_names:
                # The IN time may have changed, so recheck the punches already linked too.
                flag_punch_errors_for_attendances(list(updated_attendance_names))

        except Exception:
            frappe.db.rollback(save_point=save_point)
            frappe.log_error(
                title=_("Error in creating checkins from OT Details"),
                message=frappe.get_traceback(),
                reference_doctype=self.doctype,
                reference_name=self.name,
            )
            raise

    def get_or_create_ot_row_checkins(self, row, existing_checkins):
        """Return the IN/OUT checkin names for the row's OT window and the names that were newly created."""
        in_time = get_datetime(row.from_time).replace(microsecond=0)
        out_time = get_datetime(row.to_time).replace(microsecond=0)

        new_checkin_ids = []
        checkin_names = {}
        for log_type, checkin_time in (("IN", in_time), ("OUT", out_time)):
            key = (row.employee, checkin_time, log_type)
            checkin_name = existing_checkins.get(key)
            if not checkin_name:
                checkin_name = self._create_employee_checkin(
                    row.employee, checkin_time, log_type
                )
                existing_checkins[key] = checkin_name
                new_checkin_ids.append(checkin_name)
            checkin_names[log_type] = checkin_name

        row.in_checkin = (
            checkin_names["IN"] if checkin_names["IN"] in new_checkin_ids else None
        )
        row.out_checkin = (
            checkin_names["OUT"] if checkin_names["OUT"] in new_checkin_ids else None
        )
        return in_time, out_time, new_checkin_ids

    def create_checkins_only_for_ot_row(self, row, existing_checkins):
        in_time, out_time, _new_checkin_ids = self.get_or_create_ot_row_checkins(
            row, existing_checkins
        )
        row.attendance = None
        row.first_in = in_time.strftime("%H:%M:%S")
        row.last_out = out_time.strftime("%H:%M:%S")

    def create_checkins_for_working_day_ot_row(
        self, row, existing_checkins, attendance_by_employee_date
    ):
        """Create the checkins of the row and return the attendance name if the attendance was updated."""
        attendance = attendance_by_employee_date[
            (row.employee, getdate(row.attendance_date))
        ]
        in_time, out_time, new_checkin_ids = self.get_or_create_ot_row_checkins(
            row, existing_checkins
        )

        updated_attendance = None
        if new_checkin_ids:
            # A reused punch means part of this window is already counted, so add hours only for a new pair.
            ot_duration_hours = (
                time_diff_in_hours(out_time, in_time)
                if len(new_checkin_ids) == 2
                else 0
            )
            updated_attendance = self._update_existing_attendance(
                attendance,
                in_time,
                out_time,
                new_checkin_ids,
                ot_duration_hours,
            )

        row.attendance = attendance.name
        if attendance.in_time:
            row.first_in = get_datetime(attendance.in_time).strftime("%H:%M:%S")
        if attendance.out_time:
            row.last_out = get_datetime(attendance.out_time).strftime("%H:%M:%S")

        return updated_attendance

    def get_attendance_for_ot_rows(self, rows):
        employees = list({row.employee for row in rows})
        attendance_dates = list({getdate(row.attendance_date) for row in rows})

        attendance_list = frappe.get_all(
            "Attendance",
            filters=[
                ["employee", "in", employees],
                ["attendance_date", "in", attendance_dates],
                ["docstatus", "=", 1],
            ],
            fields=[
                "name",
                "employee",
                "attendance_date",
                "shift",
                "in_time",
                "out_time",
                "working_hours",
                "status",
            ],
        )
        attendance_by_employee_date = {
            (attendance.employee, getdate(attendance.attendance_date)): attendance
            for attendance in attendance_list
        }

        missing = [
            _(
                "Row {0}: No submitted Attendance for Employee <b>{1}</b> on <b>{2}</b>"
            ).format(row.idx, row.employee, frappe.format(row.attendance_date, "Date"))
            for row in rows
            if (row.employee, getdate(row.attendance_date))
            not in attendance_by_employee_date
            and row.work_location not in ("OD", "WFH")
        ]
        if missing:
            frappe.throw("<br>".join(missing), title=_("Attendance Not Found"))

        return attendance_by_employee_date

    def skip_absent_ot_rows(self, rows, attendance_by_employee_date):
        """Leave out rows whose Attendance is Absent or On Leave, so no checkins or OT Log are created for them."""
        messages = []
        rows_to_process = []

        for row in rows:
            attendance = attendance_by_employee_date[
                (row.employee, getdate(row.attendance_date))
            ]
            if attendance.status in ("Absent", "On Leave"):
                self.flags.absent_ot_row_indexes.add(row.idx)
                messages.append(
                    _(
                        "Row {0}: Employee <b>{1}</b> is {2} on <b>{3}</b>, OT cannot be created."
                    ).format(
                        row.idx,
                        row.employee,
                        _(attendance.status),
                        frappe.format(row.attendance_date, "Date"),
                    )
                )
            else:
                rows_to_process.append(row)

        if messages:
            frappe.msgprint(
                "<br>".join(messages),
                title=_("OT Skipped for Absent Employees"),
                indicator="orange",
            )

        return rows_to_process

    def get_existing_checkins_for_ot_rows(self, rows):
        employees = list({row.employee for row in rows})
        checkin_times = list(
            {get_datetime(row.from_time).replace(microsecond=0) for row in rows}
            | {get_datetime(row.to_time).replace(microsecond=0) for row in rows}
        )

        checkins = frappe.get_all(
            "Employee Checkin",
            filters=[["employee", "in", employees], ["time", "in", checkin_times]],
            fields=["name", "employee", "time", "log_type"],
        )
        return {
            (
                checkin.employee,
                get_datetime(checkin.time).replace(microsecond=0),
                checkin.log_type,
            ): checkin.name
            for checkin in checkins
        }

    def recalculate_ot_hours_for_ot_rows(self, rows, attendance_by_employee_date):
        """Set Attn OT Hrs and Allowed OT from the Attendance in/out against the shift, the same way
        OT Allowance Entry calculates them."""
        shifts = list(
            {
                attendance.shift
                for attendance in attendance_by_employee_date.values()
                if attendance.shift
            }
        )
        if not shifts:
            return

        shift_types = {
            shift_type.name: shift_type
            for shift_type in frappe.get_all(
                "Shift Type",
                filters={"name": ["in", shifts]},
                fields=["name", "start_time", "end_time"],
            )
        }
        personal_out_logs = self.get_personal_out_logs_for_ot_rows(rows)

        for row in rows:
            if row.work_location in ("WFH", "OD"):
                continue

            attendance_date = getdate(row.attendance_date)
            attendance = attendance_by_employee_date[(row.employee, attendance_date)]
            shift_type = shift_types.get(attendance.shift)
            if not (shift_type and attendance.in_time and attendance.out_time):
                continue

            in_time = get_datetime(attendance.in_time)
            out_time = get_datetime(attendance.out_time)
            start_time = get_timedelta(shift_type.start_time)
            end_time = get_timedelta(shift_type.end_time)

            shift_date = get_datetime(getdate(in_time))
            shift_start = shift_date + start_time
            shift_end = shift_date + end_time
            if end_time < start_time:
                shift_end += datetime.timedelta(days=1)

            ot_seconds = max((out_time - shift_end).total_seconds(), 0) + max(
                (shift_start - in_time).total_seconds(), 0
            )
            ot_seconds -= self.get_personal_out_seconds_after_shift(
                personal_out_logs.get((row.employee, attendance_date), []), shift_end
            )

            if ot_seconds < 30 * 60:
                ot_seconds = 0
            elif ot_seconds > 86399:
                continue

            ot_hours = str(datetime.timedelta(seconds=int(ot_seconds)))
            row.attn_ot_hrs = ot_hours
            if not (row.from_time or row.to_time):
                row.allowed_ot = ot_hours

    def get_personal_out_logs_for_ot_rows(self, rows):
        personal_out_logs = {}
        for log in frappe.get_all(
            "Personal Out Log",
            filters=[
                ["employee", "in", list({row.employee for row in rows})],
                ["date", "in", list({getdate(row.attendance_date) for row in rows})],
                ["is_cancelled", "=", 0],
            ],
            fields=["employee", "date", "out_time", "in_time"],
        ):
            personal_out_logs.setdefault((log.employee, getdate(log.date)), []).append(
                log
            )

        return personal_out_logs

    def get_personal_out_seconds_after_shift(self, personal_out_logs, shift_end):
        """Personal out time that ends after the shift end, counted only from the shift end onwards."""
        shift_end_time = get_timedelta(shift_end.strftime("%H:%M:%S"))
        total_seconds = 0
        for log in personal_out_logs:
            if not (log.in_time and log.out_time):
                continue

            returned_at = get_timedelta(log.in_time)
            if returned_at <= shift_end_time:
                continue

            left_at = max(get_timedelta(log.out_time), shift_end_time)
            total_seconds += (returned_at - left_at).total_seconds()

        return total_seconds

    def create_ot_logs(self):
        """Sync OT Logs with the OT Details rows, the same way OT Allowance Entry does."""
        rows_to_remove = [
            row for row in self.ot_details if row.ot_log and not is_ot_row_allowed(row)
        ]
        linked_rows = [
            row for row in self.ot_details if row.ot_log and is_ot_row_allowed(row)
        ]
        absent_row_indexes = self.flags.absent_ot_row_indexes or set()

        frappe.flags.in_ot_auto_sync = True
        try:
            self.remove_disallowed_ot_logs(rows_to_remove)
            self.update_linked_ot_logs(linked_rows)
            self.create_or_link_ot_logs(
                [
                    row
                    for row in self.ot_details
                    if not row.ot_log
                    and is_ot_row_allowed(row)
                    and row.idx not in absent_row_indexes
                    and not is_ot_log_created_on_attendance_submit(row)
                ]
            )
        finally:
            frappe.flags.in_ot_auto_sync = False

    def remove_disallowed_ot_logs(self, rows):
        if not rows:
            return

        ot_log_names = list({row.ot_log for row in rows})

        # Clear this request's saved links first, otherwise delete_doc finds them and raises LinkExistsError.
        OTDetails = frappe.qb.DocType("OT Details")
        (
            frappe.qb.update(OTDetails)
            .set(OTDetails.ot_log, None)
            .where(OTDetails.parenttype == self.doctype)
            .where(OTDetails.parent == self.name)
            .where(OTDetails.ot_log.isin(ot_log_names))
        ).run()

        existing_ot_logs = set(
            frappe.get_all(
                "OT Log", filters={"name": ["in", ot_log_names]}, pluck="name"
            )
        )
        for ot_log_name in ot_log_names:
            if ot_log_name in existing_ot_logs:
                self.delete_or_cancel_ot_log(ot_log_name)

        for row in rows:
            row.ot_log = None

    def delete_or_cancel_ot_log(self, ot_log_name):
        """Delete the OT Log. If another document still links to it, mark it cancelled instead."""
        save_point = "ot_request_delete_ot_log"
        frappe.db.savepoint(save_point)
        try:
            frappe.delete_doc("OT Log", ot_log_name, ignore_permissions=True)
        except frappe.LinkExistsError:
            frappe.db.rollback(save_point=save_point)
            frappe.clear_last_message()

            ot_log = frappe.get_doc("OT Log", ot_log_name)
            ot_log.is_cancelled = 1
            ot_log.save(ignore_permissions=True)
            ot_log.update_monthly_in_out_log()
            frappe.msgprint(_("OT Log {0} cancelled").format(ot_log_name))
        else:
            frappe.msgprint(_("OT Log {0} deleted").format(ot_log_name))

    def update_linked_ot_logs(self, rows):
        if not rows:
            return

        ot_logs = {
            ot_log.name: ot_log
            for ot_log in frappe.get_all(
                "OT Log",
                filters={
                    "name": ["in", list({row.ot_log for row in rows})],
                    "is_cancelled": 0,
                },
                fields=[
                    "name",
                    "attn_ot_hrs",
                    "allow",
                    "allowed_ot",
                    "remarks",
                    "weekly_off",
                    "first_in",
                    "last_out",
                    "attendance",
                    "ot_request",
                    "is_system_generated",
                ],
            )
        }

        for row in rows:
            ot_log = ot_logs.get(row.ot_log)
            if not ot_log:
                # The linked OT Log was removed or cancelled outside this request, so create a new one.
                row.ot_log = None
                continue

            if ot_log.is_system_generated and not ot_log.ot_request:
                # Search linked an automatic OT Log, so it now moves to this request.
                self.update_existing_ot_log(ot_log.name, row)
                continue

            if not self.is_ot_log_changed(ot_log, row):
                continue

            ot_log_doc = frappe.get_doc("OT Log", ot_log.name)
            ot_log_doc.update(
                {
                    "attn_ot_hrs": row.attn_ot_hrs,
                    "allow": row.allow,
                    "allowed_ot": row.allowed_ot,
                    "remarks": row.remarks,
                    "weekly_off": row.weekly_off,
                    "first_in": row.first_in,
                    "last_out": row.last_out,
                    "attendance": row.attendance,
                }
            )
            ot_log_doc.save(ignore_permissions=True)
            ot_log_doc.update_monthly_in_out_log()

    def is_ot_log_changed(self, ot_log, row):
        return (
            cint(ot_log.allow) != cint(row.allow)
            or get_timedelta(ot_log.attn_ot_hrs) != get_timedelta(row.attn_ot_hrs)
            or get_timedelta(ot_log.allowed_ot) != get_timedelta(row.allowed_ot)
            or (ot_log.remarks or "") != (row.remarks or "")
            or cint(ot_log.weekly_off) != cint(row.weekly_off)
            or get_timedelta(ot_log.first_in) != get_timedelta(row.first_in)
            or get_timedelta(ot_log.last_out) != get_timedelta(row.last_out)
            or (ot_log.attendance or "") != (row.attendance or "")
        )

    def create_or_link_ot_logs(self, rows):
        if not rows:
            return

        existing_logs = {}
        for log in frappe.get_all(
            "OT Log",
            filters=[
                ["employee", "in", list({row.employee for row in rows})],
                ["attendance_date", "in", list({row.attendance_date for row in rows})],
                ["is_cancelled", "=", 0],
            ],
            fields=[
                "name",
                "employee",
                "attendance_date",
                "is_system_generated",
                "ot_request",
            ],
        ):
            existing_logs[(log.employee, getdate(log.attendance_date))] = log

        skipped_rows = []
        for row in rows:
            existing_log = existing_logs.get(
                (row.employee, getdate(row.attendance_date))
            )

            if not existing_log:
                row.ot_log = self.create_ot_log(row)
            elif existing_log.is_system_generated or existing_log.ot_request:
                # A log from an earlier OT Request is extended by this one, so it moves to this request.
                self.update_existing_ot_log(existing_log.name, row)
                row.ot_log = existing_log.name
            else:
                skipped_rows.append(row.idx)

        if skipped_rows:
            frappe.msgprint(
                _(
                    "OT Log was not created for rows {0} because a manual OT Log already exists."
                ).format(", ".join(str(idx) for idx in skipped_rows))
            )

    def create_ot_log(self, row):
        ot_log = frappe.new_doc("OT Log")
        ot_log.update(
            {
                "employee": row.employee,
                "employee_name": row.employee_name,
                "attendance_date": row.attendance_date,
                "attn_ot_hrs": row.attn_ot_hrs,
                "allow": row.allow,
                "allowed_ot": row.allowed_ot,
                "first_in": row.first_in,
                "last_out": row.last_out,
                "attendance": row.attendance,
                "remarks": row.remarks,
                "weekly_off": row.weekly_off,
                "company": row.company or self.company,
                "department": row.department,
                "branch": row.branch,
                "designation": row.designation,
                "is_system_generated": 0,
                "ot_request": self.name,
            }
        )
        ot_log.insert(ignore_permissions=True)
        return ot_log.name

    def update_existing_ot_log(self, ot_log_name, row):
        ot_log = frappe.get_doc("OT Log", ot_log_name)
        ot_log.update(
            {
                "attn_ot_hrs": row.attn_ot_hrs,
                "allow": row.allow,
                "allowed_ot": row.allowed_ot,
                "remarks": row.remarks,
                "weekly_off": row.weekly_off,
                "first_in": row.first_in,
                "last_out": row.last_out,
                "attendance": row.attendance,
                "ot_request": self.name,
                "is_system_generated": 0,
            }
        )
        ot_log.save(ignore_permissions=True)
        ot_log.update_monthly_in_out_log()

    def before_insert(self):
        if self.amended_from:
            self.ot_details = []

    def on_cancel(self):
        self.delete_checkins_from_ot_details()

        ot_logs = frappe.get_all(
            "OT Log", filters={"ot_request": self.name, "is_cancelled": 0}, pluck="name"
        )
        for ot_log_name in ot_logs:
            ot_log = frappe.get_doc("OT Log", ot_log_name)
            ot_log.is_cancelled = 1
            ot_log.save(ignore_permissions=True)
            ot_log.update_monthly_in_out_log()

    def delete_checkins_from_ot_details(self):
        rows_with_checkins = [
            row for row in self.ot_details if row.in_checkin or row.out_checkin
        ]
        self.delete_ot_row_checkins(rows_with_checkins)

    def reverse_checkins_for_changed_ot_rows(self):
        """Remove the checkins of rows whose From Time or To Time changed, or that were removed, so the
        next Create OT creates them again with the new times."""
        doc_before_save = self.get_doc_before_save()
        if not doc_before_save:
            return

        current_rows = {row.name: row for row in self.ot_details}
        changed_rows = []
        for previous_row in doc_before_save.get("ot_details", []):
            if not (previous_row.in_checkin or previous_row.out_checkin):
                continue

            row = current_rows.get(previous_row.name)
            if row and not self.is_ot_time_changed(row, previous_row):
                continue

            changed_rows.append(previous_row)
            if row:
                row.in_checkin = None
                row.out_checkin = None

        if not changed_rows:
            return

        self.delete_ot_row_checkins(changed_rows)

        changed_employee_dates = {
            (previous_row.employee, getdate(previous_row.attendance_date))
            for previous_row in changed_rows
        }
        self.refresh_ot_rows_from_attendance(
            [
                row
                for row in self.ot_details
                if (row.employee, getdate(row.attendance_date))
                in changed_employee_dates
            ]
        )

    def refresh_ot_rows_from_attendance(self, rows):
        """Set Attendance, First In, Last Out, Attn OT Hrs and Allowed OT on the given rows from their
        submitted Attendance."""
        if not rows:
            return

        attendance_list = frappe.get_all(
            "Attendance",
            filters=[
                ["employee", "in", list({row.employee for row in rows})],
                [
                    "attendance_date",
                    "in",
                    list({getdate(row.attendance_date) for row in rows}),
                ],
                ["docstatus", "=", 1],
            ],
            fields=[
                "name",
                "employee",
                "attendance_date",
                "shift",
                "in_time",
                "out_time",
            ],
        )
        attendance_by_employee_date = {
            (attendance.employee, getdate(attendance.attendance_date)): attendance
            for attendance in attendance_list
        }

        rows_with_attendance = []
        for row in rows:
            attendance = attendance_by_employee_date.get(
                (row.employee, getdate(row.attendance_date))
            )
            if not attendance:
                continue

            row.attendance = attendance.name
            row.first_in = (
                get_datetime(attendance.in_time).strftime("%H:%M:%S")
                if attendance.in_time
                else None
            )
            row.last_out = (
                get_datetime(attendance.out_time).strftime("%H:%M:%S")
                if attendance.out_time
                else None
            )
            rows_with_attendance.append(row)

        self.recalculate_ot_hours_for_ot_rows(
            rows_with_attendance, attendance_by_employee_date
        )

    def is_ot_time_changed(self, row, previous_row):
        if not row.from_time or not row.to_time:
            return True

        return get_datetime(row.from_time) != get_datetime(
            previous_row.from_time
        ) or get_datetime(row.to_time) != get_datetime(previous_row.to_time)

    def delete_ot_row_checkins(self, rows):
        """Delete the checkins created from the given OT Details rows and remove their OT duration from the
        linked Attendance. Checkins still linked in another submitted OT Request are only unlinked."""
        linked_checkins = [
            name for row in rows for name in (row.in_checkin, row.out_checkin) if name
        ]
        if not linked_checkins:
            return

        checkins_used_by_other_requests = self.get_checkins_linked_in_other_ot_requests(
            linked_checkins
        )
        checkin_names = []
        ot_hours_by_attendance = {}
        for row in rows:
            row_checkins = [name for name in (row.in_checkin, row.out_checkin) if name]
            if not row_checkins:
                continue

            if checkins_used_by_other_requests.intersection(row_checkins):
                checkin_names.extend(
                    name
                    for name in row_checkins
                    if name not in checkins_used_by_other_requests
                )
                continue

            checkin_names.extend(row_checkins)
            # Hours were added only when both checkins were created, so subtract them only in that case.
            if (
                row.attendance
                and row.from_time
                and row.to_time
                and row.in_checkin
                and row.out_checkin
            ):
                ot_hours_by_attendance[row.attendance] = ot_hours_by_attendance.get(
                    row.attendance, 0
                ) + time_diff_in_hours(row.to_time, row.from_time)

        # Clear the saved links first, otherwise the link check blocks deleting the checkins.
        OTDetails = frappe.qb.DocType("OT Details")
        (
            frappe.qb.update(OTDetails)
            .set(OTDetails.in_checkin, None)
            .set(OTDetails.out_checkin, None)
            .where(OTDetails.parenttype == self.doctype)
            .where(OTDetails.parent == self.name)
            .where(OTDetails.name.isin([row.name for row in rows]))
        ).run()

        if checkin_names:
            existing_checkins = frappe.get_all(
                "Employee Checkin",
                filters={"name": ["in", checkin_names]},
                pluck="name",
            )
            for checkin_name in existing_checkins:
                frappe.delete_doc(
                    "Employee Checkin", checkin_name, ignore_permissions=True
                )

        self.restore_attendance_after_checkin_delete(ot_hours_by_attendance)

    def get_checkins_linked_in_other_ot_requests(self, checkin_names):
        """Return the checkins that rows of other submitted OT Requests also link to."""
        shared_rows = frappe.get_all(
            "OT Details",
            filters=[
                ["parenttype", "=", self.doctype],
                ["parent", "!=", self.name],
                ["docstatus", "=", 1],
            ],
            or_filters=[
                ["in_checkin", "in", checkin_names],
                ["out_checkin", "in", checkin_names],
            ],
            fields=["in_checkin", "out_checkin"],
        )
        requested_checkins = set(checkin_names)
        return {
            checkin
            for row in shared_rows
            for checkin in (row.in_checkin, row.out_checkin)
            if checkin in requested_checkins
        }

    def restore_attendance_after_checkin_delete(self, ot_hours_by_attendance):
        """Subtract the removed OT hours from the Attendance working hours and set in/out to the first and
        last remaining punch inside the shift window. Attendance without any remaining punch keeps its
        in/out times."""
        if not ot_hours_by_attendance:
            return

        attendance_list = frappe.get_all(
            "Attendance",
            filters={"name": ["in", list(ot_hours_by_attendance)]},
            fields=["name", "employee", "attendance_date", "working_hours"],
        )
        checkin_times_by_attendance = self.get_remaining_checkin_times_by_attendance(
            attendance_list
        )

        for attendance in attendance_list:
            values = {
                "working_hours": flt(
                    max(
                        0,
                        (attendance.working_hours or 0)
                        - ot_hours_by_attendance[attendance.name],
                    ),
                    2,
                )
            }
            checkin_times = checkin_times_by_attendance.get(attendance.name)
            if checkin_times:
                values["in_time"] = min(checkin_times)
                values["out_time"] = max(checkin_times)

            frappe.db.set_value("Attendance", attendance.name, values)

    def get_remaining_checkin_times_by_attendance(self, attendance_list):
        """Return the checkin times of each Attendance. Checkins are matched by the employee's shift window,
        since punches of the day are not always linked to the Attendance. Attendance without a shift falls
        back to the linked checkins."""
        shift_by_employee_date = get_current_shift_by_employee_date(
            {
                (attendance.employee, getdate(attendance.attendance_date))
                for attendance in attendance_list
            }
        )

        shift_by_attendance = {}
        attendance_without_shift = []
        for attendance in attendance_list:
            shift = shift_by_employee_date.get(
                (attendance.employee, getdate(attendance.attendance_date))
            )
            if shift:
                shift_by_attendance[attendance.name] = shift
            else:
                attendance_without_shift.append(attendance.name)

        checkin_times_by_attendance = {}
        if shift_by_attendance:
            employee_by_attendance = {
                attendance.name: attendance.employee for attendance in attendance_list
            }
            checkins = frappe.get_all(
                "Employee Checkin",
                filters=[
                    [
                        "employee",
                        "in",
                        list(
                            {
                                employee_by_attendance[name]
                                for name in shift_by_attendance
                            }
                        ),
                    ],
                    [
                        "time",
                        ">=",
                        min(
                            shift.actual_start for shift in shift_by_attendance.values()
                        ),
                    ],
                    [
                        "time",
                        "<=",
                        max(shift.actual_end for shift in shift_by_attendance.values()),
                    ],
                ],
                fields=["employee", "time"],
            )
            for attendance_name, shift in shift_by_attendance.items():
                employee = employee_by_attendance[attendance_name]
                checkin_times = [
                    get_datetime(checkin.time)
                    for checkin in checkins
                    if checkin.employee == employee
                    and shift.actual_start
                    <= get_datetime(checkin.time)
                    <= shift.actual_end
                ]
                if checkin_times:
                    checkin_times_by_attendance[attendance_name] = checkin_times

        if attendance_without_shift:
            for checkin in frappe.get_all(
                "Employee Checkin",
                filters={"attendance": ["in", attendance_without_shift]},
                fields=["attendance", "time"],
            ):
                checkin_times_by_attendance.setdefault(checkin.attendance, []).append(
                    get_datetime(checkin.time)
                )

        return checkin_times_by_attendance


@frappe.whitelist()
def fill_employee_details(department_head, branch=None, gender=None):
    filters = {"reports_to": department_head, "status": "Active"}
    if branch:
        filters["branch"] = branch
    if gender:
        filters["gender"] = gender

    employees = frappe.get_all(
        "Employee", filters=filters, fields=["name", "employee_name"]
    )
    if employees:
        return employees

    frappe.msgprint(_("There is no Employees for Selected Department Head."))
