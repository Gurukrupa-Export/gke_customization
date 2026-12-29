# Copyright (c) 2025, Gurukrupa Export and contributors
# For license information, please see license.txt

from datetime import timedelta

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate


class InactivePayroll(Document):
    def autoname(self):
        company_abbr = frappe.db.get_value("Company", self.company, "abbr")

        prefix = f"{company_abbr}-IAP-"
        self.name = frappe.model.naming.make_autoname(prefix)


def get_relieved_employees(doc):
    if not doc.from_date or not doc.to_date:
        frappe.throw(_("Please set both From Date and To Date."))

    relieving_date_limit = getdate(doc.to_date) + timedelta(days=7)
    return frappe.get_all(
        "Employee",
        filters={
            "status": ["in", ["Left", "Inactive"]],
            "relieving_date": ["between", [doc.from_date, relieving_date_limit]],
            "company": doc.company,
            "branch": doc.branch,
        },
        fields=[
            "name",
            "employee_name",
            "department",
            "designation",
            "company",
            "branch",
        ],
    )


def append_employee_row(doc, emp):
    doc.append(
        "employee",
        {
            "employee": emp.name,
            "employee_name": emp.employee_name,
            "department": emp.department,
            "designation": emp.designation,
            "company": emp.company,
            "branch": emp.branch,
        },
    )


@frappe.whitelist()
def get_inactive_employees(docname):
    doc = frappe.get_doc("Inactive Payroll", docname)
    inactive_employees = get_relieved_employees(doc)

    doc.employees = []
    for emp in inactive_employees:
        append_employee_row(doc, emp)

    doc.save()
    return _("Employees fetched successfully.")


@frappe.whitelist()
def get_inactive_employees_list(docname):
    doc = frappe.get_doc("Inactive Payroll", docname)
    inactive_employees = get_relieved_employees(doc)

    employees_with_attendance = set()
    if inactive_employees:
        employees_with_attendance = set(
            frappe.get_list(
                "Attendance",
                filters={
                    "employee": ["in", [emp.name for emp in inactive_employees]],
                    "attendance_date": ["between", [doc.from_date, doc.to_date]],
                },
                pluck="employee",
                distinct=True,
            )
        )

    doc.employees = []
    for emp in inactive_employees:
        if emp.name in employees_with_attendance:
            append_employee_row(doc, emp)

    doc.save()
    return _("Employees fetched successfully.")


@frappe.whitelist()
def activate_employees(docname):
    doc = frappe.get_doc("Inactive Payroll", docname)
    count = 0
    for row in doc.employee:
        emp = frappe.get_doc("Employee", row.employee)
        if emp.status in ["Inactive", "Left"]:
            emp.db_set("status", "Active")
            emp.save()
            count += 1

    return _("{0} employees marked as Active.").format(count)


@frappe.whitelist()
def create_payroll_entries(docname):
    doc = frappe.get_doc("Inactive Payroll", docname)
    if not doc.employee:
        frappe.throw(_("No employees found in the Inactive Payroll record."))
    first_row = doc.employee[0]

    company_details = frappe.db.get_value(
        "Company",
        first_row.company,
        ["default_payroll_payable_account", "cost_center"],
        as_dict=True,
    )

    payroll_doc = frappe.new_doc("Payroll Entry")
    payroll_doc.employee = first_row.employee
    payroll_doc.posting_date = getdate()
    payroll_doc.payroll_frequency = "Monthly"
    payroll_doc.company = first_row.company
    payroll_doc.branch = first_row.branch
    payroll_doc.payroll_payable_account = (
        company_details.default_payroll_payable_account
    )
    payroll_doc.cost_center = company_details.cost_center
    payroll_doc.start_date = doc.from_date
    payroll_doc.end_date = doc.to_date
    payroll_doc.status = "Draft"
    payroll_doc.exchange_rate = 1

    try:
        payroll_doc.insert()
    except Exception:
        frappe.log_error(title=_("Inactive Payroll: Payroll Entry creation failed"))
        frappe.throw(_("Failed to create payroll entry"))

    frappe.msgprint(_("Payroll Entry Created"))
    return payroll_doc.name
