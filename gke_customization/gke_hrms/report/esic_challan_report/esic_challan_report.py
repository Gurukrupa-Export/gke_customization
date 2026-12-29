# Copyright (c) 2025, Gurukrupa Export and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import get_site_path
from openpyxl import Workbook

from gke_customization.gke_hrms.report.pf_esic_utils import (
    get_age_in_years,
    get_employee_details_map,
    get_latest_employee_promotions,
)

ESIC_SALARY_COMPONENT = "Employees State Insurance Corporation"


def execute(filters=None):
    columns = get_columns(filters)
    data = get_data(filters)

    return columns, data


def get_query_values(filters):
    return {
        "from_date": filters.get("from_date"),
        "to_date": filters.get("to_date"),
        "company": filters.get("company"),
        "branch": filters.get("branch"),
        "salary_component": ESIC_SALARY_COMPONENT,
    }


def get_branch_condition(filters):
    return "AND e.branch = %(branch)s" if filters.get("branch") else ""


def get_data(filters):
    data = frappe.db.sql(
        """
		SELECT
			ss.company,
			ss.branch,
			ss.department,
			ss.designation,
			ss.employee AS employee_id,
			ss.employee_name,
			MAX(ss.gross_pay) AS gross_pay,
			MAX(ss.net_pay) AS net_pay,
			sd.amount AS esic_amount,
			ss.payment_days AS present_days,
			ss.absent_days,
			ss.custom_gross_salary AS ctc,
			ss.total_working_days,
			ss.leave_without_pay AS leave_days,
			ss.custom_month,
			e.status,
			e.relieving_date,
			e.date_of_birth
		FROM `tabSalary Slip` AS ss
		JOIN `tabSalary Detail` AS sd ON ss.name = sd.parent
		JOIN `tabEmployee` AS e ON ss.employee = e.employee
		WHERE sd.salary_component = %(salary_component)s
			AND ss.company = %(company)s
			AND ss.start_date = %(from_date)s
			AND ss.end_date = %(to_date)s
			{branch_condition}
		GROUP BY ss.employee
		""".format(branch_condition=get_branch_condition(filters)),
        get_query_values(filters),
        as_dict=True,
    )

    data += get_totals(data, filters)

    return data


def get_totals(data, filters):
    totals = {
        "company": "",
        "branch": "Total",
        "employee_id": "",
        "employee_name": _("Employee Count: {0}").format(len(data)),
        "employee_count": len(data),
        "gross_pay": sum(row.get("gross_pay") or 0 for row in data),
        "esic_amount": sum(row.get("esic_amount") or 0 for row in data),
    }

    esic = get_esic_total(filters)[0]
    employee_contribution = esic.employee_cont
    employer_contribution = (
        round(employee_contribution * 433.33 / 100) if employee_contribution else 0
    )

    return [
        totals,
        get_blank_row(),
        get_blank_row(),
        get_summary_row(
            _("Total Employees"), esic.total_emp, _("Total Gross"), esic.total_gross
        ),
        get_summary_row(
            _("Excepted Employees"),
            esic.excepted_emp,
            _("Excepted Gross"),
            esic.excepted_gross,
        ),
        get_summary_row(
            _("ESIC Members"), esic.esic_member, _("ESIC Wages"), esic.esic_wages
        ),
        get_summary_row("", "", _("Employee Contribution"), employee_contribution),
        get_summary_row("", "", _("Employer Contribution"), employer_contribution),
        get_summary_row(
            "",
            "",
            _("Total Contribution"),
            (employee_contribution or 0) + employer_contribution,
        ),
    ]


def get_blank_row():
    return {
        "company": "",
        "branch": "",
        "employee_id": "",
        "employee_name": "",
        "gross_pay": None,
        "esic_amount": None,
    }


def get_summary_row(branch, employee_id, employee_name, gross_pay):
    return {
        "company": "",
        "branch": branch,
        "employee_id": employee_id,
        "employee_name": employee_name,
        "gross_pay": gross_pay,
        "esic_amount": None,
    }


