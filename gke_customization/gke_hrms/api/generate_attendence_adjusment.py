import math
from collections import defaultdict
from datetime import timedelta

import frappe
import openpyxl
from frappe import _
from frappe.utils import add_days, flt, get_datetime, getdate
from frappe.utils.file_manager import get_file_path

from gke_customization.gke_hrms.sandwich_rule import (
    LEAVE_WITHOUT_PAY,
    get_attendance_request_dates,
    get_day_status_map,
    get_lookup_window,
    get_sandwiched_holidays,
)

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
        filters=[
            ["name", "in", employee_ids],
            ["relieving_date", "is", "set"],
            ["relieving_date", "<", from_date],
        ],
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


def get_employee_holiday_lists(employee_map):
    """Return the Holiday List of each employee, falling back to the company default."""
    companies_without_list = {
        details.company
        for details in employee_map.values()
        if not details.holiday_list and details.company
    }
    company_holiday_lists = {}
    if companies_without_list:
        company_holiday_lists = dict(
            frappe.get_all(
                "Company",
                filters={"name": ["in", list(companies_without_list)]},
                fields=["name", "default_holiday_list"],
                as_list=True,
            )
        )

    return {
        employee: details.holiday_list or company_holiday_lists.get(details.company)
        for employee, details in employee_map.items()
    }


def get_holiday_map(holiday_lists, from_date, to_date):
    """Return weekly off dates and paid holiday dates per Holiday List."""
    weekly_off_map = defaultdict(set)
    paid_holiday_map = defaultdict(set)
    holiday_lists = list(
        {holiday_list for holiday_list in holiday_lists if holiday_list}
    )

    if not holiday_lists:
        return weekly_off_map, paid_holiday_map

    holidays = frappe.get_all(
        "Holiday",
        filters={
            "parent": ["in", holiday_lists],
            "holiday_date": ["between", [from_date, to_date]],
        },
        fields=["parent", "holiday_date", "weekly_off"],
    )

    for holiday in holidays:
        if holiday.weekly_off:
            weekly_off_map[holiday.parent].add(getdate(holiday.holiday_date))
        else:
            paid_holiday_map[holiday.parent].add(getdate(holiday.holiday_date))

    return weekly_off_map, paid_holiday_map


def get_period_holidays(start, end, holiday_list, weekly_off_map, paid_holiday_map):
    weekly_off_dates = {
        date for date in weekly_off_map[holiday_list] if start <= date <= end
    }
    paid_holiday_dates = {
        date for date in paid_holiday_map[holiday_list] if start <= date <= end
    }
    return weekly_off_dates, paid_holiday_dates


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

    if monthly_salary < actual_salary:
        action = "Checkin Adjustment"
    elif monthly_salary > actual_salary:
        action = "Incentive"
    else:
        action = "No Adjustment"

    return {
        "per_day_wage": per_day_wage,
        "adjusted_days": adjusted_days,
        "target_days": math.ceil(rounded_days),
        "fractional_hours": flt(fractional_day * shift_hours, 2),
        "action": action,
    }


