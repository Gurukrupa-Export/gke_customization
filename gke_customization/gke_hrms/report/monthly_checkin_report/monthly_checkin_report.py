# Copyright (c) 2026, Gurukrupa Export and contributors
# For license information, please see license.txt

import frappe
from frappe.utils import add_days, add_to_date, get_datetime, get_time, getdate

from gke_customization.gke_hrms.doctype.monthly_in_out_log.monthly_in_out_log import (
    get_attendance_details_by_date,
)

# Roles that can see any employee / whole department (use exact role names)
PRIVILEGED_ROLES = {"System Manager", "GK HR"}


def execute(filters=None):
    filters = frappe._dict(filters or {})
    columns = get_columns()
    data = get_data(filters)
    return columns, data


def has_full_access():
    return bool(PRIVILEGED_ROLES & set(frappe.get_roles(frappe.session.user)))


def get_department_employees(company=None, department=None, branch=None):
    emp_filters = {"status": "Active"}
    if company:
        emp_filters["company"] = company
    if department:
        emp_filters["department"] = department
    if branch:
        emp_filters["branch"] = branch

    return frappe.get_all(
        "Employee",
        filters=emp_filters,
        pluck="name",
        order_by="employee_name asc",
        ignore_permissions=True,
    )


def get_date_range(filters):
    from_date = filters.get("from_date")
    to_date = filters.get("to_date")

    if not from_date or not to_date:
        return []

    from_date = getdate(from_date)
    to_date = getdate(to_date)

    date_list = []
    current_date = from_date

    while current_date <= to_date:
        date_list.append(current_date)
        current_date = add_days(current_date, 1)

    return date_list


def get_employee_list(employee, department=None):
    """
    Return a list of Employee IDs that report to the given employee, including the employee itself.

    This function fetches all employees whose `reports_to` field matches the provided employee ID.
    It then returns a list containing their employee IDs (`name`) along with the given employee.
    """
    if not employee:
        return []

    filters = {"reports_to": employee, "status": "Active"}
    if department:
        filters["department"] = department
    employees = frappe.get_all(
        "Employee",
        filters=filters,
        fields=["name"],
        ignore_permissions=True,
    )
    # frappe.throw(str(employees))

    # selected employee first, no duplicates
    employee_ids = [employee] + [
        emp["name"] for emp in employees if emp["name"] != employee
    ]

    return employee_ids


def get_employee_holiday_and_weekoff(employee, company, from_date, to_date):
    hl_name = frappe.db.get_value("Employee", employee, "holiday_list")

    # fallback to shift holiday list
    if not hl_name:
        shift_type = frappe.db.get_value("Employee", employee, "default_shift")
        if shift_type:
            hl_name = frappe.db.get_value("Shift Type", shift_type, "holiday_list")

    # fallback to company default holiday list
    if not hl_name and company:
        hl_name = frappe.db.get_value("Company", company, "default_holiday_list")

    if not hl_name:
        return [], []

    holidays = frappe.get_all(
        "Holiday",
        {"parent": hl_name, "holiday_date": ["between", [from_date, to_date]]},
        ["holiday_date", "weekly_off"],
        ignore_permissions=1,
    )

    wo = [row.holiday_date for row in holidays if row.weekly_off]
    holiday_dates = [row.holiday_date for row in holidays if not row.weekly_off]

    return holiday_dates, wo


def get_employee_map(employee_list):
    employees = frappe.get_all(
        "Employee",
        filters={"name": ["in", employee_list]},
        fields=["name", "employee_name", "old_punch_id", "department", "default_shift"],
        ignore_permissions=True,
    )
    return {d.name: d for d in employees}


def get_shift_map(employee_map, date_range):
    """Return {(employee, date): (start_time, end_time, shift_type)}."""
    if not employee_map or not date_range:
        return {}

    assignments = frappe.get_all(
        "Shift Assignment",
        filters={
            "employee": ["in", list(employee_map)],
            "start_date": ["<=", max(date_range)],
            "status": "Active",
            "docstatus": 1,
        },
        fields=["employee", "start_date", "shift_type"],
        order_by="start_date desc",
        ignore_permissions=True,
    )
    assignment_map = {}
    for row in assignments:
        assignment_map.setdefault(row.employee, []).append(row)

    shift_types = {
        d.name: (d.start_time, d.end_time)
        for d in frappe.get_all(
            "Shift Type",
            fields=["name", "start_time", "end_time"],
            ignore_permissions=True,
        )
    }

    shift_map = {}
    for emp, details in employee_map.items():
        for date in date_range:
            shift_type = (
                next(
                    (
                        d.shift_type
                        for d in assignment_map.get(emp, [])
                        if d.start_date <= getdate(date)
                    ),
                    None,
                )
                or details.default_shift
            )

            if shift_type:
                start_time, end_time = shift_types.get(shift_type, (None, None))
                shift_map[(emp, date)] = (start_time, end_time, shift_type)

    return shift_map


