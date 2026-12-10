# Copyright (c) 2026, Gurukrupa Export and contributors
# For license information, please see license.txt

import frappe
import json
from frappe import _

# Fields users can move between Fields / Rows / Columns (columns of `tabManufacturing Work Order`).
# Only these names are ever put into SQL. Keep the same list in PIVOT_FIELDS in the .js.
FIELDS = {
    "item_category": {"label": "Item Category", "default": "No Category", "width": 200},
    "setting_type": {"label": "Setting Type", "default": "", "width": 120},
    "sub_setting_type": {"label": "Sub Setting Type", "default": "No Setting Type", "width": 160},
    "customer": {"label": "Customer", "default": "No Customer", "width": 160},
    "department": {"label": "Department", "default": "No Department", "width": 160},
    "manufacturer": {"label": "Manufacturer", "default": "No Manufacturer", "width": 160},
    "branch": {"label": "Branch", "default": "No Branch", "width": 160},
    "company": {"label": "Company", "default": "No Company", "width": 160},
}

DEFAULT_ROWS = ["item_category", "setting_type", "sub_setting_type"]
DEFAULT_COLS = ["department"]
DEFAULT_SUBTOTAL = "first"      # same as the original report
# MAX_COLUMNS = 60                           # stop if the column fields give too many columns

# three exclusions
BASE_WHERE = """
    IFNULL(mwo.is_finding_mwo, 0) = 0
    AND IFNULL(mwo.has_split_mwo, 0) = 0
    AND IFNULL(mwo.for_fg, 0) = 0
"""

def execute(filters=None):
    filters = filters or {}
    
    col_fields = get_col_fields(filters)
    row_fields = get_row_fields(filters, col_fields)
    col_values = get_active_columns(filters, col_fields)
    return (
        get_columns(row_fields, col_fields, col_values),
        get_data(filters, row_fields, col_fields, col_values),
    )


@frappe.whitelist()
def get_setting_type_options():
    return frappe.db.sql(
        """
        SELECT DISTINCT i.sub_setting_type
        FROM `tabItem` i
        WHERE IFNULL(i.sub_setting_type, '') != ''
        ORDER BY i.sub_setting_type
        """,
        as_dict=True,
    )
    
# ---------------------------------------------------------------- pivot layout

def parse_fields(value):
    keys = [k for k in (value or "").split(",") if k in FIELDS]
    return list(dict.fromkeys(keys))          # de-duplicate, keep order


def get_col_fields(filters):
    return parse_fields(filters.get("column_fields")) or list(DEFAULT_COLS)


def get_row_fields(filters, col_fields):
    rows = [k for k in parse_fields(filters.get("row_fields")) if k not in col_fields]
    if not rows:
        rows = [k for k in DEFAULT_ROWS if k not in col_fields]
    if not rows:
        rows = [k for k in FIELDS if k not in col_fields][:1]
    return rows


def get_subtotal_field(filters, row_fields):
    value = filters.get("subtotal_by")
    if value is None:                          # filter never set: original behaviour
        value = DEFAULT_SUBTOTAL
    if value == "none" or len(row_fields) < 2:                          # filter set to "none"
        return []
    return [0]    # "none" or unknown = no subtotals


def short_label(field, value):
    if field == "department" and " - " in value:
        return value.rsplit(" - ", 1)[0].strip()
    return value


# ---------------------------------------------------------------- columns

def get_active_columns(filters, col_fields):
    """Distinct combinations of the column fields (departments by default)."""

    conditions, values = get_conditions(filters)
    
    sel, grp, order = [], [], []
    for i, f in enumerate(col_fields):
        raw = f"IFNULL(mwo.`{f}`, '')"
        values[f"cdef_{i}"] = FIELDS[f]["default"]
        sel += [f"{raw} AS c_raw_{i}", f"COALESCE(NULLIF({raw}, ''), %(cdef_{i})s) AS c_val_{i}"]
        grp += [f"c_raw_{i}", f"c_val_{i}"]
        order.append(f"c_val_{i}")

    # as in the original report: departments without a value are skipped
    extra = " AND IFNULL(mwo.department, '') != ''" if "department" in col_fields else ""


    query = f"""
        SELECT {", ".join(sel)}
        FROM `tabManufacturing Work Order` mwo
        WHERE {BASE_WHERE}
            {extra}
            {conditions}
        GROUP BY {", ".join(grp)}
        HAVING COUNT(DISTINCT mwo.manufacturing_order) > 0
        ORDER BY {", ".join(order)}
    """

    rows = frappe.db.sql(query, values, as_dict=True)
     # if len(rows) > MAX_COLUMNS:
    #     frappe.throw(
    #         _("The chosen column fields give {0} columns (limit {1}). "
    #           "Move a field to Rows or add a filter.").format(len(rows), MAX_COLUMNS)
    #     )

    out, used = [], set()
    for i, r in enumerate(rows):
        vals = [r[f"c_val_{j}"] for j in range(len(col_fields))]
        key = "c_" + frappe.scrub(" ".join(vals))
        if key in used:                        # two values scrubbing to the same key
            key = f"{key}_{i}"
        used.add(key)
        out.append({
            "key": key,
            "vals": vals,
            "raws": {f: r[f"c_raw_{j}"] for j, f in enumerate(col_fields)},
        })
    return out


