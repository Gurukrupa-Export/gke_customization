import json
import math
from collections import defaultdict
from datetime import timedelta

import frappe
import openpyxl
from frappe import _
from frappe.utils import add_days, flt, get_datetime, getdate
from frappe.utils.file_manager import get_file_path

PIECE_WORK = "piecework"


def set_shift_details(employee, from_date):
    if not from_date:
        return

    matched_shift = None

    shift_assignments = frappe.get_all(
        "Shift Assignment",
        filters={
            "employee": employee,
            "docstatus": 1,
            "status": "Active",
        },
        fields=["shift_type", "start_date", "end_date"],
        order_by="start_date desc",
    )

    for shift in shift_assignments:
        if shift.end_date:
            if shift.start_date <= from_date <= shift.end_date:
                matched_shift = shift
                break
        elif from_date >= shift.start_date:
            matched_shift = shift
            break

    if matched_shift:
        return apply_shift_time(matched_shift.shift_type)

    default_shift = frappe.db.get_value("Employee", employee, "default_shift")

    if default_shift:
        return apply_shift_time(default_shift)

    frappe.throw(
        _("No Shift Assignment or Default Shift found for Employee {0}").format(
            employee
        )
    )


@frappe.whitelist()
def check_employee_active_validation_based_on_doj(employees, from_date=None):
    """Return warnings for employees relieved before From Date. Never blocks the form."""
    if isinstance(employees, str):
        employees = frappe.parse_json(employees)

    if not employees or not from_date:
        return []

    employee_ids = []
    for row in employees:
        employee = row.get("employee") if isinstance(row, dict) else row
        if employee:
            employee_ids.append(employee)

    if not employee_ids:
        return []

    from_date = getdate(from_date)
    relieved_employees = frappe.get_all(
        "Employee",
        filters={"name": ["in", employee_ids], "relieving_date": ["<", from_date]},
        fields=["name", "employee_name", "relieving_date"],
    )

    return [
        _(
            "Employee {0} ({1}) was relieved on {2}, before From Date. No attendance will be adjusted."
        ).format(
            frappe.bold(employee.employee_name),
            employee.name,
            frappe.format(employee.relieving_date, "Date"),
        )
        for employee in relieved_employees
    ]


def apply_shift_time(shift_type):
    shift = frappe.db.get_value(
        "Shift Type", shift_type, ["start_time", "end_time"], as_dict=True
    )

    if shift:
        start_time = shift.start_time
        end_time = shift.end_time

        total_hours = end_time - start_time

        return {
            "shift": shift_type,
            "in_time": start_time,
            "out_time": end_time,
            "total_hours": total_hours.total_seconds() / 3600,
        }


def get_employee_details_map(employees):
    if not employees:
        return {}

    employee_details = frappe.get_all(
        "Employee",
        filters={"name": ["in", list(set(employees))]},
        fields=[
            "name",
            "employee_name",
            "date_of_joining",
            "relieving_date",
            "status",
            "holiday_list",
            "employment_type",
            "ctc",
            "company",
        ],
    )
    return {details.name: details for details in employee_details}


def get_effective_period(employee_details, from_date, to_date):
    """Clamp the tool period to the employee's Date of Joining and Relieving Date."""
    start = getdate(from_date)
    end = getdate(to_date)

    if employee_details.date_of_joining:
        start = max(start, getdate(employee_details.date_of_joining))

    if employee_details.relieving_date:
        end = min(end, getdate(employee_details.relieving_date))

    if start > end:
        return None

    return start, end


def get_holiday_map(holiday_lists, from_date, to_date):
    holiday_map = defaultdict(set)
    holiday_lists = list(
        {holiday_list for holiday_list in holiday_lists if holiday_list}
    )

    if not holiday_lists:
        return holiday_map

    holidays = frappe.get_all(
        "Holiday",
        filters={
            "parent": ["in", holiday_lists],
            "holiday_date": ["between", [from_date, to_date]],
        },
        fields=["parent", "holiday_date"],
    )

    for holiday in holidays:
        holiday_map[holiday.parent].add(getdate(holiday.holiday_date))

    return holiday_map


def get_working_dates(start, end, holiday_dates):
    working_dates = []
    current_date = start

    while current_date <= end:
        if current_date not in holiday_dates:
            working_dates.append(current_date)
        current_date = add_days(current_date, 1)

    return working_dates


def is_piece_work(employment_type):
    normalised = (employment_type or "").lower().replace(" ", "").replace("-", "")
    return normalised == PIECE_WORK


def validate_employees_for_adjustment(rows, employee_map, from_date, to_date):
    """Split rows into valid rows and flagged employees with the reason they are blocked."""
    valid_rows = []
    flagged = []

    for row in rows:
        employee = row.get("employee")
        details = employee_map.get(employee)

        if not details:
            flagged.append(
                {
                    "employee": employee,
                    "employee_name": "",
                    "reason": _("Employee not found"),
                }
            )
            continue

        reason = None
        actual_salary = flt(row.get("actual_salary"), 2)
        ctc = flt(details.ctc, 2)

        if not is_piece_work(details.employment_type):
            reason = _("Employment Type is {0}, not Piece Work").format(
                details.employment_type or _("not set")
            )
        elif actual_salary != ctc:
            reason = _("Actual Salary {0} does not match Employee CTC {1}").format(
                actual_salary, ctc
            )
        elif not get_effective_period(details, from_date, to_date):
            reason = _(
                "No working days in the period (Date of Joining {0}, Relieving Date {1})"
            ).format(
                frappe.format(details.date_of_joining, "Date"),
                frappe.format(details.relieving_date, "Date"),
            )

        if reason:
            flagged.append(
                {
                    "employee": employee,
                    "employee_name": details.employee_name,
                    "reason": reason,
                }
            )
        else:
            valid_rows.append(row)

    return valid_rows, flagged


