# Copyright (c) 2026, Gurukrupa Export and contributors
# For license information, please see license.txt

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import add_days, flt, get_first_day, getdate, nowdate

# Set to False to hide the billing-wise summary.
SHOW_BILLING_SUMMARY = True

ITEM_LIKE_CONDITIONS = "(item_code LIKE 'D-Polished%%' OR item_code LIKE 'D-LGD%%')"


def execute(filters=None):
	filters = frappe._dict(filters or {})

	today = getdate(nowdate())
	from_date = getdate(filters.from_date) if filters.from_date else get_first_day(today)
	to_date = getdate(filters.to_date) if filters.to_date else today
	company = filters.company

	columns = get_columns()
	data = get_data(company, from_date, to_date)

	return columns, data


def get_columns():
	return [
		{"label": _("Date"), "fieldname": "date", "fieldtype": "Date", "width": 100},
		{"label": _("Opening Stock (Crt)"), "fieldname": "opening_stock", "fieldtype": "Float", "width": 150},
		{"label": _("Inward Qty (Crt)"), "fieldname": "inward_qty", "fieldtype": "Float", "width": 140},
		{"label": _("Return Qty (Crt)"), "fieldname": "return_qty", "fieldtype": "Float", "width": 140},
		{"label": _("Total Stock (Crt)"), "fieldname": "total_stock", "fieldtype": "Float", "width": 140},
		{"label": _("Supply Crt (Sold Qty)"), "fieldname": "supply_qty", "fieldtype": "Float", "width": 160},
		{"label": _("Sales return Qty (Crt)"), "fieldname": "sales_return_qty", "fieldtype": "Float", "width": 140},
		{"label": _("Closing Stock (Crt)"), "fieldname": "closing_stock", "fieldtype": "Float", "width": 150},
	]


def get_data(company, from_date, to_date):
	opening_stock = get_opening_balance(company, from_date)

	pr_daily = get_daily_purchase_receipt_data(company, from_date, to_date)
	dn_daily = get_daily_delivery_note_data(company, from_date, to_date)
	si_return_daily = get_daily_sales_invoice_return_data(company, from_date, to_date)

	data = []
	current_date = from_date
	balance = opening_stock

	while current_date <= to_date:
		pr = pr_daily.get(current_date, {"inward": 0.0, "return": 0.0})
		supply = dn_daily.get(current_date, 0.0)
		sales_return_qty = si_return_daily.get(current_date, 0.0)

		opening = balance
		inward = pr["inward"]
		return_qty = pr["return"]
		total_stock = opening + inward - return_qty
		closing = total_stock - supply + sales_return_qty

		data.append(
			{
				"date": current_date,
				"opening_stock": opening,
				"inward_qty": inward,
				"return_qty": return_qty,
				"total_stock": total_stock,
				"supply_qty": supply,
				"sales_return_qty": sales_return_qty,
				"closing_stock": closing,
			}
		)

		balance = closing
		current_date = add_days(current_date, 1)

	return data


@frappe.whitelist()
def get_summary(company=None):
	today = getdate(nowdate())

	current_month_start = get_first_day(today)

	previous_month_end = add_days(current_month_start, -1)
	previous_month_start = get_first_day(previous_month_end)

	fiscal_year = frappe.db.get_value(
		"Fiscal Year",
		{"year_start_date": ["<=", today], "year_end_date": [">=", today]},
		["year_start_date"],
	)
	fy_start = getdate(fiscal_year) if fiscal_year else get_first_day(today, 0)

	periods = {
		"today": (today, today),
		"current_month": (current_month_start, today),
		"previous_month": (previous_month_start, previous_month_end),
		"current_fy": (fy_start, today),
	}

	summary = {}
	for key, (from_date, to_date) in periods.items():
		summary[key] = get_period_summary(company, from_date, to_date)
		summary[key]["from_date"] = from_date
		summary[key]["to_date"] = to_date

	if SHOW_BILLING_SUMMARY:
		summary["today"].update(get_billing_summary(company))

	return summary