def get_attendance_map(employee_list, date_range):
    if not date_range:
        return {}

    attendance_list = frappe.get_all(
        "Attendance",
        filters={
            "employee": ["in", employee_list],
            "attendance_date": ["between", [min(date_range), max(date_range)]],
            "docstatus": 1,
        },
        fields=[
            "employee",
            "attendance_date",
            "in_time",
            "out_time",
            "custom_is_employee_attendance_tool",
        ],
        order_by="creation desc",
        ignore_permissions=True,
    )
    attendance_map = {}
    for row in attendance_list:
        attendance_map.setdefault((row.employee, row.attendance_date), row)

    return attendance_map


def get_checkin_window(date, shift, attendance):
    """Time range used for check-ins that are not matched by shift_actual_start."""
    if attendance and attendance.in_time and attendance.out_time:
        return get_datetime(attendance.in_time), get_datetime(attendance.out_time)

    start_time, end_time = shift[0], shift[1]
    if not start_time or not end_time:
        start_dt = get_datetime(str(date) + " 00:00:00")
        return start_dt, add_to_date(start_dt, days=1)

    start_dt = get_datetime(f"{date} {start_time}")
    end_dt = get_datetime(f"{date} {end_time}")

    if get_time(end_time) < get_time(start_time):
        end_dt = add_to_date(end_dt, days=1)

    return add_to_date(start_dt, minutes=-90), add_to_date(end_dt, minutes=90)


def get_checkin_map(employee_list, date_range, shift_map, attendance_map):
    """Return {(employee, date): check-ins sorted by time}."""
    if not employee_list or not date_range:
        return {}

    shift_checkins = frappe.get_all(
        "Employee Checkin",
        filters={
            "employee": ["in", employee_list],
            "shift_actual_start": [
                "between",
                [f"{min(date_range)} 00:00:00", f"{max(date_range)} 23:59:59"],
            ],
        },
        fields=["employee", "time", "log_type", "shift_actual_start"],
        order_by="time asc",
    )
    checkin_map = {}
    for row in shift_checkins:
        checkin_map.setdefault(
            (row.employee, getdate(row.shift_actual_start)), []
        ).append(row)

    windows = {
        (emp, date): get_checkin_window(
            date,
            shift_map.get((emp, date), (None, None, None)),
            attendance_map.get((emp, getdate(date))),
        )
        for emp in employee_list
        for date in date_range
        if (emp, getdate(date)) not in checkin_map
    }
    if not windows:
        return checkin_map

    fallback_employees = list({emp for emp, date in windows})
    time_checkins = frappe.get_all(
        "Employee Checkin",
        filters={
            "employee": ["in", fallback_employees],
            "time": [
                "between",
                [
                    min(w[0] for w in windows.values()),
                    max(w[1] for w in windows.values()),
                ],
            ],
        },
        fields=["employee", "time", "log_type"],
        order_by="time asc",
    )
    employee_checkins = {}
    for row in time_checkins:
        employee_checkins.setdefault(row.employee, []).append(row)

    for (emp, date), (start_dt, end_dt) in windows.items():
        checkin_map[(emp, getdate(date))] = [
            d for d in employee_checkins.get(emp, []) if start_dt <= d.time <= end_dt
        ]

    return checkin_map


def get_in_out_times(checkins, attendance):
    in_times = []
    out_times = []

    for index, checkin in enumerate(checkins):
        times = in_times if index % 2 == 0 else out_times
        times.append(checkin.time.strftime("%H:%M:%S"))

    error_status = "ERR" if len(checkins) % 2 else ""

    if (
        (not in_times or not out_times)
        and attendance
        and attendance.custom_is_employee_attendance_tool
        and attendance.in_time
        and attendance.out_time
    ):
        in_times.append(attendance.in_time.strftime("%H:%M:%S"))
        out_times.append(attendance.out_time.strftime("%H:%M:%S"))

    return in_times, out_times, error_status