def calculate_payable_days(actual_salary, monthly_salary, calendar_days, shift_hours):
    per_day_wage = actual_salary / calendar_days if calendar_days else 0
    adjusted_days = monthly_salary / per_day_wage if per_day_wage else 0

    rounded_days = flt(adjusted_days, 2)
    fractional_day = rounded_days - math.floor(rounded_days)

    return {
        "per_day_wage": per_day_wage,
        "adjusted_days": adjusted_days,
        "target_days": math.ceil(rounded_days),
        "fractional_hours": flt(fractional_day * shift_hours, 2),
        "action": "Checkin Adjustment"
        if monthly_salary < actual_salary
        else "Incentive",
    }


def clear_conflicting_records(employee, start, end):
    """Remove logs on the adjusted dates that would conflict with the regenerated checkins."""
    log_date_fields = {
        "Personal Out Log": "date",
        "OT Log": "attendance_date",
        "Manual Punch Entry": "date",
    }

    for doctype, date_field in log_date_fields.items():
        log_names = frappe.get_all(
            doctype,
            filters={"employee": employee, date_field: ["between", [start, end]]},
            pluck="name",
        )
        for log_name in log_names:
            frappe.delete_doc(doctype, log_name, ignore_permissions=True)

    frappe.db.set_value(
        "Attendance",
        {"employee": employee, "attendance_date": ["between", [start, end]]},
        "overtime_hrs",
        0,
    )


@frappe.whitelist(allow_guest=True)
def process_salary_adjustment(docname):
    doc = frappe.get_doc("Attendance Adjustment Tool", docname)

    if not doc.records:
        frappe.throw(_("Please attach an Excel file"))

    file_full_path = get_file_path(doc.records)

    if not file_full_path:
        frappe.throw(_("File not found in request"))

    sheet = openpyxl.load_workbook(file_full_path).active
    headers = [cell.value for cell in sheet[1]]

    data = []
    for values in sheet.iter_rows(min_row=2, values_only=True):
        row = dict(zip(headers, values))
        if row.get("employee"):
            data.append(row)

    employee_map = get_employee_details_map([row.get("employee") for row in data])
    valid_rows, flagged = validate_employees_for_adjustment(
        data, employee_map, doc.from_date, doc.to_date
    )
    holiday_map = get_holiday_map(
        [employee_map[row.get("employee")].holiday_list for row in valid_rows],
        doc.from_date,
        doc.to_date,
    )

    review_data = []
    for row in valid_rows:
        employee = row.get("employee")
        details = employee_map[employee]
        actual_salary = flt(row.get("actual_salary"))
        monthly_salary = flt(row.get("monthly_salary"))
        calendar_days = flt(row.get("calendar_days"))

        shift_details = set_shift_details(employee, doc.from_date) or {}
        shift_hours = flt(shift_details.get("total_hours"))

        payable = calculate_payable_days(
            actual_salary, monthly_salary, calendar_days, shift_hours
        )

        start, end = get_effective_period(details, doc.from_date, doc.to_date)
        working_dates = get_working_dates(start, end, holiday_map[details.holiday_list])
        holidays = (end - start).days + 1 - len(working_dates)
        present_days = max(payable["target_days"] - holidays, 0)

        remove_days = 0
        if payable["action"] == "Checkin Adjustment":
            remove_days = max(len(working_dates) - present_days, 0)

        incentive = 0
        if monthly_salary > actual_salary:
            incentive = monthly_salary - actual_salary

        review_data.append(
            {
                "employee": employee,
                "employee_name": details.employee_name,
                "per_day_wage": payable["per_day_wage"],
                "adjusted_days": payable["adjusted_days"],
                "full_days": flt(payable["adjusted_days"], 2),
                "calendar_days": calendar_days,
                "holidays": holidays,
                "present_days": present_days,
                "fractional_hours": payable["fractional_hours"],
                "remove_days": remove_days,
                "shift_hours": shift_hours,
                "action": payable["action"],
                "monthly_salary": monthly_salary,
                "actual_salary": actual_salary,
                "incentive": incentive,
            }
        )

    frappe.response["message"] = {"rows": review_data, "flagged": flagged}


