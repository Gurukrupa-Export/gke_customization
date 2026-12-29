from datetime import datetime, timedelta

import frappe
import frappe.utils
from frappe.query_builder import CustomFunction
from frappe.query_builder.functions import Concat, Count, Date, IfNull, Sum
from frappe.utils import add_days, flt, format_time, get_datetime, get_time, getdate
from gurukrupa_customizations.gurukrupa_customizations.doctype.manual_punch.manual_punch import (
    get_checkins,
)

STATUS = {
    "Absent": "A",
    "Present": "P",
    "Half Day": "HD",
    "Privilege Leave": "PL",
    "Casual Leave": "CL",
    "Sick Leave": "SL",
    "Leave Without Pay": "LWP",
    "Outdoor Duty": "OD",
    "Work From Home": "WFH",
    "Maternity Leave": "ML",
}


@frappe.whitelist(allow_guest=True)
def attendance1(from_date=None, to_date=None, employee=None):
    Attendance = frappe.qb.DocType("Attendance")
    Employee = frappe.qb.DocType("Employee")
    ShiftType = frappe.qb.DocType("Shift Type")
    PersonalOutLog = frappe.qb.DocType("Personal Out Log")
    OTLog = frappe.qb.DocType("OT Log")

    conditions = get_conditions(from_date, to_date, employee)

    TIME_FORMAT = CustomFunction("TIME_FORMAT", ["time", "format"])
    TIMEDIFF = CustomFunction("TIMEDIFF", ["time1", "time2"])
    SEC_TO_TIME = CustomFunction("SEC_TO_TIME", ["seconds"])
    TIME_TO_SEC = CustomFunction("TIME_TO_SEC", ["time"])
    IF = CustomFunction("IF", ["condition", "true_expr", "false_expr"])
    TIMESTAMP = CustomFunction("TIMESTAMP", ["date", "time"])
    TIME = CustomFunction("TIME", ["time"])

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

    # Main Query
    query = (
        frappe.qb.from_(Attendance)
        .left_join(Employee)
        .on(Attendance.employee == Employee.name)
        # .left_join(ShiftType).on(Employee.default_shift == ShiftType.name)
        .left_join(ShiftType)
        .on(Attendance.shift == ShiftType.name)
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
            (Attendance.shift).as_("shift_name"),
            Concat(
                TIME_FORMAT(ShiftType.start_time, "%H:%i:%s"),
                " TO ",
                TIME_FORMAT(ShiftType.end_time, "%H:%i:%s"),
            ).as_("shift"),
            TIME(Attendance.in_time).as_("in_time"),
            TIME(Attendance.out_time).as_("out_time"),
            TIMEDIFF(Attendance.out_time, Attendance.in_time).as_("spent_hours"),
            Attendance.late_entry,
            IF(
                Attendance.late_entry,
                TIMEDIFF(TIME(Attendance.in_time), ShiftType.start_time),
                None,
            ).as_("late_hrs"),
            IF(
                Attendance.early_exit,
                TIMEDIFF(ShiftType.end_time, TIME(Attendance.out_time)),
                None,
            ).as_("early_hrs"),
            pol_subquery.hrs.as_("p_out_hrs"),
            SEC_TO_TIME(
                IF(
                    (  # Attendance.attendance_request.isnotnull() |
                        (Attendance.status == "On Leave")
                        & (
                            Attendance.leave_type.isin(
                                frappe.db.get_list(
                                    "Leave Type", filters={"is_lwp": 0}, pluck="name"
                                )
                            )
                        )
                    ),
                    ShiftType.shift_hours * 3600,
                    IF(
                        Attendance.out_time,
                        TIME_TO_SEC(TIMEDIFF(Attendance.out_time, Attendance.in_time)),
                        Attendance.working_hours * 3600,
                    ),
                )
                + IF(
                    (Attendance.status != "Half Day")
                    & (Attendance.late_entry == 0)
                    & (TIME(Attendance.in_time) > ShiftType.start_time),
                    TIME_TO_SEC(
                        TIMEDIFF(TIME(Attendance.in_time), ShiftType.start_time)
                    ),
                    0,
                )
                - IF(
                    (Attendance.status != "Half Day") & TIME(Attendance.in_time)
                    < ShiftType.start_time,
                    TIME_TO_SEC(
                        TIMEDIFF(ShiftType.start_time, TIME(Attendance.in_time))
                    ),
                    0,
                )
                - IF(
                    (Attendance.status != "Half Day") & Attendance.out_time
                    > TIMESTAMP(Date(Attendance.in_time), ShiftType.end_time),
                    TIME_TO_SEC(
                        TIMEDIFF(
                            Attendance.out_time,
                            TIMESTAMP(Date(Attendance.in_time), ShiftType.end_time),
                        )
                    ),
                    0,
                )
                - IfNull(TIME_TO_SEC(pol_subquery.hrs), 0)
                + (
                    frappe.qb.from_(PersonalOutLog)
                    .select(IfNull(Sum(TIME_TO_SEC(PersonalOutLog.total_hours)), 0))
                    .where(
                        (PersonalOutLog.is_cancelled == 0)
                        & (PersonalOutLog.employee == Attendance.employee)
                        & (PersonalOutLog.date == Attendance.attendance_date)
                        & (PersonalOutLog.out_time >= ShiftType.end_time)
                    )
                )
            ).as_("net_wrk_hrs"),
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

    data = query.run(as_dict=1)

    if not data:
        return

    data = process_data(data, from_date, to_date, employee)

    return data


# 17-06-2026
@frappe.whitelist(allow_guest=True)
def attendance(from_date=None, to_date=None, employee=None):
    Attendance = frappe.qb.DocType("Attendance")
    Employee = frappe.qb.DocType("Employee")
    ShiftType = frappe.qb.DocType("Shift Type")
    ShiftAssignment = frappe.qb.DocType("Shift Assignment")
    PersonalOutLog = frappe.qb.DocType("Personal Out Log")
    OTLog = frappe.qb.DocType("OT Log")

    conditions = get_conditions(from_date, to_date, employee)

    TIME_FORMAT = CustomFunction("TIME_FORMAT", ["time", "format"])
    TIMEDIFF = CustomFunction("TIMEDIFF", ["time1", "time2"])
    SEC_TO_TIME = CustomFunction("SEC_TO_TIME", ["seconds"])
    TIME_TO_SEC = CustomFunction("TIME_TO_SEC", ["time"])
    IF = CustomFunction("IF", ["condition", "true_expr", "false_expr"])
    TIMESTAMP = CustomFunction("TIMESTAMP", ["date", "time"])
    TIME = CustomFunction("TIME", ["time"])
    ADDDATE = CustomFunction("ADDDATE", ["date", "days"])
    ADDTIME = CustomFunction("ADDTIME", ["date", "time"])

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
    # SHIFT WINDOW -- New Added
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

    # --- NEW: clamped deduction subquery (separate from display subquery) --- #<-- changes
    pol_deduction_subquery = (
        frappe.qb.from_(PersonalOutLog)
        .select(
            IfNull(
                Sum(
                    IF(
                        TIME(PersonalOutLog.out_time) > TIME(shift_end),
                        0,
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
            Attendance.name,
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
            # IF(Attendance.late_entry, TIMEDIFF(TIME(Attendance.in_time), ShiftType.start_time), None).as_('late_hrs'),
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
            # TIMEDIFF(Attendance.out_time, Attendance.in_time).as_('spent_hours'),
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
            pol_deduction_subquery.as_("p_out_deduction_hrs"),  # <-- changes
            ################################################
            # ✅ FIXED NET WORKING HOURS -- Negative hours Issue solved
            SEC_TO_TIME(
                IfNull(
                    IF(
                        Attendance.status.isin(["A", "ERR"]),
                        0,
                        TIME_TO_SEC(TIMEDIFF(effective_out, effective_in))
                        # - IfNull(TIME_TO_SEC(pol_subquery.hrs), 0)
                        - pol_deduction_subquery,  # <-- changes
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
        .where(
            (
                Attendance.docstatus == 1
                #  &
                #  IF(ShiftAssignment.shift_type, ShiftAssignment.shift_type == Attendance.shift,
                #     Attendance.shift == ShiftType.name
                #     # Employee.default_shift == ShiftType.name
                #     )
            )
        )
        .orderby(Attendance.attendance_date, order=frappe.qb.asc)
    )

    for condition in conditions:
        query = query.where(condition)

    data = query.run(as_dict=1)
    if not data:
        return

    data = process_data(data, from_date, to_date, employee)
    totals = get_totals(data, employee)

    # return data
    return {"data": data, "totals": totals}


def get_conditions(from_date, to_date, employee):
    """Return a list of QB conditions instead of raw SQL string."""
    Attendance = frappe.qb.DocType("Attendance")

    # fallback to frappe.form_dict if not passed explicitly
    from_date = from_date or frappe.form_dict.get("from_date")
    to_date = to_date or frappe.form_dict.get("to_date")
    employee = employee or frappe.form_dict.get("employee")

    conditions = []

    if from_date and to_date:
        conditions.append(Attendance.attendance_date.between(from_date, to_date))
    if employee:
        conditions.append(Attendance.employee == employee)

    return conditions


def process_data(data, from_date, to_date, employee):
    processed = {}
    result = []
    holidays = []
    wo = []
    emp_det = frappe.db.get_value(
        "Employee",
        employee,
        [
            "default_shift",
            "holiday_list",
            "date_of_joining",
            "employee_name",
            "company",
            "department",
            "allowed_personal_hours",
            "designation",
            "old_punch_id",
            "middle_name",
            "gender",
            "date_of_birth",
            "branch",
        ],
        as_dict=1,
    )

    default_shift = emp_det.get("default_shift")  # <<< CHANGED

    shift = ""
    for row in data:
        shift = row.shift_name

    if not shift:
        shift = default_shift  # <<< CHANGED

    # shift = emp_det.get("default_shift")
    shift_det = frappe.db.get_value(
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
    shift_hours = flt(shift_det.get("shift_hours"))
    grace_period = shift_det.get("early_exit_grace_period")

    EmployeeCheckin = frappe.qb.DocType("Employee Checkin")
    addition_day = add_days(to_date, 1)

    # checkins = (
    # 	frappe.qb.from_(EmployeeCheckin)
    # 	.select(
    # 		Date(EmployeeCheckin.time).as_("login_date"),
    # 		EmployeeCheckin.attendance,
    # 		Count(EmployeeCheckin.name).as_("cnt")
    # 	)
    # 	.where(
    # 		(EmployeeCheckin.time.between(from_date, addition_day)) &
    # 		(EmployeeCheckin.employee == employee)
    # 		&
    # 		(EmployeeCheckin.attendance.isnotnull()) &
    # 		(EmployeeCheckin.attendance != "")
    # 	)
    # 	.groupby(EmployeeCheckin.attendance)
    # ).run(as_dict=True)

    ################################################
    from_date_time = get_datetime(from_date)
    to_date_time = get_datetime(f"{addition_day} 23:59:59")

    is_night_shift = get_time(shift_det.get("start_time")) > get_time(
        shift_det.get("end_time")
    )

    TIME = CustomFunction("TIME", ["time"])
    IF = CustomFunction("IF", ["condition", "true_expr", "false_expr"])

    # Modify the checkins query to handle night shifts:
    if is_night_shift:
        # For night shifts, group check-ins by the shift start date
        # If time is before shift start (meaning it's from next day), use previous date
        shift_start_time = shift_det.get("start_time")
        checkins = (
            frappe.qb.from_(EmployeeCheckin)
            .select(
                IF(
                    TIME(EmployeeCheckin.time)
                    < shift_start_time,  # shift_start_time = 23:00:00 and time =  22:00:00
                    Date(EmployeeCheckin.time - timedelta(days=1)),  #
                    Date(EmployeeCheckin.time),
                ).as_("login_date"),
                EmployeeCheckin.attendance,
                Count(EmployeeCheckin.name).as_("cnt"),
            )
            .where(
                (EmployeeCheckin.time.between(from_date_time, to_date_time))
                & (EmployeeCheckin.employee == employee)
                & (EmployeeCheckin.attendance.isnotnull())
                & (EmployeeCheckin.attendance != "")
            )
            .groupby(EmployeeCheckin.attendance)
        ).run(as_dict=True)
    else:
        # Keep existing logic for day shifts
        checkins = (
            frappe.qb.from_(EmployeeCheckin)
            .select(
                Date(EmployeeCheckin.time).as_("login_date"),
                EmployeeCheckin.attendance,
                Count(EmployeeCheckin.name).as_("cnt"),
            )
            .where(
                (EmployeeCheckin.time.between(from_date_time, to_date_time))
                & (EmployeeCheckin.employee == employee)
                & (EmployeeCheckin.attendance.isnotnull())
                & (EmployeeCheckin.attendance != "")
            )
            .groupby(EmployeeCheckin.attendance)
        ).run(as_dict=True)
    #########################################################

    checkins = {row.login_date: row.cnt for row in checkins}

    # od = frappe.get_list("Employee Checkin",{'employee':employee,'source':"Outdoor Duty", "time": ['between',[from_date,add_days(to_date,1)]]},'date(time) as login_date', pluck='login_date',group_by='login_date')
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
        # holidays = frappe.get_list("Holiday", {"parent": hl_name,
        # 			"holiday_date":["between",[from_date, to_date]]}, ["holiday_date","weekly_off"], ignore_permissions=1)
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

    for row in data:
        # for security grace period 45 min
        if grace_period != 0:
            if not (row.early_hrs):
                if row.status == "Absent":
                    row.net_wrk_hrs = timedelta(0)
                    row.total_pay_hrs = timedelta(0)
                elif row.status == "Leave Without Pay":
                    # FIXED: Force LWP to 0 hours
                    row.net_wrk_hrs = timedelta(0)
                    row.total_pay_hrs = timedelta(0)
                elif row.late_hrs or row.p_out_hrs:
                    late = row.late_hrs or timedelta(0)
                    # p_out = row.p_out_hrs or timedelta(0)
                    p_out = timedelta(
                        seconds=row.p_out_deduction_hrs or 0
                    )  # <-- changes
                    total = late + p_out

                    row.net_wrk_hrs = timedelta(hours=shift_hours) - total
                    # row.total_pay_hrs = timedelta(0)
                    row.total_pay_hrs = row.net_wrk_hrs + (
                        row.ot_hours or timedelta(0)
                    )  # <-- changes
                else:
                    row.net_wrk_hrs = timedelta(hours=shift_hours)
                    row.total_pay_hrs = row.net_wrk_hrs + (row.ot_hours or timedelta(0))

        if row.lh:
            row.status = STATUS.get(row.status) or "LH"
        shift_hours_in_sec = 0  # <-- changes
        if row.shift_hours:
            shift_hours_in_sec = row.shift_hours * 3600
            if row.status not in ["Leave Without Pay", "Absent"]:
                if (
                    row.net_wrk_hrs.total_seconds() > shift_hours_in_sec
                    or (shift_hours_in_sec - row.net_wrk_hrs.total_seconds()) < 60
                ):
                    row.net_wrk_hrs = timedelta(hours=row.shift_hours)
            leave_status = frappe.db.get_value(
                "Leave Type", {"name": row.status, "is_earned_leave": 1}, ["name"]
            )
            if leave_status:
                row.status = STATUS.get(row.status) or row.status
                row.net_wrk_hrs = timedelta(hours=row.shift_hours)
        else:
            # shift = emp_det.get("default_shift")
            # shift_det = frappe.db.get_value("Shift Type", shift, ['shift_hours','start_time', 'end_time'], as_dict=1)
            # shift_hours = flt(shift_det.get("shift_hours"))
            # shift_name = f"{format_time(shift_det.get('start_time'))} To {format_time(shift_det.get('end_time'))}"
            # row.shift = shift_name
            # <<< CHANGED
            row_shift_det = get_shift_for_date(
                employee, row.attendance_date, default_shift
            )
            row_shift_hours = flt(row_shift_det.get("shift_hours"))
            row_shift_name = f"{format_time(row_shift_det.get('start_time'))} To {format_time(row_shift_det.get('end_time'))}"
            row.shift = row_shift_name
            # <<< CHANGED END

            leave_status = frappe.db.get_value(
                "Leave Type", {"name": row.status, "is_earned_leave": 1}, ["name"]
            )
            e_leave_status = frappe.db.get_value(
                "Leave Type",
                {"name": row.status, "max_continuous_days_allowed": [">", 0]},
                ["name"],
            )

            # FIXED: Check if LWP specifically
            is_lwp = frappe.db.get_value(
                "Leave Type", {"name": row.status, "is_lwp": 1}, ["name"]
            )

            if is_lwp:
                # Force LWP to 0 hours
                row.status = STATUS.get(row.status) or row.status
                row.net_wrk_hrs = timedelta(0)
            elif leave_status or e_leave_status:
                row.status = STATUS.get(row.status) or row.status
                row.net_wrk_hrs = timedelta(hours=row_shift_hours)  # <<< CHANGED
            else:
                row.net_wrk_hrs = timedelta(0)

        row["total_pay_hrs"] = row.net_wrk_hrs + (row.get("ot_hours") or timedelta(0))
        row.status = STATUS.get(row.status) or row.status
        processed[row.attendance_date] = row

    # ot_for_wo = frappe.get_all("OT Log", {"employee":employee,"attendance_date": ["between",[from_date,to_date]], "is_cancelled":0}, ["attendance_date","allowed_ot as ot_hours", "first_in as in_time", "last_out as out_time"])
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
    date_range = get_date_range(from_date, to_date)

    for date in date_range:
        row = processed.get(date, ot_for_wo.get(date, {}))
        status = row.get("status") or "XX"

        #########################################################
        # Check for odd checkin count first, but don't override WO/Holiday status later
        has_checkin_error = False
        # frappe.log_error(message=f"{checkins=}", title="Checkins -- Monthly In Out")
        if count := checkins.get(date):
            if count % 2 != 0:
                has_checkin_error = True
        #########################################################
        # ---- NEW: resolve the shift active on THIS specific date, for OD/WO/Holiday/fallback use ---- #<<< CHANGED
        date_shift_det = get_shift_for_date(employee, date, default_shift)  # <<< NEW
        date_shift_hours = flt(date_shift_det.get("shift_hours"))  # <<< NEW
        date_shift_name = f"{format_time(date_shift_det.get('start_time'))} To {format_time(date_shift_det.get('end_time'))}"  # <<< NEW

        if date in od:
            status = "OD"
            row["status"] = status
            date_time = datetime.combine(
                getdate(date), get_time(date_shift_det.start_time)
            )  # <<< CHANGED
            if first_in_last_out := get_checkins(employee, date_time):
                row["in_time"] = get_time(first_in_last_out[0].get("time"))
                row["out_time"] = get_time(first_in_last_out[-1].get("time"))
            if row.get("ot_hours"):
                if ot_hours := row.get("ot_hours"):
                    row["total_pay_hrs"] = ot_hours
            else:
                row["total_pay_hrs"] = row.get("total_pay_hrs") or timedelta(0)
        elif date in wo and (date >= getdate(emp_det.get("date_of_joining"))):
            # status = "WO"
            # date_time = datetime.combine(getdate(date), get_time(shift_det.start_time))
            # if first_in_last_out := get_checkins(employee,date_time):
            # 	row["in_time"] = get_time(first_in_last_out[0].get("time"))
            # 	row["out_time"] = get_time(first_in_last_out[-1].get("time"))
            # if ot_hours:=row.get("ot_hours"):
            # 	row['total_pay_hrs'] = ot_hours
            if row.get("status") not in ["LWP", "PL", "CL", "SL", "ML", "WFH"]:
                status = "WO"
                row["status"] = status
                date_time = datetime.combine(
                    getdate(date), get_time(date_shift_det.start_time)
                )  # <<< CHANGED
                ########### bhavika  ##############
                if first_in_last_out := get_checkins(employee, date_time):
                    # Ignore check-ins that already belong to another attendance
                    has_previous_attendance = False

                    for ci in first_in_last_out:
                        if frappe.db.get_value(
                            "Employee Checkin", ci.get("employee_checkin"), "attendance"
                        ):
                            has_previous_attendance = True
                            break

                    if has_previous_attendance:
                        has_checkin_error = False
                        row["in_time"] = ""
                        row["out_time"] = ""

                    else:
                        if len(first_in_last_out) % 2 != 0:
                            row["status"] = "ERR"

                        if len(first_in_last_out) == 1:
                            # Single punch
                            if first_in_last_out[0].get("type") == "IN":
                                row["in_time"] = get_time(
                                    first_in_last_out[0].get("time")
                                )
                                row["out_time"] = ""
                            else:
                                row["in_time"] = ""
                                row["out_time"] = get_time(
                                    first_in_last_out[0].get("time")
                                )
                        else:
                            # 2, 3, 4, 5... punches
                            row["in_time"] = get_time(first_in_last_out[0].get("time"))
                            row["out_time"] = get_time(
                                first_in_last_out[-1].get("time")
                            )
                else:
                    # No check-ins found for this WO date - clean WO
                    has_checkin_error = False

                # Add OT hours if OT Log exists (created 1-2 days after work)
                if ot_hours := row.get("ot_hours"):
                    row["total_pay_hrs"] = ot_hours
            ##########################################################################
        elif (date in holidays) and (date >= getdate(emp_det.get("date_of_joining"))):
            if row.get("status") in ["LWP", "PL", "CL", "SL", "ML", "WFH"]:
                pass
            else:
                status = "H"
                row["net_wrk_hrs"] = timedelta(hours=date_shift_hours)  # <<< CHANGED
                row["total_pay_hrs"] = timedelta(hours=date_shift_hours)  # <<< CHANGED
        else:
            status = "XX"
        # Apply ERR status only if the date is NOT a WO, Holiday, or OD
        # if has_checkin_error and status not in ["WO", "H", "OD"]:
        if has_checkin_error:
            status = "ERR"
            row["net_wrk_hrs"] = timedelta(0)
            row["total_pay_hrs"] = timedelta(0)
        temp = {
            "login_date": date,
            "shift": date_shift_name,
            "status": status,
            "employee": employee,
            "employee_name": emp_det.get("employee_name"),
            "company": emp_det.get("company"),
            "branch": emp_det.get("branch"),
            "department": emp_det.get("department"),
            "designation": emp_det.get("designation"),
            "old_punch_id": emp_det.get("old_punch_id"),
            "middle_name": emp_det.get("middle_name"),
            "gender": emp_det.get("gender"),
            "date_of_birth": emp_det.get("date_of_birth"),
            "date_of_joining": emp_det.get("date_of_joining"),
            "allowed_personal_hours": emp_det.get("allowed_personal_hours"),
            "attendance_date": date,
            "shift_hours": flt(shift_det.get("shift_hours")),
        }
        if not row.get("spent_hours"):
            row["spent_hours"] = None
        temp.update(row)
        result.append(temp)
    return result


def get_shift_for_date(employee, check_date, default_shift):
    assigned_shift = frappe.db.get_value(
        "Shift Assignment",
        {
            "employee": employee,
            "docstatus": 1,
            "start_date": ["<=", check_date],
        },
        ["shift_type", "end_date"],
        as_dict=True,
        order_by="start_date desc",
    )
    if assigned_shift and (
        not assigned_shift.end_date or assigned_shift.end_date >= check_date
    ):
        shift = assigned_shift.shift_type
    else:
        shift = default_shift

    shift_det = frappe.db.get_value(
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
    return shift_det


def get_date_range(start_date, end_date):
    import datetime

    start_date = getdate(start_date)
    end_date = getdate(end_date)

    range = []
    delta = datetime.timedelta(days=1)
    current_date = start_date

    while current_date <= end_date:
        range.append(current_date)
        current_date += delta

    return range


@frappe.whitelist(allow_guest=True)
def employee_details(branch=None, company=None, department=None):
    company = frappe.form_dict["company"]
    department = frappe.form_dict["department"]
    branch = frappe.form_dict["branch"]

    Employee = frappe.qb.DocType("Employee")
    data = (
        frappe.qb.from_(Employee)
        .select(
            Employee.name.as_("employee"),
            Employee.employee_name,
            Employee.company,
            Employee.department,
            Employee.default_shift.as_("shift"),
            Employee.designation,
            Employee.old_punch_id,
            Employee.branch,
        )
        .where(
            (Employee.company == company)
            & (Employee.department == department)
            & (Employee.branch == branch)
            & (Employee.status == "Active")
        )
    ).run(as_dict=True)

    return data


def get_totals(data, employee):
    totals = {
        "employee": data[0].get("employee") if data else "Unknown",
        "employee_name": data[0].get("employee_name") if data else "Unknown",
        "company": data[0].get("company") if data else "Unknown",
        "department": data[0].get("department") if data else "Unknown",
        "designation": data[0].get("designation") if data else "Unknown",
        "old_punch_id": data[0].get("old_punch_id") if data else "Unknown",
        "net_wrk_hrs": timedelta(0),
        "spent_hours": timedelta(0),
        "late_hrs": timedelta(0),
        "early_hrs": timedelta(0),
        "p_out_hrs": timedelta(0),
        "ot_hours": timedelta(0),
        "total_pay_hrs": timedelta(0),
        "late_count": 0,
    }

    late_count = 0
    penalty_days = 0
    totals["shift_hours"] = 0.0
    half_day_count = 0
    shift = ""
    personal_out = timedelta(0)  # <-- changes
    personal_out_dedu = timedelta(0)

    for row in data:
        personal_out += row.get("p_out_hrs") or timedelta(0)  # <-- changes
        personal_out_dedu += timedelta(
            seconds=(row.get("p_out_deduction_hrs") or 0)
        )  # <-- changes

        totals["net_wrk_hrs"] += row.get("net_wrk_hrs") or timedelta(0)
        totals["total_pay_hrs"] += row.get("total_pay_hrs") or timedelta(0)
        totals["ot_hours"] += row.get("ot_hours") or timedelta(0)
        totals["early_hrs"] += row.get("early_hrs") or timedelta(0)
        totals["late_hrs"] += row.get("late_hrs") or timedelta(0)
        # totals["p_out_hrs"] += (row.get("p_out_hrs") or timedelta(0))
        totals["p_out_hrs"] = personal_out_dedu or timedelta(0)  # <-- changes
        totals["spent_hours"] += row.get("spent_hours") or timedelta(0)
        shift = row.get("shift_name")

        if row.get("late_entry"):
            late_count += 1
        if not totals["shift_hours"] and row.get("shift_hours"):
            totals["shift_hours"] = flt(row.get("shift_hours"))
        if row.get("lh"):
            half_day_count += 1

    totals["late_count"] = late_count
    totals["half_day_count"] = half_day_count

    half_day_shift_hours = frappe.db.get_value(
        "Shift Type", {"name": shift}, "working_hours_threshold_for_half_day"
    )
    totals["half_day_days"] = flt(
        (half_day_count * flt(half_day_shift_hours)) / flt(totals["shift_hours"] or 1),
        2,
    )

    if late_count > 4 and late_count < 10:
        penalty_days = 0.5
    if late_count >= 10 and late_count < 15:
        penalty_days = 1
    if late_count >= 15:
        penalty_days = 1.5

    conversion_factor = 3600 * flt(totals.get("shift_hours", 1))
    conversion_factor = 0
    con_factor = 3600 * flt(totals["shift_hours"])
    if con_factor > 0:
        conversion_factor = con_factor
    else:
        conversion_factor = 1

    shift_hour_value = frappe.db.get_value(
        "Shift Type",
        {"name": frappe.db.get_value("Employee", employee, "default_shift")},
        "shift_hours",
    ) or timedelta(0)
    if totals["shift_hours"]:
        penalty_hrs = timedelta(
            hours=flt(totals["shift_hours"]) * penalty_days
        ) or timedelta(0)
    else:
        penalty_hrs = timedelta(
            hours=flt(shift_hour_value) * penalty_days
        ) or timedelta(0)

    for key in [
        "net_wrk_hrs",
        "spent_hours",
        "late_hrs",
        "early_hrs",
        "p_out_hrs",
        "ot_hours",
        "total_pay_hrs",
    ]:
        totals[f"total_days_{key}"] = (
            flt(totals[key].total_seconds() / conversion_factor, 2)
            if conversion_factor
            else 0
        )

    allowed_personal_hours = frappe.db.get_value(
        "Employee", employee, "allowed_personal_hours"
    ) or timedelta(0)
    totals["refund"] = min(
        allowed_personal_hours,
        (totals["early_hrs"] + totals["late_hrs"] + totals["p_out_hrs"]),
    )
    totals["refund_days"] = (
        flt(totals["refund"].total_seconds() / conversion_factor, 2)
        if conversion_factor
        else 0
    )

    totals["penalty_days"] = penalty_days

    totals["net_pay_hrs"] = (
        totals["net_wrk_hrs"] + totals["ot_hours"] + totals["refund"] - penalty_hrs
    )
    totals["net_pay_days"] = (
        flt(totals["net_pay_hrs"].total_seconds() / conversion_factor, 2)
        if conversion_factor
        else 0
    )

    totals["net_pay_hrs_wo_ot"] = totals["net_wrk_hrs"] + totals["refund"] - penalty_hrs
    totals["net_pay_days_wo_ot"] = (
        flt(totals["net_pay_hrs_wo_ot"].total_seconds() / conversion_factor, 2)
        if conversion_factor
        else 0
    )

    return totals
