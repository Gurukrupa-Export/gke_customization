# # Copyright (c) 2026, Gurukrupa Export and contributors
# # For license information, please see license.txt

from datetime import datetime, timedelta

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.query_builder import CustomFunction
from frappe.query_builder.functions import Concat, Date, IfNull, Sum
from frappe.utils import add_days, flt, format_time, get_time, getdate
from gurukrupa_customizations.gurukrupa_customizations.doctype.manual_punch.manual_punch import (
    get_checkins,  # pyright: ignore[reportMissingImports]
)

from gke_customization.gke_hrms.utils import get_employee_shift

# ============================================================
# CONSTANTS
# ============================================================

STATUS = {
    "Absent": "Absent",
    "Present": "Present",
    "Half Day": "Half Day",
    "On Leave": "On Leave",
    "Leave Without Pay": "On Leave",
    "Sick Leave": "On Leave",
    "Casual Leave": "On Leave",
    "Marriage Leave": "On Leave",
    "Work From Home": "Work From Home",
}

REVERSE_STATUS = {v: k for k, v in STATUS.items()}

TOTAL_STATUS_ROWS = [
    "Total Hours",
    "Total Days",
    "Refund Min(P.Hrs)",
    "Penalty in Days",
    "Net Hrs",
    "Net Days",
    "Net Hrs w/o OT",
    "Net Days w/o OT",
]


# ============================================================
# DOCUMENT CONTROLLER
# ============================================================


class MonthlyInOutLog(Document):
    def validate(self):
        """
        By default populate on validate if employee + attendance_date present.
        Change this behavior if you want manual button-based population instead.
        """
        self.company = frappe.db.get_value("Employee", self.employee, "company")
        self.shit_type = get_employee_shift(self.employee, self.attendance_date)
        self.shift_hours = frappe.db.get_value(
            "Shift Type", self.shit_type, "shift_hours"
        )

        if not self.validate_duplicate_entry():
            self.populate_from_attendance()

    def on_submit(self):
        self.populate_from_attendance()

        if not self.attendance:
            atten_doc = frappe.db.get_value(
                "Attendance",
                {
                    "employee": self.employee,
                    "attendance_date": self.attendance_date,
                    "docstatus": 1,
                },
                "name",
            )
            if atten_doc:
                self.db_set("attendance", atten_doc)

    def validate_duplicate_entry(self):
        """
        Prevent duplicate Monthly In-Out Log for same employee & date
        """

        if not self.employee or not self.attendance_date:
            return

        login_date = getdate(self.attendance_date)

        duplicate = frappe.db.exists(
            "Monthly In-Out Log",
            {
                "employee": self.employee,
                "attendance_date": login_date,
                "docstatus": ["in", [0, 1]],
                "name": ["!=", self.name],
            },
        )

        if duplicate:
            return True

    @frappe.whitelist()
    def populate_from_attendance(self):
        """
        Populate document fields using the service function.
        Uses the first record returned for the date.
        """
        try:
            # normalize
            attendance_date = getdate(self.attendance_date)

            if self.attendance:
                attendance_doc = frappe.get_doc("Attendance", self.attendance)
                if not attendance_doc.working_hours:
                    self.net_wrk_hrs = timedelta(0)
                    self.spent_hrs = timedelta(0)
                    self.p_out_hrs = timedelta(0)
                    self.ot_hrs = timedelta(0)
                    self.in_time = timedelta(0)
                    self.out_time = timedelta(0)
                    self.early_hrs = timedelta(0)
                    self.late_hrs = timedelta(0)
                    self.late = 0
                    return

            # call the shared service function (module-level)
            res = get_attendance_details_by_date(
                self.company, self.employee, attendance_date
            )
            records = res.get("records") or []

            if not records:
                return

            # use the first (daily) record for the date
            record = records[0]

            # Reset all fields you expect to populate
            for f in (
                "status",
                "spent_hrs",
                "net_wrk_hrs",
                "in_time",
                "out_time",
                "p_out_hrs",
                "late",
                "late_hrs",
                "early_hrs",
                "ot_hrs",
            ):
                if hasattr(self, f):
                    setattr(self, f, None)

            self.status = record.get("status")

            # time/duration fields as HH:MM:SS
            self.spent_hrs = fmt_td_or_value(
                record.get("spent_hrs") or record.get("spent_hours")
            )

            # net_wrk_hrs may be timedelta; keep as string
            # if net_wrk_hrs is negative then convert into positive
            net_wrk_hrs = record.get("net_wrk_hrs")
            if net_wrk_hrs and net_wrk_hrs < timedelta(0):
                net_wrk_hrs = -net_wrk_hrs
            self.net_wrk_hrs = fmt_td_or_value(net_wrk_hrs)

            self.in_time = fmt_td_or_value(record.get("in_time"))
            self.out_time = fmt_td_or_value(record.get("out_time"))

            self.p_out_hrs = fmt_td_or_value(record.get("p_out_hrs"))

            self.late = record.get("late") or record.get("late_entry")
            self.late_hrs = fmt_td_or_value(record.get("late_hrs"))
            self.early_hrs = fmt_td_or_value(record.get("early_hrs"))
            self.ot_hrs = fmt_td_or_value(record.get("ot_hours") or record.get("othrs"))

        except Exception:
            frappe.log_error(
                title="MonthlyInOutLog.populate_from_attendance_error",
                message=frappe.get_traceback(with_context=True),
                reference_doctype=self.doctype,
            )


