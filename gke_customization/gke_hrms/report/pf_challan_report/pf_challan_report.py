import math

import frappe
from frappe import _
from frappe.utils import get_site_path

from gke_customization.gke_hrms.report.pf_contribution_report.pf_contribution_report import (
    get_pf_data,
)
from gke_customization.gke_hrms.report.pf_esic_utils import (
    get_age_in_years,
    get_employee_details_map,
)


def execute(filters=None):
    columns = get_columns(filters)
    data = get_data(filters)
    return columns, data


def get_data(filters=None):
    from_date = filters.get("from_date")
    to_date = filters.get("to_date")
    company = filters.get("company")
    branch = filters.get("branch")

    conditions = []
    values = {"from_date": from_date, "to_date": to_date, "company": company}

    if branch:
        conditions.append("e.branch = %(branch)s")
        values["branch"] = branch

    condition_query = ""
    if conditions:
        condition_query = " AND " + " AND ".join(conditions)

    query = f"""
		SELECT
			ss.company AS company,
			ss.branch AS branch,
			ss.department AS department,
			ss.designation AS designation,
			ss.employee AS employee_id,
			ss.employee_name AS employee_name,
			ss.custom_gross_salary,
			ss.absent_days,
			e.date_of_birth,
			ss.payment_days,
			ss.total_working_days,


			MAX(ss.gross_pay) AS gross_pay,


			COALESCE(
				SUM(
					CASE
						WHEN sd.salary_component = 'Provident Fund'
						THEN sd.amount
						ELSE 0
					END
				),
				0
			) AS pf_amount,


			MAX(
				CASE
					WHEN sd.salary_component = 'Basic'
					THEN sd.amount
					ELSE 0
				END
			) AS epf_wages,


			MAX(
				CASE
					WHEN sd.salary_component = 'Advance'
					THEN sd.amount
					ELSE 0
				END
			) AS refund_advance,

			e.gender AS gender

		FROM
			`tabSalary Slip` ss
		LEFT JOIN
			`tabSalary Detail` sd
				ON ss.name = sd.parent
		JOIN
			`tabEmployee` e
				ON ss.employee = e.name


		WHERE
			ss.company = %(company)s
			AND ss.start_date = %(from_date)s
			AND ss.end_date = %(to_date)s
			AND ss._is_pf_applicable = 1

			{condition_query}
		GROUP BY ss.employee
		ORDER BY ss.employee
	"""

    data = frappe.db.sql(query, values, as_dict=True)
    totals = get_total(data, filters.get("employee"), filters)
    data += totals

    return data


def get_total(data, employee=None, filters=None):
    totals = {
        "company": "Total",
        "branch": "",
        "employee_id": "",
        "employee_name": _("Employee Count: {0}").format(len(data)),
        "employee_count": len(data),
        "gross_pay": sum((row.get("gross_pay") or 0) for row in data),
        "pf_amount": sum((row.get("pf_amount") or 0) for row in data),
    }
    return [totals]


@frappe.whitelist()
def get_account_total_summary(filters=None):
    if isinstance(filters, str):
        filters = frappe.parse_json(filters)
    filters = filters or {}

    data = get_data(filters)

    employee_data = [row for row in data if row.get("company") != "Total"]

    ac1_subscribers = len(employee_data)
    ac21_subscribers = len(employee_data)

    pf_totals = get_pf_data(filters)
    total_row = next((row for row in pf_totals if row.get("company") == "Total"), {})

    eps_wage_total = [row for row in pf_totals if row.get("company") != "Total"]

    employee_count = sum(1 for row in eps_wage_total if (row.get("eps_wage") > 0))

    ac10_subscribers = employee_count

    total_epf_amount = total_row.get("epf_wage", 0)
    total_eps_amount = total_row.get("eps_wage", 0)
    total_ee_share = total_row.get("ee_share")
    total_eps_contribution = total_row.get("eps_con")
    total_er_share = total_row.get("er_share", 0)

    ac1_wages = total_epf_amount
    ac10_wages = total_eps_amount
    ac21_wages = total_epf_amount

    ac_no_1_employee = total_ee_share
    ac_no_1_employer = total_er_share
    ac_no_2 = round((total_epf_amount * 0.5) / 100)
    ac_no_10 = total_eps_contribution
    ac_no_21 = round((total_epf_amount * 0.5) / 100)
    ac_no_22 = 0

    total_amount = (
        (ac_no_1_employee or 0)
        + (ac_no_1_employer or 0)
        + (ac_no_2 or 0)
        + (ac_no_10 or 0)
        + (ac_no_21 or 0)
        + (ac_no_22 or 0)
    )

    return {
        "ac1": {"subscribers": ac1_subscribers, "wages": ac1_wages},
        "ac10": {"subscribers": ac10_subscribers, "wages": ac10_wages},
        "ac21": {"subscribers": ac21_subscribers, "wages": ac21_wages},
        "contribution": {
            "ac_no_1_employee": ac_no_1_employee,
            "ac_no_1_employer": ac_no_1_employer,
            "ac_no_2": ac_no_2,
            "ac_no_10": ac_no_10,
            "ac_no_21": ac_no_21,
            "ac_no_22": ac_no_22,
        },
        "grand_total": total_amount,
        "employee_count": len(employee_data),
        "gross_pay": sum((row.get("gross_pay") or 0) for row in data),
        "pf_amount": sum((row.get("pf_amount") or 0) for row in data),
    }