@frappe.whitelist(allow_guest=True)
def proceed_check_in_modify(docname):
    doc = frappe.get_doc("Attendance Adjustment Tool", docname)

    try:
        from_date = doc.from_date
        to_date = doc.to_date

        emp_dates_map = json.loads(doc.date or "{}")

        for row in doc.adjustment_details:
            if row.processed != 1:
                frappe.throw(
                    "Please check the 'Proceed' checkbox in Adjustment Details before continuing."
                )

            if not row.processed:
                continue

            monthly_salary = float(row.monthly_salary or 0)
            actual_salary = float(row.actual_salary or 0)
            fractional_hours = float(row.fractional_hours or 0)

            action = row.action
            employee = row.employee

            shift_hours = set_shift_details(employee, doc.from_date)

            per_day_wage = (
                actual_salary / float(row.calendar_days)
                if row.calendar_days and float(row.calendar_days) > 0
                else 0
            )

            adjusted_days = monthly_salary / per_day_wage if per_day_wage else 0

            # frappe.throw(f"adjusted_days{adjusted_days}")

            fractional_date = None

            if monthly_salary < actual_salary and action == "Checkin Adjustment":
                keep_days = round(adjusted_days)

                # 🔹 Employee Shift

                from_dt = get_datetime(from_date)
                to_dt = get_datetime(to_date).replace(hour=23, minute=59, second=59)

                # 🔹 Checkins
                employee_check_in = frappe.db.get_all(
                    "Employee Checkin",
                    filters={
                        "employee": employee,
                        "time": ["between", [from_dt, to_dt]],
                    },
                    fields=["name", "employee", "time", "log_type", "attendance"],
                )

                employee_check_in = sorted(employee_check_in, key=lambda x: x["time"])

                # holidays dates

                holiday_list = frappe.db.get_value("Employee", employee, "holiday_list")

                holiday_dates = []

                if holiday_list:
                    holiday_dates = frappe.get_all(
                        "Holiday",
                        filters={
                            "parent": holiday_list,
                            "holiday_date": ["between", [from_date, to_date]],
                        },
                        pluck="holiday_date",
                    )

                holiday_dates = set([getdate(x) for x in holiday_dates])

                # if employee == "GEPL - 00209":
                #     frappe.throw(f"holiday_dates{holiday_dates},  {sorted(date_map.keys())[:keep_days]}")

                employee_check_in = [
                    row
                    for row in employee_check_in
                    if getdate(row.time) not in holiday_dates
                ]

                date_map = defaultdict(list)

                for log in employee_check_in:
                    date = getdate(log["time"])
                    date_map[date].append(log)

                sorted_dates = sorted(date_map.keys())

                # if employee == "GEPL - 00209":
                #         frappe.throw(f"ggggggggggg {sorted(date_map.keys())[:keep_days]}")

                # 🔹 Group by date
                off_dates = set()
                keep_dates = None
                remove_dates = None
                if keep_days == round(adjusted_days):
                    keep_dates = sorted_dates[: keep_days + 1]
                    remove_dates = sorted_dates[keep_days + 1 :]
                    # frappe.throw(f"cccccccccccccccccccccommon_dates{remove_dates}")
                else:
                    keep_dates = sorted_dates[:keep_days]
                    # frappe.throw(f"common_dates{keep_dates}")
                    remove_dates = sorted_dates[keep_days:]

                correct_date, d = get_even_odd_cases_from_check_in_out(
                    holiday_dates, employee, date_map, keep_dates
                )

                if correct_date:
                    # get_checkin_res = frappe.db.get_value("Employee Checkin", d[max(d.keys())], ["time"])

                    shift_out_time = shift_hours.get("out_time", "00:00:00")

                    shift_end = get_datetime(
                        f"{add_days(max(d.keys()), -1)} {shift_out_time}"
                    )

                    # frappe.throw(f"{shift_end}")

                    # new_out_time = (
                    #         get_datetime(get_checkin_res)
                    #         + timedelta(hours=fractional_hours)
                    # ).replace(second=0, microsecond=0)

                    frappe.db.set_value(
                        "Employee Checkin",
                        d[max(d.keys())],
                        {"time": shift_end, "skip_auto_attendance": 0},
                        update_modified=True,
                    )

                # odd case when the out is in holiday
                for date in remove_dates:
                    logs = date_map.get(date, [])

                    in_count = 0
                    out_count = 0

                    for log in logs:
                        if log["log_type"] == "IN":
                            in_count += 1

                        elif log["log_type"] == "OUT":
                            out_count += 1

                    # agar proper IN-OUT nahi hai to off consider karo
                    if in_count == 0 or out_count == 0:
                        off_dates.add(date)

                # common_dates = off_dates.intersection(date_map.keys())

                correct_date = set()
                d = {}
                for dt in off_dates:
                    check_actual_time = frappe.get_all(
                        "Employee Checkin",
                        filters={
                            "employee": employee,
                            "time": ["between", [f"{dt} 00:00:00", f"{dt} 23:59:59"]],
                        },
                        fields=[
                            "name",
                            "employee",
                            "time",
                            "log_type",
                            "attendance",
                            "shift_actual_start",
                            "shift_actual_end",
                        ],
                        order_by="time",
                    )

                    if check_actual_time and check_actual_time[0].log_type == "IN":
                        next_day = add_days(dt, 1)

                        next_day_checkins = frappe.get_all(
                            "Employee Checkin",
                            filters={
                                "employee": employee,
                                "time": [
                                    "between",
                                    [f"{next_day} 00:00:00", f"{next_day} 23:59:59"],
                                ],
                            },
                            fields=[
                                "name",
                                "employee",
                                "time",
                                "shift",
                                "log_type",
                                "shift_actual_start",
                                "shift_actual_end",
                            ],
                            order_by="time",
                        )

                        for row in next_day_checkins:
                            if (
                                row.shift_actual_start
                                and getdate(row.shift_actual_start) == dt
                            ):
                                if row.shift:
                                    shift_doc = frappe.get_cached_doc(
                                        "Shift Type", row.shift
                                    )

                                    begin_before = (
                                        shift_doc.begin_check_in_before_shift_start_time
                                        or 0
                                    )
                                    allow_after = (
                                        shift_doc.allow_check_out_after_shift_end_time
                                        or 0
                                    )

                                    checkin_time = get_datetime(row.time)

                                    shift_start = get_datetime(row.shift_actual_start)
                                    shift_end = get_datetime(row.shift_actual_end)

                                    allowed_checkin_start = shift_start - timedelta(
                                        minutes=begin_before
                                    )

                                    allowed_checkout_end = shift_end + timedelta(
                                        minutes=allow_after
                                    )

                                    # frappe.throw(f"eeeeeeeeeeeeeeeeeeeeeeeee{allowed_checkin_start,   allowed_checkout_end }")
                                    # check row time lies inside allowed range
                                    if (
                                        allowed_checkin_start
                                        <= checkin_time
                                        <= allowed_checkout_end
                                    ):
                                        if getdate(next_day) in holiday_dates:
                                            # frappe.throw(f"dtttttttttttttttttttttt{dt}")
                                            correct_date.add(next_day)
                                            d[next_day] = row.name
                                        # correct_date.add(next_day)
                correct_date, d = get_even_odd_cases_from_check_in_out(
                    holiday_dates, employee, date_map, remove_dates
                )
                remove_dates = sorted(set(remove_dates).union(correct_date))

                # frappe.throw(f"dddddddddddddddddddddddddddddddddddddddd{remove_dates}")

                for date in remove_dates:
                    if not date_map[date] and date in holiday_dates:
                        # frappe.throw(f"{d.get(date)}")
                        # get_checkin_res = frappe.db.get_value("Employee Checkin", d.get(date), ["attendance"])
                        # frappe.throw(f"{get_checkin_res}")
                        frappe.db.set_value(
                            "Employee Checkin", d.get(date), "skip_auto_attendance", 1
                        )
                        # frappe.db.set_value(
                        #         "Attendance",
                        #         get_checkin_res,
                        #         "skip_auto_attendance",
                        #         1
                        #   )

                    for log in date_map[date]:
                        frappe.db.set_value(
                            "Employee Checkin", log["name"], "skip_auto_attendance", 1
                        )
                # frappe.throw(f"{date_map}")
                #  Fractional logic.
                if fractional_hours > 0 and keep_dates:
                    fractional_date = keep_dates[-1]

                    logs = frappe.db.get_all(
                        "Employee Checkin",
                        filters={
                            "employee": employee,
                            "time": [
                                "between",
                                [fractional_date, str(fractional_date) + " 23:59:59"],
                            ],
                        },
                        fields=["name", "log_type", "time"],
                        order_by="time asc",
                    )

                    in_log = None
                    out_log = None

                    for log in logs:
                        if log.log_type == "IN":
                            in_log = log

                        elif log.log_type == "OUT":
                            out_log = log

                    # update OUT time
                    if in_log and out_log:
                        new_out_time = (
                            get_datetime(in_log.time)
                            + timedelta(hours=fractional_hours)
                        ).replace(second=0, microsecond=0)

                        frappe.db.set_value(
                            "Employee Checkin",
                            out_log.name,
                            {"time": new_out_time, "skip_auto_attendance": 0},
                        )
            # if monthly_salary < actual_salary and action == "Checkin Adjustment":

            #     keep_days = int(adjusted_days)

            #     # frappe.throw(f"kkkkkkkkkkkkkkkkkkkkkk{keep_days}")

            #     from_dt = get_datetime(from_date)
            #     to_dt = get_datetime(to_date).replace(hour=23, minute=59, second=59)

            #     # Employee Checkins
            #     employee_check_in = frappe.db.get_all(
            #         "Employee Checkin",
            #         filters={
            #             "employee": employee,
            #             "time": ["between", [from_dt, to_dt]]
            #         },
            #         fields=["name", "employee", "time", "log_type", "attendance"]
            #     )

            #     employee_check_in = sorted(
            #         employee_check_in,
            #         key=lambda x: x["time"]
            #     )

            #     # -----------------------------
            #     # Get Employee Holiday List
            #     # -----------------------------
            #     holiday_list = frappe.db.get_value(
            #         "Employee",
            #         employee,
            #         "holiday_list"
            #     )

            #     holiday_dates = []

            #     if holiday_list:
            #         holiday_dates = frappe.get_all(
            #             "Holiday",
            #             filters={
            #                 "parent": holiday_list,
            #                 "holiday_date": [
            #                     "between",
            #                     [from_date, to_date]
            #                 ]
            #             },
            #             pluck="holiday_date"
            #         )

            #     holiday_dates = set(
            #         [getdate(x) for x in holiday_dates]
            #     )

            #     # frappe.throw(",lklkyftydtyvub" + str(holiday_dates))

            #     # -----------------------------
            #     # Group only working day checkins
            #     # -----------------------------
            #     date_map = defaultdict(list)

            #     off_dates = set()

            #     for log in employee_check_in:

            #         log_date = getdate(log["time"])

            #         # Skip holiday checkins
            #         if log_date in holiday_dates:
            #             continue

            #         date_map[log_date].append(log)

            #     # frappe.throw(f"ddddddddddddddddddd{date_map}")

            #     for date, logs in date_map.items():

            #         in_count = 0
            #         out_count = 0

            #         for log in logs:
            #             if log["log_type"] == "IN":
            #                 in_count += 1

            #             elif log["log_type"] == "OUT":
            #                 out_count += 1

            #         # agar proper IN-OUT nahi hai to off consider karo
            #         if in_count == 0 or out_count == 0:
            #             off_dates.add(date)

            #     common_dates = off_dates.intersection(date_map.keys())

            #     # frappe.throw(f"ddddddddddddddddddd{common_dates}")

            #     for date in common_dates:
            #         date_map.pop(date, None)

            #     # frappe.throw(f"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa{date_map}")
            #     # Actual working attendance dates
            #     sorted_dates = sorted(date_map.keys())
            #     frappe.throw(f"{len(sorted_dates)}")

            #     keep_dates = sorted_dates[:keep_days]
            #     frappe.throw(f"hcgvhjblk;h{keep_dates}")
            #     remove_dates = sorted_dates[keep_days:]

            #     frappe.throw(f"rrrrrrrrrrrrrrrrrrrrrrrrrrrrrrrrrrrrrr{remove_dates}")

            #     # Remove extra working days
            #     for date in remove_dates:
            #         for log in date_map[date]:
            #             frappe.db.set_value(
            #                 "Employee Checkin",
            #                 log["name"],
            #                 "skip_auto_attendance",
            #                 1
            #             )

            #     # -----------------------------
            #     # Fractional day adjustment
            #     # -----------------------------
            #     if fractional_hours > 0 and keep_dates:

            #         fractional_date = keep_dates[-1]

            #         logs = frappe.db.get_all(
            #             "Employee Checkin",
            #             filters={
            #                 "employee": employee,
            #                 "time": [
            #                     "between",
            #                     [
            #                         fractional_date,
            #                         str(fractional_date) + " 23:59:59"
            #                     ]
            #                 ],
            #             },
            #             fields=["name", "log_type", "time"],
            #             order_by="time asc",
            #         )

            #         in_log = None
            #         out_log = None

            #         for log in logs:
            #             if log.log_type == "IN":
            #                 in_log = log

            #             elif log.log_type == "OUT":
            #                 out_log = log

            #         if in_log and out_log:

            #             new_out_time = (
            #                 get_datetime(in_log.time)
            #                 + timedelta(hours=fractional_hours)
            #             ).replace(
            #                 second=0,
            #                 microsecond=0
            #             )

            #             frappe.db.set_value(
            #                 "Employee Checkin",
            #                 out_log.name,
            #                 {
            #                     "time": new_out_time,
            #                     "skip_auto_attendance": 0
            #                 }
            #             )
            elif action == "Incentive":
                employee_details = frappe.db.get_value(
                    "Employee", employee, ["company", "relieving_date"], as_dict=True
                )

                payroll_date = doc.to_date

                # payroll date should not exceed relieving date
                if employee_details.relieving_date and getdate(payroll_date) > getdate(
                    employee_details.relieving_date
                ):
                    payroll_date = employee_details.relieving_date
                    doc.payroll_date = employee_details.relieving_date

                additional_salary = frappe.get_doc(
                    {
                        "doctype": "Additional Salary",
                        "employee": employee,
                        "payroll_date": payroll_date,
                        "salary_component": "Product Incentive",
                        "company": employee_details.company,
                        "currency": "INR",
                        "amount": monthly_salary - actual_salary,
                        "overwrite_salary_structure_amount": 0,
                    }
                )

                additional_salary.insert(ignore_permissions=True)
                additional_salary.submit()

            elif monthly_salary == 0:
                checkins = frappe.get_all(
                    "Employee Checkin",
                    filters={
                        "employee": employee,
                        "time": [
                            "between",
                            [f"{from_date} 00:00:00", f"{to_date} 23:59:59"],
                        ],
                    },
                    fields=["name"],
                )

                for row in checkins:
                    frappe.db.set_value(
                        "Employee Checkin", row.name, "skip_auto_attendance", 1
                    )

            checkins = frappe.db.get_all(
                "Employee Checkin",
                filters={
                    "employee": employee,
                    "time": [
                        "between",
                        [f"{from_date} 00:00:00", f"{to_date} 23:59:59"],
                    ],
                },
                fields=["time", "log_type", "name"],
            )

            # adjust check ins if check in time is after the actul shift time and check out before shift time
            shift_in_time = shift_hours.get("in_time", "00:00:00")
            shift_out_time = shift_hours.get("out_time", "00:00:00")

            # Example 1 (Normal)
            # IN  : 15-07-2026 08:45
            # OUT : 15-07-2026 17:55

            # previous_in.date == out.date

            # => Shift adjustment hoga.

            # Example 2 (Tumhara Case)
            # IN  : 14-07-2026 08:35
            # OUT : 15-07-2026 04:00

            # previous_in.date = 14
            # out.date = 15

            # 14 != 15

            # => continue
            # => OUT 04:00 hi rahega.

            previous_in = None

            for row in checkins:
                checkin_datetime = get_datetime(row.time)

                if row.log_type == "IN":
                    previous_in = checkin_datetime

                    shift_start = get_datetime(
                        f"{checkin_datetime.date()} {shift_in_time}"
                    )

                    if checkin_datetime > shift_start:
                        frappe.db.set_value(
                            "Employee Checkin",
                            row.name,
                            "time",
                            shift_start,
                            update_modified=True,
                        )

                elif row.log_type == "OUT":
                    if not previous_in:
                        continue

                    # create shift end based on IN date
                    shift_end = get_datetime(f"{previous_in.date()} {shift_out_time}")

                    # frappe.throw(f"{shift_end}")

                    # overnight shift handling
                    if shift_end < previous_in:
                        shift_end += timedelta(days=1)

                    # if OUT is next day but before shift end, don't modify
                    if checkin_datetime.date() != previous_in.date():
                        if checkin_datetime <= shift_end:
                            continue

                    # normal OUT adjustment
                    if checkin_datetime < shift_end:
                        frappe.db.set_value(
                            "Employee Checkin",
                            row.name,
                            "time",
                            shift_end,
                            update_modified=True,
                        )

            dates = {}
            for d in checkins:
                dt = getdate(d.time)
                dates.setdefault(dt, set()).add(d.log_type)

                # count where both IN & OUT present
            valid_days = sum(1 for v in dates.values() if "IN" in v and "OUT" in v)

            payable_days = math.floor(float(row.payable_days or 0))

            if payable_days > valid_days:
                # frappe.throw(f"{payable_days, valid_days}")

                missing_days = payable_days - valid_days

                shift_type = frappe.db.get_value(
                    "Shift Assignment",
                    {"employee": employee, "docstatus": 1, "status": "Active"},
                    "shift_type",
                )

                if not shift_type:
                    shift_type = frappe.db.get_value(
                        "Employee", employee, "default_shift"
                    )

                shift = frappe.db.get_value(
                    "Shift Type", shift_type, ["start_time", "end_time"], as_dict=1
                )

                if not shift:
                    frappe.throw("Shift Type not found")

                start_time = shift.start_time
                end_time = shift.end_time

                absent_dates = emp_dates_map.get(employee, [])

                absent_dates = [getdate(d) for d in absent_dates]

                # Sort dates (important)
                absent_dates = sorted(absent_dates)

                # Create missing attendance
                count = 0
                for new_date in absent_dates:
                    start_dt = f"{new_date} 00:00:00"
                    end_dt = f"{new_date} 23:59:59"

                    #  Existing logs
                    existing_logs = frappe.db.get_all(
                        "Employee Checkin",
                        filters={
                            "employee": employee,
                            "time": ["between", [start_dt, end_dt]],
                        },
                        fields=["name", "log_type", "time"],
                    )

                    if count >= missing_days:
                        # to change the last check in out if fraction paybale found
                        if fractional_hours > 0 and fractional_date:
                            logs = frappe.db.get_all(
                                "Employee Checkin",
                                filters={
                                    "employee": employee,
                                    "time": [
                                        "between",
                                        [
                                            fractional_date,
                                            str(fractional_date) + " 23:59:59",
                                        ],
                                    ],
                                },
                                fields=["name", "log_type", "time"],
                                order_by="time asc",
                            )

                            in_log = None
                            out_log = None

                            for log in logs:
                                if log.log_type == "IN":
                                    in_log = log

                                elif log.log_type == "OUT":
                                    out_log = log

                            # update OUT time
                            if in_log and out_log:
                                new_out_time_for_paybale_case = get_datetime(
                                    in_log.time
                                ) + timedelta(hours=fractional_hours).replace(
                                    second=0, microsecond=0
                                )

                                frappe.db.set_value(
                                    "Employee Checkin",
                                    out_log.name,
                                    {
                                        "time": new_out_time_for_paybale_case,
                                        "skip_auto_attendance": 0,
                                    },
                                )

                        break

                    log_types = [d.log_type for d in existing_logs]

                    #  Skip if already complete
                    if "IN" in log_types and "OUT" in log_types:
                        continue

                    shift_start = get_datetime(f"{new_date} {start_time}").replace(
                        second=0, microsecond=0
                    )
                    shift_end = get_datetime(f"{new_date} {end_time}").replace(
                        second=0, microsecond=0
                    )

                    # #  Night shift
                    # if end_time < start_time:
                    #     shift_end = add_days(shift_end, 1)

                    created = False

                    # IN
                    if "IN" not in log_types:
                        # exists_in = frappe.db.exists("Employee Checkin", {
                        #     "employee": employee,
                        #     "time": shift_start,
                        #     "log_type": "IN"
                        # })

                        # if not exists_in:
                        frappe.get_doc(
                            {
                                "doctype": "Employee Checkin",
                                "employee": employee,
                                "time": shift_start,
                                "log_type": "IN",
                                "skip_auto_attendance": 0,
                            }
                        ).insert(ignore_permissions=True)
                        created = True

                    # OUT
                    if "OUT" not in log_types:
                        # exists_out = frappe.db.exists("Employee Checkin", {
                        #     "employee": employee,
                        #     "time": shift_end,
                        #     "log_type": "OUT"
                        # })

                        # if not exists_out:
                        frappe.get_doc(
                            {
                                "doctype": "Employee Checkin",
                                "employee": employee,
                                "time": shift_end,
                                "log_type": "OUT",
                                "skip_auto_attendance": 0,
                            }
                        ).insert(ignore_permissions=True)
                        created = True

                    #  count tabhi badhao jab actual creation hua
                    if created:
                        count += 1

                # commit
                frappe.db.commit()
        doc.db_set("workflow_state", "Completed")

    except Exception:
        # frappe.log_error(frappe.get_traceback(), "Modify CheckIn Error")
        # doc.db_set("workflow_state", "Failed")
        error = frappe.get_traceback()
        # Error log create
        log = frappe.log_error(
            title=f"Attendance Adjustment Failed: {doc.name}", message=error
        )

        # Update document
        doc.db_set("workflow_state", "Failed")
        doc.db_set(
            "error_details",
            f"""
                Process failed.

                Check Error Log: {log.name}

                {str(error)}
                """,
        )

        frappe.db.commit()