# ============================================================
# WHITELISTED SERVICE (MODULE-LEVEL, REUSABLE)
# ============================================================


@frappe.whitelist()
def get_attendance_details_by_date(company, employee, attendance_date):
    """
    Whitelisted wrapper for the module-level fetcher.
    Normalizes input date and returns shaped result:
    {
      "employee": <employee id>,
      "attendance_date": <date>,
      "records": [ { daily record dict } ],
      "totals": [ { totals dicts } ]
    }
    """
    if not (company and employee and attendance_date):
        frappe.throw(_("Company, Employee and Attendance Date are required"))

    attendance_date = getdate(attendance_date)

    filters = {
        "company": company,
        "employee": employee,
        "from_date": attendance_date,
        "to_date": attendance_date,
    }

    return fetch_attendance_data(filters)


# ============================================================
# RESPONSE SHAPING (MODULE-LEVEL, REUSABLE)
# ============================================================


def fetch_attendance_data(filters):
    """
    Reusable service that returns shaped attendance data for the given filters.
    This function is intentionally module-level so other controllers / scripts can import it.
    """
    employee = filters.get("employee")

    # fetch basic employee fields once
    emp = (
        frappe.db.get_value(
            "Employee",
            employee,
            [
                "name",
                "employee_name",
                "department",
                "designation",
                "company",
                "attendance_device_id",
            ],
            as_dict=True,
        )
        or {}
    )

    raw_data = get_data(filters)

    if not raw_data:
        return {
            "employee": employee,
            "attendance_date": filters.get("from_date"),
            "records": [],
            "totals": [],
        }

    records = []
    totals = []

    for row in raw_data:
        # totals rows identified by status or by missing login_date + aggregate keys
        if row.get("status") in TOTAL_STATUS_ROWS:
            totals.append(row)
            continue

        if row.get("login_date") is None and any(
            k in row for k in ("total_pay_hrs", "ot_hours", "net_wrk_hrs")
        ):
            totals.append(row)
            continue

        # daily record shaping
        records.append(
            {
                "employee": emp.get("name"),
                "employee_name": emp.get("employee_name"),
                "department": emp.get("department"),
                "designation": emp.get("designation"),
                "company": emp.get("company"),
                "punch_id": emp.get("attendance_device_id"),
                "login_date": row.get("login_date"),
                "shift_type": row.get("shift"),
                "shift_hours": row.get("shift_hours"),
                "status": row.get("status"),
                "spent_hrs": row.get("spent_hours"),
                "net_wrk_hrs": row.get("net_wrk_hrs"),
                "in_time": row.get("in_time"),
                "out_time": row.get("out_time"),
                "p_out_hrs": row.get("p_out_hrs"),
                "p_out_deduction_hrs": row.get("p_out_deduction_hrs"),
                "late": row.get("late_entry"),
                "late_hrs": row.get("late_hrs"),
                "early_hrs": row.get("early_hrs"),
                "ot_hours": row.get("ot_hours"),
            }
        )

    return {
        "employee": emp.get("name"),
        "attendance_date": filters.get("from_date"),
        "records": records,
        "totals": totals,
    }


# ============================================================
# CORE REPORT LOGIC (UNCHANGED) - get_data, get_conditions, process_data, get_totals, get_date_range
# ============================================================