def get_columns(row_fields, col_fields, col_values):
    columns = [
        {
            "label": _(FIELDS[f]["label"]),
            "fieldname": f,
            "fieldtype": "Data",
            "width": FIELDS[f]["width"],
        }
        for f in row_fields
    ]

    level_labels = [FIELDS[f]["label"] for f in col_fields]

    for cv in col_values:
        levels = [short_label(f, v) for f, v in zip(col_fields, cv["vals"])]
        columns.append(
            {
                "label": _(" / ".join(levels)),       # flat label (fallback grid)
                "fieldname": cv["key"],
                "fieldtype": "Int",
                "width": 160,
                "col_raw": cv["raws"],                # {field: raw value}, used by the drill-down
                "col_fields": list(col_fields),       # used by the grouped header view
                "col_levels": levels,                 # one display value per column field
                "col_level_labels": level_labels,     # field names, shown in a caption
            }
        )

    columns.append(
        {
            "label": _("Row Total"),
            "fieldname": "row_total",
            "fieldtype": "Int",
            "width": 120,
        }
    )

    return columns


# ---------------------------------------------------------------- data

def get_data(filters, row_fields, col_fields, col_values):
    conditions, values = get_conditions(filters)

    select_cols, group_cols, order_cols = [], [], []
    for f in row_fields:
        raw = f"IFNULL(mwo.`{f}`, '')"
        values[f"default_{f}"] = FIELDS[f]["default"]
        select_cols += [f"{raw} AS `r_{f}`", f"COALESCE(NULLIF({raw}, ''), %(default_{f})s) AS `v_{f}`"]
        group_cols += [f"`r_{f}`", f"`v_{f}`"]
        order_cols.append(f"`v_{f}`")

    for i, f in enumerate(col_fields):
        raw = f"IFNULL(mwo.`{f}`, '')"
        values[f"cdef_{i}"] = FIELDS[f]["default"]
        select_cols += [f"{raw} AS cr_{i}", f"COALESCE(NULLIF({raw}, ''), %(cdef_{i})s) AS cv_{i}"]
        group_cols += [f"cr_{i}", f"cv_{i}"]

    query = f"""
        SELECT
            {", ".join(select_cols)},
            COUNT(DISTINCT mwo.manufacturing_order) AS qty
        FROM `tabManufacturing Work Order` mwo
        WHERE {BASE_WHERE}
            {conditions}
        GROUP BY {", ".join(group_cols)}
        ORDER BY {", ".join(order_cols)}
    """

    raw_data = frappe.db.sql(query, values, as_dict=True)

    col_by_vals = {tuple(cv["vals"]): cv["key"] for cv in col_values}
    col_keys = list(col_by_vals.values())
    zero = {k: 0 for k in col_keys}

    detail_map = {}
    grand_total = dict(zero)
    grand_row_total = 0

    for row in raw_data:
        ckey = col_by_vals.get(tuple(row[f"cv_{i}"] for i in range(len(col_fields))))
        if not ckey:
            continue
        qty = row["qty"] or 0

        detail_key = tuple(row[f"v_{f}"] for f in row_fields)      # every row field is in the key


        if detail_key not in detail_map:
            detail_map[detail_key] = {
                **{f: row[f"v_{f}"] for f in row_fields},
                "_raw": {f: row[f"r_{f}"] for f in row_fields},    # raw values for drill-down
                "bold": 0,
                "is_total": 0,
                "is_grand_total": 0,
                "row_total": 0,
                **zero,
            }
        detail_map[detail_key][ckey] += qty
        detail_map[detail_key]["row_total"] += qty

        grand_total[ckey] += qty
        grand_row_total += qty

    details = list(detail_map.values())

    # subtotals by the first Rows field 
    levels = get_subtotal_field(filters, row_fields)
    rows = []
    if levels:
        n = len(row_fields)
        details.sort(key=lambda d: tuple((str(d[f]).casefold(), str(d[f])) for f in row_fields))

        def new_subtotal(level, d):
            sub = {
                **{f: "" for f in row_fields},
                "bold": 1,
                "is_total": 1,
                "is_grand_total": 0,
                "row_total": 0,
                 **zero,
            }
            for i in range(level):                       # keep the parent values for context
                sub[row_fields[i]] = d[row_fields[i]]
            sub[row_fields[level]] = f"{d[row_fields[level]]} Total"
            return sub

        open_groups = {}                                 # level -> running subtotal row
        prev = None
        for d in details:
            if prev is None:
                changed = 0
            else:                                        # first row field whose value changed
                changed = next((i for i, f in enumerate(row_fields) if d[f] != prev[f]), n)

            # close the groups that ended (innermost first), then open the new ones
            for level in sorted((l for l in open_groups if l >= changed), reverse=True):
                rows.append(open_groups.pop(level))
            for level in levels:
                if level >= changed:
                    open_groups[level] = new_subtotal(level, d)

            rows.append(d)
            for sub in open_groups.values():
                for k in col_keys:
                    sub[k] += d[k]
                sub["row_total"] += d["row_total"]
            prev = d

        for level in sorted(open_groups, reverse=True):
            rows.append(open_groups.pop(level))
    else:
        rows = details

    rows.append( 
            {
                **{f: "" for f in row_fields},
                row_fields[0]: "Grand Total",
                "bold": 1,
                "is_total": 0,
                "is_grand_total": 1,
                "row_total": grand_row_total,
                **grand_total,
            }
    )

    return rows