@frappe.whitelist()
def proceed_attendance_modify(docname):
    doc = frappe.get_doc("Attendance Adjustment Tool", docname)

    try:
        from_date = doc.from_date
        to_date = doc.to_date
        emp_dates_map = {}

        for row in doc.adjustment_details:
            if row.processed != 1:
                frappe.throw(
                    "Please check the 'Proceed' checkbox in Adjustment Details before continuing."
                )

            if not row.processed:
                continue

            employee = row.employee

            if row.monthly_salary == 0:
                attendance_list = frappe.db.get_all(
                    "Attendance",
                    filters={
                        "employee": employee,
                        "attendance_date": ["between", [from_date, to_date]],
                        "docstatus": 1,
                        "status": "Present",
                    },
                    fields=["name", "attendance_date"],
                )

                for attendance in attendance_list:
                    frappe.db.set_value(
                        "Attendance",
                        attendance.name,
                        "docstatus",
                        2,
                    )

            #  Attendance fetch karo
            attendance_list = frappe.db.get_all(
                "Attendance",
                filters={
                    "employee": employee,
                    "attendance_date": ["between", [from_date, to_date]],
                    "docstatus": 1,  # only submitted
                },
                fields=["name", "attendance_date"],
            )

            attendance_absent_list = frappe.db.get_all(
                "Attendance",
                filters={
                    "employee": employee,
                    "attendance_date": ["between", [from_date, to_date]],
                    "docstatus": 1,
                    "status": "Absent",
                },
                fields=["attendance_date"],
            )

            # extract only dates
            dates = [str(d["attendance_date"]) for d in attendance_absent_list]

            # assign per employee
            emp_dates_map[employee] = dates

            # Cancel attendance
            for att in attendance_list:
                try:
                    # Cancel attendance
                    frappe.db.set_value(
                        "Attendance",
                        att["name"],
                        {
                            "docstatus": 2,  # Cancel
                            "modified": frappe.utils.now(),
                            "modified_by": frappe.session.user,
                        },
                    )

                    # Remove attendance link from checkins
                    frappe.db.set_value(
                        "Employee Checkin",
                        {"attendance": att["name"]},
                        "attendance",
                        "",
                        update_modified=False,
                    )
                except Exception:
                    frappe.log_error(f"Error updating attendance: {att['name']}")

        frappe.db.set_value(
            "Attendance Adjustment Tool", doc.name, "date", json.dumps(emp_dates_map)
        )

        frappe.db.set_value(
            "Attendance Adjustment Tool",
            docname,
            "workflow_state",
            "Update Attendance Completed",
        )

        frappe.db.set_value(
            "Attendance Adjustment Tool", docname, "update_attendance", 1
        )

    except Exception:
        # frappe.log_error(frappe.get_traceback(), "Error in Attendance Modify")
        # frappe.log_error(frappe.get_traceback(), "Modify CheckIn Error")
        error = frappe.get_traceback()

        log = frappe.log_error(
            title=f"Attendance Adjustment Failed: {doc.name}", message=error
        )

        # Update document
        doc.db_set("workflow_state", "Failed")
        doc.db_set(
            "error_details",
            f"""
            Process failed.

            Check Error Log: {log.name}

            {str(error)}
            """,
        )

        frappe.db.commit()


