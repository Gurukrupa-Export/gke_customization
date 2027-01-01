# Copyright (c) 2025, Your Company and contributors
# For license information, please see license.txt

"""
Branch Stock Summary: where every gram of a raw material actually sits, department-wise.

Quantities come from the Stock Ledger (the same source as the standard Stock
Balance report), except the department "Work Order" and
"Employee WIP" lines for Metal / Diamond / Gemstone / Finding: those are the
weight on Manufacturing Operations (Not Started, resp. WIP with an employee)
whose latest Department IR status is not In-Transit (see get_operation_stock).
The Summary button shows the effect of that on the comparison with Stock Balance. Each warehouse is placed in exactly
one section:

1. Department      - the warehouse's own `department`; else the department of the
                     warehouse's `employee`; else a department whose name the
                     warehouse name starts with (e.g. "Central Scrap" -> Central).
                     Within a department, stock is split by warehouse kind
                     (Raw Material, Manufacturing, Employee WIP, Employee MSL, ...).
2. Supplier / Job Work - warehouses with a `subcontractor`, one row per supplier.
3. Unassigned      - anything that cannot be tied to a department or supplier.

Finished pieces are tracked as Serial Nos of finished items (not as raw
material items). They are shown on the line of the warehouse holding them
(e.g. Tagging FG -> Tagging / Finished Goods, pieces in Central Transit ->
Central / Transit), with their raw material content from each piece's BOM in
the separate "FG Weight (BOM)" / "FG Pure Gold" columns. That BOM weight is not
part of Stock Balance, so it is kept out of Quantity, and the Quantity Grand
Total matches Stock Balance.

Section totals are on the section header row (Dept Total columns); the Grand
Total is Frappe's total row, so Dept Total Qty and Quantity sum to the same.
"""

import json

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate

STOCK_TYPES = [
    ("raw_material", "Raw Material"),
    ("manufacturing", "Work Order"),
    ("employee_wip", "Employee WIP"),
    ("employee_msl", "Employee MSL"),
    ("scrap", "Scrap"),
    ("reserve", "Reserve"),
    ("transit", "Transit"),
    ("finished_goods", "Finished Goods"),
    ("consumables", "Consumables"),
    ("other", "Other Warehouses"),
]

WAREHOUSE_TYPE_TO_STOCK_KEY = {
    "Raw Material": "raw_material",
    "Manufacturing": "manufacturing",
    "Scrap": "scrap",
    "Reserve": "reserve",
    "Transit": "transit",
    "Consumables": "consumables",
    "Finished Goods": "finished_goods",
}

# Finished piece serial numbers that are still physically held by the company.
FINISHED_SERIAL_STATUSES = ("Active", "Reserved")

# Roles that may change the Department filter and view every department (and
# the company-wide Summary). Everyone else is locked to their own department.
DEPARTMENT_ADMIN_ROLES = {
    "System Manager",
    "Manufacturer HOD",
    "Stock Manager",
    "Manufacturing Manager",
}

# Raw Material Type filter value that shows every type one after another.
ALL_RAW_MATERIAL_TYPES = ["Metal", "Diamond", "Gemstone", "Finding", "Alloy", "Other"]

# Manufacturing Operation weight field per raw material type; the department
# Work Order line is taken from operations for these types.
OPERATION_WEIGHT_FIELDS = {
    "Metal": "net_wt",
    "Diamond": "diamond_wt",
    "Gemstone": "gemstone_wt",
    "Finding": "finding_wt",
}

# Raw material types with a Pure Gold weight. Purity is always the "Metal Purity"
# attribute of the raw material item itself (see get_item_purities): the ledger
# item, the items on an operation's MOP Log, or the metal items of a piece's BOM.
PURE_GOLD_TYPES = ("Metal", "Finding")

# MOP Log items whose purity makes up an operation's pure gold, per type.
OPERATION_LOG_ITEMS = {
    "Metal": "M-%",
    "Finding": "F%",
}

# Department lines taken from Manufacturing Operations instead of the Stock
# Ledger, with the operation status that puts the weight on that line.
# Subcontracted WIP operations are with a supplier, not an employee.
OPERATION_STOCK_CONDITIONS = {
    "manufacturing": "mop.status = 'Not Started'",
    "employee_wip": "mop.status = 'WIP' AND mop.for_subcontracting = 0",
}


def get_selected_types(filters):
    """Raw Material Type filter as a list of types. It is a multi-select, so it may
    arrive as a list, a JSON string or a plain string; "All" means every type."""
    value = filters.get("raw_material_type")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            pass
    if isinstance(value, str):
        value = [value]
    value = [v for v in (value or []) if v]
    if "All" in value:
        return list(ALL_RAW_MATERIAL_TYPES)
    return [t for t in ALL_RAW_MATERIAL_TYPES if t in value]


# Columns shown only when the "Show FG Columns" check is ticked.
FG_FIELDS = ("pieces", "fg_weight", "fg_pure_gold")


def show_fg(filters):
    return bool(cint(filters.get("show_fg")))


def execute(filters=None):
    filters = frappe._dict(filters or {})

    if not filters.get("company"):
        frappe.throw(_("Company is required"))
    if not get_selected_types(filters):
        frappe.throw(_("Raw Material Type is required"))

    apply_department_access(filters)
    types = get_selected_types(filters)
    if len(types) > 1:
        return (
            get_multi_type_columns(types, show_fg(filters)),
            get_multi_type_data(filters, types),
        )
    return get_columns(show_fg(filters)), get_data(filters)


# ---------------------------------------------------------------------------
# Department access
# ---------------------------------------------------------------------------


def can_view_all_departments(user=None):
    user = user or frappe.session.user
    return user == "Administrator" or bool(
        DEPARTMENT_ADMIN_ROLES & set(frappe.get_roles(user))
    )


def get_user_department(user=None):
    """The user's session default Department, else their Employee record's."""
    user = user or frappe.session.user
    return frappe.defaults.get_user_default(
        "department", user=user
    ) or frappe.db.get_value(
        "Employee", {"user_id": user, "status": "Active"}, "department"
    )