def get_data(filters):
    """
    Original report logic lifted into this controller file.
    Business rules preserved exactly.
    """
    Attendance = frappe.qb.DocType("Attendance")
    Employee = frappe.qb.DocType("Employee")
    ShiftType = frappe.qb.DocType("Shift Type")
    ShiftAssignment = frappe.qb.DocType("Shift Assignment")
    PersonalOutLog = frappe.qb.DocType("Personal Out Log")
    OTLog = frappe.qb.DocType("OT Log")

    TIME_FORMAT = CustomFunction("TIME_FORMAT", ["time", "format"])
    TIMEDIFF = CustomFunction("TIMEDIFF", ["time1", "time2"])
    SEC_TO_TIME = CustomFunction("SEC_TO_TIME", ["seconds"])
    TIME_TO_SEC = CustomFunction("TIME_TO_SEC", ["time"])
    IF = CustomFunction("IF", ["condition", "true_expr", "false_expr"])
    TIMESTAMP = CustomFunction("TIMESTAMP", ["date", "time"])
    TIME = CustomFunction("TIME", ["time"])
    ADDDATE = CustomFunction("ADDDATE", ["date", "days"])
    ADDTIME = CustomFunction("ADDTIME", ["date", "time"])

    conditions = get_conditions(filters)

    # Personal Out Log subquery
    pol_subquery = (
        frappe.qb.from_(PersonalOutLog)
        .select(
            PersonalOutLog.employee,
            PersonalOutLog.date,
            SEC_TO_TIME(IfNull(Sum(TIME_TO_SEC(PersonalOutLog.total_hours)), 0)).as_(
                "hrs"
            ),
        )
        .where(PersonalOutLog.is_cancelled == 0)
        .groupby(PersonalOutLog.employee, PersonalOutLog.date)
    ).as_("pol")

    # OT Log subquery
    ot_subquery = (
        frappe.qb.from_(OTLog).select("*").where(OTLog.is_cancelled == 0)
    ).as_("ot")

    # -----------------------------
    # SHIFT WINDOW (KEY FIX)
    # -----------------------------
    shift_start = TIMESTAMP(Attendance.attendance_date, ShiftType.start_time)

    shift_end = IF(
        ShiftType.start_time < ShiftType.end_time,
        TIMESTAMP(Attendance.attendance_date, ShiftType.end_time),
        TIMESTAMP(ADDDATE(Attendance.attendance_date, 1), ShiftType.end_time),
    )

    shift_start_with_grace = ADDTIME(
        shift_start, SEC_TO_TIME(ShiftType.late_entry_grace_period * 60)
    )

    effective_in = IF(
        Attendance.in_time <= shift_start_with_grace, shift_start, Attendance.in_time
    )

    effective_out = IF(Attendance.out_time > shift_end, shift_end, Attendance.out_time)
    # Clamped deduction subquery, separate from the display subquery
    pol_deduction_subquery = (
        frappe.qb.from_(PersonalOutLog)
        .select(
            IfNull(
                Sum(
                    IF(
                        TIME(PersonalOutLog.out_time)
                        > TIME(shift_end),  # NEW: out_time already past shift end?
                        0,  # → this personal out shouldn't count at all
                        TIME_TO_SEC(
                            TIMEDIFF(
                                IF(
                                    TIME(PersonalOutLog.in_time) > TIME(shift_end),
                                    TIME(shift_end),
                                    PersonalOutLog.in_time,
                                ),
                                PersonalOutLog.out_time,
                            )
                        ),
                    )
                ),
                0,
            )
        )
        .where(
            (PersonalOutLog.is_cancelled == 0)
            & (PersonalOutLog.employee == Attendance.employee)
            & (PersonalOutLog.date == Attendance.attendance_date)
        )
    )

    # Main Query
    query = (
        frappe.qb.from_(Attendance)
        .left_join(Employee)
        .on(Attendance.employee == Employee.name)
        # .left_join(ShiftType).on(Attendance.shift == ShiftType.name)
        .left_join(ShiftAssignment)
        .on(
            (Attendance.employee == ShiftAssignment.employee)
            & (
                Attendance.attendance_date.between(
                    ShiftAssignment.start_date, ShiftAssignment.end_date
                )
            )
            # & (ShiftAssignment.shift_type == Attendance.shift)
            # & (ShiftAssignment.status == 'Active')
        )
        .left_join(ShiftType)
        .on(
            (
                (ShiftAssignment.shift_type.isnotnull())
                & (ShiftAssignment.shift_type == ShiftType.name)
            )
            | (
                (ShiftAssignment.shift_type.isnull())
                & (Attendance.shift == ShiftType.name)
            )
        )
        .left_join(pol_subquery)
        .on(
            (Attendance.attendance_date == pol_subquery.date)
            & (Attendance.employee == pol_subquery.employee)
        )
        .left_join(ot_subquery)
        .on(
            (Attendance.attendance_date == ot_subquery.attendance_date)
            & (Attendance.employee == ot_subquery.employee)
        )
        .select(
            Attendance.attendance_date,
            # (Attendance.shift).as_('shift_name'),
            IF(
                ShiftAssignment.shift_type.isnotnull(),
                ShiftAssignment.shift_type,
                # Attendance.shift
                Employee.default_shift,
            ).as_("shift_name"),
            Concat(
                TIME_FORMAT(ShiftType.start_time, "%H:%i:%s"),
                " TO ",
                TIME_FORMAT(ShiftType.end_time, "%H:%i:%s"),
            ).as_("shift"),
            TIME(Attendance.in_time).as_("in_time"),
            TIME(Attendance.out_time).as_("out_time"),
            Attendance.late_entry,
            IF(
                Attendance.late_entry,
                TIMEDIFF(
                    Attendance.in_time,
                    TIMESTAMP(Attendance.attendance_date, ShiftType.start_time),
                ),
                None,
            ).as_("late_hrs"),
            IF(
                Attendance.early_exit,
                TIMEDIFF(ShiftType.end_time, TIME(Attendance.out_time)),
                None,
            ).as_("early_hrs"),
            ################################################
            # ✅ FIXED SPENT HOURS (date aware)
            SEC_TO_TIME(
                IF(
                    Attendance.out_time.isnull(),
                    0,
                    TIME_TO_SEC(
                        TIMEDIFF(
                            IF(
                                Attendance.out_time < Attendance.in_time,
                                TIMESTAMP(
                                    ADDDATE(Date(Attendance.in_time), 1),
                                    TIME(Attendance.out_time),
                                ),
                                Attendance.out_time,
                            ),
                            Attendance.in_time,
                        )
                    ),
                )
            ).as_("spent_hours"),
            ################################################
            pol_subquery.hrs.as_("p_out_hrs"),
            pol_deduction_subquery.as_("p_out_deduction_hrs"),
            # SEC_TO_TIME(
            # 	IF(
            # 		# FIXED: Check for LWP first - force 0 hours
            # 		(Attendance.status == "On Leave") &
            # 		(Attendance.leave_type == "Leave Without Pay"),
            # 		0,
            # 		IF(
            # 			# Check for Absent - force 0 hours
            # 			Attendance.status == "Absent",
            # 			0,
            # 			IF(
            # 				# Check for paid leaves (not LWP) - use shift hours
            # 				( (Attendance.status == "On Leave") &
            # 				(Attendance.leave_type.isin(frappe.db.get_list('Leave Type', filters={'is_lwp': 0}, pluck='name')) ) ),
            # 				ShiftType.shift_hours * 3600,
            # 				# For Present/WFH - calculate actual hours
            # 				IF(Attendance.out_time, TIME_TO_SEC(TIMEDIFF(Attendance.out_time, Attendance.in_time)), Attendance.working_hours * 3600)
            # 			)
            # 		)
            # 	)
            # 	+ IF((Attendance.late_entry == 0) & (TIME(Attendance.in_time) > ShiftType.start_time),
            # 		TIME_TO_SEC(TIMEDIFF(TIME(Attendance.in_time), ShiftType.start_time)), 0)
            # 	- IF(TIME(Attendance.in_time) < ShiftType.start_time,
            # 		TIME_TO_SEC(TIMEDIFF(ShiftType.start_time, TIME(Attendance.in_time))), 0)
            # 	- IF(Attendance.out_time > TIMESTAMP(Date(Attendance.in_time), ShiftType.end_time),
            # 		TIME_TO_SEC(TIMEDIFF(Attendance.out_time, TIMESTAMP(Date(Attendance.in_time), ShiftType.end_time))), 0)
            # 	- IfNull(TIME_TO_SEC(pol_subquery.hrs), 0)
            # 	+ (
            # 		frappe.qb.from_(PersonalOutLog)
            # 		.select(IfNull(Sum(TIME_TO_SEC(PersonalOutLog.total_hours)), 0))
            # 		.where(
            # 			(PersonalOutLog.is_cancelled == 0) &
            # 			(PersonalOutLog.employee == Attendance.employee) &
            # 			(PersonalOutLog.date == Attendance.attendance_date) &
            # 			(PersonalOutLog.out_time >= ShiftType.end_time)
            # 		)
            # 	)
            # ).as_('net_wrk_hrs'),
            ################################################
            # ✅ FIXED NET WORKING HOURS -- Negative hours Issue solved
            SEC_TO_TIME(
                IfNull(
                    IF(
                        Attendance.status.isin(["A", "ERR"]),
                        0,
                        TIME_TO_SEC(TIMEDIFF(effective_out, effective_in))
                        # - IfNull(TIME_TO_SEC(pol_subquery.hrs), 0)
                        - pol_deduction_subquery,
                    ),
                    0,
                )
            ).as_("net_wrk_hrs"),
            ################################################
            ShiftType.shift_hours,
            IF(
                (
                    ShiftType.working_hours_threshold_for_half_day
                    > Attendance.working_hours
                )
                & (Attendance.working_hours > 0),
                1,
                0,
            ).as_("lh"),
            ot_subquery.allowed_ot.as_("ot_hours"),
            IfNull(Attendance.leave_type, Attendance.status).as_("status"),
            Attendance.attendance_request,
        )
        .where((Attendance.docstatus == 1))
        .orderby(Attendance.attendance_date, order=frappe.qb.asc)
    )

    for condition in conditions:
        query = query.where(condition)

    data = query.run(as_dict=True)

    if not data:
        return []

    data = process_data(data, filters)
    data.extend(get_totals(data, filters.get("employee")))

    return data


