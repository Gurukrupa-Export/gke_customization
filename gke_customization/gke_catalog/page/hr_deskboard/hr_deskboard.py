# Copyright (c) 2026, Gurukrupa Export and contributors
# For license information, please see license.txt

import json

import frappe
from frappe import _
from frappe.utils import (
    get_last_day,
    getdate,
    nowdate,
    add_months,
    get_first_day,
    today,
)


def _filters(filters):
    if isinstance(filters, str):
        filters = json.loads(filters or "{}")
    filters = frappe._dict(filters or {})
    to_date = getdate(filters.to_date or nowdate())
    from_date = getdate(filters.from_date or f"{to_date.year}-01-01")
    return filters, from_date, to_date


def _where(
    filters, table_alias, company="company", branch="branch", department="department"
):
    """Build AND-clauses and values for the Company / Branch / Department filters."""
    cond, val = [], {}
    for key, col in (
        ("company", company),
        ("branch", branch),
        ("department", department),
    ):
        v = filters.get(key)
        if v and col:
            if isinstance(v, (list, tuple)):
                cond.append(f"{table_alias}.{col} IN %({key})s")
                val[key] = tuple(v)
            else:
                cond.append(f"{table_alias}.{col} = %({key})s")
                val[key] = v

    # Always make from_date / to_date available as query parameters if present
    if filters.get("from_date"):
        val["from_date"] = filters["from_date"]
    if filters.get("to_date"):
        val["to_date"] = filters["to_date"]

    return (" AND " + " AND ".join(cond)) if cond else "", val


# Open Positions (Metabase): Job Openings with status Open posted in the current month
# OPEN_POSITIONS_WHERE = "jo.status = 'Open' AND MONTH(jo.posted_on) <= MONTH(CURDATE()) AND YEAR(jo.posted_on) <= YEAR(CURDATE())"
OPEN_POSITIONS_WHERE = (
    "jo.status = 'Open' AND jo.posted_on BETWEEN %(from_date)s AND %(to_date)s"
)

# Termination: reason "Termination" and date_resignation within From/To Date (no docstatus filter)
TERMINATION_WHERE = (
    "r.reason_for_resignation = 'Termination' "
    "AND r.date_resignation BETWEEN %(from_date)s AND %(to_date)s"
)


# Resignation (Metabase): submitted, HR-approved, resigned in the month of the date (today by default)
# RESIGNATION_WHERE = (
# 	"r.docstatus = 1 AND r.hr_manager_approval = 'Approved' "
# 	"AND MONTH(r.date_resignation) = MONTH(%(to_date)s) AND YEAR(r.date_resignation) = YEAR(%(to_date)s) "
# 	"AND r.date_resignation >= %(from_date)s"
# )
RESIGNATION_WHERE = (
    "IFNULL(r.reporting_manager_approval, '') NOT IN ('Rejected', 'Cancel') "
    "AND r.date_resignation BETWEEN %(from_date)s AND %(to_date)s"
)


def _job_opening_where(raw_filters):
    """Total Vacancies (Metabase): Job Opening with status = 'Open'. Date on posted_on (only when From/To
    Date are given); Branch maps to the Job Opening's location (which holds the branch).
    """
    raw = frappe._dict(
        json.loads(raw_filters) if isinstance(raw_filters, str) else (raw_filters or {})
    )
    cond, val = _where(raw, "jo", branch="location")
    if raw.from_date:
        cond += " AND jo.posted_on >= %(from_date)s"
        val["from_date"] = getdate(raw.from_date)
    if raw.to_date:
        cond += " AND jo.posted_on <= %(to_date)s"
        val["to_date"] = getdate(raw.to_date)
    return cond, val


def _jr_budget_where(raw_filters):
    """Manpower Budget: Job Opening linked to Job Requisition (status = 'Open & Approved').
    Includes openings overlapping [from_date, to_date], even when posted_on or closes_on is NULL.
    """
    raw = frappe._dict(
        json.loads(raw_filters) if isinstance(raw_filters, str) else (raw_filters or {})
    )
    cond, val = _where(raw, "jr", branch="custom_branch")
    if raw.to_date:
        cond += " AND (jo.posted_on IS NULL OR DATE(jo.posted_on) <= %(to_date)s)"
        val["to_date"] = getdate(raw.to_date)
    if raw.from_date:
        cond += " AND (jo.closes_on IS NULL OR DATE(jo.closes_on) >= %(from_date)s)"
        val["from_date"] = getdate(raw.from_date)
    return cond, val


@frappe.whitelist()
def get_key_kpis(filters=None):
    """Key KPI cards for the HR Deskboard.

    Definitions (change here if HR defines them differently):
      total_employee   - all Employees joined on/before To Date
      active_employees - status Active, joined on/before To Date
      new_joining      - date_of_joining between From and To Date
      actual_strength  - count(joined <= To Date) - count(relieved <= To Date)  (Metabase query)
      total_vacancies  - sum(Job Opening.vacancies) where status = 'Open' (Metabase query), date on posted_on, branch on location
      manpower_budget  - sum(Job Requisition.no_of_positions) where docstatus = 0 (Metabase query), date on posting_date
      resignation      - Employee Resignation docstatus=1, HR approved, resigned in the month of To Date (Metabase query)
      termination      - Employee Resignation with reason_for_resignation = 'Termination' and docstatus = 0 (Metabase query; no date filter)
    """
    raw_filters = filters
    filters, from_date, to_date = _filters(filters)
    emp_cond, val = _where(filters, "e")
    val.update(from_date=from_date, to_date=to_date)

    def one(sql, v=None):
        return frappe.db.sql(sql, v or val)[0][0] or 0

    total = one(
        f"select count(*) from `tabEmployee` e where e.date_of_joining <= %(to_date)s {emp_cond}"
    )
    active = one(
        f"select count(*) from `tabEmployee` e where e.status='Active' "
        f"and e.date_of_joining <= %(to_date)s {emp_cond}"
    )
    new_joining = one(
        f"select count(*) from `tabEmployee` e where e.date_of_joining between %(from_date)s and %(to_date)s {emp_cond}"
    )
    # Metabase: count(joined <= date) - count(relieved <= date)
    # strength = one(
    # 	f"select count(case when e.date_of_joining <= %(to_date)s then 1 end) "
    # 	f"- count(case when e.relieving_date <= %(to_date)s then 1 end) "
    # 	f"from `tabEmployee` e where 1=1 {emp_cond}"
    # )

    jo_cond, jo_val = _job_opening_where(raw_filters)
    vacancies = one(
        f"select sum(jo.vacancies) from `tabJob Opening` jo where jo.status = 'Open' {jo_cond}",
        jo_val,
    )

    rs_cond, rs_val = _where(filters, "r")
    rs_val.update(from_date=from_date, to_date=to_date)
    resignation = one(
        f"select count(*) from `tabEmployee Resignation` r where {RESIGNATION_WHERE} {rs_cond}",
        rs_val,
    )
    termination = one(
        f"select count(*) from `tabEmployee Resignation` r where {TERMINATION_WHERE} {rs_cond}",
        rs_val,
    )
    jr_cond, jr_val = _jr_budget_where(raw_filters)
    manpower_budget = one(
        f"""
        select coalesce(sum(jr.no_of_positions), 0)
        from `tabJob Opening` jo
        inner join `tabJob Requisition` jr on jo.job_requisition = jr.name
        where jr.status = 'Open & Approved' {jr_cond}
        """,
        jr_val,
    )

    return {
        "total_employee": total,
        "active_employees": active,
        "new_joining": new_joining,
        # "actual_strength": strength,
        "manpower_budget": int(manpower_budget),
        "resignation": resignation,
        "total_vacancies": int(vacancies),
        "termination": termination,
    }


EMP_COLS = [
    ("name", "Employee", "Link", "Employee"),
    ("employee_name", "Employee Name", "Data", None),
    ("company", "Company", "Data", None),
    ("branch", "Branch", "Data", None),
    ("department", "Department", "Data", None),
    ("designation", "Designation", "Data", None),
    ("date_of_joining", "Date of Joining", "Date", None),
    ("relieving_date", "Relieving Date", "Date", None),
    ("status", "Status", "Data", None),
]


@frappe.whitelist()
def get_kpi_details(kpi, filters=None):
    """Records behind a KPI card (same definitions as get_key_kpis). Returns {columns, rows, doctype}."""
    raw_filters = filters
    filters, from_date, to_date = _filters(filters)
    emp_cond, val = _where(filters, "e")
    val.update(from_date=from_date, to_date=to_date)
    limit = 20000

    emp_where = {
        "total_employee": "e.date_of_joining <= %(to_date)s",
        "active_employees": "e.status='Active' AND e.date_of_joining <= %(to_date)s",
        "new_joining": "e.date_of_joining BETWEEN %(from_date)s AND %(to_date)s",
        # "actual_strength": "e.date_of_joining <= %(to_date)s AND (e.relieving_date IS NULL OR e.relieving_date > %(to_date)s)",  # same as count(joined<=D) - count(relieved<=D)
    }

    if kpi in emp_where:
        cols = ", ".join(f"e.{c[0]}" for c in EMP_COLS)
        rows = frappe.db.sql(
            f"select {cols} from `tabEmployee` e where {emp_where[kpi]} {emp_cond} "
            f"order by e.date_of_joining desc limit {limit}",
            val,
            as_dict=True,
        )
        return {
            "doctype": "Employee",
            "columns": [
                dict(fieldname=c[0], label=c[1], fieldtype=c[2], options=c[3])
                for c in EMP_COLS
            ],
            "rows": rows,
        }

    if kpi == "termination":
        rs_cond, rs_val = _where(filters, "r")
        rows = frappe.db.sql(
            f"select r.name, r.employee, r.employee_name, r.company, r.branch, r.department, r.designation, "
            f"r.date_resignation, r.last_working_day, r.reason_for_resignation, r.workflow_state "
            f"from `tabEmployee Resignation` r where {TERMINATION_WHERE} {rs_cond} "
            f"order by r.date_resignation desc limit {limit}",
            rs_val,
            as_dict=True,
        )
        cols = [
            ("name", "Resignation", "Link", "Employee Resignation"),
            ("employee", "Employee", "Link", "Employee"),
            ("employee_name", "Employee Name", "Data", None),
            ("company", "Company", "Data", None),
            ("branch", "Branch", "Data", None),
            ("department", "Department", "Data", None),
            ("designation", "Designation", "Data", None),
            ("date_resignation", "Resignation Date", "Date", None),
            ("last_working_day", "Last Working Day", "Date", None),
            ("reason_for_resignation", "Reason", "Data", None),
            ("workflow_state", "Workflow State", "Data", None),
        ]
        return {
            "doctype": "Employee Resignation",
            "columns": [
                dict(fieldname=c[0], label=c[1], fieldtype=c[2], options=c[3])
                for c in cols
            ],
            "rows": rows,
        }

    if kpi == "resignation":
        rs_cond, rs_val = _where(filters, "r")
        rs_val.update(from_date=from_date, to_date=to_date)
        rows = frappe.db.sql(
            f"select r.name, r.employee, r.employee_name, r.company, r.branch, r.department, r.designation, "
            f"r.date_resignation, r.last_working_day, r.reporting_manager_approval from `tabEmployee Resignation` r "
            f"where {RESIGNATION_WHERE} {rs_cond} "
            f"order by r.date_resignation desc limit {limit}",
            rs_val,
            as_dict=True,
        )
        cols = [
            ("name", "Resignation", "Link", "Employee Resignation"),
            ("employee", "Employee", "Link", "Employee"),
            ("employee_name", "Employee Name", "Data", None),
            ("company", "Company", "Data", None),
            ("branch", "Branch", "Data", None),
            ("department", "Department", "Data", None),
            ("designation", "Designation", "Data", None),
            ("date_resignation", "Resignation Date", "Date", None),
            ("last_working_day", "Last Working Day", "Date", None),
            ("hr_manager_approval", "HR Approval", "Data", None),
        ]
        return {
            "doctype": "Employee Resignation",
            "columns": [
                dict(fieldname=c[0], label=c[1], fieldtype=c[2], options=c[3])
                for c in cols
            ],
            "rows": rows,
        }

    if kpi == "total_vacancies":
        cond, v = _job_opening_where(raw_filters)
        rows = frappe.db.sql(
            f"select jo.name, jo.job_title, jo.company, jo.location as branch, jo.department, jo.designation, "
            f"jo.vacancies, jo.status, jo.posted_on from `tabJob Opening` jo "
            f"where jo.status = 'Open' {cond} order by jo.posted_on desc limit {limit}",
            v,
            as_dict=True,
        )
        cols = [
            ("name", "Job Opening", "Link", "Job Opening"),
            ("job_title", "Job Title", "Data", None),
            ("company", "Company", "Data", None),
            ("branch", "Branch", "Data", None),
            ("department", "Department", "Data", None),
            ("designation", "Designation", "Data", None),
            ("vacancies", "Vacancies", "Int", None),
            ("status", "Status", "Data", None),
            ("posted_on", "Posted On", "Date", None),
        ]
        return {
            "doctype": "Job Opening",
            "columns": [
                dict(fieldname=c[0], label=c[1], fieldtype=c[2], options=c[3])
                for c in cols
            ],
            "rows": rows,
        }

    if kpi == "manpower_budget":
        cond, v = _jr_budget_where(raw_filters)
        rows = frappe.db.sql(
            f"""
            select
                jo.name,
                jo.job_title,
                jo.job_requisition,
                jr.company,
                jr.custom_branch as branch,
                jr.department,
                jr.designation,
                jr.no_of_positions,
                jr.status as requisition_status,
                jo.status as opening_status,
                jo.posted_on,
                jo.closes_on
            from `tabJob Opening` jo
            inner join `tabJob Requisition` jr on jo.job_requisition = jr.name
            where jr.status = 'Open & Approved' {cond}
            order by jo.posted_on desc
            limit {limit}
            """,
            v,
            as_dict=True,
        )
        cols = [
            ("name", "Job Opening", "Link", "Job Opening"),
            ("job_title", "Job Title", "Data", None),
            ("job_requisition", "Job Requisition", "Link", "Job Requisition"),
            ("company", "Company", "Data", None),
            ("branch", "Branch", "Data", None),
            ("department", "Department", "Data", None),
            ("designation", "Designation", "Data", None),
            ("no_of_positions", "Positions", "Int", None),
            ("requisition_status", "Requisition Status", "Data", None),
            ("opening_status", "Opening Status", "Data", None),
            ("posted_on", "Posted On", "Date", None),
            ("closes_on", "Closes On", "Date", None),
        ]
        return {
            "doctype": "Job Opening",
            "columns": [
                dict(fieldname=c[0], label=c[1], fieldtype=c[2], options=c[3])
                for c in cols
            ],
            "rows": rows,
        }

    frappe.throw("Unknown KPI")


@frappe.whitelist()
def get_manpower_planning(filters=None):
    """Data for the Manpower Planning tab. Only Company and Branch filters apply.

    sanctioned_strength - Job Requisition: sum(no_of_positions) where status = 'Open & Approved' (Metabase query)
    open_positions      - count of Job Openings with status 'Open' posted this month (Metabase query)
    upcoming_workforce  - Job Requisition: sum(no_of_positions) where status in ('Pending','On Hold') (Metabase query)
    actual_strength     - count(joined <= today) - count(relieved <= today)  (Metabase query)
    recruitment_status  - Job Applicant: status, count(applicant_name) group by status (Metabase query);
                                                  Rejected/Accepted/Open shown, all other statuses grouped as Other
    branch / department / grade / cost centre - Active employees grouped
    pyramid: same Active employees per grade as the grade chart (RL level wise)
    cost centre excludes employees with no cost centre (Metabase query)
    (grade ordered by CAST(SUBSTRING(grade, 4) AS UNSIGNED), Metabase query)
    """
    filters, _from, _to = _filters(filters)
    filters.pop("department", None)
    emp_cond, val = _where(filters, "e", department=None)
    val["from_date"] = _from
    val["to_date"] = _to

    jr_cond, jr_val = _where(filters, "jr", branch="custom_branch", department=None)
    if filters.get("from_date"):
        jr_cond += " and jr.posting_date >= %(from_date)s"
        jr_val["from_date"] = _from
    if filters.get("to_date"):
        jr_cond += " and jr.posting_date <= %(to_date)s"
        jr_val["to_date"] = _to

    jo_cond, jo_val = _where(filters, "jo", branch="location", department=None)
    if filters.get("from_date") or filters.get("to_date"):  # <--- ADDED
        jo_where = "jo.status = 'Open'"
        if filters.get("from_date"):
            jo_where += (
                " and (jo.closes_on is null or date(jo.closes_on) >= %(from_date)s)"
            )
            jo_val["from_date"] = _from
        if filters.get("to_date"):
            jo_where += (
                " and (jo.posted_on is null or date(jo.posted_on) <= %(to_date)s)"
            )
            jo_val["to_date"] = _to
    else:  # <--- ADDED
        jo_where = OPEN_POSITIONS_WHERE

    sp_cond, sp_val = _where(filters, "sp", branch=None, department=None)
    if filters.get("from_date"):
        sp_cond += " and (sp.to_date is null or sp.to_date >= %(from_date)s)"
        sp_val["from_date"] = _from
    if filters.get("to_date"):
        sp_cond += " and (sp.from_date is null or sp.from_date <= %(to_date)s)"
        sp_val["to_date"] = _to

    actual = frappe.db.sql(
        f"select count(*) from `tabEmployee` e where e.status='Active' "
        f"and e.date_of_joining <= %(to_date)s {emp_cond}",
        val,
    )[0][0]

    def group(field, skip_empty=False):
        out = {}
        label_sql = f"e.{field}"
        join = ""
        if field == "branch":
            join = "left join `tabBranch` b on b.name = e.branch"
            label_sql = "b.branch_name"
        for label, c in frappe.db.sql(
            f"select nullif({label_sql}, '') l, count(*) c from `tabEmployee` e {join} "
            f"where e.status='Active' {emp_cond} "
            + (f"and ifnull(e.{field}, '') != '' " if skip_empty else "")
            + "group by 1",
            val,
        ):
            label = label or "Not Assigned"
            out[label] = out.get(label, 0) + c
        return [
            {"label": k, "value": v}
            for k, v in sorted(out.items(), key=lambda x: -x[1])
        ]

    grades = group("grade")
    grades.sort(key=lambda r: (_grade_no(r["label"]), r["label"]))

    status = dict(
        frappe.db.sql(
            "select status, count(applicant_name) from `tabJob Applicant` group by status"
        )
    )
    main = {"Rejected": 0, "Accepted": 0, "Open": 0}
    other = 0
    for k, v in status.items():
        if k in main:
            main[k] = v
        else:
            other += v
    sp_cond, sp_val = _where(filters, "sp", branch=None, department=None)
    return {
        "sanctioned_strength": int(
            frappe.db.sql(
                f"select count(*) from `tabStaffing Plan` sp where sp.docstatus = 1 {sp_cond}",
                sp_val,
            )[0][0]
            or 0
        ),
        "actual_strength": actual,
        "open_positions": int(
            frappe.db.sql(
                f"select coalesce(sum(jo.vacancies), 0) from `tabJob Opening` jo where {jo_where} {jo_cond}",
                jo_val,
            )[0][0]
            or 0
        ),
        "upcoming_workforce": int(
            frappe.db.sql(
                f"select sum(jr.no_of_positions) from `tabJob Requisition` jr "
                f"where jr.status in ('Pending','On Hold') {jr_cond}",
                jr_val,
            )[0][0]
            or 0
        ),
        "recruitment_status": [{"label": k, "value": v} for k, v in main.items()]
        + [{"label": "Other", "value": other}],
        "branch": group("branch"),
        "department": group("department"),
        "grade": grades,
        "cost_centre": group("payroll_cost_center", skip_empty=True),
    }


def _grade_no(label):
    """Same order as MySQL: ORDER BY CAST(SUBSTRING(grade, 4) AS UNSIGNED); empty grades come first."""
    if label == "Not Assigned":
        return -1
    digits = ""
    for ch in label[3:]:
        if not ch.isdigit():
            break
        digits += ch
    return int(digits) if digits else 0


def _cols(spec):
    return [
        dict(fieldname=c[0], label=c[1], fieldtype=c[2], options=c[3]) for c in spec
    ]