# @frappe.whitelist()
# def proceed_attendance_modify(docname):

#     doc = frappe.get_doc("Attendance Adjustment Tool", docname)

#     try:
#         emp_dates_map = {}
#         employees = list(set([row.employee for row in doc.adjustment_details if row.processed]))

#         # Fetch all attendance in ONE query
#         all_attendance = frappe.db.get_all(
#             "Attendance",
#             filters={
#                 "employee": ["in", employees],
#                 "attendance_date": ["between", [doc.from_date, doc.to_date]],
#                 "docstatus": 1
#             },
#             fields=["name", "employee", "attendance_date", "status"]
#         )

#         frappe.throw(f"{all_attendance} {employees}")

#         #  Group data
#         emp_att_map = {}
#         emp_absent_map = {}

#         for att in all_attendance:
#             emp_att_map.setdefault(att.employee, []).append(att.name)

#             if att.status == "Absent":
#                 emp_absent_map.setdefault(att.employee, []).append(str(att.attendance_date))

#         # Cancel Attendance (bulk style)
#         for att in all_attendance:
#             try:
#                 frappe.db.set_value(
#                     "Attendance",
#                     att.name,
#                     {
#                         "docstatus": 2,
#                         "modified": frappe.utils.now(),
#                         "modified_by": frappe.session.user
#                     }
#                 )
#             except Exception:
#                 frappe.log_error(f"Error updating attendance: {att.name}")

