// Copyright (c) 2026, Gurukrupa Export and contributors
// For license information, please see license.txt

frappe.query_reports["Daily In Out Summary"] = {
	"filters": [
		{
			"fieldname": "company",
			"label": __("Company"),
			"fieldtype": "Link",
			"options": "Company",
			"default": frappe.defaults.get_user_default("Company")
		},
		{
			"fieldname": "from_date",
			"label": __("From Date"),
			"fieldtype": "Date",
			"default": frappe.datetime.month_start()
		},
		{
			"fieldname": "to_date",
			"label": __("To Date"),
			"fieldtype": "Date",
			"default": frappe.datetime.get_today()
		}
	],
	"onload": function (report) {
		report.page.add_inner_button(__("Summary"), function () {
			show_summary_dialog(report);
		});

		report.page.add_inner_button(__("Send Test Mail"), function () {
			frappe.call({
				method:
					"gke_customization.gke_catalog.report.daily_in_out_summary.daily_in_out_summary.send_test_mail",
				args: { company: report.get_filter_value("company") },
				freeze: true,
				freeze_message: __("Sending mail..."),
				callback: function (r) {
					if (r.message) {
						frappe.msgprint(__("Test mail sent to {0}", [r.message]));
					}
				}
			});
		});
	}
};

function show_summary_dialog(report) {
	const company = report.get_filter_value("company");

	frappe.call({
		method:
			"gke_customization.gke_catalog.report.daily_in_out_summary.daily_in_out_summary.get_summary",
		args: { company: company },
		callback: function (r) {
			if (!r.message) return;
			render_summary_dialog(r.message, company);
		}
	});
}

const DETAIL_KEYS = [
	"inward_qty", "return_qty", "supply_qty", "sales_return_qty",
	"billed_qty", "billed_value", "to_bill_qty", "to_bill_value",
	"dn_issue_qty", "dn_issue_value", "sales_return_stock_qty", "sales_return_stock_value"
];

function open_detail_list(col, row, company, dialog) {
	frappe.call({
		method:
			"gke_customization.gke_catalog.report.daily_in_out_summary.daily_in_out_summary.get_detail_vouchers",
		args: { company: company, from_date: row.from_date, to_date: row.to_date, key: col },
		callback: function (r) {
			if (!r.message) return;
			const { doctype, names } = r.message;

			if (!names || !names.length) {
				frappe.msgprint(__("No records found for this figure."));
				return;
			}

			dialog.hide();
			frappe.set_route("List", doctype, { name: ["in", names] });
		}
	});
}

const SUMMARY_SECTIONS = [
	{ key: "today", title: __("Today") },
	{ key: "current_month", title: __("Current Month") },
	{ key: "previous_month", title: __("Previous Month") },
	{ key: "current_fy", title: __("Current Financial Year") }
];

const SUMMARY_COLUMNS = [
	{ label: __("Opening Stock"), key: "opening_stock" },
	{ label: __("Inward Qty"), key: "inward_qty" },
	{ label: __("Return Qty"), key: "return_qty" },
	{ label: __("Total Stock"), key: "total_stock" },
	{ label: __("Supply (Sold)"), key: "supply_qty" },
	{ label: __("Sales Return"), key: "sales_return_qty" },
	{ label: __("Closing Stock"), key: "closing_stock" }
];

const BILLING_TABLES = [
	{ title: __("Purchase Invoiced (Billed)"), qty: "billed_qty", value: "billed_value" },
	{ title: __("To Be Billed (Invoice Pending)"), qty: "to_bill_qty", value: "to_bill_value" },
	{ title: __("Stock Issued on Delivery Note"), qty: "dn_issue_qty", value: "dn_issue_value" },
	{ title: __("Sales Return Stock"), qty: "sales_return_stock_qty", value: "sales_return_stock_value" }
];

// Set to false to hide the billing-wise summary.
const SHOW_BILLING_SUMMARY = true;

