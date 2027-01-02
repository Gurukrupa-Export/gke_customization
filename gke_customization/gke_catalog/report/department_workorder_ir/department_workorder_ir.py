# Copyright (c) 2026, Gurukrupa Export and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import flt


def execute(filters=None):
    filters = filters or {}

    columns = get_columns()
    data = get_data(filters)
    data = add_department_ir_totals(data)  # 1st: needs department_ir intact
    # data = apply_grouping(data)      # 2nd: blank repeated header fields

    return columns, data


def get_columns():
    return [
        {
            "label": _("Department IR"),
            "fieldname": "department_ir",
            "fieldtype": "Data",
            "width": 180,
        },
        {
            "label": _("Trans Date"),
            "fieldname": "trans_date",
            "fieldtype": "Date",
            "width": 100,
        },
        {
            "label": _("Trans Time"),
            "fieldname": "trans_time",
            "fieldtype": "Data",
            "width": 100,
        },
        {
            "label": _("Manufacturing Work Order"),
            "fieldname": "manufacturing_work_order",
            "fieldtype": "Link",
            "options": "Manufacturing Work Order",
            "width": 200,
        },
        {
            "label": _("Parent Manufacturing Order"),
            "fieldname": "parent_manufacturing_order",
            "fieldtype": "Link",
            "options": "Parent Manufacturing Order",
            "width": 200,
        },
        {
            "label": _("Ref Customer"),
            "fieldname": "ref_customer_code",
            "fieldtype": "Link",
            "options": "Customer",
            "width": 130,
        },
        {
            "label": _("Is Finding MWO"),
            "fieldname": "mwo_is_finding",
            "fieldtype": "Data",
        },
        {
            "label": _("From Dept"),
            "fieldname": "from_department",
            "fieldtype": "Link",
            "options": "Department",
            "width": 130,
        },
        {
            "label": _("From Mgr"),
            "fieldname": "from_manager",
            "fieldtype": "Data",
            "width": 110,
        },
        {
            "label": _("To Dept"),
            "fieldname": "to_department",
            "fieldtype": "Link",
            "options": "Department",
            "width": 130,
        },
        {
            "label": _("To Mgr"),
            "fieldname": "to_manager",
            "fieldtype": "Data",
            "width": 110,
        },
        # {"label": _("Transporter"), "fieldname": "transporter", "fieldtype": "Data", "width": 100},
        {
            "label": _("Issue Confirm"),
            "fieldname": "issue_confirm",
            "fieldtype": "Data",
            "width": 100,
        },
        {
            "label": _("Receive Confirm"),
            "fieldname": "receive_confirm",
            "fieldtype": "Data",
            "width": 110,
        },
        # {"label": _("Jangad Lock Date"), "fieldname": "jangad_lock_date", "fieldtype": "Data", "width": 130},
        # {"label": _("Jangad Lock Time"), "fieldname": "jangad_lock_time", "fieldtype": "Data", "width": 130},
        # {"label": _("Jangad Lock"), "fieldname": "jangad_lock", "fieldtype": "Data", "width": 100},
        {
            "label": _("Item Code"),
            "fieldname": "item_code",
            "fieldtype": "Link",
            "options": "Item",
            "width": 130,
        },
        # {"label": _("Sample No"), "fieldname": "sample_no", "fieldtype": "Data", "width": 120},
        {
            "label": _("Category"),
            "fieldname": "category",
            "fieldtype": "Data",
            "width": 120,
        },
        {
            "label": _("Gold Wt"),
            "fieldname": "metal_wt",
            "fieldtype": "Float",
            "width": 100,
        },
        {
            "label": _("Finding Wt"),
            "fieldname": "finding_wt",
            "fieldtype": "Float",
            "width": 120,
        },
        {
            "label": _("Metal Wt"),
            "fieldname": "total_metal_wt",
            "fieldtype": "Float",
            "width": 130,
        },
        {
            "label": _("Diamond Wt"),
            "fieldname": "dia_wt",
            "fieldtype": "Float",
            "width": 100,
        },
        {
            "label": _("Gemstone Wt"),
            "fieldname": "gemstone_wt",
            "fieldtype": "Float",
            "width": 120,
        },
        {
            "label": _("Other Wt"),
            "fieldname": "other_wt",
            "fieldtype": "Float",
            "width": 100,
        },
        {
            "label": _("Gross Wt"),
            "fieldname": "gross_wt",
            "fieldtype": "Float",
            "width": 100,
        },
        {
            "label": _("Diamond Pcs"),
            "fieldname": "pcs",
            "fieldtype": "Int",
            "width": 80,
        },
        {
            "label": _("Status"),
            "fieldname": "status",
            "fieldtype": "Data",
            "width": 110,
        },
        {
            "label": _("Issue Employee"),
            "fieldname": "issue_employee",
            "fieldtype": "Data",
            "width": 130,
        },
        {
            "label": _("Receive Employee"),
            "fieldname": "receive_employee",
            "fieldtype": "Data",
            "width": 130,
        },
        {
            "label": _("Issue Date"),
            "fieldname": "issue_date",
            "fieldtype": "Date",
            "width": 100,
        },
        {
            "label": _("Receive Date"),
            "fieldname": "receive_date",
            "fieldtype": "Date",
            "width": 120,
        },
        {"label": _("Type"), "fieldname": "type", "fieldtype": "Data", "width": 90},
    ]