def get_holiday_weekoff_map(employee_list, company, from_date, to_date):
    """
    Returns:
    {
        "EMP-0001": {"holidays": [...], "weekoffs": [...]},
        "EMP-0002": {"holidays": [...], "weekoffs": [...]}
    }
    """

    if not employee_list:
        return {}

    from_date = getdate(from_date)
    to_date = getdate(to_date)

    # 1) Fetch employee holiday_list + default_shift
    employees = frappe.get_all(
        "Employee",
        filters={"name": ["in", employee_list]},
        fields=["name", "holiday_list", "default_shift"],
        ignore_permissions=1,
    )

    emp_map = {e.name: e for e in employees}

    # 2) Fetch shift holiday_list
    shift_types = list({e.default_shift for e in employees if e.default_shift})

    shift_map = {}
    if shift_types:
        shifts = frappe.get_all(
            "Shift Type",
            filters={"name": ["in", shift_types]},
            fields=["name", "holiday_list"],
            ignore_permissions=1,
        )
        shift_map = {s.name: s.holiday_list for s in shifts}

    # 3) Company fallback holiday list
    company_holiday_list = None
    if company:
        company_holiday_list = frappe.db.get_value(
            "Company", company, "default_holiday_list"
        )

    # 4) Resolve holiday list per employee
    emp_holiday_list = {}
    for emp in employee_list:
        row = emp_map.get(emp)

        hl = row.holiday_list if row and row.holiday_list else None

        if not hl and row and row.default_shift:
            hl = shift_map.get(row.default_shift)

        if not hl:
            hl = company_holiday_list

        emp_holiday_list[emp] = hl

    # 5) Unique holiday lists
    holiday_lists = list({hl for hl in emp_holiday_list.values() if hl})

    holiday_map = {emp: {"holidays": [], "weekoffs": []} for emp in employee_list}

    if not holiday_lists:
        return holiday_map

    # 6) Fetch all holidays in one query
    holidays = frappe.get_all(
        "Holiday",
        filters={
            "parent": ["in", holiday_lists],
            "holiday_date": ["between", [from_date, to_date]],
        },
        fields=["parent", "holiday_date", "weekly_off"],
        order_by="holiday_date asc",
        ignore_permissions=1,
    )

    # 7) Group by holiday list
    holiday_list_map = {}

    for row in holidays:
        if row.parent not in holiday_list_map:
            holiday_list_map[row.parent] = {"holidays": [], "weekoffs": []}

        if row.weekly_off:
            holiday_list_map[row.parent]["weekoffs"].append(row.holiday_date)
        else:
            holiday_list_map[row.parent]["holidays"].append(row.holiday_date)

    # 8) Assign holiday/weekoff per employee
    for emp, hl in emp_holiday_list.items():
        if hl and hl in holiday_list_map:
            holiday_map[emp] = holiday_list_map[hl]

    return holiday_map


def get_data(filters):
    company = filters.get("company")
    from_date = filters.get("from_date")
    to_date = filters.get("to_date")

    if not from_date or not to_date:
        frappe.throw("Please select From Date and To Date")

    if has_full_access():
        # System Manager / GK HR:
        #   employee selected -> only that employee
        #   no employee       -> whole department (department required)
        employee = filters.get("employee")
        if employee:
            employee_list = [employee]
        else:
            if not filters.get("department"):
                frappe.throw("Please select a Department or an Employee")
            employee_list = get_department_employees(
                company, filters.get("department"), filters.get("branch")
            )
    else:
        # Manager / normal employee:
        # always resolved from the logged-in user, any employee/department
        # value sent in the request is ignored.
        own = frappe.db.get_value(
            "Employee",
            {"user_id": frappe.session.user, "status": "Active"},
            ["name", "company"],
            as_dict=1,
        )
        if not own:
            frappe.throw("No active Employee record is linked to your user")

        company = company or own.company
        # Manager -> self + direct reports, otherwise only self
        employee_list = get_employee_list(own.name)

    if not employee_list:
        return []

    company = company or frappe.db.get_value("Employee", employee_list[0], "company")

    date_range = get_date_range(filters)
    holiday_map = get_holiday_weekoff_map(employee_list, company, from_date, to_date)

    attendance_details = {}

    for emp in employee_list:
        attendance_details[emp] = {}

        for date in date_range:
            res = get_attendance_details_by_date(company, emp, date) or frappe._dict()

            if res and res.get("records", []):
                data = res.get("records")[0]
                attendance_details[emp][date] = data
            else:
                attendance_details[emp][date] = {}

    final_data = process_data(attendance_details, date_range, holiday_map)

    return final_data


