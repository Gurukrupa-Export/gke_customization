# Copyright (c) 2025, Gurukrupa Export and contributors
# For license information, please see license.txt

from collections import defaultdict
from datetime import datetime, timedelta

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.query_builder import CustomFunction, DocType
from frappe.query_builder.functions import Date, IfNull, Sum, Timestamp
from frappe.utils import (
    get_datetime,
    get_datetime_str,
    get_time,
    get_timedelta,
    getdate,
    time_diff,
)
from hrms.hr.doctype.shift_assignment.shift_assignment import get_employee_shift_timings
from pypika.terms import Case, Interval


class OTAllowanceEntry(Document):
    def autoname(self):
        company_abbr = frappe.db.get_value("Company", self.company, "abbr")
        if company_abbr:
            if self.branch:
                branch_short = self.branch.split("-")[-2]
                series = f"{company_abbr}-{branch_short}-OTA-.#####"
            else:
                series = f"{company_abbr}-OTA-.#####"

            self.name = frappe.model.naming.make_autoname(series)

    def validate(self):
        self.locked_by = frappe.session.user
        if self.workflow_state == "Create OT":
            self.make_ot_logs()
        if self.employee:
            existing = frappe.db.get_all(
                "OT Allowance Entry",
                filters={
                    "from_date": self.from_date,
                    "to_date": self.to_date,
                    "employee": self.employee,
                    "name": ["!=", self.name],
                },
                fields=["name", "locked_by"],
            )

            for entry in existing:
                form_link = f"/app/ot-allowance-entry/{entry.name}"
                frappe.throw(
                    _(
                        "An entry for {0} from {1} to {2} already exists, locked by: <b>{3}</b><br>"
                    ).format(
                        self.employee, self.from_date, self.to_date, entry.locked_by
                    )
                    + f"<a href='{form_link}' target='_blank'>{_('View entry')}</a>"
                )

    def make_ot_logs(self):
        logged_days = self.get_days_with_active_ot_log()
        for log in self.ot_details:
            if not log.allow_excess_ot and get_timedelta(
                log.allowed_ot
            ) > get_timedelta(log.attn_ot_hrs):
                frappe.throw(_("Allowed OT cannot be greater than Attendance OT Hours"))

            if (
                not log.ot_log
                and (log.employee, getdate(log.attendance_date)) in logged_days
            ):
                continue

            create_ot_log(ref_doc=log)
        frappe.msgprint(_("Records Updated"))

    def get_days_with_active_ot_log(self):
        """(employee, date) pairs that already have an uncancelled OT Log,
        such as one created automatically on attendance submit."""
        employees = list(
            {log.employee for log in self.ot_details if not log.ot_log and log.employee}
        )
        if not employees:
            return set()
        dates = [
            getdate(log.attendance_date)
            for log in self.ot_details
            if log.attendance_date
        ]
        active_logs = frappe.get_all(
            "OT Log",
            filters=[
                ["employee", "in", employees],
                ["attendance_date", "between", [min(dates), max(dates)]],
                ["is_cancelled", "=", 0],
            ],
            fields=["employee", "attendance_date"],
        )
        return {(log.employee, getdate(log.attendance_date)) for log in active_logs}

    @frappe.whitelist()
    def get_ot_details(self, from_log=False):
        Attendance = frappe.qb.DocType("Attendance")
        ShiftType = frappe.qb.DocType("Shift Type")
        OTLog = frappe.qb.DocType("OT Log")
        Employee = frappe.qb.DocType("Employee")
        PersonalOutLog = frappe.qb.DocType("Personal Out Log")

        conditions = self.get_conditions(Attendance, Employee, OTLog, from_log)

        To_Seconds = CustomFunction("TIME_TO_SEC", ["date"])
        ifelse = CustomFunction("IF", ["condition", "then", "else"])
        Time_Diff = CustomFunction("TIMEDIFF", ["cur_date", "due_date"])
        Time = CustomFunction("Time", ["time"])
        Sec_To_Time = CustomFunction("SEC_TO_TIME", ["date"])

        shift_start_ts = Timestamp(Date(Attendance.in_time), ShiftType.start_time)
        shift_end_ts = (
            Case()
            .when(
                ShiftType.end_time < ShiftType.start_time,
                Timestamp(
                    Date(Attendance.in_time) + Interval(days=1), ShiftType.end_time
                ),
            )
            .else_(Timestamp(Date(Attendance.in_time), ShiftType.end_time))
        )

        sub_query_personal_out_log = (
            frappe.qb.from_(PersonalOutLog)
            .select(
                IfNull(
                    Sum(
                        To_Seconds(
                            Time_Diff(
                                PersonalOutLog.in_time,  # when they returned (end of personal out)
                                # Clamp: only count portion after shift end
                                Case()
                                .when(
                                    Time(PersonalOutLog.out_time)
                                    < Time(shift_end_ts),  # left before shift end
                                    Time(shift_end_ts),  # start counting from shift end
                                )
                                .else_(
                                    PersonalOutLog.out_time  # left after shift end, count full duration
                                ),
                            )
                        )
                    ),
                    0,
                )
            )
            .where(
                (PersonalOutLog.is_cancelled == 0)
                & (PersonalOutLog.employee == Attendance.employee)
                & (PersonalOutLog.date == Attendance.attendance_date)
                &
                # Personal out must have RETURNED after shift end
                (Time(PersonalOutLog.in_time) > Time(shift_end_ts))
            )
        )

        ot_hours = (
            # Late OT
            ifelse(
                Attendance.out_time > shift_end_ts,
                To_Seconds(Time_Diff(Attendance.out_time, shift_end_ts)),
                0,
            )
            +
            # Early OT
            ifelse(
                shift_start_ts > Attendance.in_time,
                To_Seconds(Time_Diff(shift_start_ts, Attendance.in_time)),
                0,
            )
            - sub_query_personal_out_log
        ).as_("attn_ot_hrs")

        query = (
            frappe.qb.from_(Attendance)
            .left_join(ShiftType)
            .on(Attendance.shift == ShiftType.name)
            .left_join(OTLog)
            .on((OTLog.attendance == Attendance.name) & (OTLog.is_cancelled == 0))
            .left_join(Employee)
            .on(Attendance.employee == Employee.name)
            .select(
                Attendance.name.as_("attendance"),
                Attendance.employee,
                Attendance.employee_name,
                Employee.company,
                Employee.designation,
                Employee.department,
                Employee.branch,
                Employee.old_employee_code,
                Sec_To_Time(ot_hours).as_("attn_ot_hrs"),
                Attendance.shift,
                Attendance.attendance_date,
                Time(Attendance.in_time).as_("first_in"),
                Time(Attendance.out_time).as_("last_out"),
                OTLog.name.as_("ot_log"),
                OTLog.allow,
                OTLog.allowed_ot,
                OTLog.remarks,
            )
            .where(
                (Attendance.docstatus == 1)
                & (
                    (shift_start_ts > Attendance.in_time)
                    | (To_Seconds(Time_Diff(Attendance.out_time, shift_end_ts)) > 0)
                )
            )
        )

        for condition in conditions:
            query = query.where(condition)

        data = query.run(as_dict=True)

        self.ot_details = []

        data = data + self.get_weekoffs_ot(from_log)

        if not data:
            if not frappe.flags.in_ot_auto_sync:
                frappe.msgprint(_("No Records were found for the current filters"))
            return
        data = sorted(data, key=lambda x: x.get("attendance_date"))

        shift_start_times = self.get_shift_start_times(data)
        employee_names = self.get_missing_employee_names(data)

        for row in data:
            if self.branch:
                if row.get("branch") != self.branch:
                    continue

            shift_start = shift_start_times.get(row.get("shift"))

            # If employee came early → FULL early OT must be allowed
            if row.get("first_in") and shift_start and row["first_in"] < shift_start:
                row["allowed_ot"] = row["attn_ot_hrs"]

            # Fallback: if allowed_ot still empty
            if not row.get("allowed_ot"):
                row["allowed_ot"] = row["attn_ot_hrs"]
            if row.get("allowed_ot") < timedelta(
                minutes=30
            ):  # for excluding OT that are less than 30 min
                continue
            if (
                row["allowed_ot"].total_seconds() > 86399
            ):  # OT > 23:59:59 it shows invalid date in ui
                continue

            if not row.get("employee_name"):
                row["employee_name"] = employee_names.get(row.get("employee"))

            # Lookup OT Request Hours (optional)
            row["ot_request_hrs"] = self.get_ot_request_hrs(
                row.get("employee"), row.get("attendance_date")
            )

            self.append("ot_details", row)

    def get_shift_start_times(self, rows):
        shifts = list({row.get("shift") for row in rows if row.get("shift")})
        if not shifts:
            return {}
        shift_types = frappe.get_all(
            "Shift Type",
            filters={"name": ["in", shifts]},
            fields=["name", "start_time"],
        )
        return {shift_type.name: shift_type.start_time for shift_type in shift_types}

    def get_missing_employee_names(self, rows):
        employees = list(
            {
                row.get("employee")
                for row in rows
                if row.get("employee") and not row.get("employee_name")
            }
        )
        if not employees:
            return {}
        employee_records = frappe.get_all(
            "Employee",
            filters={"name": ["in", employees]},
            fields=["name", "employee_name"],
        )
        return {employee.name: employee.employee_name for employee in employee_records}

    def get_ot_request_hrs(self, employee, attendance_date):
        """Fetch ot_hours from Overtime Request Details child table of a submitted OT Request.

        Conditions:
        - Parent OT Request: workflow_state = 'Create Checkin', docstatus = 1 (submitted)
        - Child Overtime Request Details: enable_ot_duration = 1
        - Child: employee_id matches the given employee
        - Child: DATE(work_start_date) matches attendance_date
        """
        if not employee or not attendance_date:
            return None

        OTRequest = frappe.qb.DocType("OT Request")
        OTRequestDetail = frappe.qb.DocType("Overtime Request Details")
        DateFunc = CustomFunction("DATE", ["dt"])

        result = (
            frappe.qb.from_(OTRequestDetail)
            .inner_join(OTRequest)
            .on(OTRequestDetail.parent == OTRequest.name)
            .select(OTRequestDetail.ot_hours)
            .where(
                (OTRequest.docstatus == 1)
                & (OTRequest.workflow_state == "Create Checkin")
                & (OTRequestDetail.enable_ot_duration == 1)
                & (OTRequestDetail.employee_id == employee)
                & (
                    DateFunc(OTRequestDetail.work_start_date)
                    == getdate(attendance_date)
                )
            )
            .limit(1)
            .run(as_dict=True)
        )

        if result:
            return result[0].get("ot_hours")
        return None

    def get_weekoffs_ot(self, from_log=False):
        holidays = self.get_emp_list()
        res = []

        for holiday_list, emp_list in holidays.items():
            holidays_list = frappe.get_all(
                "Holiday",
                {
                    "parent": holiday_list,
                    "holiday_date": [
                        "between",
                        [getdate(self.from_date), getdate(self.to_date)],
                    ],
                },
                ["holiday_date", "weekly_off"],
            )
            for emp in emp_list:
                res += self.get_weekoffs_ot_per_employee(from_log, emp, holidays_list)
        return res

    def get_weekoffs_ot_per_employee(self, from_log=False, emp=None, holidays=None):
        holidays = holidays or []
        res = []
        final_result = []
        for holiday in holidays:
            shift_ass = frappe.db.get_value(
                "Shift Assignment",
                {
                    "employee": emp.name,
                    "start_date": ["<=", holiday.holiday_date],
                    "end_date": [">=", holiday.holiday_date],
                    "docstatus": 1,
                },
                ["name", "shift_type"],
                as_dict=1,
            )
            default_shift = ""

            if shift_ass:
                default_shift = shift_ass.shift_type
            else:
                default_shift = emp.default_shift
            shift = get_shift(emp.name, holiday.holiday_date, default_shift)

            date_time = datetime.combine(
                getdate(holiday.holiday_date), get_time(shift.start_time)
            )

            shift_timings = get_employee_shift_timings(
                emp.name, get_datetime(date_time), True
            )[1]
            Checkin = DocType("Employee Checkin")
            Date = CustomFunction("DATE", ["time"])
            Time = CustomFunction("TIME", ["time"])

            query = (
                frappe.qb.from_(Checkin)
                .select(
                    Date(Checkin.time).as_("date"),
                    Checkin.log_type.as_("type"),
                    Time(Checkin.time).as_("time"),
                    Checkin.time.as_("date_time"),
                    Checkin.source,
                    Checkin.name.as_("employee_checkin"),
                    Date(frappe.utils.cstr(holiday.holiday_date)).as_("holiday"),
                    Checkin.employee,
                    Checkin.shift,
                )
                .where(Checkin.employee == emp.name)
                .where(
                    Checkin.time.between(
                        get_datetime_str(shift_timings.actual_start),
                        get_datetime_str(shift_timings.actual_end),
                    )
                )
                .orderby(Checkin.time)
            )

            data = query.run(as_dict=1)
            checkin = {}
            for row in data:
                if not checkin and row.type == "IN":
                    checkin = {
                        "attendance_date": row.holiday,
                        "date_time": row.date_time,
                        "first_in": row.time,
                        "employee": row.employee,
                        "employee_name": row.employee_name,
                        "shift": row.shift,
                        "weekly_off": holiday.weekly_off,
                        "company": emp.company,
                        "department": emp.department,
                        "designation": emp.designation,
                        "branch": emp.branch,
                    }
                elif checkin and row.type == "OUT":
                    ot_log = {}
                    ot_log = (
                        frappe.db.get_value(
                            "OT Log",
                            {
                                "attendance_date": row.holiday,
                                "employee": row.employee,
                                "is_cancelled": 0,
                                "first_in": checkin.get("first_in"),
                            },
                            [
                                "name as ot_log",
                                "allow",
                                "allowed_ot",
                                "remarks",
                                "attendance_date",
                            ],
                            as_dict=1,
                        )
                        or {}
                    )
                    checkin.update(ot_log)
                    checkin["last_out"] = row.time
                    checkin["attn_ot_hrs"] = time_diff(
                        row.date_time, checkin.get("date_time")
                    )
                    if not checkin.get("allowed_ot"):
                        checkin["allowed_ot"] = time_diff(
                            row.date_time, checkin.get("date_time")
                        )
                    if from_log:
                        if checkin.get("ot_log"):
                            res.append(checkin)
                        checkin = {}
                        continue
                    res.append(checkin)
                    checkin = {}
        # Group by attendance_date logic of two parts ot in weekof
        grouped = defaultdict(list)
        for entry in res:
            grouped[entry["attendance_date"]].append(entry)
        for date, entries in grouped.items():
            if len(entries) > 1:
                base = dict(entries[0])

                total_ot = sum(
                    (e.get("attn_ot_hrs", timedelta()) for e in entries), timedelta()
                )

                base["first_in"] = min(e.get("first_in") for e in entries)
                base["last_out"] = max(e.get("last_out") for e in entries)
                base["date_time"] = min(e.get("date_time") for e in entries)
                base["attn_ot_hrs"] = total_ot
                base["allowed_ot"] = total_ot
                base["attendance_date"] = base["attendance_date"]
                base["ot_log"] = base.get("ot_log")
                base["allow"] = base.get("allow")
                base["remarks"] = base.get("remarks")

                final_result.append(base)
            else:
                final_result.extend(entries)

        return final_result

    def get_emp_list(self):
        Employee = DocType("Employee")

        query = frappe.qb.from_(Employee).select(
            Employee.default_shift,
            Employee.holiday_list,
            Employee.name,
            Employee.company,
            Employee.designation,
            Employee.department,
            Employee.branch,
        )
        if self.employee:
            query = query.where(Employee.name == self.employee)
        if self.designation:
            query = query.where(Employee.designation == self.designation)
        if self.department:
            query = query.where(Employee.department == self.department)
        if self.company:
            query = query.where(Employee.company == self.company)
        if self.branch:
            query = query.where(Employee.branch == self.branch)

        emp_list = query.run(as_dict=1)
        holidays = {}
        for emp in emp_list:
            if (shift := emp.get("default_shift")) and not emp.get("holiday_list"):
                emp.holiday_list = frappe.db.get_value(
                    "Shift Type", shift, "holiday_list"
                )

            if emp.holiday_list not in holidays:
                holidays[emp.holiday_list] = [emp]
            else:
                holidays[emp.holiday_list].append(emp)
        return holidays

    def get_conditions(self, Attendance, Employee, OTLog, from_log):
        from frappe.utils import getdate

        if not (self.from_date and self.to_date):
            frappe.throw(_("Invalid Date Range"))
        conditions = [
            (
                Attendance.attendance_date.between(
                    getdate(self.from_date), getdate(self.to_date)
                )
            )
        ]
        if from_log:
            conditions.append((OTLog.name.isnotnull()))

        if self.punch_id or self.employee:
            if not self.employee:
                self.employee = frappe.db.get_value(
                    "Employee", {"attendance_device_id": self.punch_id}, "name"
                )
            conditions.append((Attendance.employee == self.employee))

        sub_query_filter = [(Employee.product_incentive_applicable == 1)]

        if self.company:
            sub_query_filter.append((Employee.company == self.company))
        else:
            frappe.throw(_("Company is mandatory"))

        if self.branch:
            sub_query_filter.append((Employee.branch == self.branch))

        if self.department:
            sub_query_filter.append((Employee.department == self.department))

        if self.designation:
            sub_query_filter.append((Employee.designation == self.designation))

        sub_query = frappe.qb.from_(Employee).select(Employee.name)
        for filter in sub_query_filter:
            sub_query = sub_query.where(filter)

        conditions.append((Attendance.employee.isin(sub_query)))

        return conditions