def get_period_summary(company, from_date, to_date):
	opening = get_opening_balance(company, from_date)

	pr_daily = get_daily_purchase_receipt_data(company, from_date, to_date)
	dn_daily = get_daily_delivery_note_data(company, from_date, to_date)
	si_return_daily = get_daily_sales_invoice_return_data(company, from_date, to_date)

	inward = sum(row["inward"] for row in pr_daily.values())
	return_qty = sum(row["return"] for row in pr_daily.values())
	supply_qty = sum(dn_daily.values())
	sales_return_qty = sum(si_return_daily.values())

	total_stock = opening + inward - return_qty
	closing = total_stock - supply_qty + sales_return_qty

	return {
		"opening_stock": opening,
		"inward_qty": inward,
		"return_qty": return_qty,
		"total_stock": total_stock,
		"supply_qty": supply_qty,
		"sales_return_qty": sales_return_qty,
		"closing_stock": closing,
	}


def get_purchase_invoice_map():
	"""{batch_no: {Purchase Invoice names}} for submitted Purchase Invoices, matching the
	batch via the PI item or its serial-and-batch bundle; only when the PI item carries neither,
	fall back to the linked Purchase Receipt item (or that item's bundle)."""
	inv_map = {}
	for batch_no, pi in frappe.db.sql(
		"""
		SELECT pii.batch_no, pi.name
		FROM `tabPurchase Invoice Item` pii
		INNER JOIN `tabPurchase Invoice` pi ON pi.name = pii.parent
		WHERE pi.docstatus = 1 AND IFNULL(pii.batch_no, '') != ''
		UNION
		SELECT sbe.batch_no, pi.name
		FROM `tabPurchase Invoice Item` pii
		INNER JOIN `tabPurchase Invoice` pi ON pi.name = pii.parent
		INNER JOIN `tabSerial and Batch Entry` sbe ON sbe.parent = pii.serial_and_batch_bundle
		WHERE pi.docstatus = 1 AND IFNULL(sbe.batch_no, '') != ''
		UNION
		SELECT pri.batch_no, pi.name
		FROM `tabPurchase Invoice Item` pii
		INNER JOIN `tabPurchase Invoice` pi ON pi.name = pii.parent
		INNER JOIN `tabPurchase Receipt Item` pri ON pri.name = pii.pr_detail
		WHERE pi.docstatus = 1 AND IFNULL(pri.batch_no, '') != ''
			AND IFNULL(pii.batch_no, '') = '' AND IFNULL(pii.serial_and_batch_bundle, '') = ''
		UNION
		SELECT sbe.batch_no, pi.name
		FROM `tabPurchase Invoice Item` pii
		INNER JOIN `tabPurchase Invoice` pi ON pi.name = pii.parent
		INNER JOIN `tabPurchase Receipt Item` pri ON pri.name = pii.pr_detail
		INNER JOIN `tabSerial and Batch Entry` sbe ON sbe.parent = pri.serial_and_batch_bundle
		WHERE pi.docstatus = 1 AND IFNULL(sbe.batch_no, '') != ''
			AND IFNULL(pii.batch_no, '') = '' AND IFNULL(pii.serial_and_batch_bundle, '') = ''
		"""
	):
		inv_map.setdefault(batch_no, set()).add(pi)
	return inv_map


