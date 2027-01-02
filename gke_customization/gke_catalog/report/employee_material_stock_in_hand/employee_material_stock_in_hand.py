# Copyright (c) 2026, Gurukrupa Export and contributors
# For license information, please see license.txt

"""Employee Material Stock In Hand — ledger based.

Source of truth: Stock Ledger Entry of every warehouse that belongs to an
employee. Whatever sits in those warehouses is the material in the employee's
hand, so   Issued - Received - Loss = Pending   always ties to the ledger.

  Issued    material that came IN from outside the employee's own warehouses
            (also positive stock-reconciliation corrections)
  Received  material that went OUT (returned, handed over, consumed in a
            "Manufacture" entry, negative reconciliation corrections)
  Loss      "Process Loss" Stock Entry (net)
  Internal  moves between two warehouses of the same employee: ignored (nets 0)

MWO / MOP / Employee IR come from the Stock Entry. Rows with no MWO are shown
under "Untagged" so totals always tie out.
"""

import frappe
from frappe import _
from frappe.utils import flt, getdate, nowdate

PRECISION = 3

MATERIALS = [
    "Gold",
    "Silver",
    "Other Metal",
    "Diamond",
    "Gemstone",
    "Finding",
    "Other",
]


def execute(filters=None):
    filters = frappe._dict(filters or {})
    return get_columns(), get_summary_data(filters)


def get_columns():
    def num(label, fieldname, width=105, precision=PRECISION):
        return {
            "label": _(label),
            "fieldname": fieldname,
            "fieldtype": "Float",
            "width": width,
            "precision": precision,
        }

    return [
        {"label": _("Employee"), "fieldname": "employee", "fieldtype": "Link", "options": "Employee", "width": 110},
        {"label": _("Employee Name"), "fieldname": "employee_name", "fieldtype": "Data", "width": 160},
        {"label": _("Material"), "fieldname": "material", "fieldtype": "Data", "width": 100},
        num("Issued", "issued"),
        num("Received", "received"),
        num("Loss", "loss"),
        num("Pending (In Hand)", "pending", 130),
        {"label": _("UOM"), "fieldname": "uom", "fieldtype": "Data", "width": 60},
        num("Pending Pcs", "pending_pcs", 100, 0),
        {"label": _("Details"), "fieldname": "details", "fieldtype": "HTML", "width": 90},
    ]


# ── LEDGER BASE QUERY ─────────────────────────────────────────────────────────

_MATERIAL_SQL = """
    CASE
        WHEN sle.item_code LIKE 'M-G-%%' THEN 'Gold'
        WHEN sle.item_code LIKE 'M-S-%%' THEN 'Silver'
        WHEN sle.item_code LIKE 'M-%%'   THEN 'Other Metal'
        WHEN sle.item_code LIKE 'D-%%'   THEN 'Diamond'
        WHEN sle.item_code LIKE 'G-%%'   THEN 'Gemstone'
        WHEN sle.item_code LIKE 'F-%%'   THEN 'Finding'
        ELSE 'Other'
    END
"""