def get_columns():
    columns = [
        {
            "label": "Employee",
            "fieldname": "employee",
            "fieldtype": "Data",
            "width": 150,
        },
        {
            "label": "Employee Name",
            "fieldname": "employee_name",
            "fieldtype": "Data",
            "width": 200,
        },
        {
            "label": "Punch ID",
            "fieldname": "punch_id",
            "fieldtype": "Data",
            "width": 100,
        },
        {
            "label": "Department",
            "fieldname": "department",
            "fieldtype": "Data",
            "width": 150,
        },
        {"label": "Date", "fieldname": "login_date", "fieldtype": "Date", "width": 120},
        {
            "label": "Shift",
            "fieldname": "shift_type",
            "fieldtype": "Data",
            "width": 120,
        },
        {
            "label": "Attendance Status",
            "fieldname": "attendance_status",
            "fieldtype": "Data",
            "width": 150,
        },
        {"label": "In Time", "fieldname": "in_time", "fieldtype": "Data", "width": 100},
        {
            "label": "Out Time",
            "fieldname": "out_time",
            "fieldtype": "Data",
            "width": 100,
        },
        {"label": "Late", "fieldname": "late", "fieldtype": "Data", "width": 100},
        {
            "label": "Late Hrs",
            "fieldname": "late_hrs",
            "fieldtype": "Time",
            "width": 100,
        },
        {
            "label": "Early Hrs",
            "fieldname": "early_hrs",
            "fieldtype": "Time",
            "width": 100,
        },
        {"label": "OT Hrs", "fieldname": "ot_hours", "fieldtype": "Time", "width": 100},
    ]
    return columns


def process_data(attendance_details, date_range, holiday_map):
    report_data = []
    employee_list = list(attendance_details)
    employee_map = get_employee_map(employee_list)
    shift_map = get_shift_map(employee_map, date_range)
    attendance_map = get_attendance_map(employee_list, date_range)
    checkin_map = get_checkin_map(employee_list, date_range, shift_map, attendance_map)

    for emp, emp_dates in attendance_details.items():
        emp_holidays = holiday_map.get(emp, {}).get("holidays", [])
        emp_weekoffs = holiday_map.get(emp, {}).get("weekoffs", [])
        employee_details = employee_map.get(emp) or frappe._dict()

        for date in date_range:
            record = emp_dates.get(date, {}) or {}

            attendance_status = record.get("status")

            if not attendance_status:
                if date in emp_holidays:
                    attendance_status = "H"
                elif date in emp_weekoffs:
                    attendance_status = "WO"
                else:
                    attendance_status = "XX"

            if attendance_status not in [
                "Absent",
                "On Leave",
            ]:
                all_in_times, all_out_times, error_status = get_in_out_times(
                    checkin_map.get((emp, getdate(date)), []),
                    attendance_map.get((emp, getdate(date))),
                )
                attendance_status = error_status if error_status else attendance_status
            else:
                all_in_times, all_out_times = [], []

            assigned_shift_type = shift_map.get((emp, date), (None, None, None))[2]

            row = {
                "employee": record.get("employee") or emp,
                "employee_name": record.get("employee_name")
                or employee_details.get("employee_name"),
                "punch_id": record.get("punch_id")
                or employee_details.get("old_punch_id"),
                "department": record.get("department")
                or employee_details.get("department"),
                "login_date": record.get("login_date") or date,
                "shift_type": record.get("shift_type") or assigned_shift_type or "",
                "attendance_status": attendance_status,
                "in_time": ", ".join(all_in_times) or "",
                "out_time": ", ".join(all_out_times) or "",
                "late": record.get("late") or "",
                "late_hrs": record.get("late_hrs"),
                "early_hrs": record.get("early_hrs"),
                "ot_hours": record.get("ot_hours"),
            }

            report_data.append(row)

    return report_data