def apply_department_access(filters):
    """Users without a DEPARTMENT_ADMIN_ROLES role only ever see their own department,
    whatever Department filter the browser sends."""
    if can_view_all_departments():
        return filters
    department = get_user_department()
    if not department:
        frappe.throw(
            _(
                "No Department is set for your user (session default or Employee record)."
            )
        )
    filters["department"] = department
    return filters


@frappe.whitelist()
def get_department_access():
    """For the report page: whether the Department filter can be changed, and the
    department to pre-select."""
    return {
        "can_change": can_view_all_departments(),
        "department": get_user_department(),
    }


def get_columns(with_fg=False):
    columns = get_all_columns()
    if with_fg:
        return columns
    return [c for c in columns if c["fieldname"] not in FG_FIELDS]


def get_all_columns():
    return [
        {
            "fieldname": "section_name",
            "label": _("Section"),
            "fieldtype": "Data",
            "width": 280,
        },
        # Department / group totals sit on the section header row (stock lines
        # leave them blank), so Frappe's total row sums each column exactly once.
        {
            "fieldname": "view_details",
            "label": _("View Details"),
            "fieldtype": "Data",
            "width": 110,
        },
        {
            "fieldname": "quantity",
            "label": _("Quantity"),
            "fieldtype": "Float",
            "width": 150,
            "precision": 3,
        },
        {
            "fieldname": "dept_total_qty",
            "label": _("Dept Total Qty"),
            "fieldtype": "Float",
            "width": 150,
            "precision": 3,
        },
        {
            "fieldname": "pure_gold_weight",
            "label": _("Pure Gold Weight"),
            "fieldtype": "Float",
            "width": 170,
            "precision": 3,
        },
        {
            "fieldname": "dept_total_pure_gold",
            "label": _("Dept Total Pure Gold"),
            "fieldtype": "Float",
            "width": 170,
            "precision": 3,
        },
        {
            "fieldname": "pieces",
            "label": _("FG Pieces"),
            "fieldtype": "Int",
            "width": 90,
        },
        {
            "fieldname": "fg_weight",
            "label": _("FG Weight (BOM)"),
            "fieldtype": "Float",
            "width": 140,
            "precision": 3,
        },
        {
            "fieldname": "fg_pure_gold",
            "label": _("FG Pure Gold"),
            "fieldtype": "Float",
            "width": 130,
            "precision": 3,
        },
    ]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def get_company_abbr(company):
    return frappe.get_cached_value("Company", company, "abbr") or ""


def strip_company_abbr(department, abbr):
    """'Casting - KGJPL' -> 'Casting' (Department names carry the company abbr as suffix)."""
    suffix = f" - {abbr}"
    if abbr and department.endswith(suffix):
        return department[: -len(suffix)].strip()
    return department.strip()


def get_item_groups(raw_material_types):
    # Both the variant ("- V") and template ("- T") groups: template items can't
    # hold stock, but variants created under the "- T" group do. Metal and
    # Finding also include their "Unused/Loose Material" groups.
    item_groups = []
    for rm_type in raw_material_types:
        if rm_type == "Metal":
            item_groups.extend(
                [
                    "Metal - V",
                    "Metal DNU",
                    "Metal - T",
                    "Metal Unused/Loose Material - V",
                    "Metal Unused/Loose Material - T",
                ]
            )
        elif rm_type == "Diamond":
            item_groups.extend(["Diamond - V", "Diamond DNU", "Diamond - T"])
        elif rm_type == "Gemstone":
            item_groups.extend(["Gemstone - V", "Gemstone DNU", "Gemstone - T"])
        elif rm_type == "Finding":
            item_groups.extend(
                [
                    "Finding - V",
                    "Finding DNU",
                    "Finding - T",
                    "Finding Unused/Loose Material - V",
                    "Finding Unused/Loose Material - T",
                ]
            )
        elif rm_type == "Alloy":
            item_groups.extend(["Alloy"])
        elif rm_type == "Other":
            item_groups.extend(
                [
                    "Other Material - V",
                    "Other Material - T",
                    "Other - V",
                    "Other DNU",
                    "Other Material",
                ]
            )
    return item_groups


def get_existing_item_groups(raw_material_type):
    """Item groups for the raw material type that exist on this site, with their
    descendants (Stock Balance also includes child groups)."""
    groups = set()
    for group in get_item_groups([raw_material_type]):
        bounds = frappe.db.get_value("Item Group", group, ["lft", "rgt"])
        if not bounds:
            continue
        groups.update(
            frappe.get_all(
                "Item Group",
                filters={"lft": [">=", bounds[0]], "rgt": ["<=", bounds[1]]},
                pluck="name",
            )
        )
    return sorted(groups)


def get_bom_weight_sql(raw_material_type):
    """Weight of a finished piece, sourced from its BOM, for the raw material type.
    Returns None when the BOM does not record that material's weight."""
    return {
        "Metal": "COALESCE(b.metal_weight, 0)",
        "Diamond": "COALESCE(b.diamond_weight, 0)",
        "Gemstone": "COALESCE(b.gemstone_weight, 0)",
    }.get(raw_material_type)


def get_item_purities(item_codes):
    """{item_code: purity}: the Purity Percentage of each item's "Metal Purity"
    attribute value (e.g. 99.9 -> 100). Items without it are left out, so their
    pure gold is 0."""
    item_codes = list({code for code in item_codes if code})
    if not item_codes:
        return {}

    return {
        item_code: flt(purity)
        for item_code, purity in frappe.db.sql(
            """
            SELECT iva.parent, av.purity_percentage
            FROM `tabItem Variant Attribute` iva
            INNER JOIN `tabAttribute Value` av ON av.name = iva.attribute_value
            WHERE iva.parenttype = 'Item'
              AND iva.attribute = 'Metal Purity'
              AND iva.parent IN %(item_codes)s
            """,
            {"item_codes": item_codes},
        )
    }


def get_pure_gold(weight, purity):
    return flt(weight) * flt(purity) / 100