def get_data(filters):
    conditions = []
    query_filters = {}

    if filters.get("company"):
        conditions.append("dir.company = %(company)s")
        query_filters["company"] = filters.get("company")

    if filters.get("branch") and frappe.db.has_column("Department IR", "branch"):
        conditions.append("dir.branch = %(branch)s")
        query_filters["branch"] = filters.get("branch")

    if filters.get("department_ir"):
        conditions.append("dir.name LIKE %(department_ir)s")
        query_filters["department_ir"] = f"%{filters.get('department_ir')}%"

    if filters.get("from_dept"):
        conditions.append("""
            CASE
                WHEN dir.type = 'Issue' THEN dir.current_department
                WHEN dir.type = 'Receive' THEN dir.previous_department
            END = %(from_dept)s
        """)
        query_filters["from_dept"] = filters.get("from_dept")

    if filters.get("to_dept"):
        conditions.append("""
            CASE
                WHEN dir.type = 'Issue' THEN dir.next_department
                WHEN dir.type = 'Receive' THEN dir.current_department
            END = %(to_dept)s
        """)
        query_filters["to_dept"] = filters.get("to_dept")

    if filters.get("from_manager"):
        conditions.append("""
            EXISTS (
                SELECT 1 FROM `tabEmployee` e
                WHERE e.department = CASE
                        WHEN dir.type = 'Issue' THEN dir.current_department
                        WHEN dir.type = 'Receive' THEN dir.previous_department
                    END
                AND e.designation IN ('Manager', 'Senior Manager')
                AND e.name = %(from_manager)s
            )
        """)
        query_filters["from_manager"] = filters.get("from_manager")

    if filters.get("to_manager"):
        conditions.append("""
            EXISTS (
                SELECT 1 FROM `tabEmployee` e
                WHERE e.department = CASE
                        WHEN dir.type = 'Issue' THEN dir.next_department
                        WHEN dir.type = 'Receive' THEN dir.current_department
                    END
                AND e.designation IN ('Manager', 'Senior Manager')
                AND e.name = %(to_manager)s
            )
        """)
        query_filters["to_manager"] = filters.get("to_manager")

    if filters.get("item_code"):
        conditions.append("mwo.item_code = %(item_code)s")
        query_filters["item_code"] = filters.get("item_code")

    if filters.get("sample_no"):
        conditions.append("item.variant_of = %(sample_no)s")
        query_filters["sample_no"] = filters.get("sample_no")

    if filters.get("category"):
        conditions.append("mwo.item_category = %(category)s")
        query_filters["category"] = filters.get("category")

    if filters.get("status"):
        conditions.append("dir.type = %(status)s")
        query_filters["status"] = filters.get("status")

    if filters.get("from_date"):
        conditions.append("DATE(dir.date_time) >= %(from_date)s")
        query_filters["from_date"] = filters.get("from_date")

    if filters.get("to_date"):
        conditions.append("DATE(dir.date_time) <= %(to_date)s")
        query_filters["to_date"] = filters.get("to_date")

    if filters.get("is_finding_mwo"):
        conditions.append("IFNULL(mwo.is_finding_mwo, 0) = %(is_finding_mwo)s")
        query_filters["is_finding_mwo"] = (
            1 if filters.get("is_finding_mwo") == "Yes" else 0
        )

    condition_sql = ""
    if conditions:
        condition_sql = " AND " + " AND ".join(conditions)

    data = frappe.db.sql(
        f"""
        SELECT
            DATE(dir.date_time) AS trans_date,
            DATE_FORMAT(dir.date_time, '%%h:%%i %%p') AS trans_time,
            REPLACE(dir.name, 'Department-IR-', '') AS department_ir,
            /* From Department */
            CASE
                WHEN dir.type = 'Issue' THEN dir.current_department
                WHEN dir.type = 'Receive' THEN dir.previous_department
            END AS from_department,
            /* From Manager */
            (
                SELECT e.employee_name
                FROM `tabEmployee` e
                WHERE e.department =
                    CASE
                        WHEN dir.type = 'Issue' THEN dir.current_department
                        WHEN dir.type = 'Receive' THEN dir.previous_department
                    END
                AND e.designation IN ('Manager', 'Senior Manager')
                ORDER BY
                    CASE
                        WHEN e.designation = 'Manager' THEN 1
                        WHEN e.designation = 'Senior Manager' THEN 2
                    END
                LIMIT 1
            ) AS from_manager,
            /* To Department */
            CASE
                WHEN dir.type = 'Issue' THEN dir.next_department
                WHEN dir.type = 'Receive' THEN dir.current_department
            END AS to_department,
            /* To Manager */
            (
                SELECT e.employee_name
                FROM `tabEmployee` e
                WHERE e.department =
                    CASE
                        WHEN dir.type = 'Issue' THEN dir.next_department
                        WHEN dir.type = 'Receive' THEN dir.current_department
                    END
                AND e.designation IN ('Manager', 'Senior Manager')
                ORDER BY
                    CASE
                        WHEN e.designation = 'Manager' THEN 1
                        WHEN e.designation = 'Senior Manager' THEN 2
                    END
                LIMIT 1
            ) AS to_manager,
            '' AS transporter,  
            CASE
                WHEN dir.type = 'Issue' THEN 'Yes'
                WHEN IFNULL(dir.receive_against, '') != '' THEN 'Yes'
                ELSE ''
            END AS issue_confirm,
            CASE
                WHEN dir.type = 'Receive' THEN 'Yes'
                WHEN EXISTS (
                    SELECT 1
                    FROM `tabDepartment IR` p
                    WHERE p.receive_against = dir.name
                      AND p.type = 'Receive'
                      AND p.docstatus < 2
                ) THEN 'Yes'
                ELSE 'No'
            END AS receive_confirm,
            '' AS jangad_lock_date,
            '' AS jangad_lock_time,
            '' AS jangad_lock,
            mwo.item_code AS item_code,
            item.variant_of AS sample_no,
            mwo.item_category AS category,
            diro.net_wt as metal_wt,
            diro.finding_wt AS finding_wt,
            (diro.net_wt + diro.finding_wt) AS total_metal_wt,
            diro.diamond_wt AS dia_wt,
            diro.gemstone_wt AS gemstone_wt,
            diro.other_wt AS other_wt,
            diro.gross_wt,
            diro.diamond_pcs AS pcs,
            (CASE WHEN mwo.is_finding_mwo=1 THEN 'Yes' ELSE 'No' END) AS mwo_is_finding,
            CASE
                WHEN dir.type = 'Issue' THEN 'Issued'
                WHEN dir.type = 'Receive' THEN 'Received'
            END AS status,
            /* Issue Employee */
            CASE
                WHEN dir.type = 'Issue' THEN issue_user.full_name
                ELSE (
                    SELECT u.full_name
                    FROM `tabDepartment IR` p
                    JOIN `tabUser` u ON u.name = p.owner
                    WHERE p.name = dir.receive_against
                    LIMIT 1
                )
            END AS issue_employee,

            /* Receive Employee */
            CASE
                WHEN dir.type = 'Receive' THEN receive_user.full_name
                ELSE (
                    SELECT GROUP_CONCAT(DISTINCT u.full_name SEPARATOR ', ')
                    FROM `tabDepartment IR` p
                    JOIN `tabUser` u ON u.name = p.owner
                    WHERE p.receive_against = dir.name
                      AND p.type = 'Receive'
                      AND p.docstatus < 2
                )
            END AS receive_employee,
            /* Issue Date */
            CASE
                WHEN dir.type = 'Issue' THEN DATE(dir.date_time)
                ELSE (
                    
                    SELECT DATE(p.date_time)
                    FROM `tabDepartment IR` p
                    WHERE p.name = dir.receive_against
                    LIMIT 1
                )
            END AS issue_date,
            /* Receive Date */
            CASE
                WHEN dir.type = 'Receive' THEN DATE(dir.date_time)
                ELSE (
                    SELECT DATE(MAX(p.date_time))
                    FROM `tabDepartment IR` p
                    WHERE p.receive_against = dir.name
                    AND p.type = 'Receive'
                    AND p.docstatus < 2
                    LIMIT 1
                )
            END AS receive_date,
            dir.type,
            diro.manufacturing_work_order,
            pmo.ref_customer AS ref_customer_code,
            pmo.name AS parent_manufacturing_order

        FROM `tabDepartment IR` dir
        LEFT JOIN `tabDepartment IR Operation` diro
            ON diro.parent = dir.name
        LEFT JOIN `tabManufacturing Work Order` mwo
            ON mwo.name = diro.manufacturing_work_order
        LEFT JOIN `tabManufacturing Operation` mo 
            ON mwo.manufacturing_operation = mo.name
        LEFT JOIN `tabParent Manufacturing Order` pmo 
            ON mwo.manufacturing_order = pmo.name
        LEFT JOIN `tabItem` item
            ON item.name = mwo.item_code
        LEFT JOIN `tabUser` issue_user
            ON issue_user.name = CASE
                                    WHEN dir.type = 'Issue' THEN dir.owner
                                 END
        LEFT JOIN `tabUser` receive_user
            ON receive_user.name = CASE
                                      WHEN dir.type = 'Receive' THEN dir.owner
                                   END
        WHERE dir.docstatus < 2
        {condition_sql}
        ORDER BY dir.date_time DESC, dir.name, diro.idx
    """.format(condition_sql=condition_sql),
        query_filters,
        as_dict=True,
    )

    return data