def get_status_stock(company=None):
	"""Snapshot of stock on hand today, bucketed by status (not by posting date).

	Buckets are mutually exclusive and add up to the closing stock:
	- sales_return: latest incoming movement is a sales return
	- dn_issue: latest incoming movement is a (non-return) Delivery Note
	- billed: remaining stock with a submitted Purchase Invoice
	- to_bill: remaining stock with no Purchase Invoice
	Returns {bucket: {"qty", "value", "batches": [..]}}.
	"""
	company_sle = "AND sle.company = %(company)s" if company else ""
	item_cond = ITEM_LIKE_CONDITIONS.replace("item_code", "sle.item_code")
	rows = frappe.db.sql(
		f"""
		SELECT
			u.batch_no, u.warehouse,
			SUM(u.qty) AS qty, SUM(u.val) AS val,
			-- last INCOMING movement (qty > 0): outgoing movements (e.g. a small Delivery Note)
			-- must not re-label the stock that is still on hand
			SUBSTRING_INDEX(GROUP_CONCAT(CASE WHEN u.qty > 0 THEN u.voucher_type END ORDER BY u.posting_datetime DESC, u.creation DESC SEPARATOR '|'), '|', 1) AS last_type,
			SUBSTRING_INDEX(GROUP_CONCAT(CASE WHEN u.qty > 0 THEN u.voucher_no END ORDER BY u.posting_datetime DESC, u.creation DESC SEPARATOR '|'), '|', 1) AS last_no
		FROM (
			SELECT sle.batch_no, sle.warehouse, sle.actual_qty AS qty, sle.stock_value_difference AS val,
				sle.voucher_type, sle.voucher_no, sle.posting_datetime, sle.creation
			FROM `tabStock Ledger Entry` sle
			WHERE sle.is_cancelled = 0 AND sle.batch_no IS NOT NULL AND sle.batch_no != ''
				AND {item_cond} {company_sle}
			UNION ALL
			SELECT e.batch_no, e.warehouse, e.qty, e.stock_value_difference,
				sle.voucher_type, sle.voucher_no, sle.posting_datetime, sle.creation
			FROM `tabStock Ledger Entry` sle
			INNER JOIN `tabSerial and Batch Entry` e ON e.parent = sle.serial_and_batch_bundle
			WHERE sle.is_cancelled = 0 AND sle.docstatus = 1 AND e.batch_no IS NOT NULL AND e.batch_no != ''
				AND {item_cond} {company_sle}
		) u
		GROUP BY u.batch_no, u.warehouse
		HAVING SUM(u.qty) > 0.0001
		""",
		{"company": company},
		as_dict=True,
	)

	def returns_of(doctype):
		names = {r.last_no for r in rows if r.last_type == doctype}
		if not names:
			return set()
		return set(frappe.get_all(doctype, filters={"name": ["in", list(names)], "is_return": 1}, pluck="name"))

	dn_returns = returns_of("Delivery Note")
	si_returns = returns_of("Sales Invoice")

	inv_map = get_purchase_invoice_map()
	invoiced = set(inv_map)

	out = {
		k: {"qty": 0.0, "value": 0.0, "batches": set(), "vouchers": set()}
		for k in ("billed", "to_bill", "dn_issue", "sales_return")
	}

	def add(bucket, r):
		out[bucket]["qty"] += flt(r.qty)
		out[bucket]["value"] += flt(r.val)
		out[bucket]["batches"].add(r.batch_no)
		out[bucket]["vouchers"].add((r.last_type, r.last_no))

	# Mutually exclusive flow per batch/warehouse still on hand:
	# returned by customer -> sales return; sent on Delivery Note -> on delivery;
	# else billed if a Purchase Invoice exists, otherwise not billed.
	# Stock that was sold again no longer has on-hand qty, so it drops out automatically.
	for r in rows:
		is_return = (r.last_type == "Delivery Note" and r.last_no in dn_returns) or (
			r.last_type == "Sales Invoice" and r.last_no in si_returns
		)
		if is_return:
			add("sales_return", r)
		elif r.last_type == "Delivery Note":
			add("dn_issue", r)
		elif r.batch_no in invoiced:
			add("billed", r)
		else:
			add("to_bill", r)

	return out


def get_billing_summary(company=None):
	snap = get_status_stock(company)
	result = {}
	for bucket, (qty_key, val_key) in BILLING_KEYS.items():
		result[qty_key] = flt(snap[bucket]["qty"])
		result[val_key] = flt(snap[bucket]["value"])
	return result


BILLING_KEYS = {
	"billed": ("billed_qty", "billed_value"),
	"to_bill": ("to_bill_qty", "to_bill_value"),
	"dn_issue": ("dn_issue_qty", "dn_issue_value"),
	"sales_return": ("sales_return_stock_qty", "sales_return_stock_value"),
}