@frappe.whitelist()
def get_manpower_details(kind, value=None, filters=None):
    """Records behind the Manpower Planning tab figures. Same definitions as get_manpower_planning."""
    filters, _from, _to = _filters(filters)
    filters.pop("department", None)
    emp_cond, val = _where(filters, "e", department=None)
    limit = 20000

    if kind == "sanctioned_strength":
        sp_cond, sp_val = _where(filters, "sp", branch=None, department=None)
        rows = frappe.db.sql(
            f"""
            select
                sp.name,
                sp.company,
                sp.department,
                sp.from_date,
                sp.to_date,
                sp.total_estimated_budget,
                sp.docstatus
            from `tabStaffing Plan` sp
            where sp.docstatus = 1 {sp_cond}
            order by sp.from_date desc, sp.creation desc
            """,
            sp_val,
            as_dict=True,
        )
        return {
            "doctype": "Staffing Plan",
            "rows": rows,
            "columns": _cols(
                [
                    ("name", "Staffing Plan", "Link", "Staffing Plan"),
                    ("company", "Company", "Data", None),
                    ("department", "Department", "Data", None),
                    ("from_date", "From Date", "Date", None),
                    ("to_date", "To Date", "Date", None),
                    ("total_estimated_budget", "Estimated Budget", "Currency", None),
                ]
            ),
        }

    if kind == "open_positions":
        jo_cond, jo_val = _where(filters, "jo", branch="location", department=None)
        if filters.get("from_date") or filters.get("to_date"):
            jo_where = "jo.status = 'Open'"
            if filters.get("from_date"):
                jo_where += (
                    " and (jo.closes_on is null or date(jo.closes_on) >= %(from_date)s)"
                )
                jo_val["from_date"] = _from
            if filters.get("to_date"):
                jo_where += (
                    " and (jo.posted_on is null or date(jo.posted_on) <= %(to_date)s)"
                )
                jo_val["to_date"] = _to
        else:
            jo_where = OPEN_POSITIONS_WHERE

        rows = frappe.db.sql(
            f"select jo.name, jo.job_title, jo.company, jo.location as branch, "
            f"jo.department, jo.designation, jo.status, jo.posted_on, jo.closes_on "
            f"from `tabJob Opening` jo "
            f"where {jo_where} {jo_cond} order by jo.posted_on desc limit {limit}",
            jo_val,
            as_dict=True,
        )
        return {
            "rows": rows,
            "columns": _cols(
                [
                    ("name", "Job Opening", "Link", "Job Opening"),
                    ("job_title", "Job Title", "Data", None),
                    ("company", "Company", "Data", None),
                    ("branch", "Branch", "Data", None),
                    ("department", "Department", "Data", None),
                    ("designation", "Designation", "Data", None),
                    ("vacancies", "Vacancies", "Int", None),
                    ("status", "Status", "Data", None),
                    ("posted_on", "Posted On", "Date", None),
                ]
            ),
        }

    if kind == "upcoming_workforce":
        jr_cond, jr_val = _where(filters, "jr", branch="custom_branch", department=None)
        rows = frappe.db.sql(
            f"select jr.name, jr.company, jr.custom_branch as branch, jr.department, jr.designation, "
            f"jr.no_of_positions, jr.status, jr.posting_date from `tabJob Requisition` jr "
            f"where jr.status in ('Pending','On Hold') {jr_cond} order by jr.posting_date desc limit {limit}",
            jr_val,
            as_dict=True,
        )
        return {
            "rows": rows,
            "columns": _cols(
                [
                    ("name", "Job Requisition", "Link", "Job Requisition"),
                    ("company", "Company", "Data", None),
                    ("branch", "Branch", "Data", None),
                    ("department", "Department", "Data", None),
                    ("designation", "Designation", "Data", None),
                    ("no_of_positions", "Positions", "Int", None),
                    ("status", "Status", "Data", None),
                    ("posting_date", "Posting Date", "Date", None),
                ]
            ),
        }

    if kind == "applicants":
        main = ("Rejected", "Accepted", "Open")
        if value == "Other":
            cond, v = "status not in %(main)s", {"main": main}
        else:
            cond, v = "status = %(s)s", {"s": value}
        rows = frappe.db.sql(
            f"select name, applicant_name, email_id, phone_number, job_title, designation, status, source, "
            f"date(creation) applied_on from `tabJob Applicant` where applicant_name is not null and {cond} order by creation desc limit {limit}",
            v,
            as_dict=True,
        )
        return {
            "rows": rows,
            "columns": _cols(
                [
                    ("name", "Job Applicant", "Link", "Job Applicant"),
                    ("applicant_name", "Applicant Name", "Data", None),
                    ("email_id", "Email", "Data", None),
                    ("phone_number", "Phone", "Data", None),
                    ("job_title", "Job Opening", "Data", None),
                    ("designation", "Designation", "Data", None),
                    ("status", "Status", "Data", None),
                    ("source", "Source", "Data", None),
                    ("applied_on", "Applied On", "Date", None),
                ]
            ),
        }

    # Employee lists
    extra = ""
    if kind == "actual_strength":
        where = "e.date_of_joining <= curdate() and (e.relieving_date is null or e.relieving_date > curdate())"
    else:
        where = "e.status = 'Active'"
        field = {
            "branch": "b.branch_name",
            "department": "e.department",
            "grade": "e.grade",
            "cost_centre": "e.payroll_cost_center",
        }.get(kind)
        if not field:
            frappe.throw("Unknown figure")
        if value == "Not Assigned":
            where += f" and ifnull({field}, '') = ''"
        else:
            where += f" and {field} = %(value)s"
            val["value"] = value
    if kind == "branch":
        extra = "left join `tabBranch` b on b.name = e.branch"

    cols = ", ".join(f"e.{c[0]}" for c in EMP_COLS)
    rows = frappe.db.sql(
        f"select {cols} from `tabEmployee` e {extra} where {where} {emp_cond} "
        f"order by e.employee_name limit {limit}",
        val,
        as_dict=True,
    )
    return {"rows": rows, "columns": _cols(EMP_COLS)}


# ---------------------------------------------------------------------------
# Tab 3: Recruitment  (filters: Company, Department only)
# NOTE: logic below is a first draft from the screenshot, to be replaced by the user's Metabase queries.
# ---------------------------------------------------------------------------

REC_FILLED_WHERE = (
    "jr.status = 'Filled' AND jr.completed_on BETWEEN %(from_date)s AND %(to_date)s"
    # "AND MONTH(jr.completed_on) <= MONTH(CURDATE()) "
    # "AND YEAR(jr.completed_on) <= YEAR(CURDATE())"
)


JOINING_RATIO_WHERE = (
    # last calendar month; written without % so it works with or without query parameters
    # "o.offer_date >= DATE_SUB(DATE_SUB(CURDATE(), INTERVAL DAYOFMONTH(CURDATE()) - 1 DAY), INTERVAL 1 MONTH) "
    # "AND o.offer_date < DATE_SUB(CURDATE(), INTERVAL DAYOFMONTH(CURDATE()) - 1 DAY)"
    "o.offer_date BETWEEN %(from_date)s AND %(to_date)s"
)

# Recruitment Dashboard Report (Metabase): CVs (Job Applicants) created last calendar month, by source
CVS_LAST_MONTH_WHERE = (
    # "ja.creation >= DATE_SUB(DATE_SUB(CURDATE(), INTERVAL DAYOFMONTH(CURDATE()) - 1 DAY), INTERVAL 1 MONTH) "
    # "AND ja.creation < DATE_SUB(CURDATE(), INTERVAL DAYOFMONTH(CURDATE()) - 1 DAY)"
    "DATE(ja.creation) BETWEEN %(from_date)s AND %(to_date)s"
)

TIME_TO_HIRE_WHERE = (
    "ja.status IN ('Accepted', 'Offer Accepted', 'Joined') "
    "AND DATE(ja.modified) BETWEEN %(from_date)s AND %(to_date)s"
    # "AND MONTH(ja.modified) = MONTH(CURDATE()) AND YEAR(ja.modified) = YEAR(CURDATE())"
)

TIME_TO_FILL_WHERE = "IFNULL(jr.time_to_fill, '') != ''"


def _rec_filters(filters):
    filters, _from, _to = _filters(filters)
    # return {k: filters.get(k) for k in ("company", "department")}
    return {
        "company": filters.get("company"),
        "department": filters.get("department"),
        "branch": filters.get("branch"),
        "from_date": _from,
        "to_date": _to,
    }


@frappe.whitelist()
def get_recruitment(filters=None):
    f = _rec_filters(filters)
    dates = {"from_date": f["from_date"], "to_date": f["to_date"]}
    jo_cond, jo_val = _where(f, "jo", branch="location")
    jr_cond, jr_val = _where(f, "jr", branch="custom_branch")
    of_cond, of_val = _where(f, "o", department="custom_department")
    ja_cond, ja_val = _where(f, "jo", branch="location")

    for d in (jo_val, jr_val, of_val, ja_val):
        d.update(dates)

    def one(sql, v):
        return frappe.db.sql(sql, v)[0][0] or 0

    total_requisition = one(
        f"""
        select count(*)
        from `tabJob Requisition` jr
        where ifnull(jr.status, '') not in ('Cancelled', 'Rejected')
        and jr.posting_date between %(from_date)s and %(to_date)s
          {jr_cond}
        """,
        jr_val,
    )

    open_positions = one(
        f"select coalesce(sum(jo.vacancies), 0) from `tabJob Opening` jo where {OPEN_POSITIONS_WHERE} {jo_cond}",
        jo_val,
    )
    filled = one(
        f"select coalesce(sum(jr.no_of_positions), 0) from `tabJob Requisition` jr where {REC_FILLED_WHERE} {jr_cond}",
        jr_val,
    )
    # Time to Fill (Metabase): avg days from requisition Posting Date to Date of Joining of employees (same
    # designation) who joined this month, for Filled requisitions
    # time_to_fill = one(
    #     f"select coalesce(sum(jr.no_of_positions), 0) from `tabJob Requisition` jr where {TIME_TO_FILL_WHERE} {jr_cond}",
    #     jr_val,
    # )
    time_to_fill_row = frappe.db.sql(
        f"""
        select
            coalesce(sum(greatest(datediff(emp.date_of_joining, jr.posting_date), 0)), 0) as total_days,
            count(*) as total_positions
        from `tabJob Requisition` jr
        inner join `tabEmployee` emp
            on emp.designation = jr.designation
            and emp.company = jr.company
            and emp.date_of_joining is not null
            and emp.date_of_joining >= jr.posting_date
        where jr.status = 'Filled'
        and jr.posting_date is not null
        and emp.date_of_joining between %(from_date)s and %(to_date)s
        {jr_cond}
        """,
        jr_val,
        as_dict=True,
    )[0]

    total_days = time_to_fill_row.total_days or 0
    total_positions = time_to_fill_row.total_positions or 0
    time_to_fill = round(total_days / total_positions, 2) if total_positions else 0

    # Time To Hire (Metabase): avg days from Job Applicant creation to last modified, for accepted/joined
    # applicants whose record was last modified this month. Company/Department come from the applicant's Job Opening.
    # time_to_hire = one(
    #     f"select coalesce(round(avg(datediff(ja.modified, ja.creation)), 0), 0) from `tabJob Applicant` ja "
    #     f"left join `tabJob Opening` jo on jo.name = ja.job_title where {TIME_TO_HIRE_WHERE} {ja_cond}",
    #     ja_val,
    # )
    time_to_hire_row = frappe.db.sql(
        f"""
        select
            coalesce(sum(greatest(datediff(emp.date_of_joining, o.offer_date), 0)), 0) as total_days,
            count(*) as total_positions
        from `tabJob Offer` o
        inner join `tabEmployee` emp
            on (
                (emp.job_applicant is not null and emp.job_applicant != '' and emp.job_applicant = o.job_applicant)
                or (
                    (emp.job_applicant is null or emp.job_applicant = '')
                    and emp.designation = o.designation
                    and emp.company = o.company
                )
            )
            and emp.date_of_joining is not null
            and emp.date_of_joining >= o.offer_date
        where o.status = 'Accepted'
        and o.offer_date is not null
        and emp.date_of_joining between %(from_date)s and %(to_date)s
        {of_cond}
        """,
        of_val,
        as_dict=True,
    )[0]

    tth_days = time_to_hire_row.total_days or 0
    tth_positions = time_to_hire_row.total_positions or 0
    time_to_hire = round(tth_days / tth_positions, 2) if tth_positions else 0

    # Joining Ratio (Metabase): accepted Job Offers / all Job Offers made last month x 100
    offers = one(
        f"select count(*) from `tabJob Offer` o where {JOINING_RATIO_WHERE} {of_cond}",
        of_val,
    )
    accepted = one(
        f"select count(*) from `tabJob Offer` o where o.status = 'Accepted' and {JOINING_RATIO_WHERE} {of_cond}",
        of_val,
    )

    # Offer Acceptance Rate (Metabase): per month - offers made, accepted, % accepted. Metabase hardcodes the
    # company "Sadguru Diamond"; here the Company filter is used instead. Department via custom_department.
    oa_cond, oa_val = _where(f, "o", department="custom_department")
    offer_rate = []
    for y, m, total, acc in frappe.db.sql(
        f"select year(o.offer_date), month(o.offer_date), count(*), sum(case when o.status = 'Accepted' then 1 else 0 end) "
        f"from `tabJob Offer` o where o.offer_date is not null {oa_cond} "
        f"group by year(o.offer_date), month(o.offer_date) order by 1 desc, 2 desc",
        oa_val,
    ):
        offer_rate.append(
            {
                "key": f"{y}-{m:02d}",
                "month": getdate(f"{y}-{m:02d}-01").strftime("%y-%B"),
                "offered": total,
                "accepted": int(acc),
                "percent": round(100.0 * int(acc) / total, 2),
            }
        )

    sources = [
        {"source": s, "cvs": c}
        for s, c in frappe.db.sql(
            f"select ifnull(nullif(ja.source, ''), '-') s, count(*) c from `tabJob Applicant` ja "
            f"left join `tabJob Opening` jo on jo.name = ja.job_title where {CVS_LAST_MONTH_WHERE} {ja_cond} "
            f"group by 1 order by c desc",
            ja_val,
        )
    ]

    return {
        "total_requisition": total_requisition,
        "open_positions": open_positions,
        "position_filled": int(filled),
        "time_to_fill": int(time_to_fill),
        "time_to_hire": int(time_to_hire),
        "joining_ratio": round(accepted * 100.0 / offers, 2) if offers else 0,
        "sources": sources,
        "offer_rate": offer_rate,
    }


@frappe.whitelist()
def get_recruitment_details(kind, value=None, filters=None):
    f = _rec_filters(filters)
    dates = {"from_date": f["from_date"], "to_date": f["to_date"]}
    limit = 20000

    if kind == "total_requisition":
        cond, v = _where(f, "jr", branch="custom_branch")
        v.update(dates)
        rows = frappe.db.sql(
            f"select jr.name, jr.company, jr.custom_branch as branch, jr.department, jr.designation, "
            f"jr.no_of_positions, jr.status, jr.posting_date from `tabJob Requisition` jr "
            f"where ifnull(jr.status, '') not in ('Cancelled', 'Rejected') and jr.docstatus != 2 {cond} "
            f"order by jr.posting_date desc limit {limit}",
            v,
            as_dict=True,
        )
        return {
            "doctype": "Job Requisition",
            "rows": rows,
            "columns": _cols(
                [
                    ("name", "Job Requisition", "Link", "Job Requisition"),
                    ("company", "Company", "Data", None),
                    ("branch", "Branch", "Data", None),
                    ("department", "Department", "Data", None),
                    ("designation", "Designation", "Data", None),
                    ("no_of_positions", "Positions", "Int", None),
                    ("status", "Status", "Data", None),
                    ("posting_date", "Posting Date", "Date", None),
                ]
            ),
        }

    if kind == "open_positions":
        cond, v = _where(f, "jo", branch="location")
        v.update(dates)
        rows = frappe.db.sql(
            f"select jo.name, jo.job_title, jo.company, jo.location as branch, jo.department, jo.designation, jo.vacancies, jo.status, "
            f"jo.posted_on from `tabJob Opening` jo where {OPEN_POSITIONS_WHERE} {cond} order by jo.posted_on desc limit {limit}",
            v,
            as_dict=True,
        )
        cols = [
            ("name", "Job Opening", "Link", "Job Opening"),
            ("job_title", "Job Title", "Data", None),
            ("company", "Company", "Data", None),
            ("branch", "Branch", "Data", None),
            ("department", "Department", "Data", None),
            ("designation", "Designation", "Data", None),
            ("vacancies", "Vacancies", "Int", None),
            ("status", "Status", "Data", None),
            ("posted_on", "Posted On", "Date", None),
        ]

    elif kind == "position_filled":
        cond, v = _where(f, "jr", branch="custom_branch")
        v.update(dates)
        rows = frappe.db.sql(
            f"select jr.name, jr.company, jr.custom_branch as branch, jr.department, jr.designation, "
            f"jr.no_of_positions, jr.posting_date, jr.completed_on from `tabJob Requisition` jr "
            f"where {REC_FILLED_WHERE} {cond} order by jr.completed_on desc limit {limit}",
            v,
            as_dict=True,
        )
        cols = [
            ("name", "Job Requisition", "Link", "Job Requisition"),
            ("company", "Company", "Data", None),
            ("branch", "Branch", "Data", None),
            ("department", "Department", "Data", None),
            ("designation", "Designation", "Data", None),
            ("no_of_positions", "Positions", "Int", None),
            ("posting_date", "Posting Date", "Date", None),
            ("completed_on", "Completed On", "Date", None),
        ]
    elif kind == "time_to_fill":
        cond, v = _where(f, "jr", branch="custom_branch")
        v.update(dates)
        rows = frappe.db.sql(
            f"""
            select
                jr.name,
                jr.company,
                jr.custom_branch as branch,
                jr.department,
                jr.designation,
                jr.posting_date as opening_date,
                emp.date_of_joining as joining_date,
                greatest(datediff(emp.date_of_joining, jr.posting_date), 0) as days_diff
            from `tabJob Requisition` jr
            inner join `tabEmployee` emp
                on emp.designation = jr.designation
                and emp.company = jr.company
                and emp.date_of_joining is not null
                and emp.date_of_joining >= jr.posting_date
            where jr.status = 'Filled'
            and jr.posting_date is not null
            and emp.date_of_joining between %(from_date)s and %(to_date)s
            {cond}
            order by emp.date_of_joining desc
            limit {limit}
            """,
            v,
            as_dict=True,
        )
        cols = [
            ("name", "Job Requisition", "Link", "Job Requisition"),
            ("company", "Company", "Data", None),
            ("branch", "Branch", "Data", None),
            ("department", "Department", "Data", None),
            ("designation", "Designation", "Data", None),
            ("opening_date", "Opening Date", "Date", None),
            ("joining_date", "Joining Date", "Date", None),
            ("days_diff", "Days Diff", "Int", None),
        ]

    elif kind == "time_to_hire":
        cond, v = _where(f, "o", department="custom_department")
        v.update(dates)
        rows = frappe.db.sql(
            f"""
            select
                o.name,
                o.applicant_name,
                o.company,
                o.custom_department as department,
                o.designation,
                o.offer_date,
                emp.date_of_joining as joining_date,
                greatest(datediff(emp.date_of_joining, o.offer_date), 0) as days_to_hire
            from `tabJob Offer` o
            inner join `tabEmployee` emp
                on (
                    (emp.job_applicant is not null and emp.job_applicant != '' and emp.job_applicant = o.job_applicant)
                    or (
                        (emp.job_applicant is null or emp.job_applicant = '')
                        and emp.designation = o.designation
                        and emp.company = o.company
                    )
                )
                and emp.date_of_joining is not null
                and emp.date_of_joining >= o.offer_date
            where o.status = 'Accepted'
            and o.offer_date is not null
            and emp.date_of_joining between %(from_date)s and %(to_date)s
            {cond}
            order by emp.date_of_joining desc
            limit {limit}
            """,
            v,
            as_dict=True,
        )
        cols = [
            ("name", "Job Offer", "Link", "Job Offer"),
            ("applicant_name", "Applicant Name", "Data", None),
            ("company", "Company", "Data", None),
            ("department", "Department", "Data", None),
            ("designation", "Designation", "Data", None),
            ("offer_date", "Offer Date", "Date", None),
            ("joining_date", "Joining Date", "Date", None),
            ("days_to_hire", "Days to Hire", "Int", None),
        ]

    elif kind == "offer_month":
        cond, v = _where(f, "o", department="custom_department")
        v.update(dates)
        y, m = (int(x) for x in value.split("-"))
        v.update(y=y, m=m)
        rows = frappe.db.sql(
            f"select o.name, o.applicant_name, o.company, o.custom_department department, o.designation, "
            f"o.offer_date, o.status from `tabJob Offer` o where year(o.offer_date) = %(y)s and month(o.offer_date) = %(m)s "
            f"{cond} order by o.offer_date desc limit {limit}",
            v,
            as_dict=True,
        )
        cols = [
            ("name", "Job Offer", "Link", "Job Offer"),
            ("applicant_name", "Applicant", "Data", None),
            ("company", "Company", "Data", None),
            ("department", "Department", "Data", None),
            ("designation", "Designation", "Data", None),
            ("offer_date", "Offer Date", "Date", None),
            ("status", "Status", "Data", None),
        ]
    elif kind == "source":
        cond, v = _where(f, "jo", branch="location")
        v.update(dates)
        if value == "-":
            cond += " and ifnull(ja.source, '') = ''"
        else:
            cond += " and ja.source = %(src)s"
            v["src"] = value
        rows = frappe.db.sql(
            f"select ja.name, ja.applicant_name, ja.email_id, ja.phone_number, ja.job_title, ja.designation, ja.status, "
            f"ja.source, date(ja.creation) applied_on from `tabJob Applicant` ja "
            f"left join `tabJob Opening` jo on jo.name = ja.job_title where {CVS_LAST_MONTH_WHERE} {cond} "
            f"order by ja.creation desc limit {limit}",
            v,
            as_dict=True,
        )
        cols = [
            ("name", "Job Applicant", "Link", "Job Applicant"),
            ("applicant_name", "Applicant Name", "Data", None),
            ("email_id", "Email", "Data", None),
            ("phone_number", "Phone", "Data", None),
            ("job_title", "Job Opening", "Data", None),
            ("designation", "Designation", "Data", None),
            ("status", "Status", "Data", None),
            ("source", "Source", "Data", None),
            ("applied_on", "Applied On", "Date", None),
        ]
    else:
        frappe.throw("Unknown figure")
    return {"rows": rows, "columns": _cols(cols)}


