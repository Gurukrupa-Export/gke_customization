# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

from collections import defaultdict

import frappe
from frappe import _
from frappe.query_builder.functions import Sum
from frappe.utils import flt, get_datetime, today


def execute(filters=None):
	columns, data = [], []
	data = get_data(filters)
	columns = get_columns(filters)
	return columns, data


def get_columns(filters):
	columns = [
		{
			"label": _("Item Code"),
			"fieldname": "item_code",
			"fieldtype": "Link",
			"options": "Item",
			"width": 200,
		}
	]

	if filters.show_item_name:
		columns.append(
			{
				"label": _("Item Name"),
				"fieldname": "item_name",
				"fieldtype": "Link",
				"options": "Item",
				"width": 200,
			}
		)

	columns.extend(
		[
			{
				"label": _("Warehouse"),
				"fieldname": "warehouse",
				"fieldtype": "Link",
				"options": "Warehouse",
				"width": 200,
			},
			{
				"label": _("Batch No"),
				"fieldname": "batch_no",
				"fieldtype": "Link",
				"width": 150,
				"options": "Batch",
			},
			{
				"label": _("Source Document Type"),
				"fieldname": "reference_doctype",
				"fieldtype": "Data",
				"width": 180,
			},
			{
				"label": _("Source Document Name"),
				"fieldname": "reference_name",
				"fieldtype": "Dynamic Link",
				"options": "reference_doctype",
				"width": 200,
			},
			{
				"label": _("Expiry Date"),
				"fieldname": "expiry_date",
				"fieldtype": "Date",
				"width": 120,
			},
			{	"label": _("Balance Qty"),
    			"fieldname": "balance_qty",
       			"fieldtype": "Float",
          		"width": 150
            },
			{
				"label": _("Rate"),
				"fieldname": "incoming_rate",
				"fieldtype": "Currency",
				"width": 120,
        	},
			{
				"label": _("Value"),
				"fieldname": "value",
				"fieldtype": "Currency",
				"width": 150,
			},
			{
				"label": _("Invoice Done"),
				"fieldname": "invoice_done",
				"fieldtype": "Check",
				"width": 100,
			},
			{
				"label": _("Status"),
				"fieldname": "batch_status",
				"fieldtype": "Data",
				"width": 100,
			},
		]
	)

	return columns


def get_data(filters):
	data = []
	batchwise_data = get_batchwise_data_from_stock_ledger(filters)
	batchwise_data = get_batchwise_data_from_serial_batch_bundle(batchwise_data, filters)

	data = parse_batchwise_data(batchwise_data)

	return data


def parse_batchwise_data(batchwise_data):
	data = []
	for key in batchwise_data:
		d = batchwise_data[key]

		if flt(d.balance_qty) == 0:
			continue

		data.append(d)

	batch_nos = {d.batch_no for d in data if d.batch_no}
	invoiced_batches = get_invoiced_batches(batch_nos)
	for d in data:
		d.invoice_done = 1 if d.batch_no in invoiced_batches else 0

	# Billed qty is Inactive, unbilled qty is Active
	inactive_out, inactive_stock = get_inactive_qty(batch_nos)
	remaining = dict(inactive_stock)
	last_index = {d.batch_no: i for i, d in enumerate(data)}

	result = []
	for i, d in enumerate(data):
		qty = flt(d.balance_qty)

		# Billed part of the stock in hand
		billed_part = flt(min(qty, remaining.get(d.batch_no, 0)), 3)
		if billed_part > 0:
			remaining[d.batch_no] -= billed_part
			result.append(make_row(d, billed_part, "Inactive"))

		# Unbilled part of the stock in hand
		active_qty = flt(qty - billed_part, 3)
		if active_qty > 0:
			result.append(make_row(d, active_qty, "Active"))

		# Billed qty that has already left the stock (no warehouse)
		out_qty = inactive_out.get(d.batch_no)
		if out_qty and last_index[d.batch_no] == i:
			result.append(make_row(d, out_qty, "Out/Return", warehouse=None))

	return result


def make_row(d, qty, status, **overrides):
	row = frappe._dict(d)
	row.balance_qty = qty
	row.value = qty * flt(row.get("incoming_rate", 0))
	row.batch_status = status
	row.update(overrides)
	return row


def get_invoiced_batches(batch_nos):
	if not batch_nos:
		return set()

	pi = frappe.qb.DocType("Purchase Invoice")
	pi_item = frappe.qb.DocType("Purchase Invoice Item")

	query = (
		frappe.qb.from_(pi_item)
		.inner_join(pi)
		.on(pi_item.parent == pi.name)
		.select(pi_item.batch_no)
		.distinct()
		.where((pi.docstatus == 1) & (pi_item.batch_no.isin(list(batch_nos))))
	)

	return {d.batch_no for d in query.run(as_dict=True)}


