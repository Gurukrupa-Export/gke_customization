# Copyright (c) 2024, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.query_builder.functions import Count


def execute(filters=None):
    columns = get_columns()
    data = get_data(filters)
    return columns, data


def get_data(filters=None):
    filters = filters or {}
    attendance = frappe.qb.DocType("Attendance")
    checkin = frappe.qb.DocType("Employee Checkin")
    employee = frappe.qb.DocType("Employee")

    query = (
        frappe.qb.from_(attendance)
        .left_join(checkin)
        .on(checkin.attendance == attendance.name)
        .left_join(employee)
        .on(
            (employee.name == attendance.employee)
            & (attendance.company == employee.company)
        )
        .select(
            attendance.employee,
            attendance.employee_name,
            attendance.company,
            attendance.department,
            attendance.attendance_date,
            employee.branch,
            Count(checkin.name).as_("punch_count"),
        )
        .where(attendance.in_time.isnotnull() | attendance.out_time.isnotnull())
        .where(attendance.out_time.isnull())
        .groupby(attendance.employee, attendance.attendance_date)
        .having(Count(checkin.name) > 0)
        .orderby(attendance.attendance_date)
        .orderby(attendance.employee)
    )

    if filters.get("company"):
        query = query.where(attendance.company == filters.get("company"))
    if filters.get("from_date") and filters.get("to_date"):
        query = query.where(
            attendance.attendance_date.between(
                filters.get("from_date"), filters.get("to_date")
            )
        )
    if filters.get("department"):
        query = query.where(attendance.department == filters.get("department"))
    if filters.get("employee"):
        query = query.where(attendance.employee == filters.get("employee"))
    if filters.get("branch"):
        query = query.where(employee.branch == filters.get("branch"))

    return query.run(as_dict=True)


def get_columns():
    return [
        {
            "label": _("Company"),
            "fieldname": "company",
            "fieldtype": "Data",
            "width": 250,
        },
        {
            "label": _("Employee ID"),
            "fieldname": "employee",
            "fieldtype": "Data",
            "width": 150,
        },
        {
            "label": _("Employee Name"),
            "fieldname": "employee_name",
            "fieldtype": "Data",
            "width": 210,
        },
        {
            "label": _("Punch Date"),
            "fieldname": "attendance_date",
            "fieldtype": "Date",
            "width": 120,
        },
        {
            "label": _("Department"),
            "fieldname": "department",
            "fieldtype": "Data",
            "width": 210,
        },
        {
            "label": _("Branch"),
            "fieldname": "branch",
            "fieldtype": "Data",
            "width": 130,
        },
        {
            "label": _("Punch Count"),
            "fieldname": "punch_count",
            "fieldtype": "Int",
            "width": 80,
        },
    ]