def get_columns(filters=None):
    columns = [
        {
            "label": _("Company"),
            "fieldname": "company",
            "fieldtype": "Data",
            "width": 200,
        },
        {
            "label": _("Branch"),
            "fieldname": "branch",
            "fieldtype": "Data",
            "width": 180,
        },
        {
            "label": _("Employee"),
            "fieldname": "employee_id",
            "fieldtype": "Data",
            "width": 150,
        },
        {
            "label": _("Employee Name"),
            "fieldname": "employee_name",
            "fieldtype": "Data",
            "width": 250,
        },
        {
            "label": _("Gross Pay"),
            "fieldname": "gross_pay",
            "fieldtype": "Currency",
            "width": 200,
        },
        {
            "label": _("PF Amount"),
            "fieldname": "pf_amount",
            "fieldtype": "Currency",
            "width": 200,
        },
    ]
    return columns


@frappe.whitelist()
def export_txt(filters=None):
    if isinstance(filters, str):
        filters = frappe.parse_json(filters)

    data = get_data(filters)
    employee_rows = [
        row for row in data if row.get("company") != "Total" and row.get("employee_id")
    ]
    employee_map = get_employee_details_map(
        [row["employee_id"] for row in employee_rows],
        ["uan_number", "name_as_per_aadhar"],
    )
    lines = []

    for row in employee_rows:
        employee = employee_map.get(row["employee_id"]) or frappe._dict()
        age = get_age_in_years(row.get("date_of_birth"))
        gross_pay = round(row.get("gross_pay") or 0)
        uan_number = employee.get("uan_number")
        name_as_per_aadhar = (employee.get("name_as_per_aadhar") or "").strip().upper()
        basic_earning = round(row.get("epf_wages") or 0)
        epf_wages = min(basic_earning, 15000)
        edli_wages = epf_wages
        eps_wages = 0 if age >= 58 else epf_wages

        if basic_earning < 15000:
            epf_contribution = round(basic_earning * 0.12)
            eps_contribution = 0 if age >= 58 else round(basic_earning * 0.0833)
        else:
            epf_contribution = round(row.get("pf_amount") or 0)
            eps_contribution = 0 if age >= 58 else round(15000 * 0.0833)

        contribution = epf_contribution - eps_contribution
        payment_days = math.floor((row.get("payment_days") or 0) + 0.5)
        if row.get("absent_days"):
            ncp = round(row.get("absent_days"))
        else:
            ncp = round((row.get("total_working_days") or 0) - payment_days)
        refund_advance = row.get("refund_advance") or 0

        lines.append(
            f"{uan_number}#~#{name_as_per_aadhar}#~#{gross_pay}#~#{epf_wages}"
            f"#~#{eps_wages}#~#{edli_wages}#~#{epf_contribution}"
            f"#~#{eps_contribution}#~#{contribution}#~#{ncp}#~#{refund_advance}"
        )

    file_name = "pf_export.txt"
    file_path = get_site_path("public", "files", file_name)

    with open(file_path, "w", encoding="utf-8") as export_file:
        export_file.write("\n".join(lines))

    return f"/files/{file_name}"