#         # Prepare map
#         for emp in employees:
#             emp_dates_map[emp] = emp_absent_map.get(emp, [])

#         # Single DB write (better)
#         doc.db_set({
#             "date": json.dumps(emp_dates_map),
#             "workflow_state": "Update Attendance Completed",
#             "update_attendance": 1
#         })

#     except Exception:
#         frappe.log_error(frappe.get_traceback(), "Error in Attendance Modify")

#         doc.db_set("workflow_state", "Failed")


def after_job_success(job, method, *args, **kwargs):
    frappe.throw("SUccess")

    docname = kwargs.get("docname")

    frappe.db.set_value(
        "Attendance Adjustment Tool", docname, "workflow_state", "Completed"
    )

    frappe.db.commit()


def after_job_failure(job, method, *args, **kwargs):
    frappe.throw("failure")

    docname = kwargs.get("docname")

    frappe.db.set_value(
        "Attendance Adjustment Tool", docname, "workflow_state", "Failed"
    )

    frappe.db.commit()


def validate_processed_rows(doc):
    for row in doc.adjustment_details:
        if not row.processed:
            frappe.throw(
                _(
                    "Please check the 'Proceed' checkbox in Adjustment Details before continuing."
                )
            )


def log_flagged_employees(doc, flagged):
    if not flagged:
        return

    message = "\n".join(
        "{0} ({1}): {2}".format(row["employee"], row["employee_name"], row["reason"])
        for row in flagged
    )
    frappe.log_error(
        title="Attendance Adjustment Skipped Employees: {0}".format(doc.name),
        message=message,
    )