# ---------------------------------------------------------------------------
# Tab 4: Attrition & Retention
# No Metabase SQL supplied yet, so these are assumed definitions (to be replaced per card):
#   - an attrition = submitted, HR-approved Employee Resignation
#   - Monthly Attrition / Branch / Department / Reasons: resigned in the current month
#   - Voluntary / Involuntary: resigned in the current year, split by reason
# ---------------------------------------------------------------------------
ATTR_BASE = "r.docstatus = 1 AND r.hr_manager_approval = 'Approved'"
# ATTR_MONTH = "MONTH(r.date_resignation) = MONTH(CURDATE()) AND YEAR(r.date_resignation) = YEAR(CURDATE())"
ATTR_MONTH = "r.date_resignation BETWEEN %(from_date)s AND %(to_date)s"
ATTR_YEAR = "YEAR(r.date_resignation) = YEAR(CURDATE())"
INVOLUNTARY_REASONS = (
    "Termination",
    "Layoff",
    "Misconduct",
    "Absconding",
    "Integrity Issue",
    "Violation Of Sop",
    "Performance Issue",
    "Behavioral Issue",
)
_INVOL_SQL = "r.reason_for_resignation IN (%s)" % ", ".join(
    f"'{x}'" for x in INVOLUNTARY_REASONS
)
# Involuntary Attrition (Metabase): distinct employees, these reasons, current month, no docstatus filter
INVOL_METABASE_WHERE = (
    "r.reason_for_resignation IN ('Absconding','Behavioral Issue','Cultural Issues','Integrity Issue','Layoff',"
    "'Misconduct','Other','Performance Issue','Termination') AND " + ATTR_MONTH
)
ATTR_COLS = [
    ("name", "Resignation", "Link", "Employee Resignation"),
    ("employee", "Employee", "Link", "Employee"),
    ("employee_name", "Employee Name", "Data", None),
    ("company", "Company", "Data", None),
    ("branch", "Branch", "Data", None),
    ("department", "Department", "Data", None),
    ("designation", "Designation", "Data", None),
    ("date_resignation", "Resignation Date", "Date", None),
    ("last_working_day", "Last Working Day", "Date", None),
    ("reason_for_resignation", "Reason", "Data", None),
]


# Critical Position Attrition (Metabase): Terminations of employees whose Designation grade is RL-1..RL-7
# (no date / docstatus filter)
# CRITICAL_WHERE = "r.reason_for_resignation = 'Termination' AND d.custom_grade IN ('RL-1','RL-2','RL-3','RL-4','RL-5','RL-6','RL-7')"
CRITICAL_WHERE = (
    "d.custom_grade IN ('RL-1','RL-2','RL-3','RL-4','RL-5','RL-6','RL-7') AND "
    + ATTR_MONTH
)


# Voluntary Attrition (Metabase): distinct employees, these reasons, current month, no docstatus filter.
# The Metabase list is missing a comma between 'Starting Own Business' and 'Relocation' (SQL would glue them
# into one non-matching string); the intended list, with both reasons, is used here.
VOL_METABASE_WHERE = (
    "r.reason_for_resignation IN ('Better Compensation','Better Opportunity','Family Reason','Health Issue',"
    "'Higher Education','Marriage','Other','Retirement','Starting Own Business','Relocation') AND "
    + ATTR_MONTH
)


def _attr_cond(raw):
    filters, _from, _to = _filters(raw)
    cond, val = _where(
        {k: filters.get(k) for k in ("company", "branch", "department")}, "r"
    )
    val.update({"from_date": _from, "to_date": _to})
    return cond, val


# Branch Attrition (Metabase): approved resignations grouped by the Employee's branch. Metabase hardcodes
# month 8 / year 2026, which are NOT copied: the current month is used (see BRANCH_ATTR_PERIOD). Department Attrition (Metabase) is the same, grouped by
# the Employee's department. Branch / Department filters apply to the Employee's branch / department.
BRANCH_ATTR_PERIOD = ATTR_MONTH  # current month - hardcoded Metabase dates are not used

ALL_ATTR_WHERE = f"(({INVOL_METABASE_WHERE}) OR ({VOL_METABASE_WHERE}))"


def _branch_attr_cond(raw):
    filters, _from, _to = _filters(raw)
    cond, val = _where({"company": filters.get("company")}, "r")
    for k in ("branch", "department"):
        if filters.get(k):
            cond += f" AND e.{k} = %({k})s"
            val[k] = filters[k]
    val.update({"from_date": _from, "to_date": _to})
    return cond, val


def _att_type_where(filters):
    f = _filters(filters)[0]
    att_type = f.get("att_type")
    if att_type == "all":
        return f"AND {ALL_ATTR_WHERE}", ""
    if att_type == "critical":
        return (
            f"AND {CRITICAL_WHERE}",
            "LEFT JOIN `tabDesignation` d ON d.name = r.designation",
        )
    if att_type == "involuntary":
        return f"AND {INVOL_METABASE_WHERE}", ""
    if att_type == "voluntary":
        return f"AND {VOL_METABASE_WHERE}", ""
    return f"AND {ATTR_BASE} AND {ATTR_MONTH}", ""


TENURE_BUCKETS = (
    "0 To 0.5 Month",
    "0.6 To 0.11 Month",
    "1 Year To 2 Year",
    "2 Year To 3 Year",
    "3 Year To 4 Year",
    "4 Year To 5 Year",
    "5 Year To 6 Year",
    "6 Year To 20 Year",
)

TENURE_CASE_SQL = """
CASE
    WHEN TIMESTAMPDIFF(MONTH, e.date_of_joining, COALESCE(r.last_working_day, r.date_resignation)) < 6 THEN '0 To 0.5 Month'
    WHEN TIMESTAMPDIFF(MONTH, e.date_of_joining, COALESCE(r.last_working_day, r.date_resignation)) < 12 THEN '0.6 To 0.11 Month'
    WHEN TIMESTAMPDIFF(MONTH, e.date_of_joining, COALESCE(r.last_working_day, r.date_resignation)) < 24 THEN '1 Year To 2 Year'
    WHEN TIMESTAMPDIFF(MONTH, e.date_of_joining, COALESCE(r.last_working_day, r.date_resignation)) < 36 THEN '2 Year To 3 Year'
    WHEN TIMESTAMPDIFF(MONTH, e.date_of_joining, COALESCE(r.last_working_day, r.date_resignation)) < 48 THEN '3 Year To 4 Year'
    WHEN TIMESTAMPDIFF(MONTH, e.date_of_joining, COALESCE(r.last_working_day, r.date_resignation)) < 60 THEN '4 Year To 5 Year'
    WHEN TIMESTAMPDIFF(MONTH, e.date_of_joining, COALESCE(r.last_working_day, r.date_resignation)) < 72 THEN '5 Year To 6 Year'
    ELSE '6 Year To 20 Year'
END
"""


@frappe.whitelist()
def get_attrition(filters=None):
    cond, val = _attr_cond(filters)
    f, _from, _to = _filters(filters)
    emp_cond, emp_val = _where(
        {k: f.get(k) for k in ("company", "branch", "department")}, "e"
    )
    att_type = f.get("att_type")
    type_where, desig_join = _att_type_where(filters)

    def count(extra):
        return (
            frappe.db.sql(
                f"select count(*) from `tabEmployee Resignation` r where {ATTR_BASE} and {extra} {cond}",
                val,
            )[0][0]
            or 0
        )

        att_type = _filters(filters)[0].get("att_type")

    type_where, desig_join = _att_type_where(filters)

    def group(field):
        if field in ("branch", "department"):
            bc, bv = _branch_attr_cond(filters)
            if att_type == "all":
                return [
                    {"label": k, "value": c}
                    for k, c in frappe.db.sql(
                        f"""
                        SELECT k, COUNT(*) c FROM (
                            SELECT ifnull(nullif(e.{field}, ''), 'Not Assigned') k
                            FROM `tabEmployee Resignation` r
                            LEFT JOIN `tabEmployee` e ON e.name = r.employee
                            WHERE {INVOL_METABASE_WHERE} {bc}
                            UNION ALL
                            SELECT ifnull(nullif(e.{field}, ''), 'Not Assigned') k
                            FROM `tabEmployee Resignation` r
                            LEFT JOIN `tabEmployee` e ON e.name = r.employee
                            WHERE {VOL_METABASE_WHERE} {bc}
                        ) t
                        GROUP BY 1 ORDER BY c DESC, k
                        """,
                        bv,
                    )
                    if c > 0
                ]
        return [
            {"label": k, "value": c}
            for k, c in frappe.db.sql(
                f"select ifnull(nullif(e.{field}, ''), 'Not Assigned') k, count(r.name) c "
                f"from `tabEmployee Resignation` r "
                f"left join `tabEmployee` e on e.name = r.employee "
                f"{desig_join} "
                f"where 1=1 {type_where} {bc} group by 1 order by c desc, k",
                bv,
            )
            if c > 0
        ]

    if att_type == "all":
        counts = dict(
            frappe.db.sql(
                f"""
            SELECT ifnull(nullif(reason, ''), 'Not Assigned'), COUNT(*) FROM (
                SELECT r.reason_for_resignation reason
                FROM `tabEmployee Resignation` r
                WHERE {INVOL_METABASE_WHERE} {cond}
                UNION ALL
                SELECT r.reason_for_resignation reason
                FROM `tabEmployee Resignation` r
                WHERE {VOL_METABASE_WHERE} {cond}
            ) t
            GROUP BY 1
            """,
                val,
            )
        )
    else:
        counts = dict(
            frappe.db.sql(
                f"select ifnull(nullif(r.reason_for_resignation, ''), 'Not Assigned'), count(r.name) "
                f"from `tabEmployee Resignation` r {desig_join} "
                f"where 1=1 {type_where} {cond} group by 1",
                val,
            )
        )

    reasons = [
        {"reason": k, "count": c}
        for k, c in sorted(counts.items(), key=lambda x: (-x[1], x[0]))
        if c > 0
    ]

    if att_type == "all":
        t_counts = dict(
            frappe.db.sql(
                f"""
                SELECT bucket, COUNT(*) FROM (
                    SELECT {TENURE_CASE_SQL} bucket
                    FROM `tabEmployee Resignation` r
                    LEFT JOIN `tabEmployee` e ON e.name = r.employee
                    WHERE {INVOL_METABASE_WHERE} {cond}
                    UNION ALL
                    SELECT {TENURE_CASE_SQL} bucket
                    FROM `tabEmployee Resignation` r
                    LEFT JOIN `tabEmployee` e ON e.name = r.employee
                    WHERE {VOL_METABASE_WHERE} {cond}
                ) t
                GROUP BY 1.
                """,
                val,
            )
        )
    else:
        t_counts = dict(
            frappe.db.sql(
                f"SELECT {TENURE_CASE_SQL}, COUNT(r.name) "
                f"FROM `tabEmployee Resignation` r "
                f"LEFT JOIN `tabEmployee` e ON e.name = r.employee "
                f"{desig_join} "
                f"WHERE 1=1 {type_where} {cond} GROUP BY 1",
                val,
            )
        )

    tenure = [
        {"label": b, "count": int(t_counts.get(b, 0) or 0)} for b in TENURE_BUCKETS
    ]

    critical = (
        frappe.db.sql(
            f"select count(r.name) from `tabEmployee Resignation` r "
            f"left join `tabDesignation` d on d.name = r.designation where {CRITICAL_WHERE} {cond}",
            val,
        )[0][0]
        or 0
    )

    # separations = count(ATTR_MONTH)
    # m_start = frappe.utils.get_first_day(_to or frappe.utils.today())
    # m_end = frappe.utils.get_last_day(_to or frappe.utils.today())
    separations = count(ATTR_MONTH)
    opening_hc = (
        frappe.db.sql(
            f"select count(*) from `tabEmployee` e where e.date_of_joining <= %(s)s "
            f"and (e.relieving_date is null or e.relieving_date >= %(s)s) {emp_cond}",
            {**emp_val, "s": _from},
        )[0][0]
        or 0
    )
    closing_hc = (
        frappe.db.sql(
            f"select count(*) from `tabEmployee` e where e.date_of_joining <= %(e)s "
            f"and (e.relieving_date is null or e.relieving_date > %(e)s) {emp_cond}",
            {**emp_val, "e": _to},
        )[0][0]
        or 0
    )
    avg_hc = (opening_hc + closing_hc) / 2.0
    monthly_attrition_pct = round((separations / avg_hc) * 100, 2) if avg_hc else 0.0

    # Total number of months in the selected date filter (inclusive)
    total_months = (
        ((_to.year - _from.year) * 12 + (_to.month - _from.month) + 1)
        if (_from and _to)
        else 1
    )
    total_months = max(total_months, 1)

    # Yearly Attrition = Monthly Attrition % / Total No. of Months
    yearly_attrition_pct = round(monthly_attrition_pct / total_months, 2)
    involuntary = (
        frappe.db.sql(
            f"select count(r.name) from `tabEmployee Resignation` r where {INVOL_METABASE_WHERE} {cond}",
            val,
        )[0][0]
        or 0
    )
    voluntary = (
        frappe.db.sql(
            f"select count(r.name) from `tabEmployee Resignation` r where {VOL_METABASE_WHERE} {cond}",
            val,
        )[0][0]
        or 0
    )

    return {
        "all": involuntary + voluntary,
        "critical": critical,
        "monthly_attrition": separations,
        "monthly_attrition_pct": monthly_attrition_pct,
        "yearly_attrition_pct": yearly_attrition_pct,
        "involuntary": frappe.db.sql(
            f"select count(r.name) from `tabEmployee Resignation` r where {INVOL_METABASE_WHERE} {cond}",
            val,
        )[0][0]
        or 0,
        "voluntary": frappe.db.sql(
            f"select count(r.name) from `tabEmployee Resignation` r where {VOL_METABASE_WHERE} {cond}",
            val,
        )[0][0]
        or 0,
        "branch": group("branch"),
        "department": group("department"),
        "reasons": reasons,
        "tenure": tenure,
    }


@frappe.whitelist()
def get_attrition_details(kind, value=None, filters=None):
    cond, val = _attr_cond(filters)
    att_type = _filters(filters)[0].get("att_type")
    if kind == "critical":
        rows = frappe.db.sql(
            f"select r.name, r.employee, r.employee_name, r.company, r.branch, r.department, r.designation, "
            f"r.date_resignation, r.last_working_day, r.reason_for_resignation, d.custom_grade grade "
            f"from `tabEmployee Resignation` r left join `tabDesignation` d on d.name = r.designation "
            f"where {CRITICAL_WHERE} {cond} order by r.date_resignation desc limit 20000",
            val,
            as_dict=True,
        )
        return {
            "rows": rows,
            "columns": _cols(ATTR_COLS + [("grade", "Grade", "Data", None)]),
        }
    if kind in ("monthly_attrition", "yearly_attrition"):
        extra = ATTR_MONTH
    elif kind == "involuntary":
        rows = frappe.db.sql(
            f"select r.name, r.employee, r.employee_name, r.company, r.branch, r.department, r.designation, "
            f"r.date_resignation, r.last_working_day, r.reason_for_resignation from `tabEmployee Resignation` r "
            f"where {INVOL_METABASE_WHERE} {cond} order by r.date_resignation desc limit 20000",
            val,
            as_dict=True,
        )
        return {"rows": rows, "columns": _cols(ATTR_COLS)}
    elif kind == "voluntary":
        rows = frappe.db.sql(
            f"select r.name, r.employee, r.employee_name, r.company, r.branch, r.department, r.designation, "
            f"r.date_resignation, r.last_working_day, r.reason_for_resignation from `tabEmployee Resignation` r "
            f"where {VOL_METABASE_WHERE} {cond} order by r.date_resignation desc limit 20000",
            val,
            as_dict=True,
        )
        return {"rows": rows, "columns": _cols(ATTR_COLS)}

    elif kind in ("branch", "department"):
        type_where, desig_join = _att_type_where(filters)
        bc, bv = _branch_attr_cond(filters)
        if value == "Not Assigned":
            bc += f" and ifnull(e.{kind}, '') = ''"
        else:
            bc += f" and e.{kind} = %(bv)s"
            bv["bv"] = value
        rows = frappe.db.sql(
            f"select distinct r.name, r.employee, r.employee_name, r.company, e.branch, e.department, r.designation, "
            f"r.date_resignation, r.last_working_day, r.reason_for_resignation from `tabEmployee Resignation` r "
            f"left join `tabEmployee` e on e.name = r.employee {desig_join} "
            f"where 1=1 {type_where} {bc} order by r.date_resignation desc limit 20000",
            bv,
            as_dict=True,
        )
        return {"rows": rows, "columns": _cols(ATTR_COLS)}

    elif kind == "reason":
        type_where, desig_join = _att_type_where(filters)
        val["v"] = value
        rows = frappe.db.sql(
            f"select distinct r.name, r.employee, r.employee_name, r.company, r.branch, r.department, r.designation, "
            f"r.date_resignation, r.last_working_day, r.reason_for_resignation from `tabEmployee Resignation` r "
            f"{desig_join} where 1=1 {type_where} and r.reason_for_resignation = %(v)s {cond} "
            f"order by r.date_resignation desc limit 20000",
            val,
            as_dict=True,
        )
        return {"rows": rows, "columns": _cols(ATTR_COLS)}

    elif kind == "all":
        rows = frappe.db.sql(
            f"""
        SELECT * FROM (
            SELECT r.name, r.employee, r.employee_name, r.company, r.branch, r.department, r.designation,
                    r.date_resignation, r.last_working_day, r.reason_for_resignation
            FROM `tabEmployee Resignation` r
            WHERE {INVOL_METABASE_WHERE} {cond}
            UNION ALL
            SELECT r.name, r.employee, r.employee_name, r.company, r.branch, r.department, r.designation,
                    r.date_resignation, r.last_working_day, r.reason_for_resignation
            FROM `tabEmployee Resignation` r
            WHERE {VOL_METABASE_WHERE} {cond}
        ) combined
        ORDER BY date_resignation DESC
        LIMIT 20000
        """,
            val,
            as_dict=True,
        )
        return {"rows": rows, "columns": _cols(ATTR_COLS)}

    elif kind == "tenure":
        val["v"] = value
        if att_type == "all":
            rows = frappe.db.sql(
                f"""
                SELECT * FROM (
                    SELECT r.name, r.employee, r.employee_name, r.company, r.branch, r.department, r.designation,
                           e.date_of_joining, r.date_resignation, r.last_working_day, r.reason_for_resignation
                    FROM `tabEmployee Resignation` r
                    LEFT JOIN `tabEmployee` e ON e.name = r.employee
                    WHERE {INVOL_METABASE_WHERE} AND ({TENURE_CASE_SQL}) = %(v)s {cond}
                    UNION ALL
                    SELECT r.name, r.employee, r.employee_name, r.company, r.branch, r.department, r.designation,
                           e.date_of_joining, r.date_resignation, r.last_working_day, r.reason_for_resignation
                    FROM `tabEmployee Resignation` r
                    LEFT JOIN `tabEmployee` e ON e.name = r.employee
                    WHERE {VOL_METABASE_WHERE} AND ({TENURE_CASE_SQL}) = %(v)s {cond}
                ) combined
                ORDER BY date_resignation DESC
                LIMIT 20000
                """,
                val,
                as_dict=True,
            )
            return {
                "rows": rows,
                "columns": _cols(
                    ATTR_COLS + [("date_of_joining", "Date of Joining", "Date", None)]
                ),
            }

        type_where, desig_join = _att_type_where(filters)
        rows = frappe.db.sql(
            f"SELECT DISTINCT r.name, r.employee, r.employee_name, r.company, r.branch, r.department, r.designation, "
            f"e.date_of_joining, r.date_resignation, r.last_working_day, r.reason_for_resignation "
            f"FROM `tabEmployee Resignation` r "
            f"LEFT JOIN `tabEmployee` e ON e.name = r.employee "
            f"{desig_join} WHERE 1=1 {type_where} AND ({TENURE_CASE_SQL}) = %(v)s {cond} "
            f"ORDER BY r.date_resignation DESC LIMIT 20000",
            val,
            as_dict=True,
        )
        return {
            "rows": rows,
            "columns": _cols(
                ATTR_COLS + [("date_of_joining", "Date of Joining", "Date", None)]
            ),
        }

    rows = frappe.db.sql(
        f"select r.name, r.employee, r.employee_name, r.company, r.branch, r.department, r.designation, "
        f"r.date_resignation, r.last_working_day, r.reason_for_resignation from `tabEmployee Resignation` r "
        f"where {ATTR_BASE} and {extra} {cond} order by r.date_resignation desc limit 20000",
        val,
        as_dict=True,
    )
    return {"rows": rows, "columns": _cols(ATTR_COLS)}


# ---------------------------------------------------------------------------
# Tab 5: Attendance & Discipline
# No Metabase SQL supplied yet, so these are assumed definitions (to be replaced per card):
#   KPIs / Shift Wise / Unauthorized Absence: submitted Attendance between From Date and To Date
#   Habitual / Red Flag reports: submitted Attendance in the calendar month of To Date
# ---------------------------------------------------------------------------
ATT_STATUS = {
    "present": "a.status IN ('Present', 'Work From Home')",
    "absent": "a.status = 'Absent'",
    "late": "a.late_entry = 1",
    # Leave (Metabase): submitted Attendance with status On Leave on the day (CURDATE(); here the From/To Date range,
    # which the tab defaults to today). Company / Department filters apply to the Attendance.
    "leave": "a.status = 'On Leave'",
    "overtime": "ifnull(a.overtime_hrs, 0) > 0",
}
ATT_DETAIL_COLS = [
    ("name", "Attendance", "Link", "Attendance"),
    ("employee", "Employee", "Link", "Employee"),
    ("employee_name", "Employee Name", "Data", None),
    ("company", "Company", "Data", None),
    ("department", "Department", "Data", None),
    ("shift", "Shift", "Data", None),
    ("attendance_date", "Date", "Date", None),
    ("status", "Status", "Data", None),
    ("in_time", "In Time", "Data", None),
    ("out_time", "Out Time", "Data", None),
    ("overtime_hrs", "Overtime Hrs", "Data", None),
]
HABITUAL_MIN = 5  # Habitual Late Comers (>=5) threshold
ABSENTEE_MIN = 7  # Habitual Absentees threshold (Metabase)
RED_FLAG_ABSENT_MIN = (
    7  # Red Flag Employees (Metabase): at least this many absent days ...
)
RED_FLAG_LATE_MIN = 5  # ... and this many late-entry days