function build_billing_tables(summary, prefix, linkable) {
	if (!SHOW_BILLING_SUMMARY) return "";
	const p = (c) => `${prefix}${c}`;
	const row = summary.today || {};
	const cell = (key, fmt) => {
		const v = fmt(row[key]);
		return linkable
			? `<span class="sadguru-value-link" data-section="today" data-col="${key}">${v}</span>`
			: v;
	};
	const tq = BILLING_TABLES.reduce((a, t) => a + flt(row[t.qty]), 0);
	const tv = BILLING_TABLES.reduce((a, t) => a + flt(row[t.value]), 0);

	// Horizontal layout: one column per status, rows for Cts and Value
	const heads = BILLING_TABLES.map((t) => `<th>${t.title}</th>`).join("");
	const qty_cells = BILLING_TABLES.map((t) => `<td>${cell(t.qty, flt_fmt)}</td>`).join("");
	const val_cells = BILLING_TABLES.map((t) => `<td>${cell(t.value, money_fmt)}</td>`).join("");

	return `
		<div class="${p("section-title")}">${__("Current Stock Status")} – ${frappe.datetime.str_to_user(row.from_date)}</div>
		<div class="${p("table-wrap")}">
			<table class="${linkable ? "sadguru-table " : ""}${p("billing")}">
				<thead><tr>
					<th class="${p("col-period")}"></th>
					${heads}
					<th>${__("Total (= Closing Stock)")}</th>
				</tr></thead>
				<tbody>
					<tr>
						<td class="${p("col-period")}"><div class="${p("period-title")}">${__("Cts")}</div></td>
						${qty_cells}
						<td><b>${flt_fmt(tq)}</b></td>
					</tr>
					<tr>
						<td class="${p("col-period")}"><div class="${p("period-title")}">${__("Value")}</div></td>
						${val_cells}
						<td><b>${money_fmt(tv)}</b></td>
					</tr>
				</tbody>
			</table>
		</div>`;
}

function money_fmt(value) {
	return frappe.format(flt(value || 0), { fieldtype: "Currency" });
}

const DIAMOND_GLYPH = `
	<svg width="13" height="13" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
		<path d="M4 9L12 3L20 9L12 21L4 9Z" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/>
		<path d="M4 9H20M8.5 9L12 3L15.5 9M8.5 9L12 21M15.5 9L12 21" stroke="currentColor" stroke-width="0.9" opacity="0.6"/>
	</svg>`;

function period_label(section, row) {
	return section.key === "today"
		? frappe.datetime.str_to_user(row.from_date)
		: `${frappe.datetime.str_to_user(row.from_date)} – ${frappe.datetime.str_to_user(row.to_date)}`;
}

function render_summary_dialog(summary, company) {
	const generated_on = frappe.datetime.str_to_user(frappe.datetime.get_today());

	let rows = "";
	SUMMARY_SECTIONS.forEach((section) => {
		const row = summary[section.key] || {};

		rows += `
			<tr>
				<td class="sadguru-col-period">
					<div class="sadguru-period-title">${section.title}</div>
					<div class="sadguru-period-range">${period_label(section, row)}</div>
				</td>
				${SUMMARY_COLUMNS.map((c) => {
					const cls = c.key === "closing_stock" ? "sadguru-closing" : c.key === "total_stock" ? "sadguru-subtotal" : "";
					const value = flt_fmt(row[c.key]);
					const inner = DETAIL_KEYS.includes(c.key)
						? `<span class="sadguru-value-link" data-section="${section.key}" data-col="${c.key}">${value}</span>`
						: value;
					return `<td class="${cls}">${inner}</td>`;
				}).join("")}
			</tr>`;
	});

	const html = `
		<div class="sadguru-summary">
			<div class="sadguru-report-head">
				<div class="sadguru-brand">${DIAMOND_GLYPH}<span>${__("Sadguru Stock Statement")}</span></div>
				<div class="sadguru-report-meta">
					<div>${__("As on")} <b>${generated_on}</b></div>
					<div class="sadguru-report-sub">${__("Quantity in Carats (Cts)")}</div>
				</div>
			</div>
			<div class="sadguru-accent-bar"></div>
			<div class="sadguru-table-wrap">
				<table class="sadguru-table">
					<thead>
						<tr>
							<th class="sadguru-col-period">${__("Period")}</th>
							${SUMMARY_COLUMNS.map((c) => `<th>${c.label}</th>`).join("")}
						</tr>
					</thead>
					<tbody>${rows}</tbody>
				</table>
			</div>
			${build_billing_tables(summary, "sadguru-", true)}
			<div class="sadguru-footer">${__("Generated by")} ${frappe.session.user_fullname || frappe.session.user}</div>
		</div>`;

	const dialog = new frappe.ui.Dialog({
		title: "",
		size: "extra-large",
		fields: [
			{
				fieldtype: "HTML",
				fieldname: "summary_html",
				options: html
			}
		],
		primary_action_label: __("Export as PDF"),
		primary_action: function () {
			export_summary_pdf(summary, generated_on);
		}
	});

	if (!document.getElementById("sadguru-summary-style")) {
		const style = document.createElement("style");
		style.id = "sadguru-summary-style";
		style.innerHTML = SADGURU_SUMMARY_CSS;
		document.head.appendChild(style);
	}

	dialog.show();

	dialog.$wrapper.find(".sadguru-value-link").on("click", function () {
		const section_key = $(this).data("section");
		const col = $(this).data("col");
		const row = summary[section_key];
		if (!row) return;

		open_detail_list(col, row, company, dialog);
	});
}