def get_billing_detail(company, bucket):
	"""Source documents behind a Current Stock Status row, so the user lands on a
	document list (Delivery Note / Purchase Invoice / ...) instead of a Batch list."""
	data = get_status_stock(company)[bucket]
	batches = sorted(data["batches"])
	vouchers = data["vouchers"]

	if bucket == "dn_issue":
		# stock whose last movement is a Delivery Note
		return {"doctype": "Delivery Note", "names": sorted({n for t, n in vouchers if t == "Delivery Note"})}

	if bucket == "sales_return":
		# last movement is a return Delivery Note or return Sales Invoice; a list route
		# shows one doctype, so open the one holding most of the stock
		by_type = {}
		for t, n in vouchers:
			by_type.setdefault(t, set()).add(n)
		doctype = max(by_type, key=lambda t: len(by_type[t])) if by_type else "Sales Invoice"
		return {"doctype": doctype, "names": sorted(by_type.get(doctype, []))}

	if bucket == "billed":
		# submitted Purchase Invoices that carry these batches
		inv_map = get_purchase_invoice_map()
		names = set().union(*(inv_map.get(b, set()) for b in batches))
		return {"doctype": "Purchase Invoice", "names": sorted(names)}

	# to_bill: the Purchase Receipts the batches were received on
	names = set()
	for i in range(0, len(batches), 5000):
		names |= set(
			frappe.get_all(
				"Batch",
				filters={"name": ["in", batches[i : i + 5000]], "reference_doctype": "Purchase Receipt"},
				pluck="reference_name",
			)
		)
	return {"doctype": "Purchase Receipt", "names": sorted(n for n in names if n)}


@frappe.whitelist()
def get_detail_vouchers(company=None, from_date=None, to_date=None, key=None):
	from_date = getdate(from_date)
	to_date = getdate(to_date)

	params = {"from_date": from_date, "to_date": to_date, "company": company}

	billing_bucket = {k: b for b, ks in BILLING_KEYS.items() for k in ks}.get(key)
	if billing_bucket:
		return get_billing_detail(company, billing_bucket)

	if key in ("inward_qty", "return_qty"):
		doctype = "Purchase Receipt"
		company_condition = "AND pr.company = %(company)s" if company else ""
		qty_condition = "pri.qty > 0" if key == "inward_qty" else "pri.qty < 0"
		rows = frappe.db.sql(
			f"""
			SELECT DISTINCT pr.name
			FROM `tabPurchase Receipt Item` pri
			INNER JOIN `tabPurchase Receipt` pr ON pr.name = pri.parent
			WHERE pr.docstatus = 1
				AND pr.posting_date BETWEEN %(from_date)s AND %(to_date)s
				AND {qty_condition}
				AND {ITEM_LIKE_CONDITIONS.replace("item_code", "pri.item_code")}
				{company_condition}
			""",
			params,
			as_list=True,
		)
	elif key in ("supply_qty", "dn_issue_qty", "dn_issue_value"):
		doctype = "Delivery Note"
		company_condition = "AND dn.company = %(company)s" if company else ""
		rows = frappe.db.sql(
			f"""
			SELECT DISTINCT dn.name
			FROM `tabDelivery Note Item` dni
			INNER JOIN `tabDelivery Note` dn ON dn.name = dni.parent
			WHERE dn.docstatus = 1
				AND dn.posting_date BETWEEN %(from_date)s AND %(to_date)s
				AND {ITEM_LIKE_CONDITIONS.replace("item_code", "dni.item_code")}
				{company_condition}
			""",
			params,
			as_list=True,
		)
	elif key in ("sales_return_qty", "sales_return_stock_qty", "sales_return_stock_value"):
		doctype = "Sales Invoice"
		company_condition = "AND si.company = %(company)s" if company else ""
		rows = frappe.db.sql(
			f"""
			SELECT DISTINCT si.name
			FROM `tabSales Invoice Item` sii
			INNER JOIN `tabSales Invoice` si ON si.name = sii.parent
			WHERE si.docstatus = 1
				AND si.is_return = 1
				AND si.update_stock = 1
				AND si.posting_date BETWEEN %(from_date)s AND %(to_date)s
				AND {ITEM_LIKE_CONDITIONS.replace("item_code", "sii.item_code")}
				{company_condition}
			""",
			params,
			as_list=True,
		)
	else:
		frappe.throw(_("Invalid detail key: {0}").format(key))

	return {"doctype": doctype, "names": [row[0] for row in rows]}