def get_manufacturer_departments(manufacturer):
    """Departments belonging to a manufacturer: those linked to it on the
    Department master, plus any where its Manufacturing Operations run."""
    return set(
        frappe.db.sql_list(
            """
        SELECT d.name FROM `tabDepartment` d WHERE d.manufacturer = %(manufacturer)s
        UNION
        SELECT DISTINCT mop.department FROM `tabManufacturing Operation` mop
        WHERE mop.manufacturer = %(manufacturer)s AND mop.department IS NOT NULL
        """,
            {"manufacturer": manufacturer},
        )
    )


# ---------------------------------------------------------------------------
# Warehouse classification
# ---------------------------------------------------------------------------


def get_warehouse_map(company, branch=None):
    """Classify every (leaf) warehouse of the company.

    Returns {warehouse: dict(group, key, label, stock_key, department, employee,
    employee_name, supplier_name)} where `group` is 'department',
    'supplier' or 'unassigned' and `key` identifies the row within the group.
    """
    abbr = get_company_abbr(company)
    warehouses = frappe.db.sql(
        """
        SELECT
            w.name, w.warehouse_name, w.warehouse_type, w.department, w.employee,
            w.subcontractor, w.custom_branch,
            e.department as employee_department, e.employee_name,
            s.supplier_name
        FROM `tabWarehouse` w
        LEFT JOIN `tabEmployee` e ON e.name = w.employee
        LEFT JOIN `tabSupplier` s ON s.name = w.subcontractor
        WHERE w.company = %(company)s AND w.is_group = 0
        """,
        {"company": company},
        as_dict=True,
    )

    # Department base names for the name-prefix fallback, longest first so
    # "Diamond Setting" wins over "Diamond".
    departments = frappe.get_all(
        "Department", filters={"company": company, "is_group": 0}, pluck="name"
    )
    prefixes = sorted(
        ((strip_company_abbr(d, abbr).lower() + " ", d) for d in departments),
        key=lambda p: len(p[0]),
        reverse=True,
    )

    def department_from_name(warehouse_name):
        name = (warehouse_name or "").strip().lower()
        for prefix, department in prefixes:
            if name.startswith(prefix):
                return department
        return None

    warehouse_map = {}
    for wh in warehouses:
        # Warehouses tagged to another branch are left out; untagged ones are kept
        # because most employee/supplier warehouses have no branch set.
        if branch and wh.custom_branch and wh.custom_branch != branch:
            continue

        info = frappe._dict(
            warehouse=wh.name,
            employee=wh.employee,
            employee_name=wh.employee_name,
        )

        if wh.subcontractor:
            info.update(
                group="supplier",
                key=wh.subcontractor,
                label=wh.supplier_name or wh.subcontractor,
                stock_key="supplier",
                supplier_name=wh.supplier_name or wh.subcontractor,
            )
            warehouse_map[wh.name] = info
            continue

        department = (
            wh.department
            or wh.employee_department
            or department_from_name(wh.warehouse_name)
        )
        if not department:
            info.update(
                group="unassigned", key=wh.name, label=wh.name, stock_key="unassigned"
            )
            warehouse_map[wh.name] = info
            continue

        if wh.employee:
            stock_key = (
                "employee_wip"
                if wh.warehouse_type == "Manufacturing"
                else "employee_msl"
            )
        else:
            stock_key = WAREHOUSE_TYPE_TO_STOCK_KEY.get(wh.warehouse_type, "other")

        info.update(
            group="department",
            key=department,
            label=strip_company_abbr(department, abbr),
            stock_key=stock_key,
            department=department,
        )
        warehouse_map[wh.name] = info

    return warehouse_map


def get_allowed_departments(filters):
    """None = no department restriction; otherwise the set of allowed departments."""
    allowed = None
    if filters.get("manufacturer"):
        allowed = get_manufacturer_departments(filters.get("manufacturer"))
    if filters.get("department"):
        allowed = (
            {filters.get("department")}
            if allowed is None
            else allowed & {filters.get("department")}
        )
    return allowed


def filter_warehouse_map(warehouse_map, allowed_departments):
    """Apply the manufacturer/department filters. When either is set, only
    department sections are shown (suppliers and unassigned have no department)."""
    if allowed_departments is None:
        return warehouse_map
    return {
        wh: info
        for wh, info in warehouse_map.items()
        if info.group == "department" and info.department in allowed_departments
    }


# ---------------------------------------------------------------------------
# Stock queries
# ---------------------------------------------------------------------------


def get_ledger_balances(company, item_groups, as_on_date, warehouses=None):
    """Balance per (warehouse, item) from the Stock Ledger as on a date."""
    if not item_groups:
        return []

    conditions = ""
    values = {"company": company, "item_groups": item_groups, "as_on_date": as_on_date}
    if warehouses is not None:
        if not warehouses:
            return []
        conditions = " AND sle.warehouse IN %(warehouses)s"
        values["warehouses"] = list(warehouses)

    return frappe.db.sql(
        f"""
        SELECT sle.warehouse, sle.item_code, SUM(sle.actual_qty) as qty
        FROM `tabStock Ledger Entry` sle
        INNER JOIN `tabItem` i ON i.name = sle.item_code
        WHERE sle.company = %(company)s
          AND i.item_group IN %(item_groups)s
          AND sle.posting_date <= %(as_on_date)s
          AND sle.is_cancelled = 0
          AND sle.docstatus < 2
          {conditions}
        GROUP BY sle.warehouse, sle.item_code
        HAVING ABS(SUM(sle.actual_qty)) > 0.0005
        """,
        values,
        as_dict=True,
    )