def get_esic_total(filters):
    return frappe.db.sql(
        """
		SELECT
			COUNT(DISTINCT ss.employee) AS total_emp,
			SUM(ss.gross_pay) AS total_gross,
			COUNT(DISTINCT CASE WHEN esic.amount = 0 OR esic.amount IS NULL THEN ss.employee END) AS excepted_emp,
			SUM(CASE WHEN esic.amount = 0 OR esic.amount IS NULL THEN ss.gross_pay ELSE 0 END) AS excepted_gross,
			COUNT(DISTINCT CASE WHEN esic.amount > 0 THEN ss.employee END) AS esic_member,
			SUM(CASE WHEN esic.amount > 0 THEN ss.gross_pay ELSE 0 END) AS esic_wages,
			SUM(CASE WHEN esic.amount > 0 THEN esic.amount ELSE 0 END) AS employee_cont
		FROM `tabSalary Slip` AS ss
		LEFT JOIN `tabSalary Detail` AS esic
			ON ss.name = esic.parent AND esic.salary_component = %(salary_component)s
		JOIN `tabEmployee` AS e ON ss.employee = e.employee
		WHERE ss.company = %(company)s
			AND ss.start_date = %(from_date)s
			AND ss.end_date = %(to_date)s
			{branch_condition}
		""".format(branch_condition=get_branch_condition(filters)),
        get_query_values(filters),
        as_dict=True,
    )


def get_columns(filters=None):
    return [
        {
            "fieldname": "company",
            "label": _("Company"),
            "fieldtype": "Data",
            "width": 200,
        },
        {
            "fieldname": "branch",
            "label": _("Branch"),
            "fieldtype": "Data",
            "width": 200,
        },
        {
            "fieldname": "employee_id",
            "label": _("Employee"),
            "fieldtype": "Data",
            "width": 150,
        },
        {
            "fieldname": "employee_name",
            "label": _("Employee Name"),
            "fieldtype": "Data",
            "width": 200,
        },
        {
            "fieldname": "gross_pay",
            "label": _("Gross Pay"),
            "fieldtype": "Currency",
            "width": 120,
            "default": "",
        },
        {
            "fieldname": "esic_amount",
            "label": _("ESIC Amount"),
            "fieldtype": "Currency",
            "width": 120,
        },
    ]


@frappe.whitelist()
def export_txt(filters=None):
    if isinstance(filters, str):
        filters = frappe.parse_json(filters)

    data = get_data(filters)
    employee_ids = [row.get("employee_id") for row in data if "present_days" in row]
    employee_details = get_employee_details_map(
        employee_ids, ["_esic_number", "name_as_per_aadhar"]
    )
    promotions = get_latest_employee_promotions(
        employee_ids, filters.get("from_date"), filters.get("to_date")
    )

    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "ESIC Report"
    worksheet.append(
        [
            "IP Number \n (10 Digits)",
            "IP Name IP Name \n (Only alphabets and space)",
            "No of Days for which wages paid/payable during the month",
            "Total Monthly Wages",
            "Reason Code",
            "Last Working Day \n (Format DD/MM/YYYY  or DD-MM-YYYY)",
        ]
    )

    for row in data:
        if row.get("company") == "Total":
            continue

        employee = employee_details.get(row.get("employee_id")) or {}
        reason_code, last_working_day = get_reason_code(row, promotions)
        worksheet.append(
            [
                employee.get("_esic_number"),
                employee.get("name_as_per_aadhar"),
                round(row.get("present_days") or 0),
                round(row.get("gross_pay") or 0),
                reason_code,
                last_working_day,
            ]
        )

    file_name = "esic_export.xlsx"
    workbook.save(get_site_path("public", "files", file_name))

    return f"/files/{file_name}"


def get_reason_code(row, promotions):
    status = row.get("status")
    relieving_date = row.get("relieving_date")

    if row.get("payment_days") == 0:
        return 1, ""

    if status == "Left" or (status == "Inactive" and relieving_date):
        last_working_day = ""
        if (row.get("present_days") or 0) > 1 and relieving_date:
            last_working_day = relieving_date.strftime("%d-%m-%Y")
        return 2, last_working_day

    if relieving_date and get_age_in_years(row.get("date_of_birth")) > 58:
        return 3, relieving_date.strftime("%d-%m-%Y")

    if row.get("custom_month") in [4, 10] and is_revised_above_esic_limit(
        promotions.get(row.get("employee_id")), row.get("custom_month")
    ):
        return 4, ""

    return 0, ""


def is_revised_above_esic_limit(promotion, month):
    if (
        not promotion
        or not promotion.promotion_date
        or promotion.promotion_date.month != month
    ):
        return False

    if not promotion.current_ctc or not promotion.revised_ctc:
        return False

    return (
        promotion.revised_ctc > promotion.current_ctc and promotion.revised_ctc >= 21000
    )
