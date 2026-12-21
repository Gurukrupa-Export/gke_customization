# Copyright (c) 2026, Gurukrupa Export and contributors
# For license information, please see license.txt

import frappe
from frappe import _

LOSS_ENTRY_TYPE = "Process Loss"


def execute(filters: dict | None = None):
	"""Loss detail based on submitted Stock Entries of type 'Process Loss'.

	- Stock Entry with a Manufacturing Operation -> "Operation Loss"
	- Stock Entry without a Manufacturing Operation -> "Tree Loss"
	"""
	filters = frappe._dict(filters or {})
	return get_columns(), get_data(filters)


def get_columns() -> list[dict]:
	return [
		{"label": _("Stock Entry"), "fieldname": "stock_entry", "fieldtype": "Link", "options": "Stock Entry", "width": 160},
		{"label": _("Posting Date"), "fieldname": "posting_date", "fieldtype": "Date", "width": 100},
		{"label": _("Loss Type"), "fieldname": "loss_type", "fieldtype": "Data", "width": 110},
		{"label": _("Manufacturing Operation"), "fieldname": "manufacturing_operation", "fieldtype": "Link", "options": "Manufacturing Operation", "width": 180},
		{"label": _("Department"), "fieldname": "department", "fieldtype": "Link", "options": "Department", "width": 140},
		{"label": _("Employee"), "fieldname": "employee", "fieldtype": "Link", "options": "Employee", "width": 130},
		{"label": _("Item Code"), "fieldname": "item_code", "fieldtype": "Link", "options": "Item", "width": 150},
		{"label": _("Target Warehouse"), "fieldname": "target_warehouse", "fieldtype": "Link", "options": "Warehouse", "width": 160},
		{"label": _("Qty"), "fieldname": "qty", "fieldtype": "Float", "width": 90},
	]


def get_data(filters) -> list[dict]:
	conditions = [
		"se.docstatus = 1",
		"se.stock_entry_type = %(entry_type)s",
		"IFNULL(sed.t_warehouse, '') != ''",
	]
	values = {"entry_type": LOSS_ENTRY_TYPE}

	if filters.get("company"):
		conditions.append("se.company = %(company)s")
		values["company"] = filters.company
	if filters.get("from_date"):
		conditions.append("se.posting_date >= %(from_date)s")
		values["from_date"] = filters.from_date
	if filters.get("to_date"):
		conditions.append("se.posting_date <= %(to_date)s")
		values["to_date"] = filters.to_date
	if filters.get("department"):
		conditions.append("se.department = %(department)s")
		values["department"] = filters.department
	if filters.get("employee"):
		conditions.append("se.employee = %(employee)s")
		values["employee"] = filters.employee
	if filters.get("manufacturing_operation"):
		conditions.append("se.manufacturing_operation = %(manufacturing_operation)s")
		values["manufacturing_operation"] = filters.manufacturing_operation

	has_operation = "IFNULL(se.manufacturing_operation, '') != ''"
	if filters.get("loss_type") == "Operation Loss":
		conditions.append(has_operation)
	elif filters.get("loss_type") == "Tree Loss":
		conditions.append(f"NOT ({has_operation})")

	return frappe.db.sql(
		f"""
		SELECT
			se.name AS stock_entry,
			se.posting_date,
			IF({has_operation}, 'Operation Loss', 'Tree Loss') AS loss_type,
			se.manufacturing_operation,
			se.department,
			se.employee,
			sed.item_code,
			sed.t_warehouse AS target_warehouse,
			sed.qty
		FROM `tabStock Entry` se
		INNER JOIN `tabStock Entry Detail` sed ON sed.parent = se.name
		WHERE {" AND ".join(conditions)}
		ORDER BY se.posting_date DESC, se.name DESC, sed.idx
		""",
		values,
		as_dict=True,
	)