def get_finished_goods(company, raw_material_type, warehouse_map, serial_detail=False):
    """Finished pieces (Serial Nos) per warehouse with their BOM raw material weight.
    Metal pure gold uses the purity of the BOM's metal items (see
    get_bom_metal_purities). Serial No status is current, so this reflects today
    regardless of As On Date."""
    weight_sql = get_bom_weight_sql(raw_material_type)
    if not weight_sql or not warehouse_map:
        return []

    if serial_detail:
        select = f"""
            sn.name as serial_no, sn.item_code, sn.warehouse, sn.status,
            sn.custom_bom_no as bom, {weight_sql} as qty, 1 as pieces
        """
        group_by = "ORDER BY sn.warehouse, sn.name"
    else:
        select = f"""
            sn.warehouse, sn.custom_bom_no as bom, COUNT(*) as pieces,
            SUM({weight_sql}) as qty
        """
        group_by = "GROUP BY sn.warehouse, sn.custom_bom_no"

    pieces = frappe.db.sql(
        f"""
        SELECT {select}
        FROM `tabSerial No` sn
        LEFT JOIN `tabBOM` b ON b.name = sn.custom_bom_no
        WHERE sn.company = %(company)s
          AND sn.status IN %(statuses)s
          AND sn.warehouse IN %(warehouses)s
          AND COALESCE(sn.custom_bom_no, '') != ''  -- finished pieces; skips serialised consumables
        {group_by}
        """,
        {
            "company": company,
            "statuses": FINISHED_SERIAL_STATUSES,
            "warehouses": list(warehouse_map),
        },
        as_dict=True,
    )

    bom_purities = (
        get_bom_metal_purities({p.bom for p in pieces})
        if raw_material_type == "Metal"
        else {}
    )
    for p in pieces:
        p.pure_gold = get_pure_gold(p.qty, bom_purities.get(p.bom))

    if serial_detail:
        return pieces

    totals = {}
    for p in pieces:
        total = totals.setdefault(
            p.warehouse,
            frappe._dict(warehouse=p.warehouse, pieces=0, qty=0.0, pure_gold=0.0),
        )
        total.pieces += cint(p.pieces)
        total.qty += flt(p.qty)
        total.pure_gold += flt(p.pure_gold)
    return list(totals.values())


def get_bom_metal_purities(boms):
    """{bom: purity}: the weighted purity of each BOM's metal items
    (BOM Metal Detail item_variant), from their item attribute."""
    boms = [bom for bom in boms if bom]
    if not boms:
        return {}

    metals = frappe.db.sql(
        """
        SELECT parent as bom, item_variant, quantity
        FROM `tabBOM Metal Detail`
        WHERE parenttype = 'BOM' AND parent IN %(boms)s
        """,
        {"boms": boms},
        as_dict=True,
    )
    item_purities = get_item_purities(m.item_variant for m in metals)

    weight, pure_gold = {}, {}
    for m in metals:
        weight[m.bom] = weight.get(m.bom, 0.0) + flt(m.quantity)
        pure_gold[m.bom] = pure_gold.get(m.bom, 0.0) + get_pure_gold(
            m.quantity, item_purities.get(m.item_variant)
        )

    return {bom: pure_gold[bom] * 100 / weight[bom] for bom in weight if weight[bom]}


def get_operation_stock(
    company,
    raw_material_type,
    filters,
    stock_key,
    allowed_departments=None,
    department=None,
    detail=False,
    with_pure_gold=True,
):
    """Weight on Manufacturing Operations for a department line (see
    OPERATION_STOCK_CONDITIONS) whose latest Department IR status is not
    In-Transit, on submitted work orders. Every qualifying operation is summed,
    including several of the same work order. Operation status is current, so
    this reflects today regardless of As On Date. Returns per-department totals,
    or operation rows. Pure gold needs each operation's own item purities (see
    set_operation_pure_gold), so Metal / Finding are fetched per operation and
    summed here."""
    weight_field = OPERATION_WEIGHT_FIELDS.get(raw_material_type)
    if not weight_field or stock_key not in OPERATION_STOCK_CONDITIONS:
        return []

    conditions = ""
    values = {"company": company}
    if allowed_departments is not None:
        if not allowed_departments:
            return []
        conditions += " AND mop.department IN %(departments)s"
        values["departments"] = list(allowed_departments)
    if department:
        conditions += " AND mop.department = %(department)s"
        values["department"] = department
    if filters.get("branch"):
        # Work orders without a branch are kept, like untagged warehouses.
        conditions += " AND COALESCE(mwo.branch, '') IN ('', %(branch)s)"
        values["branch"] = filters.get("branch")

    log_items = OPERATION_LOG_ITEMS.get(raw_material_type) if with_pure_gold else None
    if detail or log_items:
        select = f"""
            mop.name as operation_name, mop.manufacturing_work_order, mop.operation,
            mop.department, mop.item_code, mop.department_ir_status, mop.employee, emp.employee_name,
            COALESCE(mop.{weight_field}, 0) as qty, 0.0 as pure_gold
        """
        tail = f"HAVING qty != 0 ORDER BY qty DESC"
    else:
        select = f"""
            mop.department, COUNT(*) as operations,
            SUM(COALESCE(mop.{weight_field}, 0)) as qty, 0.0 as pure_gold
        """
        tail = "GROUP BY mop.department"

    operations = frappe.db.sql(
        f"""
        SELECT {select}
        FROM `tabManufacturing Operation` mop
        INNER JOIN `tabManufacturing Work Order` mwo ON mwo.name = mop.manufacturing_work_order
        LEFT JOIN `tabEmployee` emp ON emp.name = mop.employee
        WHERE mop.company = %(company)s
          AND mwo.docstatus = 1
          AND {OPERATION_STOCK_CONDITIONS[stock_key]}
          AND COALESCE(mop.department_ir_status, '') != 'In-Transit'
          AND COALESCE(mop.department, '') != ''
          {conditions}
        {tail}
        """,
        values,
        as_dict=True,
    )

    if log_items:
        set_operation_pure_gold(operations, log_items)
        if not detail:
            operations = sum_operations_by_department(operations)
    return operations