function export_summary_pdf(summary, generated_on) {
	let rows = "";

	SUMMARY_SECTIONS.forEach((section) => {
		const row = summary[section.key] || {};

		rows += `
			<tr>
				<td class="col-period">
					<div class="period-title">${section.title}</div>
					<div class="period-range">${period_label(section, row)}</div>
				</td>
				${SUMMARY_COLUMNS.map((c) => {
					const cls = c.key === "closing_stock" ? "closing" : c.key === "total_stock" ? "subtotal" : "";
					return `<td class="${cls}">${flt_fmt(row[c.key])}</td>`;
				}).join("")}
			</tr>`;
	});

	const html = `
		<html>
		<head>
			<meta charset="utf-8">
			<style>
				* { box-sizing: border-box; }
				body { font-family: "Helvetica Neue", Arial, sans-serif; color: #2b1420; margin: 32px; }
				.head { display: flex; align-items: center; justify-content: space-between; }
				.brand { display: flex; align-items: center; gap: 8px; font-family: Georgia, "Times New Roman", serif;
					font-size: 21px; font-weight: 700; letter-spacing: 0.2px; color: #b23a6b; }
				.brand svg { color: #b23a6b; }
				.meta { font-size: 12.5px; color: #8a6473; text-align: right; }
				.meta b { color: #3a1526; font-weight: 600; }
				.meta-sub { font-size: 10.5px; color: #b08a9a; margin-top: 3px; font-style: italic; }
				.accent-bar { height: 2px; margin: 14px 0 22px; background: #e8a3c2; }
				.table-wrap { border: 1px solid #f1d7e2; border-radius: 10px; overflow: hidden; }
				table { width: 100%; border-collapse: collapse; font-size: 12.5px; line-height: 1.4; }
				thead th { text-align: right; font-size: 10px; font-weight: 700; text-transform: uppercase;
					letter-spacing: 0.5px; color: #9c6b7e; background: #fdf2f7;
					border-bottom: 1px solid #f1d7e2; padding: 13px 16px; }
				tbody td { text-align: right; padding: 14px 16px; border-bottom: 1px solid #f8eaf0; color: #3a1526; }
				tbody tr:last-child td { border-bottom: none; }
				tbody tr:nth-child(even) { background: #fdf7fa; }
				table.billing { table-layout: fixed; }
				table.billing thead th, table.billing tbody td { text-align: center; white-space: normal; padding: 10px 6px; font-size: 11px; }
				table.billing .col-period { min-width: 0; width: 60px; padding-left: 10px !important; text-align: left; }
				.col-period { text-align: left !important; min-width: 200px; padding-left: 16px !important; }
				.period-title { font-weight: 600; font-size: 13px; }
				.period-range { font-size: 10.5px; color: #9c6b7e; margin-top: 2px; }
				.subtotal { background: #eef2f7; font-weight: 600; }
				.closing { font-weight: 700; color: #9c2c5c; background: #fbe7ef; border-left: 1px solid #f3c4d8;
					padding-right: 20px !important; }
				.total-row td { font-weight: 700; background: #fbe7ef; color: #9c2c5c; }
				.section-title { margin: 24px 0 8px; font-size: 13px; font-weight: 700; color: #b23a6b; }
				.footer { margin-top: 18px; padding-top: 10px; border-top: 1px solid #f1d7e2;
					font-size: 10.5px; color: #b08a9a; text-align: right; font-style: italic; }
			</style>
		</head>
		<body>
			<div class="head">
				<div>
					<div class="brand">${DIAMOND_GLYPH}<span>${__("Sadguru Stock Statement")}</span></div>
				</div>
				<div class="meta">
					<div>${__("As on")} <b>${generated_on}</b></div>
					<div class="meta-sub">${__("Quantity in Carats (Cts)")}</div>
				</div>
			</div>
			<div class="accent-bar"></div>
			<div class="table-wrap">
				<table>
					<thead>
						<tr>
							<th class="col-period">${__("Period")}</th>
							${SUMMARY_COLUMNS.map((c) => `<th>${c.label}</th>`).join("")}
						</tr>
					</thead>
					<tbody>${rows}</tbody>
				</table>
			</div>
			${build_billing_tables(summary, "", false)}
			<div class="footer">${__("Generated by")} ${frappe.session.user_fullname || frappe.session.user}</div>
		</body>
		</html>`;

	frappe.render_pdf(html, {
		orientation: "Landscape",
		report_name: "Sadguru-In-Out-Summary.pdf"
	});
}