# Present (Metabase): distinct employees with an IN checkin on the day, within their joining/relieving window.
# Metabase uses CURDATE(); here the From/To Date range is used (the tab defaults both to today).
# Company / Department filters apply to the Employee.
PRESENT_WHERE = (
    "c.log_type = 'IN' AND DATE(c.time) BETWEEN %(from_date)s AND %(to_date)s "
    "AND DATE(c.time) BETWEEN e.date_of_joining AND IFNULL(e.relieving_date, CURDATE())"
)


def _present_cond(raw):
    filters, from_date, to_date = _filters(raw)
    cond, val = _where(
        {k: filters.get(k) for k in ("company", "branch", "department")}, "e"
    )
    val.update(from_date=from_date, to_date=to_date)
    return cond, val


# Absent (Metabase): Active employees (joined, not yet relieved) with no IN checkin and no approved Leave Application
# on the day. Metabase uses CURDATE(); here the day is the To Date (the tab defaults it to today).
# Company / Department filters apply to the Employee.
ABSENT_WHERE = (
    "e.status = 'Active' AND e.date_of_joining <= %(to_date)s "
    "AND (e.relieving_date IS NULL OR e.relieving_date >= %(to_date)s) "
    "AND NOT EXISTS (SELECT 1 FROM `tabEmployee Checkin` c WHERE c.employee = e.name AND c.log_type = 'IN' "
    "AND DATE(c.time) = %(to_date)s) "
    "AND NOT EXISTS (SELECT 1 FROM `tabLeave Application` la WHERE la.employee = e.name AND la.docstatus = 1 "
    "AND la.status = 'Approved' AND %(to_date)s BETWEEN la.from_date AND la.to_date)"
)


# Late Coming (Metabase): each Active employee's first IN checkin of YESTERDAY that is later than the shift start +
# late-entry grace (shift must have late-entry marking enabled). Metabase uses CURDATE() - 1 day; here the day is
# the day before the To Date (today by default). Company / Department filters apply to the Employee.
LATE_WHERE = (
    "e.status = 'Active' AND IFNULL(c.skip_auto_attendance, 0) = 0 AND c.log_type = 'IN' "
    "AND DATE(c.time) = DATE_SUB(%(to_date)s, INTERVAL 1 DAY) AND IFNULL(s.enable_late_entry_marking, 0) = 1 "
    "AND TIME(c.time) > ADDTIME(s.start_time, SEC_TO_TIME(IFNULL(s.late_entry_grace_period, 0) * 60)) "
    "AND NOT EXISTS (SELECT 1 FROM `tabEmployee Checkin` c2 WHERE c2.employee = c.employee AND c2.log_type = 'IN' "
    "AND DATE(c2.time) = DATE_SUB(%(to_date)s, INTERVAL 1 DAY) AND c2.time < c.time)"
)
LATE_FROM = (
    "`tabEmployee Checkin` c INNER JOIN `tabEmployee` e ON e.name = c.employee "
    "INNER JOIN `tabShift Type` s ON s.name = c.shift"
)


# Overtime (Metabase): distinct employees in approved OT Allowance Entries with an allowed OT detail line.
# Metabase hardcodes the dates ('>= 2026-08-01' AND '= 2026-08-31' - the "=" looks like a typo for "<="), so the
# From/To Date range is used here instead. Company / Department filters apply to the OT Details line.
OT_FROM = "`tabOT Request` ot INNER JOIN `tabOvertime Request Details` d ON d.parent = ot.name"
OT_WHERE = (
    "ot.workflow_state = 'Approved' AND ot.date BETWEEN %(from_date)s AND %(to_date)s"
)


def _ot_cond(raw):
    filters, from_date, to_date = _filters(raw)
    cond, val = _where(
        {k: filters.get(k) for k in ("company", "branch", "department")}, "ot"
    )
    val.update(from_date=from_date, to_date=to_date)
    return cond, val


def _att_ctx(raw):
    filters, from_date, to_date = _filters(raw)
    cond, val = _where(
        {k: filters.get(k) for k in ("company", "branch", "department")}, "e"
    )
    val.update(
        from_date=from_date,
        to_date=to_date,
        m_from=to_date.replace(day=1),
        m_to=get_last_day(to_date),
    )
    return cond, val


# Present (fast form of PRESENT_WHERE): same result, but the checkin range is filtered first so MySQL does not
# join every Employee against 1.8M checkins.
PRESENT_FROM = (
    "(SELECT c.employee, DATE(c.time) d, MIN(c.time) first_in, MAX(c.shift) shift FROM `tabEmployee Checkin` c "
    "WHERE c.log_type = 'IN' AND c.time >= %(from_date)s AND c.time < DATE_ADD(%(to_date)s, INTERVAL 1 DAY) "
    "GROUP BY c.employee, DATE(c.time)) x JOIN `tabEmployee` e ON e.name = x.employee"
)
PRESENT_FAST_WHERE = (
    "x.d BETWEEN e.date_of_joining AND IFNULL(e.relieving_date, CURDATE())"
)


def _att_part(part, filters):
    cond, val = _att_ctx(filters)
    day = "a.docstatus = 1 AND a.attendance_date BETWEEN %(from_date)s AND %(to_date)s"
    month = "a.docstatus = 1 AND a.attendance_date BETWEEN %(m_from)s AND %(m_to)s"
    pc, pv = _present_cond(filters)
    one = lambda sql, v: frappe.db.sql(sql, v)[0][0] or 0

    if part == "present":
        return one(
            f"select count(distinct x.employee) from {PRESENT_FROM} where {PRESENT_FAST_WHERE} {pc}",
            pv,
        )
    if part == "absent":
        return one(
            f"select count(distinct e.name) from `tabEmployee` e where {ABSENT_WHERE} {pc}",
            pv,
        )
    if part == "late":
        return one(f"select count(*) from {LATE_FROM} where {LATE_WHERE} {pc}", pv)
    if part == "overtime":
        oc, ov = _ot_cond(filters)
        return one(
            f"SELECT COUNT(DISTINCT d.employee_id) FROM {OT_FROM} WHERE {OT_WHERE} {oc}",
            ov,
        )

    if part == "leave":
        return one(
            f"select count(*) from `tabAttendance` a inner join `tabEmployee` e on e.name = a.employee "
            f"where {day} and {ATT_STATUS['leave']} {cond}",
            val,
        )

    if part == "shifts":
        # Shift Wise Attendance (Metabase): distinct Active employees with a checkin per shift on the day. Metabase uses
        # CURDATE(); here the From/To Date range (the tab defaults it to today). Company / Department apply to the Employee.
        return [
            {"shift": s, "punched": n}
            for s, n in frappe.db.sql(
                f"select ifnull(nullif(c.shift, ''), '-') s, count(distinct c.employee) n from `tabEmployee Checkin` c "
                f"inner join `tabEmployee` e on e.name = c.employee where e.status = 'Active' "
                f"and c.time >= %(from_date)s and c.time < DATE_ADD(%(to_date)s, INTERVAL 1 DAY) {pc} "
                f"group by c.shift order by c.shift",
                pv,
            )
        ]
    if part == "late_comers":
        # Habitual Late Comers (Metabase): Active employees with >= 5 distinct late days (IN punch later than shift
        # start + grace) in the 30 days before today. Here "today" is the To Date; Company / Department apply to the Employee.
        return frappe.db.sql(
            f"select c.employee, e.employee_name, count(distinct date(c.time)) days from {LATE_FROM} "
            f"where e.status = 'Active' and ifnull(c.skip_auto_attendance, 0) = 0 and c.log_type = 'IN' "
            f"and c.time >= DATE_SUB(%(to_date)s, INTERVAL 30 DAY) and c.time < %(to_date)s "
            f"and TIME(c.time) > ADDTIME(s.start_time, SEC_TO_TIME(IFNULL(s.late_entry_grace_period, 0) * 60)) {pc} "
            f"group by c.employee, e.employee_name having count(distinct date(c.time)) >= {HABITUAL_MIN} "
            f"order by days desc, c.employee",
            pv,
            as_dict=True,
        )
    if part == "absentees":
        # Habitual Absentees (Metabase): Active employees with >= 7 distinct absent days (submitted Attendance) in the
        # 30 days before today. Here "today" is the To Date; Company / Department filters apply to the Employee.
        return frappe.db.sql(
            f"select e.name employee, e.employee_name, count(distinct a.attendance_date) days from `tabAttendance` a "
            f"inner join `tabEmployee` e on e.name = a.employee where e.status = 'Active' and a.docstatus = 1 "
            f"and a.status = 'Absent' and a.attendance_date >= DATE_SUB(%(to_date)s, INTERVAL 30 DAY) "
            f"and a.attendance_date < %(to_date)s {pc} group by e.name, e.employee_name "
            f"having count(distinct a.attendance_date) >= {ABSENTEE_MIN} order by days desc, e.name",
            pv,
            as_dict=True,
        )
    if part == "unauthorized":
        return frappe.db.sql(
            f"select a.employee, a.attendance_date from `tabAttendance` a inner join `tabEmployee` e on e.name = a.employee "
            f"where {day} and a.status = 'Absent' and ifnull(a.leave_application, '') = '' {cond} "
            f"order by a.attendance_date desc, a.employee limit 2000",
            val,
            as_dict=True,
        )

    if part == "red_flag":
        # Red Flag Employees (Metabase): Active employees with >= 7 absent days AND >= 5 late-entry days (submitted
        # Attendance) in the 30 days before today. Here "today" is the To Date; Company / Department apply to the Employee.
        rows = frappe.db.sql(
            f"select e.name employee, e.employee_name, sum(a.status = 'Absent') absent_days, sum(a.late_entry = 1) late_days "
            f"from `tabAttendance` a inner join `tabEmployee` e on e.name = a.employee where e.status = 'Active' "
            f"and a.docstatus = 1 and a.attendance_date >= DATE_SUB(%(to_date)s, INTERVAL 30 DAY) "
            f"and a.attendance_date < %(to_date)s {pc} group by e.name, e.employee_name "
            f"having absent_days >= {RED_FLAG_ABSENT_MIN} and late_days >= {RED_FLAG_LATE_MIN} "
            f"order by absent_days desc, late_days desc",
            pv,
            as_dict=True,
        )
        for r in rows:
            r["absent_days"], r["late_days"] = (
                int(r["absent_days"]),
                int(r["late_days"]),
            )
        return rows
    frappe.throw("Unknown part")


ATT_PARTS = [
    "present",
    "absent",
    "late",
    "leave",
    "overtime",
    "late_comers",
    "shifts",
    "absentees",
    "unauthorized",
    "red_flag",
]


@frappe.whitelist()
def get_attendance(filters=None, part=None):
    """One part of the Attendance & Discipline tab (the page loads the parts in parallel because the Employee
    Checkin queries are heavy). Results are cached for 5 minutes per part and filters.
    """
    if part:
        raw = (
            filters
            if isinstance(filters, str)
            else json.dumps(filters or {}, sort_keys=True, default=str)
        )
        key = f"hrd_att::{part}::{raw}"
        hit = frappe.cache.get_value(key)
        if hit is not None:
            return hit
        res = _att_part(part, filters)
        frappe.cache.set_value(key, res, expires_in_sec=300)
        return res
    return {p: _att_part(p, filters) for p in ATT_PARTS}


@frappe.whitelist()
def get_attendance_details(kind, value=None, filters=None):
    cond, val = _att_ctx(filters)
    day = "a.docstatus = 1 AND a.attendance_date BETWEEN %(from_date)s AND %(to_date)s"
    if kind == "overtime":
        oc, ov = _ot_cond(filters)
        rows = frappe.db.sql(
            f"""
            SELECT
                d.employee_id AS employee,
                d.employee_name,
                ot.company,
                ot.branch,
                ot.department,
                ot.designation,
                COUNT(DISTINCT ot.date) AS ot_days,
                COALESCE(SUM(ot.ot_hours), 0) AS total_ot_hours
            FROM {OT_FROM}
            WHERE {OT_WHERE} {oc}
            GROUP BY
                d.employee_id, d.employee_name,
                ot.company, ot.branch, ot.department, ot.designation
            ORDER BY total_ot_hours DESC
            LIMIT 20000
            """,
            ov,
            as_dict=True,
        )
        cols = [
            ("employee", "Employee", "Link", "Employee"),
            ("employee_name", "Employee Name", "Data", None),
            ("company", "Company", "Data", None),
            ("branch", "Branch", "Data", None),
            ("department", "Department", "Data", None),
            ("designation", "Designation", "Data", None),
            ("ot_days", "OT Days", "Int", None),
            ("total_ot_hours", "Total OT Hours", "Float", None),
        ]
        return {"rows": rows, "columns": _cols(cols)}

    if kind == "late":
        pc, pv = _present_cond(filters)
        rows = frappe.db.sql(
            f"select e.name employee, e.employee_name, e.company, e.department, c.shift, date(c.time) attendance_date, "
            f"c.time first_in, s.start_time shift_start, s.late_entry_grace_period grace_minutes "
            f"from {LATE_FROM} where {LATE_WHERE} {pc} order by c.time desc limit 20000",
            pv,
            as_dict=True,
        )
        for r in rows:
            r["shift_start"] = str(r["shift_start"] or "")
        cols = [
            ("employee", "Employee", "Link", "Employee"),
            ("employee_name", "Employee Name", "Data", None),
            ("company", "Company", "Data", None),
            ("department", "Department", "Data", None),
            ("shift", "Shift", "Data", None),
            ("attendance_date", "Date", "Date", None),
            ("first_in", "First IN", "Data", None),
            ("shift_start", "Shift Start", "Data", None),
            ("grace_minutes", "Grace (min)", "Data", None),
        ]
        return {"rows": rows, "columns": _cols(cols)}
    if kind == "absent":
        pc, pv = _present_cond(filters)
        rows = frappe.db.sql(
            f"select e.name, e.employee_name, e.company, e.branch, e.department, e.designation, e.date_of_joining, "
            f"e.relieving_date, e.status from `tabEmployee` e where {ABSENT_WHERE} {pc} order by e.name limit 20000",
            pv,
            as_dict=True,
        )
        return {"rows": rows, "columns": _cols(EMP_COLS)}
    if kind == "present":
        pc, pv = _present_cond(filters)
        rows = frappe.db.sql(
            f"select e.name employee, e.employee_name, e.company, e.department, e.designation, x.shift, "
            f"x.d attendance_date, x.first_in from {PRESENT_FROM} where {PRESENT_FAST_WHERE} {pc} "
            f"order by x.d desc, x.first_in limit 20000",
            pv,
            as_dict=True,
        )
        cols = [
            ("employee", "Employee", "Link", "Employee"),
            ("employee_name", "Employee Name", "Data", None),
            ("company", "Company", "Data", None),
            ("department", "Department", "Data", None),
            ("designation", "Designation", "Data", None),
            ("shift", "Shift", "Data", None),
            ("attendance_date", "Date", "Date", None),
            ("first_in", "First IN", "Data", None),
        ]
        return {"rows": rows, "columns": _cols(cols)}
    if kind not in ATT_STATUS:
        frappe.throw("Unknown figure")
    rows = frappe.db.sql(
        f"select a.name, a.employee, a.employee_name, a.company, a.department, a.shift, a.attendance_date, a.status, "
        f"a.in_time, a.out_time, a.overtime_hrs from `tabAttendance` a inner join `tabEmployee` e on e.name = a.employee "
        f"where {day} and {ATT_STATUS[kind]} {cond} "
        f"order by a.attendance_date desc, a.employee limit 20000",
        val,
        as_dict=True,
    )

    return {"rows": rows, "columns": _cols(ATT_DETAIL_COLS)}


# ---------------------------------------------------------------------------
# Tab 6: Leave Management
# No Metabase SQL supplied yet, so these are assumed definitions (to be replaced per card). Filters: Company and
# Department. No hardcoded dates: windows are the current month / current year.
#   Leave Encashment Liability - submitted Leave Encashments, amount not yet paid
#   Leave Trend                - leave days of approved, submitted Leave Applications starting this month
#   Leave Utilization          - submitted applications per leave type, starting this month
#   Employee Leave Balance     - allocations starting this month, approved leave used this month, balance
#   Department Leave Calendar  - approved submitted applications starting this month
#   Long Leave Cases           - approved submitted applications of >= 5 days starting this month
# ---------------------------------------------------------------------------
LV_UTIL_TYPES = ("Casual Leave", "Sick Leave", "Leave Without Pay", "Marriage leave")
LV_BALANCE_TYPES = ("Casual Leave", "Sick Leave", "Earned Leave")
LV_LONG_MIN_DAYS = 5
LV_MONTH = "la.from_date <= LAST_DAY(CURDATE()) AND la.to_date >= DATE_SUB(CURDATE(), INTERVAL DAYOFMONTH(CURDATE()) - 1 DAY)"
LV_YEAR = "YEAR(la.from_date) = YEAR(CURDATE())"
LV_APPROVED = "la.docstatus = 1 AND la.status = 'Approved'"
LV_APP_COLS = [
    ("name", "Leave Application", "Link", "Leave Application"),
    ("employee", "Employee", "Link", "Employee"),
    ("employee_name", "Employee Name", "Data", None),
    ("department", "Department", "Data", None),
    ("leave_type", "Leave Type", "Data", None),
    ("from_date", "From Date", "Date", None),
    ("to_date", "To Date", "Date", None),
    ("total_leave_days", "Leave Days", "Data", None),
    ("status", "Status", "Data", None),
]


# def _cd(raw):
#     f = _filters(raw)[0]
#     return {k: f.get(k) for k in ("company", "department")}
def _cd(raw):
    f, from_date, to_date = _filters(raw)
    return {
        "company": f.get("company"),
        "department": f.get("department"),
        "from_date": from_date,
        "to_date": to_date,
    }


def _lv_dates(raw):
    f, from_date, to_date = _filters(raw)
    from_date = from_date or f.get("from_date") or get_first_day(today())
    to_date = to_date or f.get("to_date") or get_last_day(today())
    return {"from_date": str(from_date), "to_date": str(to_date)}


# Leave Balance (Metabase): SUM(leaves) of submitted Leave Ledger Entries starting in the current month.
# Company filters the ledger entry; Department filters through the Employee (the ledger has no department).
# LV_LEDGER_WHERE = "l.docstatus = 1 AND YEAR(l.from_date) = YEAR(CURDATE()) AND MONTH(l.from_date) = MONTH(CURDATE()) AND l.leave_type != 'Leave Without Pay'"
LV_LEDGER_WHERE = (
    "l.docstatus = 1 AND l.from_date BETWEEN %(from_date)s AND %(to_date)s "
    "AND l.leave_type != 'Leave Without Pay'"
)
LV_LEDGER_FROM = (
    "`tabLeave Ledger Entry` l LEFT JOIN `tabEmployee` e ON e.name = l.employee"
)


def _lv_ledger_cond(raw):
    cond, val = _where(
        {"company": _cd(raw).get("company")}, "l", branch=None, department=None
    )
    if _cd(raw).get("department"):
        cond += " AND e.department = %(department)s"
        val["department"] = _cd(raw)["department"]
    val.update(_lv_dates(raw))
    return cond, val


# Leave Encashment Liability (Metabase): sum of (encashment_amount - paid_amount) over submitted, non-cancelled Leave
# Encashments that still have an unpaid amount. Company / Department filters apply to the encashment.
LV_ENCASH_WHERE = (
    "le.docstatus = 1 AND le.status != 'Cancelled' "
    "AND le.encashment_date BETWEEN %(from_date)s AND %(to_date)s "
    "AND (COALESCE(le.encashment_amount, 0) - COALESCE(le.paid_amount, 0)) > 0"
)


# Leave Trend (Metabase): SUM(total_leave_days) of approved, submitted Leave Applications starting in the current month.
# LV_TREND_WHERE = (
#     "la.docstatus = 1 AND la.status = 'Approved' AND YEAR(la.from_date) = YEAR(CURDATE()) "
#     "AND MONTH(la.from_date) = MONTH(CURDATE())"
# )
LV_TREND_WHERE = (
    "la.docstatus = 1 AND la.status = 'Approved' "
    "AND la.from_date BETWEEN %(from_date)s AND %(to_date)s"
)


# Leave Utilization (Metabase): number of submitted Leave Applications (any status) per leave type, starting in the
# current month. Company / Department filters apply to the application.
# LV_UTIL_WHERE = "la.docstatus = 1 AND YEAR(la.from_date) = YEAR(CURDATE()) AND MONTH(la.from_date) = MONTH(CURDATE())"
LV_UTIL_WHERE = (
    "la.docstatus = 1 AND la.from_date BETWEEN %(from_date)s AND %(to_date)s"
)