def get_conditions(filters):
    conditions = ""
    values = {}

    default_company = frappe.defaults.get_user_default("Company")
    if default_company:
        conditions += " AND mwo.company = %(company)s"
        values["company"] = default_company

    if filters.get("item_category"):
        conditions += " AND mwo.item_category = %(item_category)s"
        values["item_category"] = filters["item_category"]

    if filters.get("setting_type"):
        conditions += " AND mwo.setting_type = %(setting_type)s"
        values["setting_type"] = filters["setting_type"]

    if filters.get("sub_setting_type"):
        conditions += " AND mwo.sub_setting_type = %(sub_setting_type)s"
        values["sub_setting_type"] = filters["sub_setting_type"]
        
    if filters.get("customer"):
        conditions += " AND mwo.customer = %(customer)s"
        values["customer"] = filters["customer"]
        
    if filters.get("department"):
        conditions += " AND mwo.department = %(department)s"
        values["department"] = filters["department"]


    return conditions, values

#---------------------------------------------------------------- drill-down
#The .js calls this when a number is clicked (mos_show_details).

def first_column(doctype, candidates):
    for col in candidates:
        if frappe.db.has_column(doctype, col):
            return col
    return None



def field_condition(field, raw, param, values):
    """Condition for one clicked row/column value. `field` must be whitelisted."""
    if field not in FIELDS:
        return ""
    if raw in (None, ""):
        return f" AND IFNULL(mwo.`{field}`, '') = ''"
    values[param] = raw
    return f" AND mwo.`{field}` = %({param})s"


def as_dict(value):
    if isinstance(value, str):
        try:
            value = json.loads(value or "{}")
        except ValueError:
            return None
    return value if isinstance(value, dict) else None


@frappe.whitelist()
def get_details(filters, col_raw=None, row_raw=None):
    """Orders behind the clicked cell, for the details dialog."""
    if isinstance(filters, str):
        filters = json.loads(filters)
    filters = frappe._dict(filters or {})

    conditions, values = get_conditions(filters)

    for i, (f, v) in enumerate((as_dict(row_raw) or {}).items()):
        conditions += field_condition(f, v, f"d_row_{i}", values)
    for i, (f, v) in enumerate((as_dict(col_raw) or {}).items()):
        conditions += field_condition(f, v, f"d_col_{i}", values)

    due_col = first_column("Order", ["delivery_date", "due_date"])
    due_expr = f"ord.{due_col}" if due_col else "NULL"

    item_col = first_column("Parent Manufacturing Order", ["item_code", "item"])
    if item_col:
        item_expr = f"pmo.{item_col}"
    else:
        mwo_item = first_column("Manufacturing Work Order", ["item_code", "item"])
        item_expr = f"mwo.{mwo_item}" if mwo_item else "NULL"

    query = f"""
        SELECT DISTINCT
            mwo.manufacturing_order AS pmo,
            {due_expr} AS due_date,
            {item_expr} AS item_code,
            pmo.order_form_id AS order_no,
            COALESCE(DATE(ord.order_date), pmo.order_form_date) AS order_date
        FROM `tabManufacturing Work Order` mwo
        LEFT JOIN `tabParent Manufacturing Order` pmo ON pmo.name = mwo.manufacturing_order
        LEFT JOIN `tabOrder` ord ON ord.name = pmo.order_form_id
        WHERE {BASE_WHERE}
            {conditions}
        ORDER BY due_date, order_no
    """

    return frappe.db.sql(query, values, as_dict=True)