function flt_fmt(value) {
	return frappe.format(flt(value || 0), { fieldtype: "Float" });
}

const SADGURU_SUMMARY_CSS = `
.sadguru-summary {
	padding: 6px 4px 12px;
	font-family: var(--font-stack, inherit);
}
.sadguru-report-head {
	display: flex;
	align-items: flex-end;
	justify-content: space-between;
}
.sadguru-brand {
	display: flex;
	align-items: center;
	gap: 8px;
	font-family: Georgia, "Times New Roman", serif;
	font-size: 20px;
	font-weight: 700;
	letter-spacing: 0.2px;
	color: #c2447a;
}
.sadguru-report-meta {
	font-size: 12.5px;
	color: var(--text-muted);
	text-align: right;
	letter-spacing: 0.1px;
}
.sadguru-report-meta b {
	color: var(--text-color);
	font-weight: 600;
}
.sadguru-report-sub {
	font-size: 11px;
	color: var(--text-muted);
	margin-top: 3px;
	font-style: italic;
}
.sadguru-accent-bar {
	height: 2px;
	margin: 12px 0 20px;
	background: #e8a3c2;
}
.sadguru-table-wrap {
	border: 1px solid var(--border-color);
	border-radius: 10px;
	overflow: hidden;
	box-shadow: 0 1px 2px rgba(0, 0, 0, 0.04);
}
.sadguru-table {
	width: 100%;
	border-collapse: collapse;
	font-size: 13px;
	line-height: 1.4;
}
.sadguru-table thead th {
	text-align: right;
	font-size: 10.5px;
	font-weight: 700;
	text-transform: uppercase;
	letter-spacing: 0.5px;
	color: #a06478;
	background: rgba(194, 68, 122, 0.06);
	border-bottom: 1px solid var(--border-color);
	padding: 12px 16px;
	white-space: nowrap;
}
.sadguru-table tbody td {
	text-align: right;
	padding: 14px 16px;
	border-bottom: 1px solid var(--border-color);
	color: var(--text-color);
	font-variant-numeric: tabular-nums;
	font-size: 13.5px;
	white-space: nowrap;
}
.sadguru-table tbody tr:last-child td {
	border-bottom: none;
}
.sadguru-table tbody tr:nth-child(even) {
	background: rgba(194, 68, 122, 0.025);
}
.sadguru-table tbody tr:hover {
	background: rgba(194, 68, 122, 0.06);
}
.sadguru-col-period {
	text-align: left !important;
	min-width: 200px;
	padding-left: 16px !important;
}
.sadguru-period-title {
	font-weight: 600;
	color: var(--text-color);
	font-size: 13.5px;
}
.sadguru-period-range {
	font-size: 11px;
	color: var(--text-muted);
	margin-top: 2px;
}
.sadguru-subtotal {
	background: rgba(71, 115, 160, 0.09);
	font-weight: 600;
}
.sadguru-closing {
	font-weight: 700;
	color: #9c2c5c;
	background: rgba(194, 68, 122, 0.09);
	border-left: 1px solid rgba(194, 68, 122, 0.25);
	padding-right: 20px !important;
}
.sadguru-billing { table-layout: fixed; }
.sadguru-billing thead th {
	white-space: normal;
	text-align: center;
	padding: 10px 6px;
	font-size: 9.5px;
	line-height: 1.25;
}
.sadguru-billing tbody td {
	white-space: normal;
	text-align: center;
	padding: 12px 6px;
	font-size: 12.5px;
	word-break: break-word;
}
.sadguru-billing .sadguru-col-period {
	min-width: 0;
	width: 60px;
	padding-left: 10px !important;
	text-align: left;
}
.sadguru-value-link {
	cursor: pointer;
	text-decoration: underline;
	text-decoration-style: dotted;
	text-decoration-color: rgba(194, 68, 122, 0.5);
	text-underline-offset: 3px;
	color: inherit;
}
.sadguru-value-link:hover {
	color: #9c2c5c;
	text-decoration-color: #9c2c5c;
}
.sadguru-total-row td {
	font-weight: 700;
	color: #9c2c5c;
	background: rgba(194, 68, 122, 0.09);
}
.sadguru-section-title {
	margin: 22px 0 8px;
	font-size: 13px;
	font-weight: 700;
	color: #c2447a;
}
.sadguru-footer {
	margin-top: 16px;
	padding-top: 10px;
	border-top: 1px solid var(--border-color);
	font-size: 11px;
	color: var(--text-muted);
	text-align: right;
	font-style: italic;
}
`;