def _base_sql(filters):
    """Return (sql, values): one row per Stock Ledger Entry of an employee
    warehouse, classified into txn_type, with MWO / MOP / Employee IR."""
    conditions = ["sle.is_cancelled = 0"]
    values = {}

    if filters.get("employee"):
        conditions.append("w.employee = %(employee)s")
        values["employee"] = filters["employee"]
    if filters.get("department"):
        conditions.append("emp.department = %(department)s")
        values["department"] = filters["department"]
    if filters.get("to_date"):
        conditions.append("sle.posting_date <= %(to_date)s")
        values["to_date"] = filters["to_date"]

    sql = f"""
        SELECT
            sle.name                AS sle_name,
            sle.posting_date        AS posting_date,
            sle.posting_time        AS posting_time,
            sle.creation            AS creation,
            sle.voucher_type        AS voucher_type,
            sle.voucher_no          AS voucher_no,
            sle.item_code           AS item_code,
            sle.actual_qty          AS qty,
            sle.warehouse           AS warehouse,
            w.employee              AS employee,
            emp.employee_name       AS employee_name,
            emp.department          AS department,
            itm.stock_uom           AS uom,
            {_MATERIAL_SQL}         AS material,
            se.stock_entry_type     AS stock_entry_type,
            se.employee_ir          AS employee_ir,
            COALESCE(NULLIF(d.custom_manufacturing_work_order, ''),
                     NULLIF(se.manufacturing_work_order, ''))  AS mwo,
            COALESCE(NULLIF(d.manufacturing_operation, ''),
                     NULLIF(se.manufacturing_operation, ''))   AS mop,
            COALESCE(NULLIF(d.custom_parent_manufacturing_order, ''),
                     NULLIF(se.manufacturing_order, ''),
                     NULLIF(mw.manufacturing_order, ''))        AS pmo,
            (CASE WHEN sle.actual_qty > 0 THEN 1 ELSE -1 END)
                * COALESCE(d.pcs, 0)                           AS pcs,
            (CASE WHEN sle.actual_qty > 0 THEN d.s_warehouse
                  ELSE d.t_warehouse END)                      AS counterpart,
            CASE
                WHEN se.stock_entry_type = 'Process Loss'      THEN 'Loss'
                WHEN sle.voucher_type = 'Stock Entry'
                     AND cw.employee IS NOT NULL
                     AND cw.employee = w.employee              THEN 'Internal'
                WHEN sle.actual_qty > 0                        THEN 'Issued'
                ELSE 'Received'
            END                                                AS txn_type
        FROM `tabStock Ledger Entry` sle
        JOIN `tabWarehouse` w
            ON w.name = sle.warehouse
           AND w.employee IS NOT NULL AND w.employee != ''
        LEFT JOIN `tabEmployee` emp ON emp.name = w.employee
        LEFT JOIN `tabItem` itm ON itm.name = sle.item_code
        LEFT JOIN `tabStock Entry` se
            ON sle.voucher_type = 'Stock Entry' AND se.name = sle.voucher_no
        LEFT JOIN `tabStock Entry Detail` d
            ON d.name = sle.voucher_detail_no
        LEFT JOIN `tabManufacturing Work Order` mw
            ON mw.name = COALESCE(NULLIF(d.custom_manufacturing_work_order, ''),
                                  NULLIF(se.manufacturing_work_order, ''))
        LEFT JOIN `tabWarehouse` cw
            ON cw.name = (CASE WHEN sle.actual_qty > 0 THEN d.s_warehouse
                               ELSE d.t_warehouse END)
        WHERE {" AND ".join(conditions)}
    """
    return sql, values


def _aggregate_select(group_cols):
    return f"""
        SELECT
            {group_cols},
            MIN(t.uom) AS uom,
            SUM(CASE WHEN t.txn_type = 'Issued'   THEN t.qty ELSE 0 END)  AS issued,
            -SUM(CASE WHEN t.txn_type = 'Received' THEN t.qty ELSE 0 END) AS received,
            -SUM(CASE WHEN t.txn_type = 'Loss'     THEN t.qty ELSE 0 END) AS loss,
            SUM(t.qty)                                                    AS pending,
            SUM(t.pcs)                                                    AS pending_pcs
    """


def _wrap(base_sql):
    return f"({base_sql}) t"


_NUM_KEYS = ("issued", "received", "loss", "pending")


def _clean(row):
    for k in _NUM_KEYS:
        row[k] = flt(row.get(k), PRECISION)
    row["pending_pcs"] = flt(row.get("pending_pcs"), 0)
    return row


def _is_zero(row):
    return all(abs(row[k]) < 0.0005 for k in _NUM_KEYS) and not row["pending_pcs"]


def _date(v):
    return str(getdate(v)) if v else None


# ── SUMMARY: one row per employee x material ─────────────────────────────────

def get_summary_data(filters):
    values_in = {"to_date": _date(filters.get("to_date")) or nowdate()}
    base, values = _base_sql({**filters, "to_date": values_in["to_date"]})
    values.update(values_in)

    material_cond = ""
    if filters.get("material"):
        material_cond = "WHERE t.material = %(material)s"
        values["material"] = filters["material"]

    rows = frappe.db.sql(
        f"""
        {_aggregate_select("t.employee, t.employee_name, t.material")}
        FROM {_wrap(base)}
        {material_cond}
        GROUP BY t.employee, t.employee_name, t.material
        ORDER BY t.employee_name, t.material
        """,
        values,
        as_dict=True,
    )

    out = []
    for row in rows:
        _clean(row)
        if _is_zero(row):
            continue
        if filters.get("only_pending") and abs(row["pending"]) < 0.0005 and not row["pending_pcs"]:
            continue
        esc = frappe.utils.escape_html
        row["details"] = (
            '<button class="btn btn-xs btn-primary ir-detail-btn"'
            f' data-employee="{esc(row["employee"])}"'
            f' data-empname="{esc(row["employee_name"] or "")}"'
            f' data-material="{esc(row["material"])}"'
            ' style="white-space:nowrap"><i class="fa fa-list"></i> View</button>'
        )
        out.append(row)
    return out


# ── WHITELISTED API – detail dialog ──────────────────────────────────────────

def _entry_id(r):
    return r.get("employee_ir") or r.get("voucher_no")