# def _lv_cond(raw):
#     filters, _f, _t = _filters(raw)
#     return _where(
#         {k: filters.get(k) for k in ("company", "department")}, "la", branch=None
#     )
def _lv_cond(raw):
    filters, from_date, to_date = _filters(raw)
    cond, val = _where(
        {k: filters.get(k) for k in ("company", "department")}, "la", branch=None
    )
    val.update({"from_date": from_date, "to_date": to_date})
    return cond, val


def _lv_part(part, filters):
    cond, val = _lv_cond(filters)
    if part == "leave_balance":
        lc, lv = _lv_ledger_cond(filters)
        return float(
            frappe.db.sql(
                f"select sum(l.leaves) from {LV_LEDGER_FROM} where {LV_LEDGER_WHERE} {lc}",
                lv,
            )[0][0]
            or 0
        )
    if part == "encashment":
        cd = _cd(filters)
        ec, ev = _where(
            {k: cd.get(k) for k in ("company", "department")}, "le", branch=None
        )
        ev.update(_lv_dates(filters))
        return float(
            frappe.db.sql(
                f"select sum(COALESCE(le.encashment_amount, 0) - COALESCE(le.paid_amount, 0)) from `tabLeave Encashment` le "
                f"where {LV_ENCASH_WHERE} {ec}",
                ev,
            )[0][0]
            or 0
        )
    if part == "trend":
        return float(
            frappe.db.sql(
                f"select sum(la.total_leave_days) from `tabLeave Application` la where {LV_TREND_WHERE} {cond}",
                val,
            )[0][0]
            or 0
        )
    if part == "utilization":
        got = dict(
            frappe.db.sql(
                f"select la.leave_type, count(*) from `tabLeave Ledger Entry` la "
                f"where {LV_UTIL_WHERE} {cond} group by la.leave_type",
                val,
            )
        )
        return [
            {"leave_type": t, "days": float(got.get(t, 0) or 0)} for t in LV_UTIL_TYPES
        ]
    if part == "lv_balance":
        # Employee Leave Balance (Metabase): per employee, leaves allocated by submitted Leave Allocations starting in the
        # current month, the approved leave days used for the same leave types (applications starting this month) and the
        # difference. Metabase hardcodes month 8 / year 2026; the current month and year are used instead.
        # Company / Department filters apply to the Employee.
        cd = _cd(filters)
        ec, ev = _where(
            {k: cd.get(k) for k in ("company", "department")}, "e", branch=None
        )
        ev.update(_lv_dates(filters))
        return frappe.db.sql(
            f"select e.name employee, e.employee_name, sum(la.total_leaves_allocated) allocated_leave, "
            f"sum(coalesce((select sum(lev.total_leave_days) from `tabLeave Application` lev where lev.employee = e.name "
            f"and lev.leave_type = la.leave_type and lev.docstatus = 1 and lev.status = 'Approved' "
            f"and month(lev.from_date) = month(curdate()) and year(lev.from_date) = year(curdate())), 0)) used_leave, "
            f"sum(la.total_leaves_allocated) - sum(coalesce((select sum(lev.total_leave_days) from `tabLeave Application` lev "
            f"where lev.employee = e.name and lev.leave_type = la.leave_type and lev.docstatus = 1 and lev.status = 'Approved' "
            f"and month(lev.from_date) = month(curdate()) and year(lev.from_date) = year(curdate())), 0)) balance "
            f"from `tabEmployee` e join `tabLeave Allocation` la on la.employee = e.name "
            f"where la.docstatus = 1 and month(la.from_date) = month(curdate()) and year(la.from_date) = year(curdate()) {ec} "
            f"group by e.name, e.employee_name order by e.employee_name",
            ev,
            as_dict=True,
        )
    if part == "lv_calendar":
        # Department Leave Calendar (Metabase): submitted, Approved Leave Applications starting in the current month,
        # ordered by From Date, department, employee name. Company / Department filters apply to the application.
        return frappe.db.sql(
            f"select la.department, la.leave_type, la.from_date, la.to_date, la.total_leave_days, la.status "
            f"from `tabLeave Application` la where {LV_TREND_WHERE} {cond} "
            f"order by la.from_date, la.department, la.employee_name",
            val,
            as_dict=True,
        )
    if part == "lv_long":
        # Long Leave Cases (Metabase): submitted, Approved applications of >= 5 days starting in the current month,
        # longest first. Company / Department filters apply to the application.
        return frappe.db.sql(
            f"select la.employee, la.employee_name, la.department, la.leave_type, la.from_date, la.to_date, "
            f"la.total_leave_days, la.description, la.status from `tabLeave Application` la "
            f"where {LV_TREND_WHERE} and la.total_leave_days >= {LV_LONG_MIN_DAYS} {cond} "
            f"order by la.total_leave_days desc",
            val,
            as_dict=True,
        )
    frappe.throw("Unknown part")


@frappe.whitelist()
def get_leave(filters=None, part=None):
    """One part of the Leave Management tab (loaded in parallel by the page); cached for 5 minutes."""
    raw = (
        filters
        if isinstance(filters, str)
        else json.dumps(filters or {}, sort_keys=True, default=str)
    )
    key = f"hrd_leave::{part}::{raw}"
    hit = frappe.cache.get_value(key)
    if hit is not None:
        return hit
    res = _lv_part(part, filters)
    frappe.cache.set_value(key, res, expires_in_sec=300)
    return res


@frappe.whitelist()
def get_leave_details(kind, value=None, filters=None):
    cond, val = _lv_cond(filters)
    if kind == "leave_balance":
        lc, lv = _lv_ledger_cond(filters)
        rows = frappe.db.sql(
            f"select l.name, l.employee, l.employee_name, e.department, l.leave_type, l.transaction_type, l.leaves, "
            f"l.from_date, l.to_date from {LV_LEDGER_FROM} where {LV_LEDGER_WHERE} {lc} "
            f"order by l.from_date desc limit 20000",
            lv,
            as_dict=True,
        )
        cols = [
            ("name", "Ledger Entry", "Link", "Leave Ledger Entry"),
            ("employee", "Employee", "Link", "Employee"),
            ("employee_name", "Employee Name", "Data", None),
            ("department", "Department", "Data", None),
            ("leave_type", "Leave Type", "Data", None),
            ("transaction_type", "Transaction", "Data", None),
            ("leaves", "Leaves", "Data", None),
            ("from_date", "From Date", "Date", None),
            ("to_date", "To Date", "Date", None),
        ]
        return {"rows": rows, "columns": _cols(cols)}
    if kind == "trend":
        rows = frappe.db.sql(
            f"select la.name, la.employee, la.employee_name, la.department, la.leave_type, la.from_date, la.to_date, "
            f"la.total_leave_days, la.status from `tabLeave Application` la where {LV_TREND_WHERE} {cond} "
            f"order by la.from_date desc limit 20000",
            val,
            as_dict=True,
        )
        return {"rows": rows, "columns": _cols(LV_APP_COLS)}
    if kind == "encashment":
        cd = _cd(filters)
        ec, ev = _where(
            {k: cd.get(k) for k in ("company", "department")}, "le", branch=None
        )
        ev.update(_lv_dates(filters))
        rows = frappe.db.sql(
            f"select le.name, le.employee, le.employee_name, le.department, le.leave_type, le.encashment_days, "
            f"le.encashment_amount, le.paid_amount, le.encashment_amount - ifnull(le.paid_amount, 0) liability "
            f"from `tabLeave Encashment` le where {LV_ENCASH_WHERE} {ec} order by le.encashment_date desc limit 20000",
            ev,
            as_dict=True,
        )
        cols = [
            ("name", "Leave Encashment", "Link", "Leave Encashment"),
            ("employee", "Employee", "Link", "Employee"),
            ("employee_name", "Employee Name", "Data", None),
            ("department", "Department", "Data", None),
            ("leave_type", "Leave Type", "Data", None),
            ("encashment_days", "Days", "Data", None),
            ("encashment_amount", "Amount", "Data", None),
            ("paid_amount", "Paid", "Data", None),
            ("liability", "Liability", "Data", None),
        ]
        return {"rows": rows, "columns": _cols(cols)}
    if kind == "utilization":
        rows = frappe.db.sql(
            f"select la.name, la.employee, la.employee_name, la.department, la.leave_type, la.from_date, la.to_date, "
            f"la.total_leave_days, la.status from `tabLeave Application` la where {LV_UTIL_WHERE} "
            f"and la.leave_type = %(lt)s {cond} order by la.from_date desc limit 20000",
            dict(val, lt=value),
            as_dict=True,
        )
        return {"rows": rows, "columns": _cols(LV_APP_COLS)}
    frappe.throw("Unknown figure")


# ---------------------------------------------------------------------------
# Tab 7: Payroll Cost
# No Metabase SQL supplied for some cards yet, so those are assumed definitions (to be replaced per card). Filters:
# Company, Branch, Department. No hardcoded dates: submitted Salary Slips of the current month / year.
#   Monthly Salary Cost        - sum of gross pay (by posting date)
#   OT Cost                    - "Variable Pay" component amounts (by posting date)
#   Incentive Cost             - "Product Incentive" component amounts (by posting date)
#   Statutory Cost             - Provident Fund, ESIC, Labor Welfare Fund (by posting date, employee filters)
#   Compliance Cost            - Provident Fund, ESIC, Professional Tax, Labor Welfare Fund (by posting date, employee filters)
#   Branch / Department Wise Salary Cost - gross pay by slip branch / department (by posting date)
#   Salary Trend               - net pay per posting month of the current year (employee filters)
#   Cost Per Employee          - per posting month: employees, total net pay, net pay per employee (employee filters)
#   Cost Per Department        - per employee department: employees, total net pay, net pay per employee (employee filters)
# ---------------------------------------------------------------------------
# PAY_MONTH = "s.docstatus = 1 AND YEAR(s.start_date) = YEAR(CURDATE()) AND MONTH(s.start_date) = MONTH(CURDATE())"
PAY_MONTH = "s.docstatus = 1 AND s.start_date BETWEEN %(from_date)s AND %(to_date)s"
# Monthly Salary Cost (Metabase): SUM(gross_pay) of submitted Salary Slips by POSTING DATE. Metabase hardcodes July 2026;
# the current month and year are used instead. Company / Branch / Department filters apply to the slip.
# PAY_MONTHLY_WHERE = "s.docstatus = 1 AND YEAR(s.posting_date) = YEAR(CURDATE()) AND MONTH(s.posting_date) = MONTH(CURDATE())"
PAY_MONTHLY_WHERE = (
    "s.docstatus = 1 AND s.posting_date BETWEEN %(from_date)s AND %(to_date)s"
)
PAY_COMPONENTS = {
    # OT Cost (Metabase): 'Variable Pay' component, slips by POSTING DATE (Metabase hardcodes July 2026; current month used)
    "ot": "sd.salary_component = 'Variable Pay'",
    # Incentive Cost (Metabase): 'Product Incentive' component, slips by POSTING DATE (hardcoded July 2026 -> current month)
    "incentive": "sd.salary_component = 'Product Incentive' and sd.docstatus != 1",
    # Statutory Cost (Metabase): PF, ESIC and Labor Welfare Fund (no Professional Tax), slips by POSTING DATE (hardcoded
    # July 2026 -> current month). Company / Branch / Department filters apply to the EMPLOYEE record, as in Metabase.
    "statutory": "sd.salary_component IN ('Provident Fund', 'Employees State Insurance Corporation', 'Labor Welfare Fund')",
    # Compliance Cost (Metabase): PF, ESIC, Professional Tax and Labor Welfare Fund (Statutory Cost plus Professional Tax),
    # slips by POSTING DATE (hardcoded July 2026 -> current month), employee filters.
    "compliance": "sd.salary_component IN ('Provident Fund', 'Employees State Insurance Corporation', 'Professional Tax', 'Labor Welfare Fund')",
}
PAY_COMPONENT_PERIOD = {  # components not listed use the slip start date (PAY_MONTH)
    "ot": PAY_MONTHLY_WHERE,
    "incentive": PAY_MONTHLY_WHERE,
    "statutory": PAY_MONTHLY_WHERE,
    "compliance": PAY_MONTHLY_WHERE,
}
PAY_SLIP_COLS = [
    ("name", "Salary Slip", "Link", "Salary Slip"),
    ("employee", "Employee", "Link", "Employee"),
    ("employee_name", "Employee Name", "Data", None),
    ("company", "Company", "Data", None),
    ("branch", "Branch", "Data", None),
    ("department", "Department", "Data", None),
    ("start_date", "Start Date", "Date", None),
    ("gross_pay", "Gross Pay", "Data", None),
    ("net_pay", "Net Pay", "Data", None),
]
PAY_EMP_FILTER = (
    "statutory",
    "compliance",
)  # components whose filters apply to the Employee instead of the Salary Slip


def _pay_emp_cond(raw):
    f, from_date, to_date = _filters(raw)
    cond, val = _where({k: f.get(k) for k in ("company", "branch", "department")}, "e")
    val.update({"from_date": from_date, "to_date": to_date})
    return cond, val


def _pay_comp_cond(kind, raw):
    """(extra join, filter condition, values) for a salary component figure."""
    if kind in PAY_EMP_FILTER:
        cond, val = _pay_emp_cond(raw)
        return "LEFT JOIN `tabEmployee` e ON e.name = s.employee", cond, val
    cond, val = _pay_cond(raw)
    return "", cond, val


def _pay_cond(raw):
    f, from_date, to_date = _filters(raw)
    cond, val = _where({k: f.get(k) for k in ("company", "branch", "department")}, "s")
    val.update({"from_date": from_date, "to_date": to_date})
    return cond, val


def _pay_part(part, filters):
    cond, val = _pay_cond(filters)
    num = lambda v: float(v or 0)
    if part == "monthly_salary":
        return num(
            frappe.db.sql(
                f"select COALESCE(SUM(s.gross_pay), 0) from `tabSalary Slip` s where {PAY_MONTHLY_WHERE} {cond}",
                val,
            )[0][0]
        )
    if part == "ot":
        return num(
            frappe.db.sql(
                f"select COALESCE(SUM(COALESCE(s.extra_working_hours, 0) * COALESCE(s.custom_gross_salary, 0)), 0) as amount "
                f"from `tabSalary Slip` s where {PAY_MONTHLY_WHERE} {cond}",
                val,
            )[0][0]
        )
    if part == "incentive":
        ec, ev = _pay_emp_cond(filters)
        return num(
            frappe.db.sql(
                f"select COALESCE(SUM(a.amount), 0) "
                f"from `tabAdditional Salary` a "
                f"left join `tabEmployee` e on e.name = a.employee "
                f"where a.docstatus != 1 "
                f"and a.payroll_date BETWEEN %(from_date)s AND %(to_date)s "
                f"and a.salary_component = 'Product Incentive' {ec}",
                ev,
            )[0][0]
        )
    if part in PAY_COMPONENTS:
        join, ccond, cval = _pay_comp_cond(part, filters)
        return num(
            frappe.db.sql(
                f"select COALESCE(SUM(sd.amount), 0) from `tabSalary Slip` s join `tabSalary Detail` sd on sd.parent = s.name "
                f"{join} where {PAY_COMPONENT_PERIOD.get(part, PAY_MONTH)} and {PAY_COMPONENTS[part]} {ccond}",
                cval,
            )[0][0]
        )

    if part in ("branch", "department"):
        # Branch / Department Wise Salary Cost (Metabase): gross pay of submitted slips by POSTING DATE, grouped by the
        # slip's branch / department, highest first (hardcoded July 2026 -> current month).
        period = PAY_MONTHLY_WHERE
        return [
            {"label": k, "value": num(v)}
            for k, v in frappe.db.sql(
                f"select ifnull(nullif(s.{part}, ''), 'Not Assigned') k, COALESCE(SUM(s.gross_pay), 0) v from `tabSalary Slip` s "
                f"where {period} {cond} group by 1 order by v desc, k",
                val,
            )
        ]
    if part == "trend":
        # Salary Trend (Metabase): total NET pay of submitted slips per posting month of the year (hardcoded 2026 ->
        # current year). Company / Branch / Department filters apply to the EMPLOYEE record, as in Metabase.
        ec, ev = _pay_emp_cond(filters)
        return [
            {"label": f"{y}-{m:02d}", "key": f"{y}-{m:02d}", "value": num(v)}
            for y, m, v in frappe.db.sql(
                f"select year(ss.posting_date), month(ss.posting_date), COALESCE(SUM(ss.net_pay), 0) from `tabSalary Slip` ss "
                f"left join `tabEmployee` e on e.name = ss.employee where ss.docstatus = 1 "
                f"and ss.posting_date BETWEEN %(from_date)s AND %(to_date)s {ec} group by 1, 2 order by 1, 2",
                ev,
            )
        ]
    if part == "cost_per_employee":
        # Cost Per Employee (Metabase): per posting month - distinct employees, total NET pay and net pay per employee
        # (submitted slips, all months; no date filter). Company / Branch / Department apply to the EMPLOYEE record.
        ec, ev = _pay_emp_cond(filters)
        return [
            {
                "month": f"{y}-{m:02d}",
                "employees": n,
                "total_salary": num(t),
                "cost_per_employee": round(num(t) / n, 2) if n else 0,
            }
            for y, m, n, t in frappe.db.sql(
                f"select year(ss.posting_date), month(ss.posting_date), count(distinct ss.employee), COALESCE(SUM(ss.net_pay), 0) "
                f"from `tabSalary Slip` ss left join `tabEmployee` e on e.name = ss.employee where ss.docstatus = 1 "
                f"and ss.posting_date BETWEEN %(from_date)s AND %(to_date)s {ec} "
                f"group by 1, 2 order by 1, 2",
                ev,
            )
        ]
    if part == "cost_per_department":
        # Cost Per Department (Metabase): per EMPLOYEE department - distinct employees, total NET pay and net pay per
        # employee (submitted slips, all months; no date filter). Company / Branch / Department apply to the Employee.
        ec, ev = _pay_emp_cond(filters)
        return [
            {
                "department": d or "",
                "employees": n,
                "total_salary": num(t),
                "cost_per_employee": round(num(t) / n, 2) if n else 0,
            }
            for d, n, t in frappe.db.sql(
                f"select e.department, count(distinct ss.employee), COALESCE(SUM(ss.net_pay), 0) from `tabSalary Slip` ss "
                f"left join `tabEmployee` e on e.name = ss.employee where ss.docstatus = 1 "
                f"and ss.posting_date BETWEEN %(from_date)s AND %(to_date)s {ec} "
                f"group by e.department order by 3 desc",
                ev,
            )
        ]
    frappe.throw("Unknown part")


@frappe.whitelist()
def get_payroll(filters=None, part=None):
    """One part of the Payroll Cost tab (loaded in parallel by the page); cached for 5 minutes."""
    raw = (
        filters
        if isinstance(filters, str)
        else json.dumps(filters or {}, sort_keys=True, default=str)
    )
    key = f"hrd_pay::{part}::{raw}"
    hit = frappe.cache.get_value(key)
    if hit is not None:
        return hit
    res = _pay_part(part, filters)
    frappe.cache.set_value(key, res, expires_in_sec=300)
    return res


@frappe.whitelist()
def get_payroll_details(kind, value=None, filters=None):
    cond, val = _pay_cond(filters)
    if kind == "ot":
        rows = frappe.db.sql(
            f"select s.name, s.employee, s.employee_name, s.company, s.branch, s.department, s.start_date, "
            f"'Overtime' as salary_component, "
            f"(COALESCE(s.extra_working_hours, 0) * COALESCE(s.custom_gross_salary, 0)) as amount "
            f"from `tabSalary Slip` s where {PAY_MONTHLY_WHERE} {cond} "
            f"and COALESCE(s.extra_working_hours, 0) > 0 "
            f"order by s.start_date desc, s.employee limit 20000",
            val,
            as_dict=True,
        )
        cols = PAY_SLIP_COLS[:7] + [
            ("salary_component", "Component", "Data", None),
            ("amount", "Amount", "Data", None),
        ]
        return {"rows": rows, "columns": _cols(cols)}

    if kind == "incentive":
        ec, ev = _where(
            {
                k: _filters(filters)[0].get(k)
                for k in ("company", "branch", "department")
            },
            "e",
        )
        rows = frappe.db.sql(
            f"select a.name, a.employee, a.employee_name, e.company, e.branch, e.department, "
            f"a.payroll_date as start_date, a.salary_component, a.amount "
            f"from `tabAdditional Salary` a "
            f"left join `tabEmployee` e on e.name = a.employee "
            f"where a.docstatus != 1 "
            f"and a.payroll_date BETWEEN %(from_date)s AND %(to_date)s "
            f"and a.salary_component = 'Product Incentive' {ec} "
            f"order by a.payroll_date desc, a.employee limit 20000",
            ev,
            as_dict=True,
        )
        cols = [
            ("name", "Additional Salary", "Link", "Additional Salary"),
            ("employee", "Employee", "Link", "Employee"),
            ("employee_name", "Employee Name", "Data", None),
            ("company", "Company", "Data", None),
            ("branch", "Branch", "Data", None),
            ("department", "Department", "Data", None),
            ("start_date", "Payroll Date", "Date", None),
            ("salary_component", "Component", "Data", None),
            ("amount", "Amount", "Data", None),
        ]
        return {"rows": rows, "columns": _cols(cols)}

    if kind in PAY_COMPONENTS:
        join, ccond, cval = _pay_comp_cond(kind, filters)
        rows = frappe.db.sql(
            f"select s.name, s.employee, s.employee_name, s.company, s.branch, s.department, s.start_date, "
            f"sd.salary_component, sd.amount from `tabSalary Slip` s join `tabSalary Detail` sd on sd.parent = s.name "
            f"{join} where {PAY_COMPONENT_PERIOD.get(kind, PAY_MONTH)} and {PAY_COMPONENTS[kind]} {ccond} "
            f"order by s.start_date desc, s.employee limit 20000",
            cval,
            as_dict=True,
        )
        cols = PAY_SLIP_COLS[:7] + [
            ("salary_component", "Component", "Data", None),
            ("amount", "Amount", "Data", None),
        ]
        return {"rows": rows, "columns": _cols(cols)}
    period = PAY_MONTH
    if kind in ("branch", "department", "cost_per_department"):
        fld = "branch" if kind == "branch" else "department"
        if kind in ("branch", "department"):
            period = PAY_MONTHLY_WHERE
        if value == "Not Assigned":
            cond += f" and ifnull(s.{fld}, '') = ''"
        else:
            cond += f" and s.{fld} = %(v)s"
            val["v"] = value
    elif kind == "trend":
        y, m = (int(x) for x in value.split("-"))
        ec, val = _where(
            {
                k: _filters(filters)[0].get(k)
                for k in ("company", "branch", "department")
            },
            "e",
        )
        val.update(y=y, m=m)
        rows = frappe.db.sql(
            f"select s.name, s.employee, s.employee_name, s.company, s.branch, s.department, s.start_date, s.gross_pay, "
            f"s.net_pay from `tabSalary Slip` s left join `tabEmployee` e on e.name = s.employee "
            f"where s.docstatus = 1 and year(s.posting_date) = %(y)s and month(s.posting_date) = %(m)s {ec} "
            f"order by s.posting_date desc, s.employee limit 20000",
            val,
            as_dict=True,
        )
        return {"rows": rows, "columns": _cols(PAY_SLIP_COLS)}
    elif kind == "monthly_salary":
        period = PAY_MONTHLY_WHERE
    else:
        frappe.throw("Unknown figure")
    rows = frappe.db.sql(
        f"select s.name, s.employee, s.employee_name, s.company, s.branch, s.department, s.start_date, s.gross_pay, "
        f"s.net_pay from `tabSalary Slip` s where {period} {cond} order by s.posting_date desc, s.employee limit 20000",
        val,
        as_dict=True,
    )
    return {"rows": rows, "columns": _cols(PAY_SLIP_COLS)}