# Department IR-level totals are inserted after each Department IR's detail rows, so that the report can display a total row for each Department IR group.
def add_department_ir_totals(data):
    num_fields = [
        "metal_wt",
        "dia_wt",
        "gemstone_wt",
        "other_wt",
        "gross_wt",
        "pcs",
        "finding_wt",
    ]
    result = []

    def make_total(rows_, label=""):
        mwo_count = len(
            {
                r.get("manufacturing_work_order")
                for r in rows_
                if r.get("manufacturing_work_order")
            }
        )
        pmo_count = len(
            {
                r.get("parent_manufacturing_order")
                for r in rows_
                if r.get("parent_manufacturing_order")
            }
        )

        total = {
            "department_ir": label,
            "manufacturing_work_order": f"MWO: {mwo_count}",
            "parent_manufacturing_order": f"PMO: {pmo_count}",
            "jangad_total": 1,
            "bold": 1,
            "is_subtotal": 1,
            "indent": 0,
        }
        for f in num_fields:
            total[f] = None  # standard total ignores this
            total[f + "_sub"] = flt(
                sum(flt(r.get(f)) for r in rows_), 3
            )  # shown by formatter
        return total

    def flush(current, rows):
        if not rows:
            return
        # parent row first (built before department_ir is blanked on the children)
        result.append(make_total(rows, label=current))
        for r in rows:
            r["indent"] = 1
            r["department_ir"] = ""
            result.append(r)

    current, rows = None, []
    for row in data:
        if row["department_ir"] != current:
            flush(current, rows)
            current, rows = row["department_ir"], []
        rows.append(row)
    flush(current, rows)

    return result


# def apply_grouping(data):
#     group_fields = [
#         "trans_date", "trans_time", "department_ir",
#         "from_department", "from_manager",
#         "to_department", "to_manager",
#         "issue_confirm", "receive_confirm",
#         "issue_employee", "receive_employee",
#     ]
#     last_department_ir = None

#     for row in data:
#         if row.get("jangad_total"):
#             last_department_ir = None
#             continue
#         if row.get("department_ir") == last_department_ir:
#             for field in group_fields:
#                 row[field] = ""
#         else:
#             last_department_ir = row.get("department_ir")
#     return data
