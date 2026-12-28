# Copyright (c) 2024, Gurukrupa Export and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.query_builder import Case, CustomFunction

MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


def execute(filters=None):
    columns = get_columns(filters)
    data = get_data(filters)
    return columns, data


def get_data(filters=None):
    filters = filters or {}
    employee = frappe.qb.DocType("Employee")
    salary_slip = frappe.qb.DocType("Salary Slip")
    month = CustomFunction("MONTH", ["value"])
    round_off = CustomFunction("ROUND", ["value", "precision"])

    month_name = Case()
    for month_number, name in enumerate(MONTH_NAMES, start=1):
        month_name = month_name.when(
            month(salary_slip.start_date) == month_number, name
        )

    query = (
        frappe.qb.from_(employee)
        .join(salary_slip)
        .on(salary_slip.employee_name == employee.employee_name)
        .select(
            month_name.as_("month_name"),
            salary_slip.start_date.as_("date"),
            employee.ctc,
            employee.variable_in,
            round_off(salary_slip.gross_pay, 0).as_("gross_pay"),
            round_off(salary_slip.gross_pay * (employee.variable_in / 100), 0).as_(
                "gross_pay_amt"
            ),
        )
        .where(salary_slip.status == "Submitted")
        .orderby(salary_slip.start_date)
        .orderby(salary_slip.name)
    )

    if filters.get("employee"):
        query = query.where(employee.name == filters.get("employee"))

    return query.run(as_dict=True)


def get_columns(filters=None):
    return [
        {
            "label": _("Month"),
            "fieldname": "month_name",
            "fieldtype": "Data",
            "width": 100,
        },
        {"label": _("Date"), "fieldname": "date", "fieldtype": "Date", "width": 130},
        {"label": _("CTC"), "fieldname": "ctc", "fieldtype": "Currency", "width": 100},
        {
            "label": _("Variable"),
            "fieldname": "variable_in",
            "fieldtype": "Percent",
            "width": 100,
        },
        {
            "label": _("Gross Pay"),
            "fieldname": "gross_pay",
            "fieldtype": "Currency",
            "width": 100,
        },
        {
            "label": _("Variable Amount"),
            "fieldname": "gross_pay_amt",
            "fieldtype": "Currency",
            "width": 180,
        },
    ]