def set_operation_pure_gold(operations, log_items):
    """Pure gold on each operation: its weight (net_wt / finding_wt) times the
    weighted purity of the items it holds, from their item attribute, on the
    operation's live MOP Log balances (latest row per item and batch, as the
    weight header is built). log_items is the item code LIKE pattern."""
    work_orders = list({op.manufacturing_work_order for op in operations})
    if not work_orders:
        return

    # Filtered on work order: MOP Log is indexed on it, not on the operation.
    logs = frappe.db.sql(
        """
        SELECT manufacturing_operation, item_code, qty
        FROM (
            SELECT
                l.manufacturing_operation, l.item_code,
                l.qty_after_transaction_batch_based as qty,
                ROW_NUMBER() OVER (
                    PARTITION BY l.manufacturing_operation, l.item_code, l.batch_no
                    ORDER BY l.creation DESC
                ) as rn
            FROM `tabMOP Log` l
            WHERE l.is_cancelled = 0
              AND l.item_code LIKE %(log_items)s
              AND l.manufacturing_work_order IN %(work_orders)s
        ) latest
        WHERE rn = 1 AND qty > 0
        """,
        {"work_orders": work_orders, "log_items": log_items},
        as_dict=True,
    )
    item_purities = get_item_purities(log.item_code for log in logs)

    log_weight, log_pure_gold = {}, {}
    for log in logs:
        name = log.manufacturing_operation
        log_weight[name] = log_weight.get(name, 0.0) + flt(log.qty)
        log_pure_gold[name] = log_pure_gold.get(name, 0.0) + get_pure_gold(
            log.qty, item_purities.get(log.item_code)
        )

    for op in operations:
        weight = log_weight.get(op.operation_name)
        op.pure_gold = (
            flt(op.qty) * log_pure_gold[op.operation_name] / weight if weight else 0.0
        )


def sum_operations_by_department(operations):
    totals = {}
    for op in operations:
        total = totals.setdefault(
            op.department,
            frappe._dict(
                department=op.department, operations=0, qty=0.0, pure_gold=0.0
            ),
        )
        total.operations += 1
        total.qty += flt(op.qty)
        total.pure_gold += flt(op.pure_gold)
    return list(totals.values())


def summarise_balances(balances, finished, warehouse_map, with_pure_gold):
    """Accumulate ledger balances and finished pieces into
    {(group, key, stock_key): {qty, pure_gold, pieces, fg_weight, fg_pure_gold, label}}.
    Finished pieces' BOM weight is kept in fg_* and never added to qty."""
    buckets = {}
    item_purities = (
        get_item_purities(row.item_code for row in balances) if with_pure_gold else {}
    )

    def bucket_for(warehouse):
        info = warehouse_map.get(warehouse)
        if not info:
            return None
        return buckets.setdefault(
            (info.group, info.key, info.stock_key),
            {
                "qty": 0.0,
                "pure_gold": 0.0,
                "pieces": 0,
                "fg_weight": 0.0,
                "fg_pure_gold": 0.0,
                "label": info.label,
            },
        )

    for row in balances:
        bucket = bucket_for(row.warehouse)
        if bucket is None:
            continue
        bucket["qty"] += flt(row.qty)
        if with_pure_gold:
            bucket["pure_gold"] += get_pure_gold(
                row.qty, item_purities.get(row.item_code)
            )

    for row in finished:
        bucket = bucket_for(row.warehouse)
        if bucket is None:
            continue
        bucket["fg_weight"] += flt(row.qty)
        bucket["fg_pure_gold"] += flt(row.pure_gold)
        bucket["pieces"] += cint(row.pieces)

    return buckets


def apply_operation_stock(
    buckets, company, raw_material_type, filters, allowed_departments
):
    """Replace the department Work Order / Employee WIP ledger
    balances with the weight on the matching Manufacturing Operations."""
    abbr = get_company_abbr(company)
    for (group, _key, stock_key), bucket in buckets.items():
        if group == "department" and stock_key in OPERATION_STOCK_CONDITIONS:
            bucket["qty"] = bucket["pure_gold"] = 0.0

    for stock_key in OPERATION_STOCK_CONDITIONS:
        for row in get_operation_stock(
            company, raw_material_type, filters, stock_key, allowed_departments
        ):
            add_operation_row(buckets, row, stock_key, abbr)


def add_operation_row(buckets, row, stock_key, abbr):
    bucket = buckets.setdefault(
        ("department", row.department, stock_key),
        {
            "qty": 0.0,
            "pure_gold": 0.0,
            "pieces": 0,
            "fg_weight": 0.0,
            "fg_pure_gold": 0.0,
            "label": strip_company_abbr(row.department, abbr),
        },
    )
    bucket["qty"] += flt(row.qty)
    bucket["pure_gold"] += flt(row.pure_gold)


def has_stock(bucket, with_fg=True):
    return abs(bucket["qty"]) > 0.0005 or (with_fg and bucket["pieces"])


# ---------------------------------------------------------------------------
# Report rows
# ---------------------------------------------------------------------------


def view_button(group, key, stock_key, label, raw_material_type=""):
    return (
        '<button class="btn btn-xs btn-primary view-stock-details" '
        f'data-rm-type="{frappe.utils.escape_html(raw_material_type)}" '
        f'data-group="{frappe.utils.escape_html(group)}" '
        f'data-key="{frappe.utils.escape_html(key)}" '
        f'data-stock-key="{frappe.utils.escape_html(stock_key)}" '
        f'data-label="{frappe.utils.escape_html(label)}">View</button>'
    )


def make_row(
    label,
    indent,
    qty="",
    pure_gold="",
    pieces="",
    fg_weight="",
    fg_pure_gold="",
    button="",
    **flags,
):
    row = {
        "section_name": label,
        "indent": indent,
        "quantity": qty,
        "pure_gold_weight": pure_gold,
        "pieces": pieces,
        "fg_weight": fg_weight,
        "fg_pure_gold": fg_pure_gold,
        "view_details": button,
    }
    row.update(flags)
    return row


def blank_if_zero(value):
    return value if abs(flt(value)) > 0.0005 else ""


def get_data(filters):
    # Several types are handled by get_multi_type_data (see execute).
    return get_type_data(filters, get_selected_types(filters)[0])


def multi_field(rm_type, name):
    return f"{rm_type.lower()}_{name}"