def get_opening_balance(company, from_date):
	company_condition = ""
	params = {"from_date": from_date}
	if company:
		company_condition = "AND sle.company = %(company)s"
		params["company"] = company

	result = frappe.db.sql(
		f"""
		SELECT SUM(t.qty_after_transaction) AS opening_stock
		FROM (
			SELECT
				sle.item_code,
				sle.warehouse,
				sle.qty_after_transaction,
				ROW_NUMBER() OVER (
					PARTITION BY sle.item_code, sle.warehouse
					ORDER BY sle.posting_datetime DESC, sle.creation DESC
				) AS rn
			FROM `tabStock Ledger Entry` sle
			WHERE sle.is_cancelled = 0
				AND sle.posting_date < %(from_date)s
				AND {ITEM_LIKE_CONDITIONS.replace("item_code", "sle.item_code")}
				{company_condition}
		) t
		WHERE t.rn = 1
		""",
		params,
		as_dict=True,
	)

	return flt(result[0].opening_stock) if result else 0.0


def get_daily_purchase_receipt_data(company, from_date, to_date):
	company_condition = ""
	params = {"from_date": from_date, "to_date": to_date}
	if company:
		company_condition = "AND pr.company = %(company)s"
		params["company"] = company

	rows = frappe.db.sql(
		f"""
		SELECT
			pr.posting_date AS posting_date,
			SUM(CASE WHEN pri.qty > 0 THEN pri.qty ELSE 0 END) AS inward,
			SUM(CASE WHEN pri.qty < 0 THEN ABS(pri.qty) ELSE 0 END) AS return_qty
		FROM `tabPurchase Receipt Item` pri
		INNER JOIN `tabPurchase Receipt` pr ON pr.name = pri.parent
		WHERE pr.docstatus = 1
			AND pr.posting_date BETWEEN %(from_date)s AND %(to_date)s
			AND {ITEM_LIKE_CONDITIONS.replace("item_code", "pri.item_code")}
			{company_condition}
		GROUP BY pr.posting_date
		""",
		params,
		as_dict=True,
	)

	result = defaultdict(lambda: {"inward": 0.0, "return": 0.0})
	for row in rows:
		result[getdate(row.posting_date)] = {
			"inward": flt(row.inward),
			"return": flt(row.return_qty),
		}

	return result


def get_daily_delivery_note_data(company, from_date, to_date):
	company_condition = ""
	params = {"from_date": from_date, "to_date": to_date}
	if company:
		company_condition = "AND dn.company = %(company)s"
		params["company"] = company

	rows = frappe.db.sql(
		f"""
		SELECT
			dn.posting_date AS posting_date,
			SUM(dni.qty) AS net_supply
		FROM `tabDelivery Note Item` dni
		INNER JOIN `tabDelivery Note` dn ON dn.name = dni.parent
		WHERE dn.docstatus = 1
			AND dn.posting_date BETWEEN %(from_date)s AND %(to_date)s
			AND {ITEM_LIKE_CONDITIONS.replace("item_code", "dni.item_code")}
			{company_condition}
		GROUP BY dn.posting_date
		""",
		params,
		as_dict=True,
	)

	return {getdate(row.posting_date): flt(row.net_supply) for row in rows}


def get_daily_sales_invoice_return_data(company, from_date, to_date):
	company_condition = ""
	params = {"from_date": from_date, "to_date": to_date}
	if company:
		company_condition = "AND si.company = %(company)s"
		params["company"] = company

	rows = frappe.db.sql(
		f"""
		SELECT
			si.posting_date AS posting_date,
			SUM(ABS(sii.qty)) AS return_qty
		FROM `tabSales Invoice Item` sii
		INNER JOIN `tabSales Invoice` si ON si.name = sii.parent
		WHERE si.docstatus = 1
			AND si.is_return = 1
			AND si.update_stock = 1
			AND si.posting_date BETWEEN %(from_date)s AND %(to_date)s
			AND {ITEM_LIKE_CONDITIONS.replace("item_code", "sii.item_code")}
			{company_condition}
		GROUP BY si.posting_date
		""",
		params,
		as_dict=True,
	)

	return {getdate(row.posting_date): flt(row.return_qty) for row in rows}