# ---------------------------------------------------------------------------------------------------------------------
# HR Compliance tab: statutory deductions (PF, ESIC, Professional Tax, LWF) from submitted Salary Slips of a month.
# The month filter ("YYYY-MM", default current month) is applied on the slip's end_date.
# ---------------------------------------------------------------------------------------------------------------------
CMP_COMPONENTS = {
    "pf": "Provident Fund",
    "esic": "Employees State Insurance Corporation",
    "pt": "Professional Tax",
    "lwf": "Labor Welfare Fund",
}


def _cmp_cond(raw):
    f = _filters(raw)[0]
    cond, val = _where({k: f.get(k) for k in ("company", "branch", "department")}, "s")
    y, m = (int(x) for x in (f.get("month") or nowdate()[:7]).split("-"))
    cond = f" AND YEAR(s.end_date) = %(cmp_y)s AND MONTH(s.end_date) = %(cmp_m)s" + cond
    val.update(cmp_y=y, cmp_m=m)
    return "s.docstatus = 1" + cond, val


def _cmp_part(part, filters):
    cond, val = _cmp_cond(filters)
    if part in CMP_COMPONENTS:
        return float(
            frappe.db.sql(
                f"select COALESCE(SUM(sd.amount), 0) from `tabSalary Slip` s join `tabSalary Detail` sd on sd.parent = s.name "
                f"where {cond} and sd.parentfield = 'deductions' and sd.salary_component = %(comp)s",
                dict(val, comp=CMP_COMPONENTS[part]),
            )[0][0]
        )
    frappe.throw("Unknown part")


@frappe.whitelist()
def get_compliance(filters=None, part=None):
    """One part of the HR Compliance tab (loaded in parallel by the page); cached for 5 minutes."""
    raw = (
        filters
        if isinstance(filters, str)
        else json.dumps(filters or {}, sort_keys=True, default=str)
    )
    key = f"hrd_cmp::{part}::{raw}"
    hit = frappe.cache.get_value(key)
    if hit is not None:
        return hit
    res = _cmp_part(part, filters)
    frappe.cache.set_value(key, res, expires_in_sec=300)
    return res


@frappe.whitelist()
def get_compliance_details(kind, value=None, filters=None):
    if kind not in CMP_COMPONENTS:
        frappe.throw("Unknown figure")
    cond, val = _cmp_cond(filters)
    rows = frappe.db.sql(
        f"select s.name, s.employee, s.employee_name, s.company, s.branch, s.department, s.start_date, s.end_date, "
        f"sd.amount from `tabSalary Slip` s join `tabSalary Detail` sd on sd.parent = s.name "
        f"where {cond} and sd.parentfield = 'deductions' and sd.salary_component = %(comp)s "
        f"order by s.employee limit 20000",
        dict(val, comp=CMP_COMPONENTS[kind]),
        as_dict=True,
    )
    return {
        "rows": rows,
        "columns": _cols(
            PAY_SLIP_COLS[:7]
            + [
                ("end_date", "End Date", "Date", None),
                ("amount", "Amount", "Data", None),
            ]
        ),
    }


# ---------------------------------------------------------------------------
# Tab 9: Branch HR
# One report row per branch (Branch Name, not the code):
#   Head Count (Active) - Active Employees of the branch
#   Attrition           - approved Employee Resignations of the branch's employees in the current month (as Branch Attrition)
#   Attendance          - Active employees of the branch with an IN checkin today
#   Productivity        - not defined yet (shown as blank)
# Company / Branch / Department filters apply to the Employee.
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Tab 9: Branch HR
# ---------------------------------------------------------------------------
BRANCH_HR_PRESENT = (
    "e.name IN (SELECT c.employee FROM `tabEmployee Checkin` c WHERE c.log_type = 'IN' "
    "AND c.time >= %(s)s AND c.time < DATE_ADD(%(e)s, INTERVAL 1 DAY))"
)
BRANCH_HR_HC_WHERE = "e.date_of_joining <= %(e)s AND (e.relieving_date IS NULL OR e.relieving_date >= %(s)s)"
BRANCH_HR_COLS = [
    ("name", "Employee", "Link", "Employee"),
    ("employee_name", "Employee Name", "Data", None),
    ("company", "Company", "Data", None),
    ("branch_name", "Branch", "Data", None),
    ("department", "Department", "Data", None),
    ("designation", "Designation", "Data", None),
    ("date_of_joining", "Date of Joining", "Date", None),
]


def _branch_hr_cond(raw):
    filters, _f, _t = _filters(raw)
    return _where({k: filters.get(k) for k in ("company", "branch", "department")}, "e")


def _period_bounds(filters):
    _f, _from, _to = _filters(filters)
    if _from and _to:
        return _from, _to
    ref_date = _to or _from or frappe.utils.add_months(frappe.utils.today(), -1)
    return frappe.utils.get_first_day(ref_date), frappe.utils.get_last_day(ref_date)


@frappe.whitelist()
def get_branch_hr(filters=None):
    cond, val = _branch_hr_cond(filters)
    m_start, m_end = _period_bounds(filters)

    head = dict(
        frappe.db.sql(
            # f"select ifnull(e.branch, '') k, count(*) c from `tabEmployee` e where e.status = 'Active' {cond} group by 1",
            # val,
            f"select ifnull(e.branch, '') k, count(*) c from `tabEmployee` e "
            f"where e.date_of_joining <= %(e)s "
            f"and (e.relieving_date is null or e.relieving_date >= %(s)s) {cond} group by 1",
            {**val, "s": m_start, "e": m_end},
        )
    )
    present = dict(
        frappe.db.sql(
            f"select ifnull(e.branch, '') k, count(*) c from `tabEmployee` e "
            f"where e.status = 'Active' and {BRANCH_HR_PRESENT} {cond} group by 1",
            {**val, "s": m_start, "e": m_end},
        )
    )
    sep = dict(
        frappe.db.sql(
            f"select coalesce(nullif(r.branch, ''), nullif(e.branch, ''), '') k, count(distinct r.employee) c "
            f"from `tabEmployee Resignation` r join `tabEmployee` e on e.name = r.employee "
            f"where {ATTR_BASE} and r.date_resignation between %(s)s and %(e)s {cond} group by 1",
            {**val, "s": m_start, "e": m_end},
        )
    )
    hc_rows = frappe.db.sql(
        f"""
        select
            ifnull(e.branch, '') k,
            sum(case when e.date_of_joining < %(s)s and (e.relieving_date is null or e.relieving_date >= %(s)s) then 1 else 0 end) open_hc,
            sum(case when e.date_of_joining <= %(e)s and (e.relieving_date is null or e.relieving_date > %(e)s) then 1 else 0 end) close_hc
        from `tabEmployee` e
        where 1=1 {cond}
        group by 1
        """,
        {**val, "s": m_start, "e": m_end},
        as_dict=True,
    )
    avg_hc_map = {r.k: ((r.open_hc or 0) + (r.close_hc or 0)) / 2.0 for r in hc_rows}

    names = dict(
        frappe.db.sql(
            "select name, ifnull(nullif(branch_name, ''), name) from `tabBranch`"
        )
    )

    rows = []
    for k in set(head) | set(present) | set(sep):
        seps = sep.get(k, 0)
        avg_hc = avg_hc_map.get(k, 0)
        attr_pct = round((seps / avg_hc) * 100, 2) if avg_hc > 0 else 0.0
        rows.append(
            {
                "branch": k,
                "branch_name": names.get(k) or _("Not Assigned"),
                "head_count": head.get(k, 0),
                "attrition": f"{attr_pct}%",
                "attendance": present.get(k, 0),
                "productivity": None,
            }
        )

    rows.sort(key=lambda r: (-r["head_count"], r["branch_name"]))
    return {"rows": rows}


@frappe.whitelist()
def get_branch_hr_details(kind, value=None, filters=None):
    cond, val = _branch_hr_cond(filters)
    if kind not in ("head_count", "attrition", "attendance"):
        frappe.throw("Unknown figure")
    if value:
        if kind == "attrition":
            cond += (
                " and coalesce(nullif(r.branch, ''), nullif(e.branch, ''), '') = %(bv)s"
            )
        else:
            cond += " and ifnull(e.branch, '') = %(bv)s"
        val["bv"] = "" if value == "__none__" else value
    if kind == "attrition":
        m_start, m_end = _period_bounds(filters)
        rows = frappe.db.sql(
            f"select r.name, r.employee, r.employee_name, r.company, b.branch_name, e.department, r.designation, "
            f"r.date_resignation, r.last_working_day, r.reason_for_resignation from `tabEmployee Resignation` r "
            f"join `tabEmployee` e on e.name = r.employee "
            f"left join `tabBranch` b on b.name = coalesce(nullif(r.branch, ''), nullif(e.branch, '')) "
            f"where {ATTR_BASE} and r.date_resignation between %(s)s and %(e)s {cond} "
            f"order by r.date_resignation desc limit 20000",
            {**val, "s": m_start, "e": m_end},
            as_dict=True,
        )
        cols = [
            ("branch_name" if c[0] == "branch" else c[0], c[1], c[2], c[3])
            for c in ATTR_COLS
        ]
        return {"rows": rows, "columns": _cols(cols)}
    extra = f" and {BRANCH_HR_PRESENT}" if kind == "attendance" else ""
    rows = frappe.db.sql(
        f"select e.name, e.employee_name, e.company, b.branch_name, e.department, e.designation, e.date_of_joining "
        f"from `tabEmployee` e left join `tabBranch` b on b.name = e.branch "
        f"where e.status = 'Active' {extra} {cond} order by e.employee_name limit 20000",
        {**val, "s": m_start, "e": m_end},
        as_dict=True,
    )
    return {"rows": rows, "columns": _cols(BRANCH_HR_COLS)}


# ---------------------------------------------------------------------------
# Tab 10: Employee Lifecycle Dashboard
# ---------------------------------------------------------------------------
def _elc_build_details(e, company, rows):
    vals = {
        "Company": company or e.company or "-",
        "Department": e.department or "-",
        "Branch": e.branch or "-",
        "Designation": None,
    }
    for r in rows:
        if r.property in vals and r.new:
            vals[r.property] = r.new
    parts = [
        f"Company : {vals['Company']}",
        f"Department : {vals['Department']}",
        f"Branch : {vals['Branch']}",
    ]
    if vals["Designation"]:
        parts.append(f"Designation : {vals['Designation']}")
    return " • ".join(parts)


@frappe.whitelist()
def get_employee_lifecycle(filters=None):
    filters = (
        frappe.parse_json(filters) if isinstance(filters, str) else (filters or {})
    )
    emp = filters.get("employee")
    if not emp:
        return {"timeline": []}

    # 1. Employee
    emp_cols = [
        "name",
        "employee_name",
        "company",
        "branch",
        "department",
        "designation",
        "job_applicant",
        "date_of_joining",
        "final_confirmation_date",
        "relieving_date",
        "status",
        "ctc",
        "salary_currency",
    ]
    for col in (
        "date_of_resignation",
        "reason_for_resignation",
        "resignation_letter_date",
        "reason_for_leaving",
    ):
        if frappe.db.has_column("Employee", col):
            emp_cols.append(col)

    e = frappe.db.get_value("Employee", emp, emp_cols, as_dict=True)
    if not e:
        return {"timeline": []}

    fmt = lambda d: frappe.utils.formatdate(d, "dd-mm-yyyy") if d else "-"

    # Resolve Job Applicant ID (from Employee.job_applicant or Job Offer / Employee Onboarding)
    applicant_id = e.job_applicant
    if not applicant_id and frappe.db.exists("DocType", "Employee Onboarding"):
        applicant_id = frappe.db.get_value(
            "Employee Onboarding",
            {"employee": emp, "docstatus": ["<", 2]},
            "job_applicant",
        )

    # 2. Job Applicant (`tabJob Applicant`)
    app = None
    if applicant_id:
        app = frappe.db.get_value(
            "Job Applicant",
            applicant_id,
            ["name", "applicant_name", "job_title", "status", "source", "creation"],
            as_dict=True,
        )

    # 3. Interview (`tabInterview`)
    interviews = []
    if applicant_id and frappe.db.exists("DocType", "Interview"):
        interviews = frappe.db.get_all(
            "Interview",
            filters={"job_applicant": applicant_id, "docstatus": ["<", 2]},
            fields=[
                "name",
                "interview_round",
                "status",
                "scheduled_on",
                "average_rating",
            ],
            order_by="scheduled_on asc",
        )

    # 4. Job Offer (`tabJob Offer`)
    offers = []
    if applicant_id and frappe.db.exists("DocType", "Job Offer"):
        offers = frappe.db.get_all(
            "Job Offer",
            filters={"job_applicant": applicant_id, "docstatus": 1},
            fields=["name", "designation", "company", "status", "offer_date"],
            order_by="offer_date asc",
        )

    # 5. Employee Onboarding (`tabEmployee Onboarding`)
    onboarding = None
    if frappe.db.exists("DocType", "Employee Onboarding"):
        ob_filters = {"employee": emp, "docstatus": ["<", 2]}
        ob_list = frappe.db.get_all(
            "Employee Onboarding",
            filters=ob_filters,
            fields=[
                "name",
                "boarding_status",
                "date_of_joining",
                "department",
                "designation",
                "company",
            ],
            order_by="creation desc",
            limit=1,
        )
        if not ob_list and applicant_id:
            ob_list = frappe.db.get_all(
                "Employee Onboarding",
                filters={"job_applicant": applicant_id, "docstatus": ["<", 2]},
                fields=[
                    "name",
                    "boarding_status",
                    "date_of_joining",
                    "department",
                    "designation",
                    "company",
                ],
                order_by="creation desc",
                limit=1,
            )
        onboarding = ob_list[0] if ob_list else None

    timeline = []

    # Stage 1: Applicant
    if app:
        app_parts = [f"Applicant ID : {app.name}", f"Job : {app.job_title or '-'}"]
        if app.source:
            app_parts.append(f"Source : {app.source}")
        app_parts.append(f"Status : {app.status or '-'}")
        timeline.append(
            {
                "stage": "APPLICANT",
                "completed": True,
                "date": fmt(app.creation),
                "color": "#2563eb",
                "details": " • ".join(app_parts),
            }
        )
    else:
        timeline.append(
            {
                "stage": "APPLICANT",
                "completed": False,
                "date": "-",
                "color": "#9ca3af",
                "details": "No Job Applicant linked",
            }
        )

    # Stage 2: Interview
    if interviews:
        last_iv = interviews[-1]
        iv_parts = [
            f"Total Interviews : {len(interviews)}",
            f"Round : {last_iv.interview_round or '-'}",
            f"Status : {last_iv.status or '-'}",
        ]
        timeline.append(
            {
                "stage": "INTERVIEW",
                "completed": True,
                "date": fmt(last_iv.scheduled_on),
                "color": "#7c3aed",
                "details": " • ".join(iv_parts),
            }
        )
    else:
        timeline.append(
            {
                "stage": "INTERVIEW",
                "completed": False,
                "date": "-",
                "color": "#9ca3af",
                "details": "No Interview record",
            }
        )

    # Stage 3: Selected (Job Offer)
    if offers:
        last_of = offers[-1]
        timeline.append(
            {
                "stage": "SELECTED",
                "completed": True,
                "date": fmt(last_of.offer_date),
                "color": "#0891b2",
                "details": (
                    f"Offer ID : {last_of.name} • "
                    f"Designation : {last_of.designation or e.designation or '-'} • "
                    f"Status : {last_of.status or '-'}"
                ),
            }
        )
    else:
        timeline.append(
            {
                "stage": "SELECTED",
                "completed": False,
                "date": "-",
                "color": "#9ca3af",
                "details": "No Job Offer record",
            }
        )

    # Stage 4: Onboarding (`Employee Onboarding`)
    if onboarding:
        timeline.append(
            {
                "stage": "ONBOARDING",
                "completed": onboarding.boarding_status == "Completed",
                "date": fmt(onboarding.date_of_joining or e.date_of_joining),
                "color": "#0284c7",
                "details": (
                    f"Onboarding ID : {onboarding.name} • "
                    f"Department : {onboarding.department or e.department or '-'} • "
                    f"Designation : {onboarding.designation or e.designation or '-'} • "
                    f"Status : {onboarding.boarding_status or '-'}"
                ),
            }
        )

        # Stage 4: Asset Provisioning (`tabEmployee Boarding Activity` -> `activity_name` only)
    activities = []
    if onboarding and e.status == "Active":
        activities = frappe.db.sql(
            """
			SELECT 
				EOA.activity_name
			FROM `tabEmployee` AS E
			INNER JOIN `tabEmployee Onboarding` AS EO 
				ON (
					EO.employee = E.name 
					OR EO.employee = E.employee
					OR (IFNULL(EO.employee, '') = '' AND EO.job_applicant = E.job_applicant AND IFNULL(E.job_applicant, '') != '')
				)
			INNER JOIN `tabEmployee Boarding Activity` AS EOA ON EO.name = EOA.parent AND EOA.parenttype = 'Employee Onboarding'
			WHERE E.employee = %(employee)s
			  AND E.status = 'Active'
			  AND IFNULL(EOA.activity_name, '') != ''
			ORDER BY EOA.idx ASC
			""",
            {"employee": emp},
            as_dict=True,
        )

    if activities:
        names = [row.activity_name for row in activities]
        timeline.append(
            {
                "stage": "ASSET PROVISIONING",
                "completed": True,
                "date": fmt(onboarding.date_of_joining or e.date_of_joining),
                "color": "#0d9488",
                "details": f"Asset : {', '.join(names)}",
            }
        )
    else:
        timeline.append(
            {
                "stage": "ASSET PROVISIONING",
                "completed": False,
                "date": "-",
                "color": "#9ca3af",
                "details": "No Asset record",
            }
        )

    # Stage 5: Joined (`Employee`)
    join_parts = [
        f"Company : {e.company or '-'}",
        f"Department : {e.department or '-'}",
        f"Branch : {e.branch or '-'}",
        f"Designation : {e.designation or '-'}",
    ]
    if e.ctc:
        join_parts.append(f"CTC : {int(e.ctc)} {e.salary_currency or 'INR'}")
    timeline.append(
        {
            "stage": "JOINED",
            "completed": bool(e.date_of_joining),
            "date": fmt(e.date_of_joining),
            "color": "#2563eb" if e.date_of_joining else "#9ca3af",
            "details": (
                " • ".join(join_parts) if e.date_of_joining else "Joining date not set"
            ),
        }
    )

    # Stage 6: Confirmed (`Employee`)
    timeline.append(
        {
            "stage": "CONFIRMED",
            "completed": bool(e.final_confirmation_date),
            "date": fmt(e.final_confirmation_date),
            "color": "#059669" if e.final_confirmation_date else "#9ca3af",
            "details": (
                f"Employee ID : {e.name} • Confirmation Completed"
                if e.final_confirmation_date
                else "Pending Confirmation"
            ),
        }
    )

    # Stage 7: Promoted (`Employee Promotion`)
    promotions = frappe.db.get_all(
        "Employee Promotion",
        filters={"employee": emp, "docstatus": 1},
        fields=["name", "promotion_date", "company"],
        order_by="promotion_date asc",
    )
    if promotions:
        for p in promotions:
            hist = frappe.db.get_all(
                "Employee Property History",
                filters={"parent": p.name},
                fields=["property", "current", "new"],
            )
            timeline.append(
                {
                    "stage": "PROMOTED",
                    "completed": True,
                    "date": fmt(p.promotion_date),
                    "color": "#16a34a",
                    "details": _elc_build_details(e, p.company, hist),
                }
            )
    else:
        timeline.append(
            {
                "stage": "PROMOTED",
                "completed": False,
                "date": "-",
                "color": "#9ca3af",
                "details": "No Promotion record",
            }
        )

    # Stage 8: Dynamic `Department Transfer` / `Branch Transfer` / `Employee Transfer`
    transfer_items = []
    stage_label = "TRANSFERRED"
    skip_types = {
        "Section Break",
        "Column Break",
        "Tab Break",
        "Table",
        "HTML",
        "Button",
        "Fold",
        "Attach",
        "Attach Image",
    }
    skip_names = {
        "employee",
        "employee_code",
        "employee_id",
        "employee_name",
        "amended_from",
        "naming_series",
        "workflow_state",
        "validity_status",
    }

    for dt_name, default_label in (
        ("Department Transfer", "DEPARTMENT TRANSFERRED"),
        ("Branch Transfer", "BRANCH TRANSFERRED"),
        ("Employee Transfer", "TRANSFERRED"),
    ):
        if not frappe.db.exists("DocType", dt_name):
            continue

        meta = frappe.get_meta(dt_name)
        date_fields = [
            f.fieldname for f in meta.fields if f.fieldtype in ("Date", "Datetime")
        ]
        emp_field = next(
            (
                f.fieldname
                for f in meta.fields
                if (f.fieldtype == "Link" and f.options == "Employee")
                or f.fieldname in ("employee", "employee_code", "employee_id")
            ),
            None,
        )

        if emp_field:
            rows = frappe.db.get_all(
                dt_name,
                filters={emp_field: emp, "docstatus": ["<", 2]},
                fields=["*"],
                order_by="creation asc",
            )
            for rec in rows:
                t_date = next(
                    (rec.get(df) for df in date_fields if rec.get(df)),
                    rec.get("creation"),
                )
                stage_label = default_label
                if dt_name == "Employee Transfer":
                    has_dept = bool(rec.get("department") or rec.get("new_department"))
                    has_branch = bool(rec.get("branch") or rec.get("new_branch"))
                    if has_dept and has_branch:
                        stage_label = "BRANCH & DEPARTMENT TRANSFERRED"
                    elif has_dept:
                        stage_label = "DEPARTMENT TRANSFERRED"
                    elif has_branch:
                        stage_label = "BRANCH TRANSFERRED"

                parts = []
                for f in meta.fields:
                    if (
                        f.fieldtype in skip_types
                        or f.fieldname in skip_names
                        or f.fieldname in date_fields
                        or (f.label and f.label.strip().lower() == "validity status")
                    ):
                        continue
                    val = rec.get(f.fieldname)
                    if val not in (None, "", 0):
                        parts.append(f"{f.label or f.fieldname} : {val}")
                transfer_items.append(
                    {
                        "stage": stage_label,
                        "completed": True,
                        "date": fmt(t_date),
                        "color": "#d97706",
                        "details": " • ".join(parts) if parts else f"ID : {rec.name}",
                    }
                )

    if transfer_items:
        timeline.extend(transfer_items)
    else:
        timeline.append(
            {
                "stage": "TRANSFERRED",
                "completed": False,
                "date": "-",
                "color": "#9ca3af",
                "details": "No Transfer record",
            }
        )

    # Stage 9: Status / Exited
    resig_date = e.get("date_of_resignation") or e.get("resignation_letter_date")
    resig_reason = e.get("reason_for_resignation") or e.get("reason_for_leaving")
    resig_status = e.status

    if not (resig_date and resig_reason):
        resig_dts = frappe.get_all(
            "DocType", filters={"name": ["like", "%Resignation%"]}, pluck="name"
        )
        for dt in resig_dts:
            if frappe.db.has_column(dt, "employee"):
                cols = [
                    c
                    for c in (
                        "date_of_resignation",
                        "reason_for_resignation",
                        "status",
                        "workflow_state",
                    )
                    if frappe.db.has_column(dt, c)
                ]
                if cols:
                    rec = frappe.db.get_all(
                        dt,
                        filters={"employee": emp, "docstatus": ["<", 2]},
                        fields=cols,
                        order_by="creation desc",
                        limit=1,
                    )
                    if rec:
                        resig_date = resig_date or rec[0].get("date_of_resignation")
                        resig_reason = resig_reason or rec[0].get(
                            "reason_for_resignation"
                        )
                        resig_status = (
                            rec[0].get("workflow_state")
                            or rec[0].get("status")
                            or resig_status
                        )
                        break

    is_exited = bool(
        e.relieving_date or resig_date or (resig_status or "").lower() == "left"
    )
    if is_exited:
        timeline.append(
            {
                "stage": "EXITED",
                "completed": True,
                "date": fmt(e.relieving_date or resig_date),
                "color": "#dc2626",
                "details": (
                    f"Resignation Date : {fmt(resig_date)} • "
                    f"Resignation Reason : {resig_reason or '-'} • "
                    f"Status : {resig_status or '-'}"
                ),
            }
        )
    else:
        timeline.append(
            {
                "color": "#16a34a",
                "details": f"Status : {resig_status or 'Active'}",
            }
        )

    return {"timeline": timeline}