def set_adjustment_failed(doc):
    error = frappe.get_traceback()
    log = frappe.log_error(
        title="Attendance Adjustment Failed: {0}".format(doc.name), message=error
    )

    doc.db_set("workflow_state", "Failed")
    doc.db_set(
        "error_details",
        "Process failed.\n\nCheck Error Log: {0}\n\n{1}".format(log.name, error),
    )

    frappe.db.commit()


def create_product_incentive(employee, company, payroll_date, amount):
    existing_incentives = frappe.get_all(
        "Additional Salary",
        filters={
            "employee": employee,
            "payroll_date": payroll_date,
            "salary_component": "Product Incentive",
            "docstatus": 1,
        },
        pluck="name",
    )

    for name in existing_incentives:
        frappe.db.set_value("Additional Salary", name, "docstatus", 2)
        frappe.clear_document_cache("Additional Salary", name)

    additional_salary = frappe.get_doc(
        {
            "doctype": "Additional Salary",
            "employee": employee,
            "payroll_date": payroll_date,
            "salary_component": "Product Incentive",
            "company": company,
            "currency": "INR",
            "amount": amount,
            "overwrite_salary_structure_amount": 0,
        }
    )
    additional_salary.insert(ignore_permissions=True)
    additional_salary.submit()


def create_employee_checkin(employee, time, log_type):
    frappe.get_doc(
        {
            "doctype": "Employee Checkin",
            "employee": employee,
            "time": time,
            "log_type": log_type,
            "skip_auto_attendance": 0,
        }
    ).insert(ignore_permissions=True)


@frappe.whitelist(allow_guest=True)
def update_proceed_check_in_modify(docname):
    doc = frappe.get_doc("Attendance Adjustment Tool", docname)

    try:
        validate_processed_rows(doc)

        employee_map = get_employee_details_map(
            [row.employee for row in doc.adjustment_details]
        )
        valid_rows, flagged = validate_employees_for_adjustment(
            doc.adjustment_details, employee_map, doc.from_date, doc.to_date
        )
        log_flagged_employees(doc, flagged)

        holiday_map = get_holiday_map(
            [employee_map[row.employee].holiday_list for row in valid_rows],
            doc.from_date,
            doc.to_date,
        )

        for row in valid_rows:
            employee = row.employee
            details = employee_map[employee]
            start, end = get_effective_period(details, doc.from_date, doc.to_date)

            frappe.db.delete(
                "Employee Checkin",
                {
                    "employee": employee,
                    "time": [
                        "between",
                        ["{0} 00:00:00".format(start), "{0} 23:59:59".format(end)],
                    ],
                },
            )
            clear_conflicting_records(employee, start, end)

            monthly_salary = flt(row.monthly_salary)
            actual_salary = flt(row.actual_salary)

            shift_details = set_shift_details(employee, doc.from_date) or {}
            shift_in_time = shift_details.get("in_time", "00:00:00")
            shift_out_time = shift_details.get("out_time", "00:00:00")

            payable = calculate_payable_days(
                actual_salary,
                monthly_salary,
                flt(row.calendar_days),
                flt(shift_details.get("total_hours")),
            )

            working_dates = get_working_dates(
                start, end, holiday_map[details.holiday_list]
            )
            holidays = (end - start).days + 1 - len(working_dates)

            if payable["action"] == "Incentive":
                present_days = len(working_dates)
                if monthly_salary > actual_salary:
                    create_product_incentive(
                        employee, details.company, end, monthly_salary - actual_salary
                    )
            else:
                present_days = max(payable["target_days"] - holidays, 0)

            fractional_hours = payable["fractional_hours"]
            apply_fractional_trim = (
                payable["action"] != "Incentive"
                and fractional_hours > 0
                and present_days <= len(working_dates)
            )
            dates_to_create = working_dates[:present_days]

            for index, current_date in enumerate(dates_to_create):
                shift_start = get_datetime(
                    "{0} {1}".format(current_date, shift_in_time)
                )
                shift_end = get_datetime("{0} {1}".format(current_date, shift_out_time))

                if apply_fractional_trim and index == len(dates_to_create) - 1:
                    shift_end = (
                        shift_start + timedelta(hours=fractional_hours)
                    ).replace(second=0, microsecond=0)

                create_employee_checkin(employee, shift_start, "IN")
                create_employee_checkin(employee, shift_end, "OUT")

            frappe.db.commit()

        doc.db_set("workflow_state", "Completed")

    except Exception:
        set_adjustment_failed(doc)