def get_multi_type_columns(types, with_fg=False):
    """Several types (or "All"): the types sit side by side, each with its own
    columns, so weights in different units are never added together. Metal and
    Finding have Pure Gold columns too; the others only quantity."""
    columns = [
        {
            "fieldname": "section_name",
            "label": _("Section"),
            "fieldtype": "Data",
            "width": 280,
        }
    ]
    for t in types:
        columns.append(
            {
                "fieldname": multi_field(t, "view"),
                "label": _("{0} - View").format(_(t)),
                "fieldtype": "Data",
                "width": 90,
            }
        )
        fields = [("quantity", "Quantity"), ("dept_total_qty", "Dept Total Qty")]
        if t in PURE_GOLD_TYPES:
            fields += [
                ("pure_gold_weight", "Pure Gold Weight"),
                ("dept_total_pure_gold", "Dept Total Pure Gold"),
            ]
        if with_fg and get_bom_weight_sql(t):
            # Only Metal, Diamond and Gemstone have a BOM weight; pure gold is Metal only.
            fields += [("pieces", "FG Pieces"), ("fg_weight", "FG Weight (BOM)")]
            if t == "Metal":
                fields.append(("fg_pure_gold", "FG Pure Gold"))
        for name, label in fields:
            columns.append(
                {
                    "fieldname": multi_field(t, name),
                    "label": f"{_(t)} - {_(label)}",
                    "fieldtype": "Int" if name == "pieces" else "Float",
                    "width": 150,
                    "precision": 3,
                }
            )
    return columns


def get_multi_type_data(filters, types):
    """One row per department / stock line, with each type's weights in its own
    columns. Finished-piece (FG) columns are not shown here; pick a single type
    to see them."""
    per_type = {t: get_type_buckets(filters, t) for t in types}

    with_fg = show_fg(filters)

    def has_qty(bucket):
        return has_stock(bucket, with_fg)

    # bucket keys that hold weight in at least one type
    keys = {k for buckets in per_type.values() for k, b in buckets.items() if has_qty(b)}
    labels = {
        k: b["label"] for buckets in per_type.values() for k, b in buckets.items()
    }

    def stock_row(key, indent=1):
        group, name, stock_key = key
        row = {"section_name": labels[key], "indent": indent, "is_stock_type": True}
        return row

    def fill_stock_row(row, key, label):
        group, name, stock_key = key
        for t in types:
            bucket = per_type[t].get(key)
            if not bucket or not has_qty(bucket):
                continue
            row[multi_field(t, "quantity")] = blank_if_zero(bucket["qty"])
            if with_fg and get_bom_weight_sql(t):
                row[multi_field(t, "pieces")] = bucket["pieces"] or ""
                row[multi_field(t, "fg_weight")] = blank_if_zero(bucket["fg_weight"])
                if t == "Metal":
                    row[multi_field(t, "fg_pure_gold")] = blank_if_zero(
                        bucket["fg_pure_gold"]
                    )
            if t in PURE_GOLD_TYPES:
                row[multi_field(t, "pure_gold_weight")] = blank_if_zero(
                    bucket["pure_gold"]
                )
            row[multi_field(t, "view")] = view_button(group, name, stock_key, label, t)

    def header_row(label, section_keys):
        row = {"section_name": label, "indent": 0, "is_department_header": True}
        for t in types:
            buckets = [per_type[t][k] for k in section_keys if k in per_type[t]]
            row[multi_field(t, "dept_total_qty")] = blank_if_zero(
                sum(b["qty"] for b in buckets)
            )
            if t in PURE_GOLD_TYPES:
                row[multi_field(t, "dept_total_pure_gold")] = blank_if_zero(
                    sum(b["pure_gold"] for b in buckets)
                )
        return row

    data = []

    # 1. Departments
    for department in sorted({k[1] for k in keys if k[0] == "department"}):
        label = next(labels[k] for k in keys if k[0] == "department" and k[1] == department)
        section_keys, rows = [], []
        for stock_key, stock_label in STOCK_TYPES:
            key = ("department", department, stock_key)
            if key not in keys:
                continue
            section_keys.append(key)
            row = stock_row(key)
            row["section_name"] = stock_label
            fill_stock_row(row, key, f"{label} - {stock_label}")
            rows.append(row)
        if rows:
            data.append(header_row(label, section_keys))
            data.extend(rows)

    # 2. Supplier / Job Work, 3. Unassigned
    for group, title in (
        ("supplier", _("Supplier / Sub-Contracting")),
        ("unassigned", _("Unassigned Warehouses")),
    ):
        group_keys = sorted((k for k in keys if k[0] == group), key=lambda k: labels[k])
        if not group_keys:
            continue
        data.append(header_row(title, group_keys))
        for key in group_keys:
            row = stock_row(key)
            fill_stock_row(row, key, labels[key])
            data.append(row)

    return data


def get_type_buckets(filters, raw_material_type):
    """Stock buckets {(group, key, stock_key): {...}} of one raw material type,
    with the department / manufacturer / branch filters applied."""
    company = filters.company
    with_pure_gold = raw_material_type in PURE_GOLD_TYPES
    as_on_date = (
        getdate(filters.get("as_on_date")) if filters.get("as_on_date") else getdate()
    )

    warehouse_map = get_warehouse_map(company, filters.get("branch"))
    warehouse_map = filter_warehouse_map(
        warehouse_map, get_allowed_departments(filters)
    )

    item_groups = get_existing_item_groups(raw_material_type)
    balances = get_ledger_balances(
        company, item_groups, as_on_date, warehouses=list(warehouse_map)
    )
    finished = get_finished_goods(company, raw_material_type, warehouse_map)
    buckets = summarise_balances(balances, finished, warehouse_map, with_pure_gold)

    if raw_material_type in OPERATION_WEIGHT_FIELDS:
        apply_operation_stock(
            buckets,
            company,
            raw_material_type,
            filters,
            get_allowed_departments(filters),
        )
    return buckets