def get_inactive_qty(batch_nos):
	"""
	Returns (inactive_out, inactive_stock), both {batch_no: qty}, based on the
	qty received on Purchase Receipts and billed on Purchase Invoices.

	Billed qty is taken to be the qty that left the stock first:
	- inactive_out   = min(billed, received - in stock): billed qty no longer in stock
	- inactive_stock = billed qty that is still in stock
	The rest of the stock is unbilled, so it stays Active.
	"""
	if not batch_nos:
		return {}, {}

	received = get_received_qty(batch_nos)
	billed = get_billed_qty(batch_nos)
	in_stock = get_batch_stock(batch_nos)

	inactive_out, inactive_stock = {}, {}
	for batch_no in batch_nos:
		received_qty = flt(received.get(batch_no), 3)
		billed_qty = flt(billed.get(batch_no), 3)
		stock_qty = max(flt(in_stock.get(batch_no), 3), 0)

		if received_qty <= 0 or billed_qty <= 0:
			continue

		out_qty = max(received_qty - stock_qty, 0)

		out_part = flt(min(billed_qty, out_qty), 3)
		stock_part = flt(min(stock_qty, max(billed_qty - out_qty, 0)), 3)

		if out_part > 0:
			inactive_out[batch_no] = out_part
		if stock_part > 0:
			inactive_stock[batch_no] = stock_part

	return inactive_out, inactive_stock


def get_received_qty(batch_nos):
	"""Qty received per batch on submitted, non-return Purchase Receipts."""
	pr = frappe.qb.DocType("Purchase Receipt")
	pr_item = frappe.qb.DocType("Purchase Receipt Item")
	bundle = frappe.qb.DocType("Serial and Batch Bundle")
	entry = frappe.qb.DocType("Serial and Batch Entry")

	# Batch set directly on the receipt row (no bundle)
	direct = (
		frappe.qb.from_(pr_item)
		.inner_join(pr)
		.on(pr_item.parent == pr.name)
		.select(pr_item.batch_no, Sum(pr_item.stock_qty).as_("qty"))
		.where(
			(pr.docstatus == 1)
			& (pr.is_return == 0)
			& (pr_item.batch_no.isin(list(batch_nos)))
			& (pr_item.serial_and_batch_bundle.isnull() | (pr_item.serial_and_batch_bundle == ""))
		)
		.groupby(pr_item.batch_no)
	).run(as_dict=True)

	# Batch recorded through a Serial and Batch Bundle
	via_bundle = (
		frappe.qb.from_(entry)
		.inner_join(bundle)
		.on(entry.parent == bundle.name)
		.inner_join(pr)
		.on(bundle.voucher_no == pr.name)
		.select(entry.batch_no, Sum(entry.qty).as_("qty"))
		.where(
			(bundle.voucher_type == "Purchase Receipt")
			& (bundle.is_cancelled == 0)
			& (pr.docstatus == 1)
			& (pr.is_return == 0)
			& (entry.batch_no.isin(list(batch_nos)))
		)
		.groupby(entry.batch_no)
	).run(as_dict=True)

	return _sum_by_batch(direct + via_bundle)


def get_billed_qty(batch_nos):
	"""Qty billed per batch on submitted, non-return Purchase Invoices."""
	pi = frappe.qb.DocType("Purchase Invoice")
	pi_item = frappe.qb.DocType("Purchase Invoice Item")

	rows = (
		frappe.qb.from_(pi_item)
		.inner_join(pi)
		.on(pi_item.parent == pi.name)
		.select(pi_item.batch_no, Sum(pi_item.stock_qty).as_("qty"))
		.where((pi.docstatus == 1) & (pi.is_return == 0) & (pi_item.batch_no.isin(list(batch_nos))))
		.groupby(pi_item.batch_no)
	).run(as_dict=True)

	return _sum_by_batch(rows)


def get_batch_stock(batch_nos):
	"""Current stock per batch from the ledger, across all warehouses."""
	sle = frappe.qb.DocType("Stock Ledger Entry")
	entry = frappe.qb.DocType("Serial and Batch Entry")

	direct = (
		frappe.qb.from_(sle)
		.select(sle.batch_no, Sum(sle.actual_qty).as_("qty"))
		.where((sle.is_cancelled == 0) & (sle.batch_no.isin(list(batch_nos))))
		.groupby(sle.batch_no)
	).run(as_dict=True)

	via_bundle = (
		frappe.qb.from_(sle)
		.inner_join(entry)
		.on(sle.serial_and_batch_bundle == entry.parent)
		.select(entry.batch_no, Sum(entry.qty).as_("qty"))
		.where(
			(sle.is_cancelled == 0) & (sle.docstatus == 1) & (entry.batch_no.isin(list(batch_nos)))
		)
		.groupby(entry.batch_no)
	).run(as_dict=True)

	return _sum_by_batch(direct + via_bundle)