##### auto mail code #####
from frappe.utils import formatdate
from frappe.utils.pdf import get_pdf

SUMMARY_SECTIONS = [
	("today", "Today"),
	("current_month", "Current Month"),
	("previous_month", "Previous Month"),
	("current_fy", "Current Financial Year"),
]

SUMMARY_COLUMNS = [
	("Opening Stock", "opening_stock"),
	("Inward Qty", "inward_qty"),
	("Return Qty", "return_qty"),
	("Total Stock", "total_stock"),
	("Supply (Sold)", "supply_qty"),
	("Sales Return", "sales_return_qty"),
	("Closing Stock", "closing_stock"),
]


BILLING_TABLES = [
	("Purchase Invoiced (Billed)", "billed_qty", "billed_value"),
	("To Be Billed (Invoice Pending)", "to_bill_qty", "to_bill_value"),
	("Stock Issued on Delivery Note", "dn_issue_qty", "dn_issue_value"),
	("Sales Return Stock", "sales_return_stock_qty", "sales_return_stock_value"),
]


def build_billing_tables_html(summary):
	if not SHOW_BILLING_SUMMARY:
		return ""
	row = summary.get("today") or {}
	total_qty = sum(flt(row.get(q)) for _t, q, _v in BILLING_TABLES)
	total_val = sum(flt(row.get(v)) for _t, _q, v in BILLING_TABLES)
	heads = "".join(f"<th>{title}</th>" for title, _q, _v in BILLING_TABLES)
	qty_cells = "".join(f"<td>{flt(row.get(q)):,.3f}</td>" for _t, q, _v in BILLING_TABLES)
	val_cells = "".join(f"<td>{flt(row.get(v)):,.2f}</td>" for _t, _q, v in BILLING_TABLES)
	return f"""
	<div class="section-title">Current Stock Status – {formatdate(row.get("from_date"))}</div>
	<table class="data billing">
		<thead><tr><th class="col-period" style="text-align:left"></th>{heads}<th>Total (= Closing Stock)</th></tr></thead>
		<tbody>
			<tr><td class="col-period"><div class="period-title">Cts</div></td>{qty_cells}<td><b>{total_qty:,.3f}</b></td></tr>
			<tr><td class="col-period"><div class="period-title">Value</div></td>{val_cells}<td><b>{total_val:,.2f}</b></td></tr>
		</tbody>
	</table>"""


