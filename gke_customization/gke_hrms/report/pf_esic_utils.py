# Copyright (c) 2026, Gurukrupa Export and contributors
# For license information, please see license.txt

import frappe
from frappe.utils import getdate, today


def get_employee_details_map(employee_ids, fields):
    if not employee_ids:
        return {}

    employees = frappe.get_all(
        "Employee",
        filters={"name": ["in", employee_ids]},
        fields=["name", *fields],
    )

    return {employee.name: employee for employee in employees}


def get_latest_employee_promotions(employee_ids, from_date, to_date):
    if not employee_ids:
        return {}

    promotions = frappe.get_all(
        "Employee Promotion",
        filters=[
            ["employee", "in", employee_ids],
            ["promotion_date", "between", [from_date, to_date]],
        ],
        fields=["name", "employee", "current_ctc", "revised_ctc", "promotion_date"],
        order_by="creation desc",
    )

    latest_promotions = {}
    for promotion in promotions:
        latest_promotions.setdefault(promotion.employee, promotion)

    return latest_promotions


def get_age_in_years(date_of_birth):
    if not date_of_birth:
        return 0

    current_date = getdate(today())
    birth_date = getdate(date_of_birth)

    return (
        current_date.year
        - birth_date.year
        - ((current_date.month, current_date.day) < (birth_date.month, birth_date.day))
    )