def clear_conflicting_records(employee, start, end):
    """Remove logs on the adjusted dates that would conflict with the regenerated checkins."""
    manual_punch_entries = frappe.get_all(
        "Manual Punch Entry",
        filters={"employee": employee, "date": ["between", [start, end]]},
        pluck="name",
    )
    if manual_punch_entries:
        frappe.db.set_value(
            "Manual Punch Details",
            {
                "parent": ["in", manual_punch_entries],
                "employee_checkin": ["is", "set"],
            },
            "employee_checkin",
            None,
            update_modified=False,
        )
        for entry_name in manual_punch_entries:
            frappe.delete_doc("Manual Punch Entry", entry_name, ignore_permissions=True)

    log_date_fields = {
        "Personal Out Log": "date",
        "OT Log": "attendance_date",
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


@frappe.whitelist()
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
    holiday_lists = get_employee_holiday_lists(employee_map)
    lookup_start, lookup_end = get_lookup_window(doc.from_date, doc.to_date)
    weekly_off_map, paid_holiday_map = get_holiday_map(
        [holiday_lists[row.get("employee")] for row in valid_rows],
        lookup_start,
        lookup_end,
    )
    sandwich_context = get_sandwich_context(
        [row.get("employee") for row in valid_rows], doc.from_date, doc.to_date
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
        weekly_off_dates, paid_holiday_dates = get_period_holidays(
            start, end, holiday_lists[employee], weekly_off_map, paid_holiday_map
        )
        working_dates = get_working_dates(
            start, end, weekly_off_dates | paid_holiday_dates
        )
        holiday_list = holiday_lists[employee]
        checkin_dates, unpaid_holidays = get_checkin_dates(
            employee,
            start,
            end,
            payable["target_days"],
            working_dates,
            paid_holiday_map[holiday_list],
            weekly_off_map[holiday_list],
            sandwich_context,
        )
        holidays = len(paid_holiday_dates) - len(unpaid_holidays)
        present_days = len(checkin_dates)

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


def get_existing_product_incentives(employees, from_date, to_date):
    incentives = frappe.get_all(
        "Additional Salary",
        filters={
            "employee": ["in", employees],
            "payroll_date": ["between", [from_date, to_date]],
            "salary_component": "Product Incentive",
            "docstatus": 1,
        },
        fields=["name", "employee"],
    )

    incentive_map = defaultdict(list)
    for incentive in incentives:
        incentive_map[incentive.employee].append(incentive.name)

    return incentive_map


def cancel_product_incentives(incentive_names):
    for name in incentive_names:
        frappe.db.set_value("Additional Salary", name, "docstatus", 2)
        frappe.clear_document_cache("Additional Salary", name)


def create_product_incentive(employee, company, payroll_date, amount):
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
    """Create an Employee Checkin unless one already exists at the same time."""
    if frappe.db.exists("Employee Checkin", {"employee": employee, "time": time}):
        return

    try:
        frappe.get_doc(
            {
                "doctype": "Employee Checkin",
                "employee": employee,
                "time": time,
                "log_type": log_type,
                "skip_auto_attendance": 0,
            }
        ).insert(ignore_permissions=True)
    except frappe.ValidationError as e:
        if "same timestamp" in str(e):
            return
        raise


def get_existing_attendance_dates(employees, from_date, to_date):
    """Return (employee, date) pairs that already have a draft or submitted Attendance."""
    attendances = frappe.get_all(
        "Attendance",
        filters={
            "employee": ["in", employees],
            "docstatus": ["<", 2],
            "attendance_date": ["between", [from_date, to_date]],
        },
        fields=["employee", "attendance_date"],
    )
    return {
        (attendance.employee, getdate(attendance.attendance_date))
        for attendance in attendances
    }


def get_sandwich_context(employees, from_date, to_date):
    """Batch fetch the attendance data the Sandwich Rule needs for all employees of the tool."""
    lookup_start, lookup_end = get_lookup_window(from_date, to_date)
    return frappe._dict(
        day_status_map=get_day_status_map(employees, lookup_start, lookup_end),
        attendance_request_dates=get_attendance_request_dates(
            employees, lookup_start, lookup_end
        ),
        existing_attendance=get_existing_attendance_dates(
            employees, from_date, to_date
        ),
    )


def get_unpaid_sandwich_holidays(
    employee, start, end, present_dates, public_holidays, weekly_offs, sandwich_context
):
    """Return the paid holidays in the period that the shared Sandwich Rule makes Leave Without Pay.

    Inside the period, a working date is Present when the tool creates checkins for it
    and Absent otherwise. Dates outside the period use the employee's attendance.
    """
    candidate_holidays = {date for date in public_holidays if start <= date <= end}
    if not candidate_holidays:
        return set()

    non_working_days = public_holidays | weekly_offs

    def get_status(day):
        if start <= day <= end and day not in non_working_days:
            return "Present" if day in present_dates else "Absent"
        return sandwich_context.day_status_map.get((employee, day), "Present")

    return get_sandwiched_holidays(
        public_holidays,
        weekly_offs,
        candidate_holidays,
        get_status,
        sandwich_context.attendance_request_dates.get(employee, set()),
    )


def get_checkin_dates(
    employee,
    start,
    end,
    target_days,
    working_dates,
    public_holidays,
    weekly_offs,
    sandwich_context,
):
    """Return the dates to create checkins on and the paid holidays that become Leave Without Pay.

    A paid holiday counts as a payable day only when the Sandwich Rule keeps it paid, so
    checkin dates are added until the checkin days and the paid holidays reach the target days.
    """
    period_holiday_count = len(
        [date for date in public_holidays if start <= date <= end]
    )
    present_days = min(max(target_days - period_holiday_count, 0), len(working_dates))

    while True:
        checkin_dates = working_dates[:present_days]
        unpaid_holidays = get_unpaid_sandwich_holidays(
            employee,
            start,
            end,
            set(checkin_dates),
            public_holidays,
            weekly_offs,
            sandwich_context,
        )
        paid_holiday_count = period_holiday_count - len(unpaid_holidays)
        target_reached = present_days + paid_holiday_count >= target_days
        no_working_dates_left = present_days >= len(working_dates)

        if target_reached or no_working_dates_left:
            return checkin_dates, unpaid_holidays

        present_days += 1


def mark_unpaid_sandwich_holidays(employee, holiday_dates, sandwich_context):
    """Create submitted Leave Without Pay attendance for the given paid holidays."""
    for holiday_date in sorted(holiday_dates):
        if (employee, holiday_date) in sandwich_context.existing_attendance:
            continue

        attendance = frappe.get_doc(
            {
                "doctype": "Attendance",
                "employee": employee,
                "attendance_date": holiday_date,
                "status": "On Leave",
                "leave_type": LEAVE_WITHOUT_PAY,
            }
        )
        attendance.insert(ignore_permissions=True)
        attendance.submit()


@frappe.whitelist()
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

        holiday_lists = get_employee_holiday_lists(employee_map)
        lookup_start, lookup_end = get_lookup_window(doc.from_date, doc.to_date)
        weekly_off_map, paid_holiday_map = get_holiday_map(
            [holiday_lists[row.employee] for row in valid_rows],
            lookup_start,
            lookup_end,
        )
        sandwich_context = get_sandwich_context(
            [row.employee for row in valid_rows], doc.from_date, doc.to_date
        )
        existing_incentives = get_existing_product_incentives(
            [row.employee for row in valid_rows], doc.from_date, doc.to_date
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
            # The latest tool run replaces any incentive created by an earlier run for this period
            cancel_product_incentives(existing_incentives[employee])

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

            weekly_off_dates, paid_holiday_dates = get_period_holidays(
                start, end, holiday_lists[employee], weekly_off_map, paid_holiday_map
            )
            working_dates = get_working_dates(
                start, end, weekly_off_dates | paid_holiday_dates
            )
            holiday_list = holiday_lists[employee]

            if payable["action"] == "Incentive":
                payroll_date = getdate(doc.to_date)
                if details.relieving_date:
                    payroll_date = min(payroll_date, getdate(details.relieving_date))

                if details.date_of_joining and (
                    getdate(doc.from_date)
                    < getdate(details.date_of_joining)
                    <= getdate(doc.to_date)
                ):
                    incentive_amount = (
                        flt(row.payable_days) - len(working_dates)
                    ) * flt(payable["per_day_wage"])
                else:
                    incentive_amount = monthly_salary - actual_salary

                create_product_incentive(
                    employee, details.company, payroll_date, incentive_amount
                )
                dates_to_create = working_dates
                unpaid_holidays = get_unpaid_sandwich_holidays(
                    employee,
                    start,
                    end,
                    set(dates_to_create),
                    paid_holiday_map[holiday_list],
                    weekly_off_map[holiday_list],
                    sandwich_context,
                )
            else:
                dates_to_create, unpaid_holidays = get_checkin_dates(
                    employee,
                    start,
                    end,
                    payable["target_days"],
                    working_dates,
                    paid_holiday_map[holiday_list],
                    weekly_off_map[holiday_list],
                    sandwich_context,
                )

            paid_holiday_count = len(paid_holiday_dates) - len(unpaid_holidays)
            fractional_hours = payable["fractional_hours"]
            apply_fractional_trim = (
                payable["action"] != "Incentive"
                and fractional_hours > 0
                and len(dates_to_create) + paid_holiday_count >= payable["target_days"]
            )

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

            mark_unpaid_sandwich_holidays(employee, unpaid_holidays, sandwich_context)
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