@frappe.whitelist()
def get_employee_details(employee, material, to_date=None):
    """One row per Issue entry (Employee IR / Stock Entry) for one employee x material.

    Return / consumption / loss entries are matched to an Issue by the same MOP
    (else the same MWO), oldest issue first (FIFO). There is no Receive->Issue
    link stored in the data, so this matching is the best available."""
    if not employee or not material:
        frappe.throw(_("Employee and Material are required"))

    to_date = _date(to_date) or nowdate()
    base, values = _base_sql({"employee": employee, "to_date": to_date})
    values["material"] = material
    txns = frappe.db.sql(
        f"""SELECT t.* FROM ({base}) t
            WHERE t.material = %(material)s AND t.txn_type != 'Internal'
            ORDER BY t.posting_date, t.posting_time, t.creation""",
        values,
        as_dict=True,
    )

    # 1. one issue line per (entry, mop/mwo)
    issues, issue_by_key = [], {}
    for t in txns:
        if t.txn_type != "Issued":
            continue
        k = (_entry_id(t), t.mop or t.mwo or "")
        line = issue_by_key.get(k)
        if not line:
            line = issue_by_key[k] = {
                "issue_id": _entry_id(t), "is_ir": 1 if t.employee_ir else 0,
                "date": str(t.posting_date), "pmo": t.pmo, "mwo": t.mwo, "mop": t.mop,
                "uom": t.uom, "issued": 0.0, "received": 0.0, "loss": 0.0, "pcs": 0.0,
                "recv": {}, "lossd": {}, "_left": 0.0,
            }
            issues.append(line)
        line["issued"] = line["issued"] + t.qty
        line["_left"] = line["_left"] + t.qty
        line["pcs"] = line["pcs"] + (t.pcs or 0)
        line["pmo"] = line["pmo"] or t.pmo
        line["mwo"] = line["mwo"] or t.mwo

    by_mop, by_mwo = {}, {}
    for line in issues:
        if line["mop"]:
            by_mop.setdefault(line["mop"], []).append(line)
        if line["mwo"]:
            by_mwo.setdefault(line["mwo"], []).append(line)

    # 2. match every outflow (Received / Used / Loss) to issue lines
    unmatched = {}
    for t in txns:
        if t.txn_type == "Issued":
            continue
        qty = -t.qty
        field, ids = ("loss", "lossd") if t.txn_type == "Loss" else ("received", "recv")
        cands = by_mop.get(t.mop) or by_mwo.get(t.mwo) or []
        eid = _entry_id(t)
        if not cands:
            u = unmatched.setdefault(
                (eid, field),
                {"issue_id": None, "is_ir": 0, "date": str(t.posting_date), "pmo": t.pmo, "mwo": t.mwo,
                 "mop": t.mop, "uom": t.uom, "issued": 0.0, "received": 0.0, "loss": 0.0, "pcs": 0.0,
                 "recv": {}, "lossd": {}},
            )
            u[field] = u[field] + qty
            u["pcs"] = u["pcs"] + (t.pcs or 0)
            u[ids][eid] = u[ids].get(eid, 0) + qty
            continue
        remaining = qty
        for line in cands:
            if remaining <= 0.0000001:
                break
            take = min(remaining, max(line["_left"], 0))
            if take > 0:
                line[field] = line[field] + take
                line["_left"] = line["_left"] - take
                line[ids][eid] = line[ids].get(eid, 0) + take
                remaining = remaining - take
        if remaining > 0.0000001:           # more went out than issued: put on newest issue
            last = cands[-1]
            last[field] = last[field] + remaining
            last["_left"] = last["_left"] - remaining
            last[ids][eid] = last[ids].get(eid, 0) + remaining

    pmos = {r["pmo"] for r in issues + list(unmatched.values()) if r["pmo"]}
    pmo_item = {}
    if pmos:
        pmo_item = dict(frappe.db.sql(
            "SELECT name, item_code FROM `tabParent Manufacturing Order` WHERE name IN %(n)s",
            {"n": list(pmos)}))

    out = []
    for r in issues + list(unmatched.values()):
        r["pending"] = flt(r["issued"] - r["received"] - r["loss"], PRECISION)
        for k in ("issued", "received", "loss"):
            r[k] = flt(r[k], PRECISION)
        r["pending_pcs"] = flt(r.pop("pcs"), 0)
        r.pop("_left", None)
        if all(abs(r[k]) < 0.0005 for k in ("issued", "received", "loss", "pending")):
            continue
        r["pmo_item"] = pmo_item.get(r["pmo"]) if r["pmo"] else None
        r["recv_ids"] = [{"id": k, "qty": flt(v, PRECISION)} for k, v in r.pop("recv").items()]
        r["loss_ids"] = [{"id": k, "qty": flt(v, PRECISION)} for k, v in r.pop("lossd").items()]
        out.append(r)

    out.sort(key=lambda r: (r["issue_id"] is None, r["date"], r["issue_id"] or ""))
    totals = {k: flt(sum(r[k] for r in out), PRECISION) for k in ("issued", "received", "loss", "pending")}
    return {"rows": out, "totals": totals}
