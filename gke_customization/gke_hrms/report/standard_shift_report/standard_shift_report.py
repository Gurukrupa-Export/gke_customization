# Copyright (c) 2024, Gurukrupa Export and contributors
# For license information, please see license.txt

from datetime import timedelta

import frappe
from frappe import _
from frappe.query_builder.functions import Date
from frappe.utils import add_days, add_to_date, getdate, today


def execute(filters=None):
    columns = get_columns(filters)
    data = get_data(filters)
    return columns, data


def get_data(filters=None):
    validate_filters(filters)

    data = frappe.db.sql(
        """
		SELECT
			attendance_date,
			in_time,
			spent_hours,
			status,
			adj_out,
			adj_spent_hour,
			rand_int,
			late_entry,
			TIME_FORMAT(ADDTIME(adj_out, SEC_TO_TIME(rand_int * 60)), "%%H:%%i") AS adj_out_2,
			TIMEDIFF(
				TIME_FORMAT(ADDTIME(adj_out, SEC_TO_TIME(rand_int * 60)), "%%H:%%i"),
				in_time
			) AS total_adj
		FROM (
			SELECT
				at.attendance_date,
				at.late_entry,
				TIME_FORMAT(at.in_time, "%%H:%%i") AS in_time,
				TIME_FORMAT(SEC_TO_TIME(at.working_hours * 3600), "%%H:%%i") AS spent_hours,
				IFNULL(at.leave_type, at.status) AS status,
				TIME_FORMAT(
					IF(
						TIMESTAMPDIFF(HOUR, at.in_time, at.out_time) >= 9,
						DATE_ADD(at.in_time, INTERVAL 9 HOUR),
						at.out_time
					),
					"%%H:%%i"
				) AS adj_out,
				TIME_FORMAT(
					TIMEDIFF(
						IF(
							TIMESTAMPDIFF(HOUR, at.in_time, at.out_time) >= 9,
							DATE_ADD(at.in_time, INTERVAL 9 HOUR),
							at.out_time
						),
						at.in_time
					),
					"%%H:%%i"
				) AS adj_spent_hour,
				FLOOR(RAND() * 10) AS rand_int
			FROM `tabAttendance` at
			WHERE at.docstatus = 1
				AND at.attendance_date BETWEEN %(from_date)s AND %(to_date)s
				AND at.employee = %(employee)s
		) AS subquery
		ORDER BY attendance_date ASC
		""",
        {
            "from_date": filters.get("from_date"),
            "to_date": filters.get("to_date"),
            "employee": filters.get("employee"),
        },
        as_dict=1,
    )

    if not data:
        return

    data = process_data(data, filters)
    data += get_totals(data)
    return data


def validate_filters(filters):
    if not (filters.get("from_date") and filters.get("to_date")):
        frappe.throw(_("From & To Dates are mandatory"))

    if not filters.get("employee"):
        frappe.throw(_("Please select an Employee"))


def process_data(data, filters):
    employee = filters.get("employee")
    from_date = filters.get("from_date")
    to_date = filters.get("to_date")

    emp_det = frappe.db.get_value(
        "Employee",
        employee,
        ["default_shift", "holiday_list", "date_of_joining"],
        as_dict=1,
    )
    od_dates = get_outdoor_duty_dates(employee, from_date, to_date)

    holiday_list = emp_det.holiday_list
    if emp_det.default_shift and not holiday_list:
        holiday_list = frappe.db.get_value(
            "Shift Type", emp_det.default_shift, "holiday_list"
        )

    weekly_offs = set()
    holidays = set()
    if holiday_list:
        for row in frappe.get_all(
            "Holiday",
            {"parent": holiday_list, "holiday_date": ["between", [from_date, to_date]]},
            ["holiday_date", "weekly_off"],
        ):
            if row.weekly_off:
                weekly_offs.add(row.holiday_date)
            else:
                holidays.add(row.holiday_date)

    processed = {}
    for row in data:
        if row.status in "Present":
            row.status = "P"
        if row.status in "Absent":
            row.status = "A"
        processed[row.attendance_date] = row

    ot_for_wo = {
        row.attendance_date: row
        for row in frappe.get_all(
            "OT Log",
            {
                "employee": employee,
                "attendance_date": ["between", [from_date, to_date]],
                "is_cancelled": 0,
            },
            [
                "attendance_date",
                "allowed_ot as ot_hours",
                "first_in as in_time",
                "last_out as out_time",
            ],
        )
    }

    date_of_joining = getdate(emp_det.date_of_joining)
    result = []
    for date in get_date_range(from_date, to_date):
        row = processed.get(date, ot_for_wo.get(date, {}))

        if date in od_dates:
            status = "OD"
        elif date in weekly_offs and date >= date_of_joining:
            status = "WO"
        elif date in holidays and date >= date_of_joining:
            status = "H"
        else:
            status = "XX"

        day_row = {"attendance_date": date, "status": status}
        day_row.update(row)
        if status == "OD":
            day_row["status"] = "OD"
        result.append(day_row)

    return result


def get_outdoor_duty_dates(employee, from_date, to_date):
    checkin = frappe.qb.DocType("Employee Checkin")
    login_date = Date(checkin.time)

    return set(
        frappe.qb.from_(checkin)
        .select(login_date.as_("login_date"))
        .where(checkin.employee == employee)
        .where(checkin.source == "Outdoor Duty")
        .where(checkin.time[from_date : add_days(to_date, 1)])
        .groupby(login_date)
        .run(pluck="login_date")
    )


def get_totals(data):
    total_hours = timedelta(0)
    for row in data:
        total_hours += str_to_timedelta(row.get("total_adj") or "00:00")

    net_days = total_hours.total_seconds() / 3600 / 9

    return (
        {"adj_out_2": _("Total Hours"), "total_adj": total_hours},
        {"adj_out_2": _("Net Days"), "total_adj": round(net_days, 2)},
    )


def get_columns(filters=None):
    return [
        {
            "label": _("Attendance Date"),
            "fieldname": "attendance_date",
            "fieldtype": "Data",
            "width": 250,
        },
        {
            "label": _("Status"),
            "fieldname": "status",
            "fieldtype": "Data",
            "width": 150,
        },
        {
            "label": _("Late Entry"),
            "fieldname": "late_entry",
            "fieldtype": "Data",
            "width": 150,
        },
        {
            "label": _("In Time"),
            "fieldname": "in_time",
            "fieldtype": "Data",
            "width": 150,
        },
        {
            "label": _("Out Time"),
            "fieldname": "adj_out_2",
            "fieldtype": "Data",
            "width": 150,
        },
        {
            "label": _("Total Spent Hours"),
            "fieldname": "total_adj",
            "fieldtype": "Data",
            "width": 250,
        },
    ]


def get_date_range(start_date, end_date):
    current_date = getdate(start_date)
    end_date = getdate(end_date)

    dates = []
    while current_date <= end_date:
        dates.append(current_date)
        current_date += timedelta(days=1)

    return dates


@frappe.whitelist()
def get_month_range():
    from frappe.utils.dateutils import get_dates_from_timegrain, get_period

    end = today()
    start = add_to_date(end, months=-12)
    periodic_range = get_dates_from_timegrain(start, end, "Monthly")
    periods = [get_period(row) for row in periodic_range]
    periods.reverse()
    return periods


def str_to_timedelta(time_str):
    # seconds are ignored on purpose
    hours, minutes = map(int, str(time_str).split(":")[:2])
    return timedelta(hours=hours, minutes=minutes)