def create_ot_log(ref_doc):
    if ref_doc.ot_log:
        doc = frappe.get_doc("OT Log", ref_doc.ot_log)
        if doc.allow and not ref_doc.allow:
            ref_doc.ot_log = None
            doc.delete()
            frappe.msgprint(f"OT Log {doc.name} deleted")
            return
    else:
        if not ref_doc.allow:
            return

        # check if ot log already exists
        if frappe.db.exists(
            "OT Log",
            {
                "attendance_date": ref_doc.attendance_date,
                "employee": ref_doc.employee,
                "is_cancelled": 0,
            },
        ):
            frappe.throw(_("OT Log already exists for this employee on this date"))
            return

        doc = frappe.new_doc("OT Log")
    fields = [
        "employee",
        "employee_name",
        "attendance_date",
        "attn_ot_hrs",
        "allow",
        "allowed_ot",
        "first_in",
        "last_out",
        "attendance",
        "remarks",
        "weekly_off",
        "ot_allowance_entry",
    ]
    data = {}
    for field in fields:
        data[field] = ref_doc.get(field)

    # update employe name as per attendance log
    data["employee_name"] = frappe.db.get_value(
        "Attendance", ref_doc.attendance, "employee_name"
    )
    data["ot_allowance_entry"] = ref_doc.get("parent", "")
    # once HR reviews a log it is manual, so auto-sync must not overwrite it
    data["is_system_generated"] = 0

    doc.update(data)
    doc.save()
    ref_doc.ot_log = doc.name
    return doc.name


def get_shift(employee, date, default_shift):
    shift = frappe.db.get_value(
        "Shift Assignment",
        {
            "employee": employee,
            "start_date": ["<=", date],
            "end_date": [">=", date],
            "status": "Active",
            "docstatus": 1,
        },
        ["shift_type"],
    )

    if not shift:
        shift = default_shift
    det = frappe.db.get_value(
        "Shift Type",
        shift,
        [
            "name",
            "start_time",
            "end_time",
            "shift_hours",
            "begin_check_in_before_shift_start_time",
            "allow_check_out_after_shift_end_time",
        ],
        as_dict=1,
    )
    return det