def build_summary_html(summary, as_on_date):
	rows = ""
	for key, title in SUMMARY_SECTIONS:
		row = summary.get(key) or {}
		if key == "today":
			period = formatdate(row["from_date"])
		else:
			period = f"{formatdate(row['from_date'])} – {formatdate(row['to_date'])}"

		rows += f"""
			<tr>
				<td class="col-period">
					<div class="period-title">{title}</div>
					<div class="period-range">{period}</div>
				</td>"""
		for label, field in SUMMARY_COLUMNS:
			cls = "closing" if field == "closing_stock" else "subtotal" if field == "total_stock" else ""
			rows += f'<td class="{cls}">{flt(row.get(field)):,.3f}</td>'
		rows += "</tr>"

	headers = "".join(f"<th>{label}</th>" for label, field in SUMMARY_COLUMNS)

	return f"""
	<html>
	<head>
		<meta charset="utf-8">
		<style>
			body {{ font-family: Arial, sans-serif; color: #2b1420; }}
			.brand {{ font-family: Georgia, serif; font-size: 21px; font-weight: bold; color: #b23a6b; }}
			.meta {{ font-size: 12px; color: #8a6473; text-align: right; }}
			.meta-sub {{ font-size: 10px; color: #b08a9a; font-style: italic; }}
			.accent-bar {{ height: 2px; margin: 14px 0 22px; background: #e8a3c2; }}
			table.data {{ width: 100%; border-collapse: collapse; font-size: 12px; border: 1px solid #f1d7e2; }}
			table.data th {{ text-align: right; font-size: 10px; text-transform: uppercase; color: #9c6b7e;
				background: #fdf2f7; border-bottom: 1px solid #f1d7e2; padding: 12px 14px; }}
			table.data td {{ text-align: right; padding: 13px 14px; border-bottom: 1px solid #f8eaf0; }}
			table.billing {{ table-layout: fixed; }}
			table.billing th, table.billing td {{ text-align: center; padding: 10px 6px; font-size: 11px; }}
			table.billing .col-period {{ min-width: 0; width: 60px; text-align: left !important; }}
			.col-period {{ text-align: left !important; min-width: 200px; }}
			.period-title {{ font-weight: bold; font-size: 13px; }}
			.period-range {{ font-size: 10px; color: #9c6b7e; }}
			.subtotal {{ background: #eef2f7; font-weight: bold; }}
			.closing {{ font-weight: bold; color: #9c2c5c; background: #fbe7ef; }}
			.total-row td {{ font-weight: bold; background: #fbe7ef; color: #9c2c5c; }}
			.section-title {{ margin: 24px 0 8px; font-size: 13px; font-weight: bold; color: #b23a6b; }}
			.footer {{ margin-top: 18px; font-size: 10px; color: #b08a9a; text-align: right; font-style: italic; }}
		</style>
	</head>
	<body>
		<table style="width:100%">
			<tr>
				<td class="brand">Sadguru Stock Statement</td>
				<td class="meta">
					<div>As on <b>{formatdate(as_on_date)}</b></div>
					<div class="meta-sub">Quantity in Carats (Cts)</div>
				</td>
			</tr>
		</table>
		<div class="accent-bar"></div>
		<table class="data">
			<thead><tr><th class="col-period" style="text-align:left">Period</th>{headers}</tr></thead>
			<tbody>{rows}</tbody>
		</table>
		{build_billing_tables_html(summary)}
		<div class="footer">Generated automatically</div>
	</body>
	</html>"""

def get_mail_summary(company, as_on_date):
	today = getdate(as_on_date)

	current_month_start = get_first_day(today)
	previous_month_end = add_days(current_month_start, -1)
	previous_month_start = get_first_day(previous_month_end)

	fiscal_year = frappe.db.get_value(
		"Fiscal Year",
		{"year_start_date": ["<=", today], "year_end_date": [">=", today]},
		["year_start_date"],
	)
	fy_start = getdate(fiscal_year) if fiscal_year else get_first_day(today, 0)

	periods = {
		"today": (today, today),
		"current_month": (current_month_start, today),
		"previous_month": (previous_month_start, previous_month_end),
		"current_fy": (fy_start, today),
	}

	summary = {}
	for key, (from_date, to_date) in periods.items():
		summary[key] = get_period_summary(company, from_date, to_date)
		summary[key]["from_date"] = from_date
		summary[key]["to_date"] = to_date

	if SHOW_BILLING_SUMMARY:
		summary["today"].update(get_billing_summary(company))

	return summary

MAIL_COMPANY = "Sadguru Diamond"


def send_summary_mail(recipients, as_on_date=None, company=None):
	company = company or MAIL_COMPANY
	as_on_date = as_on_date or add_days(nowdate(), -1)

	summary = get_mail_summary(company, as_on_date)

	sender_id = frappe.db.get_value("Biometric Settings", "Biometric Settings", "auto_mail_id") or "alerts@gkexport.com"
	cc = ["ishika_r@sgdiam.com", "bhavesh_j@sgdiam.com", "twinkal_patel@sgdiam.com", "vinay_mehta@sgdiam.com"]

	frappe.sendmail(
		recipients=recipients,
		sender=sender_id,
		cc=cc,
		subject="Sadguru Stock Statement",
		message=build_summary_html(summary, as_on_date),
		now=True,
	)


def send_daily_summary_mail():
	# 8 AM scheduler: always reports the previous day
	send_summary_mail(["jdr@sgdiam.com"])


@frappe.whitelist()
def send_test_mail(company=None):
	receiver = ["jdr@sgdiam.com"]
	prev_date = add_days(nowdate(), -1)
	send_summary_mail(receiver, prev_date, company)
	return ", ".join(receiver)