# ============================================================
# HELPERS (UNCHANGED LOGIC)
# ============================================================


def get_conditions(filters):
    Attendance = frappe.qb.DocType("Attendance")
    if not filters.get("from_date"):
        frappe.throw(_("Attendance Date is required"))

    conditions = [Attendance.attendance_date == filters.get("from_date")]

    if filters.get("employee"):
        conditions.append(Attendance.employee == filters.get("employee"))

    return conditions


# small helper to format timedelta/time-like to HH:MM:SS string
def fmt_td_or_value(val):
    if not val:
        return "00:00:00"
    if isinstance(val, timedelta):
        secs = int(val.total_seconds())
        h = secs // 3600
        m = (secs % 3600) // 60
        s = secs % 60
        return f"{h:02d}:{m:02d}:{s:02d}"
    if isinstance(val, datetime):
        # rarely expected, return date-time string
        return val.strftime("%Y-%m-%d %H:%M:%S")
    return val


def process_data(data, filters):
    employee = filters.get("employee")
    from_date = filters.get("from_date")
    to_date = filters.get("to_date")
    processed = {}
    result = []
    holidays = []
    wo = []
    emp_det = frappe.db.get_value(
        "Employee",
        employee,
        ["default_shift", "holiday_list", "date_of_joining"],
        as_dict=1,
    )

    default_shift = emp_det.get("default_shift")
    shift = ""
    for row in data:
        if row.get("shift_name"):
            shift = row.get("shift_name")

    if not shift:
        shift = default_shift

    shift_det = (
        frappe.db.get_value(
            "Shift Type",
            shift,
            [
                "shift_hours",
                "holiday_list",
                "start_time",
                "end_time",
                "early_exit_grace_period",
            ],
            as_dict=1,
        )
        or frappe._dict()
    )
    shift_hours = flt(shift_det.get("shift_hours") or 0)
    grace_period = shift_det.get("early_exit_grace_period") or 0

    od = frappe.db.sql(
        """
            SELECT DATE(time) as login_date
            FROM `tabEmployee Checkin`
            WHERE employee = %(employee)s
                AND source = 'Outdoor Duty'
                AND time BETWEEN %(from_date)s AND %(to_date)s
            GROUP BY DATE(time)
        """,
        {"employee": employee, "from_date": from_date, "to_date": add_days(to_date, 1)},
        pluck="login_date",
    )
    if shift and not emp_det.get("holiday_list"):
        emp_det["holiday_list"] = shift_det.get("holiday_list")

    if hl_name := emp_det.get("holiday_list"):
        holidays = frappe.db.sql(
            """
                    SELECT holiday_date, weekly_off
                    FROM `tabHoliday`
                    WHERE parent = %(hl_name)s
                        AND holiday_date BETWEEN %(from_date)s AND %(to_date)s
                """,
            {"hl_name": hl_name, "from_date": from_date, "to_date": to_date},
            as_dict=1,
        )
        wo = [row.holiday_date for row in holidays if row.weekly_off]
        holidays = [row.holiday_date for row in holidays if not row.weekly_off]

    leave_type_names = {row.status for row in data if row.status}
    leave_type_names.update(STATUS.keys(), STATUS.values(), ["LH"])
    leave_types = {
        d.name: d
        for d in frappe.get_all(
            "Leave Type",
            filters=[["name", "in", list(leave_type_names)]],
            fields=["name", "is_earned_leave", "max_continuous_days_allowed", "is_lwp"],
        )
    }

    date_range = get_date_range(from_date, to_date)
    shift_dates = {getdate(row.attendance_date) for row in data if row.attendance_date}
    shift_dates.update(date_range)
    shift_details_by_date = get_shift_details_by_date(
        employee, shift_dates, default_shift
    )

    for row in data:
        # security grace period logic
        if grace_period != 0:
            if not (row.get("early_hrs")):
                if row.get("status") == "Absent":
                    row["net_wrk_hrs"] = timedelta(0)
                    row["total_pay_hrs"] = timedelta(0)
                elif row.status == "Leave Without Pay":
                    row.net_wrk_hrs = timedelta(0)
                    row.total_pay_hrs = timedelta(0)
                elif row.get("late_hrs") or row.get("p_out_hrs"):
                    late = row.get("late_hrs") or timedelta(0)
                    p_out = timedelta(seconds=row.p_out_deduction_hrs or 0)
                    total = late + p_out

                    row["net_wrk_hrs"] = timedelta(hours=shift_hours) - total
                    row["total_pay_hrs"] = timedelta(0)
                else:
                    row["net_wrk_hrs"] = timedelta(hours=shift_hours)
                    row["total_pay_hrs"] = row.get("net_wrk_hrs") + (
                        row.get("ot_hours") or timedelta(0)
                    )

        if row.get("lh"):
            row.status = STATUS.get(row.status) or "LH"

        shift_hours_in_sec = ""
        if row.shift_hours:
            shift_hours_in_sec = row.shift_hours * 3600
            if row.status not in ["Leave Without Pay", "Absent"]:
                if (
                    row.net_wrk_hrs.total_seconds() > shift_hours_in_sec
                    or (shift_hours_in_sec - row.net_wrk_hrs.total_seconds()) < 60
                ):
                    row.net_wrk_hrs = timedelta(hours=row.shift_hours)
            leave_type = leave_types.get(row.status) or frappe._dict()
            if leave_type.is_earned_leave == 1:
                row.status = STATUS.get(row.status) or row.status
                row.net_wrk_hrs = timedelta(hours=row.shift_hours)
        else:
            row_shift_det = (
                shift_details_by_date.get(getdate(row.attendance_date))
                or frappe._dict()
            )
            row_shift_name = f"{format_time(row_shift_det.get('start_time'))} To {format_time(row_shift_det.get('end_time'))}"
            row.shift = row_shift_name

            leave_type = leave_types.get(row.status) or frappe._dict()
            leave_status = leave_type.is_earned_leave == 1
            e_leave_status = flt(leave_type.max_continuous_days_allowed) > 0
            is_lwp = leave_type.is_lwp == 1

            if is_lwp:
                # Force LWP to 0 hours
                row.status = STATUS.get(row.status) or row.status
                row.net_wrk_hrs = timedelta(0)
            elif leave_status or e_leave_status:
                row["status"] = STATUS.get(row.status) or row.status
                row["net_wrk_hrs"] = timedelta(hours=shift_hours)
            else:
                row["net_wrk_hrs"] = timedelta(0)

        row["total_pay_hrs"] = row.get("net_wrk_hrs") + (
            row.get("ot_hours") or timedelta(0)
        )
        status = row.get("status")

        # Normalize all leave types to "On Leave"
        if status in leave_types or row.get("status") == "On Leave":
            row["status"] = "On Leave"

        elif status in (
            "Present",
            "Absent",
            "Half Day",
            "Work From Home",
            "OD",
            "WO",
            "H",
        ):
            row["status"] = status

        else:
            # safety fallback
            row["status"] = "Absent"

        processed[row.get("attendance_date")] = row

    ot_for_wo = frappe.db.sql(
        """
                SELECT
                    attendance_date,
                    allowed_ot as ot_hours,
                    first_in as in_time,
                    last_out as out_time
                FROM `tabOT Log`
                WHERE employee = %(employee)s
                    AND attendance_date BETWEEN %(from_date)s AND %(to_date)s
                    AND is_cancelled = 0
            """,
        {"employee": employee, "from_date": from_date, "to_date": to_date},
        as_dict=1,
    )
    ot_for_wo = {row.attendance_date: row for row in ot_for_wo}

    for date in date_range:
        row = processed.get(date, ot_for_wo.get(date, {}))
        status = row.get("status") or "XX"

        date_shift_det = shift_details_by_date.get(getdate(date)) or frappe._dict()
        date_shift_hours = flt(date_shift_det.get("shift_hours"))
        date_shift_name = f"{format_time(date_shift_det.get('start_time'))} To {format_time(date_shift_det.get('end_time'))}"

        if date in od:
            status = "OD"
            if row.get("ot_hours"):
                if ot_hours := row.get("ot_hours"):
                    row["total_pay_hrs"] = ot_hours
            else:
                row["total_pay_hrs"] = row.get("total_pay_hrs")

        elif date in wo and (date >= getdate(emp_det.get("date_of_joining"))):
            status = "WO"
            date_time = datetime.combine(
                getdate(date), get_time(date_shift_det.start_time)
            )
            if first_in_last_out := get_checkins(employee, date_time):
                # Check-ins already linked to an Attendance belong to a previous shift, so their times are not shown
                checkin_ids = [
                    ci.get("employee_checkin")
                    for ci in first_in_last_out
                    if ci.get("employee_checkin")
                ]
                checkin_attendance = {}
                if checkin_ids:
                    checkin_attendance = {
                        d.name: d.attendance
                        for d in frappe.get_all(
                            "Employee Checkin",
                            filters=[["name", "in", checkin_ids]],
                            fields=["name", "attendance"],
                        )
                    }

                for ci in first_in_last_out:
                    if checkin_attendance.get(ci.get("employee_checkin")):
                        row["in_time"] = ""
                        row["out_time"] = ""
                    else:
                        row["in_time"] = get_time(first_in_last_out[0].get("time"))
                        row["out_time"] = get_time(first_in_last_out[-1].get("time"))

            # Add OT hours if OT Log exists (created 1-2 days after work)
            if ot_hours := row.get("ot_hours"):
                row["total_pay_hrs"] = ot_hours

        elif (date in holidays) and (date >= getdate(emp_det.get("date_of_joining"))):
            if row.get("status") in ["LWP", "PL", "CL", "SL", "ML", "WFH"]:
                pass
            else:
                status = "H"
                row["net_wrk_hrs"] = timedelta(hours=date_shift_hours)
                row["total_pay_hrs"] = timedelta(hours=date_shift_hours)
        else:
            status = "XX"

        temp = {"login_date": date, "shift": date_shift_name, "status": status}
        if not row.get("spent_hours"):
            row["spent_hours"] = None
        temp.update(row)
        result.append(temp)

    return result