# ---------------------------------------------------------------------------
# Tab 11: Diamond Industry Specific Dashboard
# ---------------------------------------------------------------------------
SKILLED_CATEGORIES = [
    (
        "sr_mgr_reg_sales",
        "Sr.Mgr.Regional Sales & Marketing",
        "e.designation = 'Sr.Mgr.Regional Sales & Marketing'",
    ),
    (
        "sql_developer",
        "SQL Developer",
        "e.designation in ('SQL Developer L1','SQL Developer L2','SQL Developer L3')",
    ),
    (
        "tech_project_mgr",
        "Technical Project Manager",
        "e.designation = 'Technical Project Manager'",
    ),
    ("team_leader", "Team Leader", "e.designation = 'Team Leader'"),
    (
        "software_engineer",
        "Software Engineer",
        "e.designation in ('Software Engineer L1','Software Engineer L2','Software Engineer L3')",
    ),
    ("sketch_designer", "Sketch Designer", "e.designation = 'Sketch Designer'"),
    ("senior_manager", "Seniour Manager", "e.designation = 'Seniour Manager'"),
    (
        "qc_asst_mgr",
        "Quality Control Assistant Manager",
        "e.designation = 'Quality Control Assistant Manager'",
    ),
    ("project_manager", "Project Manager", "e.designation = 'Project Manager'"),
    ("process_analyst", "Process Analyst", "e.designation = 'Process Analyst'"),
    ("mis_exec_l1", "MIS Executive L1", "e.designation = 'MIS Executive L1'"),
    ("hr_generalist", "HR Generalist", "e.designation = 'HR Generalist'"),
    (
        "hw_net_engineer",
        "Hardware &/ Network Engineer",
        "e.designation = 'Hardware &/ Network Engineer'",
    ),
    ("general_manager", "General Manager", "e.designation = 'General Manager'"),
    ("financial_analyst", "Financial Analyst", "e.designation = 'Financial Analyst'"),
    ("electrician", "Electrician", "e.designation = 'Electrician'"),
    (
        "data_analyst",
        "Data Analyst",
        "e.designation in ('Data Analyst L1','Data Analyst L2','Data Analyst L3')",
    ),
    (
        "cyber_security",
        "Cyber Security Engineer",
        "e.designation = 'Cyber Security Engineer'",
    ),
    ("automation_eng", "Automation Engineer", "e.designation = 'Automation Engineer'"),
    (
        "bd_manager",
        "Business Development Manager",
        "e.designation = 'Business Development Manager'",
    ),
    ("chemist", "Chemist", "e.designation = 'Chemist'"),
    ("company_secretary", "Company Secretary", "e.designation = 'Company Secretary'"),
]

SEMI_SKILLED_CATEGORIES = [
    (
        "sys_support_eng",
        "Sysem Support Engineer",
        "e.designation = 'Sysem Support Engineer'",
    ),
    (
        "software_tester",
        "Software Tester",
        "e.designation in ('Software Tester L1','Software Tester L2','Software Tester L3')",
    ),
    ("laser_op", "Laser Machine Operator", "e.designation = 'Laser Machine Operator'"),
    ("designer", "Designer", "e.designation = 'Designer'"),
    ("delivery_exec", "Delivery Executive", "e.designation = 'Delivery Executive'"),
    ("cvd_op", "CVD Machine Operator", "e.designation = 'CVD Machine Operator'"),
    ("crm_mgr", "CRM Manager", "e.designation = 'CRM Manager'"),
    ("coordinator", "Coordinator", "e.designation = 'Coordinator'"),
    ("apprentice", "Apprentice", "e.designation = 'Apprentice'"),
    ("artist", "Artist", "e.designation = 'Artist'"),
    (
        "buffing_op",
        "Buffing Machine Operator",
        "e.designation = 'Buffing Machine Operator'",
    ),
    ("cam_cnc_eng", "CAM & CNC Engineer", "e.designation = 'CAM & CNC Engineer'"),
    ("cam_cnc_op", "CAM & CNC Operator", "e.designation = 'CAM & CNC Operator'"),
    (
        "cam_op_prog",
        "CAM Operator & Programmer",
        "e.designation = 'CAM Operator & Programmer'",
    ),
    (
        "cad_designer",
        "Computer Aided Designer",
        "e.designation = 'Computer Aided Designer'",
    ),
    ("trainee", "Trainee", "e.designation = 'Trainee'"),
]

UNSKILLED_CATEGORIES = [
    ("housekeeping", "Housekeeping", "e.department = 'Housekeeping - GEPL'"),
    ("cook", "Cook", "e.designation = 'Cook'"),
    ("security", "Security", "e.department = 'Security - GEPL'"),
    ("chauffeur", "Chauffeur", "e.designation = 'Chauffeur'"),
]

SKILL_CATEGORY_MAP = {
    key: sql_cond
    for group in (SKILLED_CATEGORIES, SEMI_SKILLED_CATEGORIES, UNSKILLED_CATEGORIES)
    for key, _, sql_cond in group
}

LEVEL_DESIGNATIONS = [
    "Assistant Manager",
    "Manager",
    "Audit Executive",
    "Executive Assistant",
    "Senior Executive",
    "Supervisor",
    "Admin Supervisor",
    "Exec.Asst.Dir.Finance",
    "Exec.Asst.Dir.Manufacture",
    "Exec.Asst.Dir.Manufacturing",
    "Exec.Asst.Dir.Procurement",
    "Exec.Asst.Dir.R&D",
    "Exec.Asst.Dir.Sales & Marketing",
    "Exec.Dir.Manufacturing",
    "Exec.Dir.Procurement",
    "Chairman",
    "Chief Executive Officer",
    "Chief Financial Officer",
    "Chief Human Resources Officer",
    "Chief Operating Officer",
    "Chief Production Officer",
    "Chief Research and Development Officer",
    "Chief Technology Officer",
]


# def _dia_cond(raw):
#     filters, _, _ = _filters(raw)
#     return _where({k: filters.get(k) for k in ("company", "branch", "department")}, "e")
def _dia_cond(raw):
    filters, _from, _to = _filters(raw)
    from_date = _from or filters.get("from_date")
    to_date = _to or filters.get("to_date")
    cond, val = _where(
        {k: filters.get(k) for k in ("company", "branch", "department")}, "e"
    )
    if from_date and to_date:
        cond += " AND e.date_of_joining BETWEEN %(from_date)s AND %(to_date)s"
        val["from_date"] = str(from_date)
        val["to_date"] = str(to_date)
    return cond, val


@frappe.whitelist()
def get_diamond_industry(filters=None):
    cond, val = _dia_cond(filters)
    one = lambda sql: frappe.db.sql(sql, val)[0][0] or 0

    # 1. Summary Card Counts
    direct_labour = one(
        f"select count(e.employee) from `tabEmployee` e "
        f"where e.employment_type = 'Full-time' and e.status = 'Active' {cond}"
    )
    indirect_labour = one(
        f"select count(e.employee) from `tabEmployee` e "
        f"where e.employment_type = 'Piecework' and e.status = 'Active' {cond}"
    )
    trainee_strength = one(
        f"select count(e.employee) from `tabEmployee` e "
        f"where e.designation = 'Trainee' and e.status = 'Active' {cond}"
    )
    apprentice_strength = one(
        f"select count(e.employee) from `tabEmployee` e "
        f"where e.employment_type = 'Apprentice' and e.status = 'Active' {cond}"
    )
    offrole_strength = one(
        f"select count(e.employee) from `tabEmployee` e "
        f"where e.employment_type = 'Off-Role' and e.status = 'Active' {cond}"
    )
    part_time_strength = one(
        f"select count(e.employee) from `tabEmployee` e "
        f"where e.employment_type = 'Part-time' and e.status = 'Active' {cond}"
    )
    male_strength = one(
        f"select count(e.employee) from `tabEmployee` e "
        f"where e.gender = 'Male' and e.status = 'Active' {cond}"
    )
    female_strength = one(
        f"select count(e.employee) from `tabEmployee` e "
        f"where e.gender = 'Female' and e.status = 'Active' {cond}"
    )

    # 2. 3-Part Skill Category Wise Tables
    def build_skill_rows(items):
        rows = []
        for key, label, sql_cond in items:
            cnt = one(
                f"select count(e.employee) from `tabEmployee` e "
                f"where {sql_cond} and e.status = 'Active' {cond}"
            )
            if cnt > 0:
                rows.append({"key": key, "category": label, "count": cnt})
        return rows

    skilled_wise = build_skill_rows(SKILLED_CATEGORIES)
    semi_skilled_wise = build_skill_rows(SEMI_SKILLED_CATEGORIES)
    unskilled_wise = build_skill_rows(UNSKILLED_CATEGORIES)

    # 3. Level Wise Table (Only count > 0)
    level_wise = []
    for lvl in LEVEL_DESIGNATIONS:
        cnt = one(
            f"select count(e.employee) from `tabEmployee` e "
            f"where e.designation = {frappe.db.escape(lvl)} and e.status = 'Active' {cond}"
        )
        if cnt > 0:
            level_wise.append({"level": lvl, "count": cnt})

    return {
        "direct_labour": direct_labour,
        "indirect_labour": indirect_labour,
        "trainee_strength": trainee_strength,
        "apprentice_strength": apprentice_strength,
        "offrole_strength": offrole_strength,
        "part_time_strength": part_time_strength,
        "male_strength": male_strength,
        "female_strength": female_strength,
        "skilled_wise": skilled_wise,
        "semi_skilled_wise": semi_skilled_wise,
        "unskilled_wise": unskilled_wise,
        "level_wise": level_wise,
    }


@frappe.whitelist()
def get_diamond_industry_details(kind, value=None, filters=None):
    cond, val = _dia_cond(filters)
    cols = ", ".join(f"e.{c[0]}" for c in EMP_COLS)

    if kind == "direct_labour":
        where = "e.employment_type = 'Full-time' and e.status = 'Active'"
    elif kind == "indirect_labour":
        where = "e.employment_type = 'Piecework' and e.status = 'Active'"
    elif kind == "trainee_strength":
        where = "e.designation = 'Trainee' and e.status = 'Active'"
    elif kind == "apprentice_strength":
        where = "e.employment_type = 'Apprentice' and e.status = 'Active'"
    elif kind == "offrole_strength":
        where = "e.employment_type = 'Off-Role' and e.status = 'Active'"
    elif kind == "part_time_strength":
        where = "e.employment_type = 'Part-time' and e.status = 'Active'"
    elif kind == "male_strength":
        where = "e.gender = 'Male' and e.status = 'Active'"
    elif kind == "female_strength":
        where = "e.gender = 'Female' and e.status = 'Active'"
    elif kind == "skill_wise":
        if value in SKILL_CATEGORY_MAP:
            where = f"{SKILL_CATEGORY_MAP[value]} and e.status = 'Active'"
        else:
            frappe.throw("Unknown skill category")
    elif kind == "level_wise" and value:
        where = f"e.designation = {frappe.db.escape(value)} and e.status = 'Active'"
    else:
        frappe.throw("Unknown figure")

    rows = frappe.db.sql(
        f"select {cols} from `tabEmployee` e where {where} {cond} order by e.name limit 20000",
        val,
        as_dict=True,
    )
    return {"rows": rows, "columns": _cols(EMP_COLS)}


# ---------------------------------------------------------------------------
# Tab 12: HR Group Dashboard
# ---------------------------------------------------------------------------
@frappe.whitelist()
def get_hr_head_dashboard(filters=None):
    filters, from_date, to_date = _filters(filters)
    emp_cond, emp_val = _where(
        {k: filters.get(k) for k in ("company", "branch", "department")}, "e"
    )

    # 1. Total Employees (Active during selected From Date - To Date range)
    date_emp_val = dict(emp_val, from_date=from_date, to_date=to_date)
    total_employees = (
        frappe.db.sql(
            f"""
				SELECT COUNT(e.name)
				FROM `tabEmployee` e
				WHERE e.date_of_joining <= %(to_date)s
				AND (e.relieving_date IS NULL OR e.relieving_date >= %(from_date)s)
				AND e.status = 'Active'
				{emp_cond}
			""",
            date_emp_val,
        )[0][0]
        or 0
    )

    # 2. Current Vacancies (Open Job Openings)
    jo_cond, jo_val = _where(
        {k: filters.get(k) for k in ("company", "department")}, "jo"
    )
    current_vacancies = (
        frappe.db.sql(
            f"select count(jo.name) from `tabJob Opening` jo where jo.status = 'Open' {jo_cond}",
            jo_val,
        )[0][0]
        or 0
    )

    # 3. New Joiners (in selected date range)
    join_val = dict(emp_val, from_date=from_date, to_date=to_date)
    new_joiners = (
        frappe.db.sql(
            f"select count(e.employee) from `tabEmployee` e "
            f"where e.status = 'Active' and e.date_of_joining between %(from_date)s and %(to_date)s {emp_cond}",
            join_val,
        )[0][0]
        or 0
    )

    # 4. Monthly Attrition % (Resignations / Average Headcount * 100)
    resigned_count = (
        frappe.db.sql(
            f"select count(distinct r.employee) from `tabEmployee Resignation` r "
            f"inner join `tabEmployee` e on e.name = r.employee "
            f"where DATE_SUB(e.relieving_date, INTERVAL 1 DAY) between %(from_date)s and %(to_date)s {emp_cond}",
            join_val,
        )[0][0]
        or 0
    )
    opening_hc = (
        frappe.db.sql(
            f"select count(e.employee) from `tabEmployee` e "
            f"where e.date_of_joining <= %(from_date)s "
            f"and (e.relieving_date is null or DATE_SUB(e.relieving_date, INTERVAL 1 DAY) >= %(from_date)s) {emp_cond}",
            join_val,
        )[0][0]
        or 0
    )
    closing_hc = (
        frappe.db.sql(
            f"select count(e.employee) from `tabEmployee` e "
            f"where e.date_of_joining <= %(to_date)s "
            f"and (e.relieving_date is null or DATE_SUB(e.relieving_date, INTERVAL 1 DAY) > %(to_date)s) {emp_cond}",
            join_val,
        )[0][0]
        or 0
    )
    avg_hc = (opening_hc + closing_hc) / 2
    monthly_attrition_pct = round((resigned_count / avg_hc) * 100, 2) if avg_hc else 0.0

    # Yearly Attrition = Monthly Attrition % / Total No. of Months in the selected date filter
    total_months = (
        ((to_date.year - from_date.year) * 12 + (to_date.month - from_date.month) + 1)
        if (from_date and to_date)
        else 1
    )
    total_months = max(total_months, 1)
    yearly_attrition_pct = round(monthly_attrition_pct / total_months, 2)

    # 5. Attendance Percentage
    att_cond, att_val = _where(
        {k: filters.get(k) for k in ("company", "branch", "department")}, "a"
    )
    att_val.update({"from_date": from_date, "to_date": to_date})
    attendance_pct = (
        frappe.db.sql(
            f"select round((count(case when a.status = 'Present' then 1 end) / nullif(count(*), 0)) * 100, 2) "
            f"from `tabAttendance` a "
            f"where a.docstatus = 1 and a.attendance_date between %(from_date)s and %(to_date)s {att_cond}",
            att_val,
        )[0][0]
        or 0.0
    )

    # 6. Total Monthly Salary Cost (CTC / 12) & Department-Wise Breakdown
    total_monthly_ctc = round(
        (
            frappe.db.sql(
                f"select round((sum(ifnull(e.ctc, 0)) * 12) / 12, 2) from `tabEmployee` e where e.status = 'Active' {emp_cond}",
                emp_val,
            )[0][0]
            or 0
        ),
        2,
    )

    salary_cost_dept = frappe.db.sql(
        f"""
		select
			ifnull(e.department, 'Unassigned') as department,
			count(e.employee) as employee_count,
			round(sum(ifnull(e.ctc, 0)) * 12, 2) as annual_ctc,
			round((sum(ifnull(e.ctc, 0)) * 12) / 12, 2) as monthly_ctc
		from `tabEmployee` e
		where e.status = 'Active' {emp_cond}
		group by e.department
		order by monthly_ctc desc
		""",
        emp_val,
        as_dict=True,
    )

    # 7. Recruitment Status (Job Applicants)
    ja_cond, ja_val = _where(
        {k: filters.get(k) for k in ("company", "department")}, "jo"
    )
    status_rows = frappe.db.sql(
        f"""
		SELECT ja.status, COUNT(ja.name)
		FROM `tabJob Applicant` ja
		LEFT JOIN `tabJob Opening` jo ON jo.name = ja.job_title
		WHERE 1=1 {ja_cond}
		GROUP BY ja.status
		""",
        ja_val,
    )

    main = {"Rejected": 0, "Accepted": 0, "Open": 0}
    other = 0
    for k, v in status_rows:
        if k in main:
            main[k] = v
        else:
            other += v

    recruitment_status = [{"label": k, "value": v} for k, v in main.items()] + [
        {"label": "Other", "value": other}
    ]

    return {
        "total_employees": total_employees,
        "current_vacancies": current_vacancies,
        "monthly_attrition_pct": monthly_attrition_pct,
        "yearly_attrition_pct": yearly_attrition_pct,
        "new_joiners": new_joiners,
        "attendance_pct": attendance_pct,
        "total_monthly_ctc": total_monthly_ctc,
        "salary_cost_dept": salary_cost_dept,
        "recruitment_status": recruitment_status,
    }