def get_type_data(filters, raw_material_type, indent_offset=0):
    buckets = get_type_buckets(filters, raw_material_type)

    # No total rows in the data: the section total goes on the header row's
    # Dept Total columns and the Grand Total is Frappe's total row (add_total_row),
    # which recalculates on column filters/sorting.
    data = []

    def amounts(values):
        return dict(
            qty=blank_if_zero(values["qty"]),
            pure_gold=blank_if_zero(values["pure_gold"]),
            pieces=values["pieces"] or "",
            fg_weight=blank_if_zero(values["fg_weight"]),
            fg_pure_gold=blank_if_zero(values["fg_pure_gold"]),
        )

    def stock_row(label, bucket, button):
        return make_row(
            label,
            1 + indent_offset,
            button=button,
            is_stock_type=True,
            **amounts(bucket),
        )

    def header_row(label, section_buckets):
        row = make_row(label, indent_offset, is_department_header=True)
        row["dept_total_qty"] = blank_if_zero(sum(b["qty"] for b in section_buckets))
        row["dept_total_pure_gold"] = blank_if_zero(
            sum(b["pure_gold"] for b in section_buckets)
        )
        return row

    # 1. Departments
    departments = sorted(
        {key for (group, key, _sk) in buckets if group == "department"}
    )
    for department in departments:
        label = next(
            b["label"]
            for (g, k, _sk), b in buckets.items()
            if g == "department" and k == department
        )
        rows = []
        dept_buckets = []
        for stock_key, stock_label in STOCK_TYPES:
            bucket = buckets.get(("department", department, stock_key))
            if not bucket or not has_stock(bucket, show_fg(filters)):
                continue
            dept_buckets.append(bucket)
            rows.append(
                stock_row(
                    stock_label,
                    bucket,
                    view_button(
                        "department",
                        department,
                        stock_key,
                        f"{label} - {stock_label}",
                        raw_material_type if indent_offset else "",
                    ),
                )
            )
        if not rows:
            continue
        data.append(header_row(label, dept_buckets))
        data.extend(rows)

    # 2. Supplier / Job Work, 3. Unassigned
    for group, title in (
        ("supplier", _("Supplier / Sub-Contracting")),
        ("unassigned", _("Unassigned Warehouses")),
    ):
        group_buckets = sorted(
            (
                (key, bucket)
                for (g, key, _sk), bucket in buckets.items()
                if g == group and has_stock(bucket, show_fg(filters))
            ),
            key=lambda kb: -kb[1]["qty"],
        )
        if not group_buckets:
            continue
        data.append(header_row(title, [bucket for _key, bucket in group_buckets]))
        for key, bucket in group_buckets:
            data.append(
                stock_row(
                    bucket["label"],
                    bucket,
                    view_button(
                        group,
                        key,
                        group,
                        bucket["label"],
                        raw_material_type if indent_offset else "",
                    ),
                )
            )

    return data


# ---------------------------------------------------------------------------
# Whitelisted endpoints
# ---------------------------------------------------------------------------


@frappe.whitelist()
def get_stock_details(group, key, stock_key, filters, rm_type=None):
    """Rows behind one report line: item-wise balances per warehouse (with the
    employee holding it) plus any finished pieces (serial-wise) in those warehouses."""
    filters = frappe._dict(json.loads(filters) if isinstance(filters, str) else filters)
    apply_department_access(filters)
    types = get_selected_types(filters)
    if rm_type:
        filters["raw_material_type"] = rm_type
    elif len(types) == 1:
        filters["raw_material_type"] = types[0]
    else:
        frappe.throw(_("Select a Raw Material Type to view details."))
    if not can_view_all_departments() and not (
        group == "department" and key == filters.department
    ):
        frappe.throw(
            _("You can only view details of your own department."),
            frappe.PermissionError,
        )

    company = filters.company
    raw_material_type = filters.raw_material_type
    as_on_date = (
        getdate(filters.get("as_on_date")) if filters.get("as_on_date") else getdate()
    )

    if (
        group == "department"
        and stock_key in OPERATION_STOCK_CONDITIONS
        and raw_material_type in OPERATION_WEIGHT_FIELDS
    ):
        operations = get_operation_stock(
            company, raw_material_type, filters, stock_key, department=key, detail=True
        )
        rows = []
        for op in operations:
            row = {
                "Manufacturing Operation": op.operation_name,
                "Work Order": op.manufacturing_work_order,
            }
            if stock_key == "employee_wip":
                row["Employee"] = (
                    f"{op.employee_name or ''} ({op.employee})" if op.employee else ""
                )
            row.update(
                {
                    "Operation": op.operation,
                    "Item Code": op.item_code,
                    "Department IR Status": op.department_ir_status or "",
                    "Weight": flt(op.qty, 3),
                }
            )
            if raw_material_type in PURE_GOLD_TYPES:
                row["Pure Gold Weight"] = flt(op.pure_gold, 3)
            rows.append(row)
        return rows

    warehouse_map = get_warehouse_map(company, filters.get("branch"))

    selected = {
        wh: info
        for wh, info in warehouse_map.items()
        if info.group == group and info.key == key and info.stock_key == stock_key
    }
    balances = get_ledger_balances(
        company,
        get_existing_item_groups(raw_material_type),
        as_on_date,
        warehouses=list(selected),
    )

    pieces = get_finished_goods(
        company, raw_material_type, selected, serial_detail=True
    )

    with_pure_gold = raw_material_type in PURE_GOLD_TYPES
    item_purities = (
        get_item_purities(b.item_code for b in balances) if with_pure_gold else {}
    )
    show_employee = group == "department" and stock_key in (
        "employee_wip",
        "employee_msl",
    )

    def detail_row(warehouse, item_code, serial_no, qty, pure_gold):
        info = selected[warehouse]
        row = {"Warehouse": warehouse}
        if show_employee:
            row["Employee"] = f"{info.employee_name or ''} ({info.employee})"
        row["Item Code"] = item_code
        if pieces:
            row["Serial No"] = serial_no
        row["Weight"] = flt(qty, 3)
        if with_pure_gold:
            row["Pure Gold Weight"] = flt(pure_gold, 3)
        return row

    rows = [
        detail_row(
            b.warehouse,
            b.item_code,
            "",
            b.qty,
            get_pure_gold(b.qty, item_purities.get(b.item_code)),
        )
        for b in sorted(balances, key=lambda r: (r.warehouse, -flt(r.qty)))
    ]
    rows += [
        detail_row(p.warehouse, p.item_code, p.serial_no, p.qty, p.pure_gold)
        for p in pieces
    ]
    return rows