def get_shift_details_by_date(employee, dates, default_shift):
    """Return shift type details for each date, using the latest submitted Shift Assignment or the default shift."""
    dates = {getdate(date) for date in dates}
    if not dates:
        return {}

    assignments = frappe.get_all(
        "Shift Assignment",
        filters=[
            ["employee", "=", employee],
            ["docstatus", "=", 1],
            ["start_date", "<=", max(dates)],
        ],
        fields=["shift_type", "start_date", "end_date"],
        order_by="start_date desc",
    )

    shift_by_date = {}
    for date in dates:
        shift = default_shift
        for assignment in assignments:
            if getdate(assignment.start_date) <= date:
                if not assignment.end_date or getdate(assignment.end_date) >= date:
                    shift = assignment.shift_type
                break
        shift_by_date[date] = shift

    shift_names = [shift for shift in set(shift_by_date.values()) if shift]
    shift_types = {}
    if shift_names:
        shift_types = {
            d.name: d
            for d in frappe.get_all(
                "Shift Type",
                filters=[["name", "in", shift_names]],
                fields=[
                    "name",
                    "shift_hours",
                    "holiday_list",
                    "start_time",
                    "end_time",
                    "early_exit_grace_period",
                ],
            )
        }

    return {
        date: shift_types.get(shift) or frappe._dict()
        for date, shift in shift_by_date.items()
    }