def _sum_by_batch(rows):
	result = defaultdict(float)
	for d in rows:
		result[d.batch_no] += flt(d.qty)
	return result


def get_batchwise_data_from_stock_ledger(filters):
	batchwise_data = frappe._dict({})

	table = frappe.qb.DocType("Stock Ledger Entry")
	batch = frappe.qb.DocType("Batch")

	query = (
		frappe.qb.from_(table)
		.inner_join(batch)
		.on(table.batch_no == batch.name)
		.select(
			table.item_code,
			table.batch_no,
			table.warehouse,
			batch.expiry_date,
			batch.reference_doctype,
    		batch.reference_name,
			Sum(table.actual_qty).as_("balance_qty"),
		)
		.where(table.is_cancelled == 0)
		.groupby(table.batch_no, table.item_code, table.warehouse)
	)

	query = get_query_based_on_filters(query, batch, table, filters)

	for d in query.run(as_dict=True):
		key = (d.item_code, d.warehouse, d.batch_no)
		batchwise_data.setdefault(key, d)

	return batchwise_data


def get_batchwise_data_from_serial_batch_bundle(batchwise_data, filters):
	table = frappe.qb.DocType("Stock Ledger Entry")
	ch_table = frappe.qb.DocType("Serial and Batch Entry")
	batch = frappe.qb.DocType("Batch")

	query = (
		frappe.qb.from_(table)
		.inner_join(ch_table)
		.on(table.serial_and_batch_bundle == ch_table.parent)
		.inner_join(batch)
		.on(ch_table.batch_no == batch.name)
		.select(
			table.item_code,
			ch_table.batch_no,
			table.warehouse,
			batch.expiry_date,
			batch.reference_doctype,
    		batch.reference_name,
			ch_table.incoming_rate.as_("incoming_rate"),
			Sum(ch_table.qty).as_("balance_qty"),
		)
		.where((table.is_cancelled == 0) & (table.docstatus == 1))
		.groupby(ch_table.batch_no, table.item_code, ch_table.warehouse,ch_table.incoming_rate)
	)

	query = get_query_based_on_filters(query, batch, table, filters)

	for d in query.run(as_dict=True):
		key = (d.item_code, d.warehouse, d.batch_no)

		if key in batchwise_data:
			batchwise_data[key].balance_qty += flt(d.balance_qty)
			batchwise_data[key].incoming_rate = d.incoming_rate
		else:
			batchwise_data.setdefault(key, d)

	return batchwise_data

def _as_list(value):
    if not value:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, str):
        try:
            import json
            parsed = json.loads(value)
            if isinstance(parsed, list):
                return parsed
        except Exception:
            pass
        return [v.strip() for v in value.split(",") if v.strip()]
    return [value]

def get_query_based_on_filters(query, batch, table, filters):
	item_codes = _as_list(getattr(filters, "item_code", None))
	if item_codes:
		query = query.where(table.item_code.isin(item_codes))

	if filters.batch_no:
		query = query.where(batch.name == filters.batch_no)

	if filters.to_date == today():
		if not filters.include_expired_batches:
			query = query.where(
				(batch.expiry_date >= today()) | (batch.expiry_date.isnull())
			)

		query = query.where(batch.batch_qty > 0)

	else:
		to_date = get_datetime(str(filters.to_date) + " 23:59:59")
		query = query.where(table.posting_datetime <= to_date)

	warehouses_selected = _as_list(getattr(filters, "warehouse", None))
	if warehouses_selected:
		# A selected warehouse can be a group: include every leaf warehouse under it
		warehouses = []
		for selected in warehouses_selected:
			lft, rgt = frappe.db.get_value("Warehouse", selected, ["lft", "rgt"]) or (None, None)
			if lft is None:
				continue

			warehouses += frappe.get_all(
				"Warehouse",
				filters={
					"lft": (">=", lft),
					"rgt": ("<=", rgt),
					"is_group": 0,
				},
				pluck="name",
			)

		# an empty list would make the IN () clause invalid
		query = query.where(table.warehouse.isin(warehouses or ["__no_warehouse__"]))

	elif filters.warehouse_type:
		warehouses = frappe.get_all(
			"Warehouse",
			filters={
				"warehouse_type": filters.warehouse_type,
				"is_group": 0,
			},
			pluck="name",
		)

		query = query.where(table.warehouse.isin(warehouses))

	# Company Filter
	if filters.company:
		company_warehouses = frappe.get_all(
			"Warehouse",
			filters={
				"company": filters.company,
				"is_group": 0,
			},
			pluck="name",
		)

		query = query.where(table.warehouse.isin(company_warehouses))

	if filters.show_item_name:
		query = query.select(batch.item_name)

	return query