@frappe.whitelist()
def get_summary_comparison(filters):
    """Compares the report's Grand Total for the whole company (department,
    manufacturer and branch filters ignored, as Stock Balance has none of them)
    with the standard Stock Balance report for the same item groups. The finished
    pieces' BOM weight is split out, as Stock Balance does not contain it."""
    filters = frappe._dict(
        json.loads(filters) if isinstance(filters, str) else (filters or {})
    )

    if not filters.get("company"):
        frappe.throw(_("Company is required"))
    types = get_selected_types(filters)
    if not types:
        frappe.throw(_("Raw Material Type is required"))
    if len(types) != 1:
        frappe.throw(_("Select a single Raw Material Type to view the Summary."))
    filters["raw_material_type"] = types[0]
    if not can_view_all_departments():
        frappe.throw(
            _(
                "The Summary covers the whole company and is only available to {0}."
            ).format(", ".join(sorted(DEPARTMENT_ADMIN_ROLES))),
            frappe.PermissionError,
        )

    company = filters.company
    raw_material_type = filters.raw_material_type
    as_on_date = (
        getdate(filters.get("as_on_date")) if filters.get("as_on_date") else getdate()
    )

    warehouse_map = get_warehouse_map(company)
    item_groups = get_existing_item_groups(raw_material_type)
    balances = get_ledger_balances(company, item_groups, as_on_date)

    sections = {"department": 0.0, "supplier": 0.0, "unassigned": 0.0}
    unassigned_rows = {}
    for row in balances:
        info = warehouse_map.get(row.warehouse)
        group = info.group if info else "unassigned"
        sections[group] += flt(row.qty)
        if group == "unassigned":
            unassigned_rows[row.warehouse] = unassigned_rows.get(
                row.warehouse, 0.0
            ) + flt(row.qty)
    ledger_total = sum(sections.values())

    # Work Order / Employee WIP lines: ledger balance replaced by operations.
    uses_operations = raw_material_type in OPERATION_WEIGHT_FIELDS
    operation_lines = {}
    for stock_key in OPERATION_STOCK_CONDITIONS:
        ledger_qty = sum(
            flt(row.qty)
            for row in balances
            if (info := warehouse_map.get(row.warehouse))
            and info.group == "department"
            and info.stock_key == stock_key
        )
        operations_qty = (
            sum(
                flt(r.qty)
                for r in get_operation_stock(
                    company,
                    raw_material_type,
                    frappe._dict(),
                    stock_key,
                    with_pure_gold=False,
                )
            )
            if uses_operations
            else ledger_qty
        )
        operation_lines[stock_key] = {
            "ledger_qty": ledger_qty,
            "operations_qty": operations_qty,
        }
    report_total = ledger_total + sum(
        v["operations_qty"] - v["ledger_qty"] for v in operation_lines.values()
    )

    from erpnext.stock.report.stock_balance.stock_balance import (
        execute as stock_balance_execute,
    )

    stock_balance_qty = 0.0
    # Only top-level groups: Stock Balance includes descendants itself.
    for item_group in [
        g
        for g in get_item_groups([raw_material_type])
        if frappe.db.exists("Item Group", g)
    ]:
        _columns, sb_data = stock_balance_execute(
            frappe._dict(
                {
                    "company": company,
                    "from_date": "2000-01-01",
                    "to_date": as_on_date,
                    "item_group": item_group,
                }
            )
        )
        for row in sb_data:
            stock_balance_qty += flt(row.get("bal_qty") or 0)

    finished = get_finished_goods(company, raw_material_type, warehouse_map)
    finished_qty = sum(flt(r.qty) for r in finished)

    return {
        "company": company,
        "as_on_date": str(as_on_date),
        "raw_material_type": raw_material_type,
        "department_qty": sections["department"],
        "supplier_qty": sections["supplier"],
        "unassigned_qty": sections["unassigned"],
        "unassigned_breakdown": [
            {"warehouse": wh, "qty": qty}
            for wh, qty in sorted(unassigned_rows.items(), key=lambda kv: -kv[1])
            if abs(qty) > 0.0005
        ],
        "ledger_total": ledger_total,
        "uses_operations": uses_operations,
        "ledger_mfg_qty": operation_lines["manufacturing"]["ledger_qty"],
        "operations_mfg_qty": operation_lines["manufacturing"]["operations_qty"],
        "ledger_emp_wip_qty": operation_lines["employee_wip"]["ledger_qty"],
        "operations_emp_wip_qty": operation_lines["employee_wip"]["operations_qty"],
        "finished_goods_qty": finished_qty,
        "finished_goods_pieces": sum(cint(r.pieces) for r in finished),
        "report_total": report_total,
        "stock_balance_qty": stock_balance_qty,
        "difference": stock_balance_qty - ledger_total,
    }


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def department_query(doctype, txt, searchfield, start, page_len, filters):
    """Department filter options: departments of the selected company that hold
    stock warehouses (directly or through their employees), narrowed by manufacturer."""
    company = filters.get("company")
    if not company:
        return []

    warehouse_map = get_warehouse_map(company, filters.get("branch"))
    departments = {
        info.department for info in warehouse_map.values() if info.group == "department"
    }
    if not can_view_all_departments():
        departments &= {get_user_department()}
    if filters.get("manufacturer"):
        departments &= get_manufacturer_departments(filters.get("manufacturer"))

    departments = sorted(d for d in departments if not txt or txt.lower() in d.lower())
    return [[d] for d in departments[cint(start) : cint(start) + cint(page_len)]]
