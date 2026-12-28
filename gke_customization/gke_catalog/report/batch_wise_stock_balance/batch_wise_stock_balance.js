// Copyright (c) 2026, Gurukrupa Export and contributors
// For license information, please see license.txt

frappe.query_reports["Batch Wise Stock Balance"] = {
	"filters": [
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			width: "80",
			options: "Company",
			default: frappe.defaults.get_default("company"),
		},
		{
			fieldname: "to_date",
			label: __("On This Date"),
			fieldtype: "Date",
			width: "80",
			reqd: 1,
			default: frappe.datetime.get_today(),
		},
		{
			fieldname: "item_code",
			label: __("Item"),
			fieldtype: "Link",
			width: "80",
			options: "Item",
			default: "D-Polished Diamonds",
			get_query: () => {
				return {
					filters: {
						has_batch_no: 1,
						disabled: 0,
					},
				};
			},
		},
		{
			fieldname: "warehouse",
			label: __("Warehouse"),
			fieldtype: "Link",
			width: "80",
			options: "Warehouse",
			get_query: () => {
				let warehouse_type = frappe.query_report.get_filter_value("warehouse_type");
				let company = frappe.query_report.get_filter_value("company");

				return {
					filters: {
						...(warehouse_type && { warehouse_type }),
						...(company && { company }),
					},
				};
			},
		},
		{
			fieldname: "warehouse_type",
			label: __("Warehouse Type"),
			fieldtype: "Link",
			width: "80",
			options: "Warehouse Type",
		},
		{
			fieldname: "batch_no",
			label: __("Batch No"),
			fieldtype: "Link",
			width: "80",
			options: "Batch",
			get_query: () => {
				let item = frappe.query_report.get_filter_value("item_code");

				return {
					filters: {
						...(item && { item }),
					},
				};
			},
		},
		{
			fieldname: "include_expired_batches",
			label: __("Include Expired Batches"),
			fieldtype: "Check",
			width: "80",
		},
		{
			fieldname: "show_item_name",
			label: __("Show Item Name"),
			fieldtype: "Check",
			width: "80",
		},
	],
	formatter: function (value, row, column, data, default_formatter) {
		if (column.fieldname === "batch_status" && data && data.batch_status) {
			const colors = { Active: "green", Inactive: "orange" };
			return `<span class="indicator-pill ${colors[data.batch_status]}">${__(data.batch_status)}</span>`;
		}
		return default_formatter(value, row, column, data);
	},
	after_datatable_render: function (datatable) {
		// Make the table body scroll up and down
		const root = (datatable && datatable.wrapper) || document;
		const body = root.querySelector(".dt-scrollable") || document.querySelector(".dt-scrollable");
		if (body) {
			body.style.height = "60vh";
			body.style.maxHeight = "60vh";
			body.style.overflowY = "auto";
		}
	},
};