def get_totals(data, employee):
    totals = {
        "status": "Total Hours",
        "net_wrk_hrs": timedelta(0),
        "spent_hours": timedelta(0),
        "late_hrs": timedelta(0),
        "early_hrs": timedelta(0),
        "p_out_hrs": timedelta(0),
        "ot_hours": timedelta(0),
        "total_pay_hrs": timedelta(0),
    }
    late_count = 0
    penalty_days = 0
    personal_out = timedelta(0)
    personal_out_dedu = timedelta(0)

    for row in data:
        personal_out += row.get("p_out_hrs") or timedelta(0)
        personal_out_dedu += timedelta(seconds=(row.get("p_out_deduction_hrs") or 0))

        totals["net_wrk_hrs"] += row.get("net_wrk_hrs") or timedelta(0)
        totals["total_pay_hrs"] += row.get("total_pay_hrs") or timedelta(0)
        totals["ot_hours"] += row.get("ot_hours") or timedelta(0)
        totals["early_hrs"] += row.get("early_hrs") or timedelta(0)
        totals["late_hrs"] += row.get("late_hrs") or timedelta(0)
        # totals["p_out_hrs"] += (row.get("p_out_hrs") or timedelta(0))
        totals["p_out_hrs"] = personal_out_dedu or timedelta(0)
        totals["spent_hours"] += row.get("spent_hours") or timedelta(0)
        if row.get("late_entry"):
            late_count += 1
        if row.get("shift_hours"):
            totals["shift_hours"] = row.get("shift_hours")

    if late_count > 4 and late_count < 10:
        penalty_days = 0.5
    if late_count >= 10 and late_count < 15:
        penalty_days = 1
    if late_count >= 15:
        penalty_days = 1.5

    total_days = {"status": "Total Days"}
    conversion_factor = 3600 * flt(totals.get("shift_hours") or 0)

    penalty_hrs = timedelta(hours=flt(totals.get("shift_hours") or 0) * penalty_days)
    for key, value in totals.items():
        if key in ["status", "shift_hours"]:
            continue
        total_days[key] = (
            flt(value.total_seconds() / conversion_factor, 2)
            if conversion_factor
            else 0.0
        )

    refund = {
        "ot_hours": "Refund Min(P.Hrs)",
        "total_pay_hrs": min(
            frappe.db.get_value("Employee", employee, "allowed_personal_hours")
            or timedelta(0),
            (totals["early_hrs"] + totals["late_hrs"] + totals["p_out_hrs"]),
        ),
    }

    penalty_for_late_entry = {
        "ot_hours": "Penalty in Days",
        "total_pay_hrs": penalty_days,
    }

    net_pay_hrs = {
        "ot_hours": "Net Hrs",
        "total_pay_hrs": totals["net_wrk_hrs"]
        + totals["ot_hours"]
        + refund["total_pay_hrs"]
        - penalty_hrs,
    }

    net_pay_days = {
        "ot_hours": "Net Days",
        "total_pay_hrs": flt(
            net_pay_hrs["total_pay_hrs"].total_seconds() / conversion_factor, 2
        )
        if conversion_factor
        else 0.0,
    }

    net_pay_hrs_wo_ot = {
        "ot_hours": "Net Hrs w/o OT",
        "total_pay_hrs": totals["net_wrk_hrs"] + refund["total_pay_hrs"] - penalty_hrs,
    }

    net_pay_days_wo_ot = {
        "ot_hours": "Net Days w/o OT",
        "total_pay_hrs": flt(
            net_pay_hrs_wo_ot["total_pay_hrs"].total_seconds() / conversion_factor, 2
        )
        if conversion_factor
        else 0.0,
    }

    return [
        totals,
        total_days,
        refund,
        penalty_for_late_entry,
        net_pay_hrs,
        net_pay_days,
        net_pay_hrs_wo_ot,
        net_pay_days_wo_ot,
    ]