@frappe.whitelist()
def get_hr_head_details(kind, value=None, filters=None):
    filters, from_date, to_date = _filters(filters)
    emp_cond, emp_val = _where(
        {k: filters.get(k) for k in ("company", "branch", "department")}, "e"
    )
    cols = ", ".join(f"e.{c[0]}" for c in EMP_COLS)

    if kind == "total_employees":
        rows = frappe.db.sql(
            f"select {cols} from `tabEmployee` e where e.status = 'Active' {emp_cond} order by e.name limit 20000",
            emp_val,
            as_dict=True,
        )
        return {"rows": rows, "columns": _cols(EMP_COLS)}

    elif kind == "new_joiners":
        join_val = dict(emp_val, from_date=from_date, to_date=to_date)
        rows = frappe.db.sql(
            f"select {cols} from `tabEmployee` e where e.status = 'Active' "
            f"and e.date_of_joining between %(from_date)s and %(to_date)s {emp_cond} order by e.date_of_joining desc limit 20000",
            join_val,
            as_dict=True,
        )
        return {"rows": rows, "columns": _cols(EMP_COLS)}

    elif kind in ("monthly_attrition_pct", "yearly_attrition_pct"):
        join_val = dict(emp_val, from_date=from_date, to_date=to_date)
        rows = frappe.db.sql(
            f"select r.employee, r.employee_name, r.department, r.designation, "
            f"DATE_SUB(e.relieving_date, INTERVAL 1 DAY) as relieving_date "
            f"from `tabEmployee Resignation` r inner join `tabEmployee` e on e.name = r.employee "
            f"where DATE_SUB(e.relieving_date, INTERVAL 1 DAY) between %(from_date)s and %(to_date)s {emp_cond} limit 20000",
            join_val,
            as_dict=True,
        )
        return {
            "rows": rows,
            "columns": _cols(
                [
                    ("employee", "Employee", "Link", "Employee"),
                    ("employee_name", "Employee Name", "Data", None),
                    ("department", "Department", "Link", "Department"),
                    ("designation", "Designation", "Link", "Designation"),
                    ("relieving_date", "Relieving Date", "Date", None),
                ]
            ),
        }

    elif kind == "current_vacancies":
        jo_cond, jo_val = _where(
            {k: filters.get(k) for k in ("company", "department")}, "jo"
        )
        rows = frappe.db.sql(
            f"select jo.name, jo.job_title, jo.department, jo.designation, jo.status "
            f"from `tabJob Opening` jo where jo.status = 'Open' {jo_cond} limit 20000",
            jo_val,
            as_dict=True,
        )
        return {
            "rows": rows,
            "columns": _cols(
                [
                    ("name", "Job Opening", "Link", "Job Opening"),
                    ("job_title", "Job Title", "Data", None),
                    ("department", "Department", "Link", "Department"),
                    ("designation", "Designation", "Link", "Designation"),
                    ("status", "Status", "Data", None),
                ]
            ),
        }

    elif kind == "salary_dept":
        dept_cond = (
            "e.department is null"
            if value == "Unassigned"
            else f"e.department = {frappe.db.escape(value)}"
        )
        rows = frappe.db.sql(
            f"select e.employee, e.employee_name, e.department, e.designation, e.ctc, round(ifnull(e.ctc,0)/12, 2) as monthly_ctc "
            f"from `tabEmployee` e where e.status = 'Active' and {dept_cond} {emp_cond} order by e.ctc desc limit 20000",
            emp_val,
            as_dict=True,
        )
        return {
            "rows": rows,
            "columns": _cols(
                [
                    ("employee", "Employee", "Link", "Employee"),
                    ("employee_name", "Employee Name", "Data", None),
                    ("department", "Department", "Link", "Department"),
                    ("designation", "Designation", "Link", "Designation"),
                    ("ctc", "Annual CTC", "Currency", None),
                    ("monthly_ctc", "Monthly CTC", "Currency", None),
                ]
            ),
        }

    frappe.throw("Unknown figure")


# ---------------------------------------------------------------------------
# Tab 13: Analytics(AI Ready)
# ---------------------------------------------------------------------------


@frappe.whitelist()
def get_predictive_analytics(filters=None):
    if isinstance(filters, str):
        filters = json.loads(filters or "{}")
        filters = frappe._dict(filters or {})

    emp_cond, emp_val = _where(
        {k: filters.get(k) for k in ("company", "branch", "department")}, "e"
    )

    jo_cols = [
        c for c in ("company", "department") if frappe.db.has_column("Job Opening", c)
    ]
    jr_cols = [
        c
        for c in ("company", "department")
        if frappe.db.has_column("Job Requisition", c)
    ]

    jo_cond, jo_val = _where({k: filters.get(k) for k in jo_cols}, "jo")
    jr_cond, jr_val = _where({k: filters.get(k) for k in jr_cols}, "jr")

    # Filter Job Opening by company via linked Job Requisition if company column is absent on Job Opening
    jo_join = ""
    if "company" not in jo_cols and "company" in jr_cols and filters.get("company"):
        jo_join = "LEFT JOIN `tabJob Requisition` jr_link ON jr_link.name = jo.job_requisition"
        jr_link_cond, jr_link_val = _where(
            {"company": filters.get("company")}, "jr_link"
        )
        jo_cond += jr_link_cond
        jo_val.update(jr_link_val)

    # 1. Likely To Resign Employees
    likely_to_resign = frappe.db.sql(
        f"""
		SELECT
			e.name AS employee,
			e.employee_name,
			e.department,
			e.designation,
			COALESCE(la.lwp_days, 0) AS leave_without_pay_days,
			COALESCE(la.total_leave_days, 0) AS approved_leave_days,
			COALESCE(att.absent_days, 0) AS unplanned_absent_days,
			(COALESCE(la.total_leave_days, 0) + COALESCE(att.absent_days, 0)) AS total_days_away
		FROM `tabEmployee` e
		LEFT JOIN (
			SELECT
				employee,
				SUM(CASE WHEN leave_type = 'Leave Without Pay' THEN total_leave_days ELSE 0 END) AS lwp_days,
				SUM(total_leave_days) AS total_leave_days
			FROM `tabLeave Application`
			WHERE status = 'Approved'
				AND from_date >= DATE_SUB(CURDATE(), INTERVAL 12 MONTH)
			GROUP BY employee
		) la ON la.employee = e.name
		LEFT JOIN (
			SELECT
				employee,
				SUM(CASE WHEN status = 'Half Day' THEN 0.5 ELSE 1 END) AS absent_days
			FROM `tabAttendance`
			WHERE status IN ('Absent', 'Half Day')
				AND attendance_date >= DATE_SUB(CURDATE(), INTERVAL 12 MONTH)
			GROUP BY employee
		) att ON att.employee = e.name
		WHERE e.status = 'Active'
			AND (
					COALESCE(la.lwp_days, 0) >= 3
					AND (COALESCE(la.total_leave_days, 0) + COALESCE(att.absent_days, 0)) >= 10
				)
			{emp_cond}
		ORDER BY
			leave_without_pay_days DESC,
			total_days_away DESC
		LIMIT 20000
		""",
        emp_val,
        as_dict=True,
    )

    # 2. Retirement Forecast (Next 12 Months)
    retirement_count = (
        frappe.db.sql(
            f"""
			SELECT COUNT(e.name)
			FROM `tabEmployee` e
			WHERE e.status = 'Active'
				AND COALESCE(e.date_of_retirement, DATE_ADD(e.date_of_birth, INTERVAL 60 YEAR))
					BETWEEN CURDATE() AND DATE_ADD(CURDATE(), INTERVAL 12 MONTH)
				{emp_cond}
			""",
            emp_val,
        )[0][0]
        or 0
    )

    # 3. Recruitment Forecast (Next 12 Months)
    rec_val = dict(emp_val, **jo_val)
    recruitment_count = (
        frappe.db.sql(
            f"""
			SELECT COALESCE(SUM(headcount_needed), 0) FROM (
			-- 1. Currently Open Job Openings
			SELECT COALESCE(jo.vacancies, 1) AS headcount_needed
			FROM `tabJob Opening` jo
			WHERE jo.status = 'Open' {jo_cond}
   
			UNION ALL

			-- 2. Pending Job Requisitions 
			SELECT COALESCE(jr.no_of_positions, 1) AS headcount_needed
			FROM `tabJob Requisition` jr
			WHERE jr.status = 'Pending'
				AND NOT EXISTS (
					SELECT 1 FROM `tabJob Opening` jo2
					WHERE jo2.job_requisition = jr.name
						AND jo2.status = 'Open'
				)
			{jr_cond}
	
			UNION ALL

			-- 3. Upcoming Resignations / Exits (next 12 months)
			SELECT 1 AS headcount_needed
			FROM `tabEmployee` e
			WHERE e.status = 'Active'
				AND DATE_SUB(e.relieving_date, INTERVAL 1 DAY) BETWEEN CURDATE() AND DATE_ADD(CURDATE(), INTERVAL 12 MONTH)
			{emp_cond}

			UNION ALL

			-- 4. Upcoming Retirements (next 12 months, excluding those already resigning)
			SELECT 1 AS headcount_needed
			FROM `tabEmployee` e
			WHERE e.status = 'Active'
				AND e.relieving_date IS NULL
				AND COALESCE(e.date_of_retirement, DATE_ADD(e.date_of_birth, INTERVAL 60 YEAR))
					BETWEEN CURDATE() AND DATE_ADD(CURDATE(), INTERVAL 12 MONTH)
			{emp_cond}
		) t

			""",
            rec_val,
        )[0][0]
        or 0
    )

    # 4. Salary Budget Forecast (12-Month Projected CTC, Department-wise)
    salary_forecast = frappe.db.sql(
        f"""
		SELECT 
			COALESCE(e.department, 'Unassigned') AS department,
			COUNT(e.name) AS active_employees,
			ROUND(SUM(IFNULL(e.ctc, 0)) / 12, 2) AS current_monthly_ctc,
			ROUND(SUM(IFNULL(e.ctc, 0)), 2) AS predicted_12m_ctc
		FROM `tabEmployee` e
		WHERE e.status = 'Active'
			AND (e.relieving_date IS NULL OR DATE_SUB(e.relieving_date, INTERVAL 1 DAY) > DATE_ADD(CURDATE(), INTERVAL 12 MONTH))
			AND (e.date_of_retirement IS NULL OR e.date_of_retirement > DATE_ADD(CURDATE(), INTERVAL 12 MONTH))
			{emp_cond}
		GROUP BY e.department
		ORDER BY predicted_12m_ctc DESC
		""",
        emp_val,
        as_dict=True,
    )
    total_predicted_ctc = round(
        sum(float(r.get("predicted_12m_ctc") or 0) for r in salary_forecast), 2
    )

    # 5. Attrition Forecast (Next 12 Months)
    attrition_forecast = frappe.db.sql(
        f"""
		SELECT 
			active_count AS current_headcount,
			known_exits AS confirmed_upcoming_exits,
			ROUND(monthly_exit_avg * 12, 0) AS projected_unplanned_exits,
			ROUND(known_exits + (monthly_exit_avg * 12), 0) AS total_forecast_exits,
			ROUND(((known_exits + (monthly_exit_avg * 12)) / NULLIF(active_count, 0)) * 100, 1) AS forecast_attrition_pct
		FROM (
			SELECT 
				(SELECT COUNT(e.name) FROM `tabEmployee` e WHERE e.status = 'Active' {emp_cond}) AS active_count,
				(SELECT COUNT(DISTINCT e.name) 
				FROM `tabEmployee` e
				LEFT JOIN `tabEmployee Resignation` r ON r.employee = e.name
				WHERE e.status = 'Active'
					AND (
						DATE_SUB(e.relieving_date, INTERVAL 1 DAY) BETWEEN CURDATE() AND DATE_ADD(CURDATE(), INTERVAL 12 MONTH)
						OR COALESCE(e.date_of_retirement, DATE_ADD(e.date_of_birth, INTERVAL 60 YEAR)) BETWEEN CURDATE() AND DATE_ADD(CURDATE(), INTERVAL 12 MONTH)
					)
					{emp_cond}) AS known_exits,
				(SELECT COALESCE(COUNT(r.name) / 12.0, 0)
				FROM `tabEmployee Resignation` r
				INNER JOIN `tabEmployee` e ON e.name = r.employee
				WHERE DATE_SUB(e.relieving_date, INTERVAL 1 DAY) BETWEEN DATE_SUB(CURDATE(), INTERVAL 12 MONTH) AND CURDATE()
					{emp_cond}) AS monthly_exit_avg
		) calc
		""",
        emp_val,
        as_dict=True,
    )[0]

    return {
        "likely_to_resign_count": len(likely_to_resign),
        "retirement_forecast_count": int(retirement_count),
        "recruitment_forecast_count": int(recruitment_count),
        "salary_budget_forecast": total_predicted_ctc,
        "forecast_attrition_pct": float(
            attrition_forecast.get("forecast_attrition_pct") or 0
        ),
        "total_forecast_exits": int(
            attrition_forecast.get("total_forecast_exits") or 0
        ),
        "salary_forecast": salary_forecast,
        "attrition_forecast": attrition_forecast,
    }


@frappe.whitelist()
def get_predictive_details(kind, value=None, filters=None):
    if isinstance(filters, str):
        filters = json.loads(filters or "{}")
    filters = frappe._dict(filters or {})

    emp_cond, emp_val = _where(
        {k: filters.get(k) for k in ("company", "branch", "department")}, "e"
    )
    jo_cond, jo_val = _where(
        {k: filters.get(k) for k in ("company", "department")}, "jo"
    )
    limit = 20000

    if kind == "likely_to_resign":
        rows = frappe.db.sql(
            f"""
			SELECT DISTINCT
				e.name, e.employee_name, e.company, e.branch, e.department, e.designation, e.date_of_joining,
				e.relieving_date,
				r.name AS resignation_id
			FROM `tabEmployee` e
			LEFT JOIN `tabEmployee Resignation` r 
				ON r.employee = e.name AND r.docstatus IN (0, 1)
			WHERE e.status = 'Active'
				AND (
					e.relieving_date BETWEEN CURDATE() AND DATE_ADD(CURDATE(), INTERVAL 12 MONTH)
					OR (r.name IS NOT NULL AND e.relieving_date IS NULL)
				)
				{emp_cond}
			ORDER BY e.relieving_date ASC, e.employee_name
			LIMIT {limit}
			""",
            emp_val,
            as_dict=True,
        )
        return {
            "rows": rows,
            "columns": _cols(
                EMP_COLS[:7]
                + [
                    ("relieving_date", "Relieving Date", "Date", None),
                    (
                        "resignation_id",
                        "Resignation ID",
                        "Link",
                        "Employee Resignation",
                    ),
                ]
            ),
        }

    if kind == "retirement_forecast":
        rows = frappe.db.sql(
            f"""
			SELECT e.name, e.employee_name, e.company, e.branch, e.department, e.designation,
				e.date_of_birth,
				COALESCE(e.date_of_retirement, DATE_ADD(e.date_of_birth, INTERVAL 60 YEAR)) AS retirement_date
			FROM `tabEmployee` e
			WHERE e.status = 'Active'
			AND COALESCE(e.date_of_retirement, DATE_ADD(e.date_of_birth, INTERVAL 60 YEAR)) CURDATE() AND DATE_ADD(CURDATE(), INTERVAL 12 MONTH
			{emp_cond}
			ORDER BY retirement_date ASC
			LIMIT {limit}
			""",
            emp_val,
            as_dict=True,
        )
        return {
            "rows": rows,
            "columns": _cols(
                EMP_COLS[:6]
                + [
                    ("date_of_birth", "Date of Birth", "Date", None),
                    ("retirement_date", "Retirement Date", "Date", None),
                ]
            ),
        }

    if kind == "recruitment_forecast":
        rec_val = dict(emp_val, **jo_val)
        rows = frappe.db.sql(
            f"""
			SELECT 'Open Job Opening' AS source, jo.name AS reference, jo.job_title AS title,
				jo.department, jo.designation, COALESCE(jo.planned_vacancies, 1) AS headcount_needed
			FROM `tabJob Opening` jo
			WHERE jo.status = 'Open' {jo_cond}

			UNION ALL

			SELECT 'Scheduled Exit' AS source, e.name AS reference, e.employee_name AS title,
				e.department, e.designation, 1 AS headcount_needed
			FROM `tabEmployee` e
			WHERE e.relieving_date BETWEEN CURDATE() AND DATE_ADD(CURDATE(), INTERVAL 12 MONTH) {emp_cond}

			UNION ALL

			SELECT 'Upcoming Retirement' AS source, e.name AS reference, e.employee_name AS title,
				e.department, e.designation, 1 AS headcount_needed
			FROM `tabEmployee` e
			WHERE e.status = 'Active' AND e.relieving_date IS NULL
			AND COALESCE(e.date_of_retirement, DATE_ADD(e.date_of_birth, INTERVAL 60 YEAR)) BETWEEN CURDATE() AND DATE_ADD(CURDATE(), INTERVAL 12 MONTH)
			{emp_cond}
			LIMIT {limit}
			""",
            rec_val,
            as_dict=True,
        )
        return {
            "rows": rows,
            "columns": _cols(
                [
                    ("source", "Forecast Source", "Data", None),
                    ("reference", "Reference ID", "Data", None),
                    ("title", "Title / Employee", "Data", None),
                    ("department", "Department", "Data", None),
                    ("designation", "Designation", "Data", None),
                    ("headcount_needed", "Headcount Needed", "Int", None),
                ]
            ),
        }

    if kind in ("salary_budget_forecast", "salary_dept"):
        dept_cond = ""
        if kind == "salary_dept":
            dept_cond = (
                "AND (e.department IS NULL OR e.department = '')"
                if value == "Unassigned"
                else f"AND e.department = {frappe.db.escape(value)}"
            )
        rows = frappe.db.sql(
            f"""
			SELECT e.name, e.employee_name, e.company, e.branch, e.department, e.designation,
				e.ctc, ROUND(IFNULL(e.ctc, 0), 2) AS predicted_12m_ctc
			FROM `tabEmployee` e
			WHERE e.status = 'Active'
			AND (e.relieving_date IS NULL OR e.relieving_date  > DATE_ADD(CURDATE(), INTERVAL 12 MONTH))
			AND (e.date_of_retirement IS NULL OR e.date_of_retirement > DATE_ADD(CURDATE(), INTERVAL 12 MONTH))
			{dept_cond} {emp_cond}
			ORDER BY e.ctc DESC
			LIMIT {limit}
			""",
            emp_val,
            as_dict=True,
        )
        return {
            "rows": rows,
            "columns": _cols(
                EMP_COLS[:6]
                + [
                    ("ctc", "Annual CTC", "Currency", None),
                    ("predicted_12m_ctc", "Predicted 12M CTC", "Currency", None),
                ]
            ),
        }

    if kind == "attrition_forecast":
        rows = frappe.db.sql(
            f"""
			SELECT DISTINCT e.name, e.employee_name, e.company, e.branch, e.department, e.designation,
				COALESCE(e.relieving_date, e.date_of_retirement, DATE_ADD(e.date_of_birth, INTERVAL 60 YEAR)) AS expected_exit_date,
				CASE WHEN r.name IS NOT NULL OR e.relieving_date IS NOT NULL THEN 'Confirmed Resignation' ELSE 'Projected Retirement' END AS exit_type
			FROM `tabEmployee` e
			LEFT JOIN `tabEmployee Resignation` r ON r.employee = e.name AND r.docstatus = 1
			WHERE e.status = 'Active'
			AND (
				DATE_SUB(e.relieving_date, INTERVAL 1 DAY) BETWEEN CURDATE() AND DATE_ADD(CURDATE(), INTERVAL 12 MONTH)
				OR COALESCE(e.date_of_retirement, DATE_ADD(e.date_of_birth, INTERVAL 60 YEAR)) BETWEEN CURDATE() AND DATE_ADD(CURDATE(), INTERVAL 12 MONTH)
			)
			{emp_cond}
			ORDER BY expected_exit_date ASC
			LIMIT {limit}
			""",
            emp_val,
            as_dict=True,
        )
        return {
            "rows": rows,
            "columns": _cols(
                EMP_COLS[:6]
                + [
                    ("expected_exit_date", "Expected Exit Date", "Date", None),
                    ("exit_type", "Exit Type", "Data", None),
                ]
            ),
        }

    frappe.throw("Unknown figure")


@frappe.whitelist()
def get_all_companies():
    return frappe.db.sql_list("SELECT name FROM `tabCompany` ORDER BY name ASC")