@frappe.whitelist()
def update_proceed_attendance_modify(docname):
    doc = frappe.get_doc("Attendance Adjustment Tool", docname)

    try:
        validate_processed_rows(doc)

        employee_map = get_employee_details_map(
            [row.employee for row in doc.adjustment_details]
        )
        valid_rows, flagged = validate_employees_for_adjustment(
            doc.adjustment_details, employee_map, doc.from_date, doc.to_date
        )
        log_flagged_employees(doc, flagged)

        effective_periods = {
            row.employee: get_effective_period(
                employee_map[row.employee], doc.from_date, doc.to_date
            )
            for row in valid_rows
        }

        attendance_to_cancel = []
        if effective_periods:
            attendance_list = frappe.get_all(
                "Attendance",
                filters={
                    "employee": ["in", list(effective_periods)],
                    "attendance_date": ["between", [doc.from_date, doc.to_date]],
                    "docstatus": 1,
                },
                fields=["name", "employee", "attendance_date"],
            )

            for attendance in attendance_list:
                start, end = effective_periods[attendance.employee]
                if start <= getdate(attendance.attendance_date) <= end:
                    attendance_to_cancel.append(attendance.name)

        if attendance_to_cancel:
            frappe.db.set_value(
                "Attendance", {"name": ["in", attendance_to_cancel]}, "docstatus", 2
            )

        frappe.db.commit()

        doc.db_set("workflow_state", "Update Attendance Completed")
        doc.db_set("update_attendance", 1)

    except Exception:
        set_adjustment_failed(doc)


def validate_adjustment_rows_before_enqueue(doc):
    employee_map = get_employee_details_map(
        [row.employee for row in doc.adjustment_details]
    )
    valid_rows, flagged = validate_employees_for_adjustment(
        doc.adjustment_details, employee_map, doc.from_date, doc.to_date
    )

    if not flagged:
        return

    blocked_rows = "".join(
        "<li><b>{0}</b> {1}: {2}</li>".format(
            row["employee"], row["employee_name"], row["reason"]
        )
        for row in flagged
    )
    frappe.throw(
        _("Remove these employees from Adjustment Details before continuing:")
        + "<ul>{0}</ul>".format(blocked_rows),
        title=_("Blocked Employees"),
    )


@frappe.whitelist()
def enqueue_modify_checkin(docname):
    validate_adjustment_rows_before_enqueue(
        frappe.get_doc("Attendance Adjustment Tool", docname)
    )

    job = frappe.enqueue(
        method="gke_customization.gke_hrms.api.generate_attendence_adjusment.update_proceed_check_in_modify",
        queue="long",
        timeout=10000,
        job_name="Modify Checkin {0}".format(docname),
        now=False,
        docname=docname,
    )

    frappe.msgprint(_("Job Enqueued: {0}").format(job.id))
    return job.id


@frappe.whitelist()
def enqueue_modify_attendance(docname):
    validate_adjustment_rows_before_enqueue(
        frappe.get_doc("Attendance Adjustment Tool", docname)
    )

    job = frappe.enqueue(
        method="gke_customization.gke_hrms.api.generate_attendence_adjusment.update_proceed_attendance_modify",
        queue="long",
        timeout=10000,
        job_name="Modify Attendance {0}".format(docname),
        now=False,
        docname=docname,
    )

    frappe.msgprint(_("Job Enqueued: {0}").format(job.id))
    return job.id


def get_even_odd_cases_from_check_in_out(holiday_dates, employee, date_map, dates):
    # frappe.throw(f"{dates}")
    off_dates = set()

    for date in dates:
        # frappe.throw(f"{date_map}")
        logs = date_map.get(date, [])

        in_count = 0
        out_count = 0

        for log in logs:
            if log["log_type"] == "IN":
                in_count += 1
            elif log["log_type"] == "OUT":
                out_count += 1

        # Agar proper IN-OUT nahi hai to off consider karo
        if in_count == 0 or out_count == 0:
            off_dates.add(date)

    correct_date = set()
    d = {}

    for dt in off_dates:
        check_actual_time = frappe.get_all(
            "Employee Checkin",
            filters={
                "employee": employee,
                "time": ["between", [f"{dt} 00:00:00", f"{dt} 23:59:59"]],
            },
            fields=[
                "name",
                "employee",
                "time",
                "log_type",
                "attendance",
                "shift_actual_start",
                "shift_actual_end",
            ],
            order_by="time",
        )

        if check_actual_time and check_actual_time[0].log_type == "IN":
            next_day = add_days(dt, 1)

            next_day_checkins = frappe.get_all(
                "Employee Checkin",
                filters={
                    "employee": employee,
                    "time": [
                        "between",
                        [f"{next_day} 00:00:00", f"{next_day} 23:59:59"],
                    ],
                },
                fields=[
                    "name",
                    "employee",
                    "time",
                    "shift",
                    "log_type",
                    "shift_actual_start",
                    "shift_actual_end",
                ],
                order_by="time",
            )

            for row in next_day_checkins:
                if row.shift_actual_start and getdate(row.shift_actual_start) == dt:
                    if row.shift:
                        shift_doc = frappe.get_cached_doc(
                            "Shift Type",
                            row.shift,
                        )

                        begin_before = (
                            shift_doc.begin_check_in_before_shift_start_time or 0
                        )
                        allow_after = (
                            shift_doc.allow_check_out_after_shift_end_time or 0
                        )

                        checkin_time = get_datetime(row.time)
                        shift_start = get_datetime(row.shift_actual_start)
                        shift_end = get_datetime(row.shift_actual_end)

                        allowed_checkin_start = shift_start - timedelta(
                            minutes=begin_before
                        )

                        allowed_checkout_end = shift_end + timedelta(
                            minutes=allow_after
                        )

                        # Check row time lies inside allowed range
                        if (
                            allowed_checkin_start
                            <= checkin_time
                            <= allowed_checkout_end
                        ):
                            if getdate(next_day) in holiday_dates:
                                correct_date.add(next_day)
                                d[next_day] = row.name
                            else:
                                correct_date.add(next_day)
                                d[next_day] = row.name

    return correct_date, d