def get_date_range(start_date, end_date):
    start_date = getdate(start_date)
    end_date = getdate(end_date)

    range_list = []
    delta = timedelta(days=1)
    current_date = start_date

    while current_date <= end_date:
        range_list.append(current_date)
        current_date += delta

    return range_list


def create_monthly_in_out_log(doc, method=None):
    """
    Create Monthly In-Out Log when Attendance is submitted
    """

    # Safety checks
    if not doc.employee or not doc.attendance_date:
        return

    attendance_date = getdate(doc.attendance_date)

    # Prevent duplicate Monthly In-Out Log
    if frappe.db.exists(
        "Monthly In-Out Log",
        {
            "attendance": doc.name,
            "attendance_date": attendance_date,
            "docstatus": ["in", [0, 1]],  # only submitted,draft docs
        },
    ):
        return

    # Create Monthly In-Out Log
    monthly_log = frappe.new_doc("Monthly In-Out Log")
    monthly_log.employee = doc.employee
    monthly_log.attendance_date = attendance_date
    monthly_log.attendance = doc.name
    monthly_log.status = doc.status

    monthly_log.save()
    monthly_log.submit()
    frappe.db.commit()


def cancel_monthly_in_out_log(doc, method=None):
    """
    Cancel Monthly In-Out Log when Attendance is cancelled
    """

    if not doc.employee or not doc.attendance_date:
        return

    attendance_date = getdate(doc.attendance_date)

    monthly_log_name = frappe.db.get_value(
        "Monthly In-Out Log",
        {
            "attendance": doc.name,
            "attendance_date": attendance_date,
            "docstatus": 1,  # only submitted docs
        },
        "name",
    )
    if not monthly_log_name:
        return

    monthly_log = frappe.get_doc("Monthly In-Out Log", monthly_log_name)
    monthly_log.cancel()
