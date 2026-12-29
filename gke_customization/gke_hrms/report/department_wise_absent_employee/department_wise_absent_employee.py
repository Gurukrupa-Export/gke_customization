# Copyright (c) 2024, Gurukrupa Export and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.query_builder import CustomFunction, Interval
from frappe.query_builder.functions import CurDate, Date, Max
from pypika.terms import ValueWrapper


def execute(filters=None):
    columns = get_columns(filters)
    data = get_data(filters)
    return columns, data


def get_data(filters=None):
    filters = filters or {}
    employee = frappe.qb.DocType("Employee")
    checkin = frappe.qb.DocType("Employee Checkin")
    time_of = CustomFunction("TIME", ["value"])

    query = (
        frappe.qb.from_(employee)
        .left_join(checkin)
        .on(
            (employee.employee == checkin.employee)
            & (checkin.time >= CurDate())
            & (checkin.time < CurDate() + Interval(days=1))
        )
        .select(
            employee.employee.as_("employee_id"),
            employee.employee_name,
            employee.department,
            employee.company,
            employee.designation,
            ValueWrapper("Absent").as_("attendance"),
            Max(Date(checkin.time)).as_("lastCheckinDate"),
            Max(time_of(checkin.time)).as_("lastCheckinTime"),
        )
        .where(employee.status == "Active")
        .where(checkin.employee.isnull())
        .groupby(
            employee.employee,
            employee.employee_name,
            employee.department,
            employee.company,
        )
        .orderby(employee.department)
        .orderby(employee.employee)
    )

    if filters.get("company"):
        query = query.where(employee.company == filters.get("company"))

    return query.run(as_dict=True)


def get_columns(filters=None):
    return [
        {
            "label": _("Employee ID"),
            "fieldname": "employee_id",
            "fieldtype": "Data",
            "width": 0,
        },
        {
            "label": _("Employee Name"),
            "fieldname": "employee_name",
            "fieldtype": "Data",
            "width": 0,
        },
        {
            "label": _("Department"),
            "fieldname": "department",
            "fieldtype": "Data",
            "width": 150,
        },
        {
            "label": _("Company"),
            "fieldname": "company",
            "fieldtype": "Data",
            "width": 0,
        },
        {
            "label": _("Designation"),
            "fieldname": "designation",
            "fieldtype": "Data",
            "width": 0,
        },
        {
            "label": _("Attendance"),
            "fieldname": "attendance",
            "fieldtype": "Data",
            "width": 0,
        },
        {
            "label": _("Last Checkin Date"),
            "fieldname": "lastCheckinDate",
            "fieldtype": "Date",
            "width": 0,
        },
        {
            "label": _("Last Checkin Time"),
            "fieldname": "lastCheckinTime",
            "fieldtype": "Data",
            "width": 0,
        },
    ]
