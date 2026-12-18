// Copyright (c) 2026, Gurukrupa Export and contributors
// For license information, please see license.txt

const AVR_METHOD = "gke_customization.gke_order_forms.attribute_value_requests";

frappe.ui.form.on("Attribute Value Request", {
	refresh(frm) {
		if (frm.doc.status !== "Pending") {
			frm.disable_form();
			return;
		}
		if (!frm.is_new() && avr_can_decide(frm)) {
			frm.add_custom_button(__("Approve"), () => avr_open_approve(frm)).addClass("btn-primary");
			frm.add_custom_button(__("Reject"), () => avr_open_reject(frm)).addClass("btn-danger");
		}
	},
});

function avr_can_decide(frm) {
	const is_manager = frappe.user.has_role("System Manager");
	if (!is_manager && !frappe.user.has_role("Attribute Value Approver")) return false;
	return is_manager || frm.doc.requested_by !== frappe.session.user;
}

function avr_open_approve(frm) {
	const save_first = frm.is_dirty() ? frm.save() : Promise.resolve();
	save_first
		.then(() =>
			frappe.call({
				method: `${AVR_METHOD}.get_approval_preview`,
				args: { request: frm.doc.name },
			})
		)
		.then((r) => r && r.message && avr_show_approve(frm, r.message));
}

function avr_show_approve(frm, preview) {
	const dialog = new frappe.ui.Dialog({
		title: __("Approve {0}", [frm.doc.name]),
		fields: [
			{
				fieldname: "summary",
				fieldtype: "HTML",
				options:
					`<p class="mb-3">${preview.summary}</p>` +
					(preview.warning ? `<div class="alert alert-warning mb-3">${preview.warning}</div>` : ""),
			},
			{
				fieldname: "new_value",
				fieldtype: "Data",
				label: __("New Value"),
				default: preview.new_value || "",
				reqd: preview.is_new_value ? 1 : 0,
				hidden: !preview.is_new_value,
				description: __("Correct the spelling here if needed. The value is created with this name."),
			},
			{
				fieldname: "batch_abbreviation",
				fieldtype: "Data",
				label: __("Batch Abbreviation"),
				default: preview.batch_abbreviation,
				reqd: preview.is_new_size || preview.needs_batch ? 1 : 0,
				hidden: !(preview.is_new_size || preview.needs_batch),
				description: __("Batch names are built from it."),
			},
			{
				fieldname: "item_attribute_abbreviation",
				fieldtype: "Data",
				label: __("Item Attribute Abbreviation"),
				default: preview.item_attribute_abbreviation,
				reqd: preview.needs_list_abbreviation,
				hidden: !preview.needs_list_abbreviation,
				description: preview.is_new_value
					? __("Must not be used by another value in this list.")
					: "",
			},
			{
				fieldname: "size",
				fieldtype: "Data",
				label: preview.size_label || __("Size"),
				default: preview.size || "",
				reqd: preview.has_size ? 1 : 0,
				hidden: !preview.has_size,
				description: __("First size asked for with the new value. Correct it here if needed."),
			},
			{
				fieldname: "size_batch_abbreviation",
				fieldtype: "Data",
				label: __("Size Batch Abbreviation"),
				default: preview.size_batch_abbreviation || "",
				reqd: preview.has_size && preview.size_is_new ? 1 : 0,
				hidden: !(preview.has_size && preview.size_is_new),
				description: __("The size does not exist yet; batch names are built from this."),
			},
			{
				fieldname: "weight",
				fieldtype: "Float",
				label: preview.is_new_sieve ? __("Weight Per Piece (cts)") : __("Weight"),
				precision: 3,
				default: preview.weight || null,
				// Required for finding sizes only; diamond and sieve weights are optional.
				reqd: preview.weight_required ? 1 : 0,
				hidden: !preview.needs_weight,
			},
			{
				fieldname: "diameter",
				fieldtype: "Float",
				label: __("Diameter (mm)"),
				precision: 3,
				default: preview.diameter || null,
				reqd: preview.is_new_sieve ? 1 : 0,
				hidden: !preview.is_new_sieve,
				description: __("A Round size with this mm number fills this sieve size on the Order."),
			},
			{
				fieldname: "sieve_size_range",
				fieldtype: "Link",
				options: "Attribute Value",
				label: __("Sieve Size Range"),
				get_query: () => ({
					query: "jewellery_erpnext.query.item_attribute_query",
					filters: { item_attribute: preview.sieve_range_attribute },
				}),
				default: preview.sieve_size_range || "",
				reqd: preview.is_new_sieve ? 1 : 0,
				hidden: !preview.is_new_sieve,
			},
		],
		primary_action_label: __("Approve"),
		primary_action(values) {
			dialog.disable_primary_action();
			frappe
				.call({
					method: `${AVR_METHOD}.approve_request`,
					args: { request: frm.doc.name, ...values },
					freeze: true,
					freeze_message: __("Adding the value..."),
				})
				.then((r) => {
					if (!r || r.exc) return;
					dialog.hide();
					frappe.show_alert({ message: __("Request approved"), indicator: "green" });
					frm.reload_doc();
				})
				.always(() => dialog.enable_primary_action());
		},
	});
	dialog.show();
}

function avr_open_reject(frm) {
	const dialog = new frappe.ui.Dialog({
		title: __("Reject {0}", [frm.doc.name]),
		fields: [
			{
				fieldname: "reason",
				fieldtype: "Small Text",
				label: __("Reason"),
				reqd: 1,
				description: __("The requester sees this. Say what to do instead if you can."),
			},
		],
		primary_action_label: __("Reject"),
		primary_action(values) {
			dialog.disable_primary_action();
			frappe
				.call({
					method: `${AVR_METHOD}.reject_request`,
					args: { request: frm.doc.name, reason: values.reason },
					freeze: true,
				})
				.then((r) => {
					if (!r || r.exc) return;
					dialog.hide();
					frappe.show_alert({ message: __("Request rejected"), indicator: "red" });
					frm.reload_doc();
				})
				.always(() => dialog.enable_primary_action());
		},
	});
	dialog.get_primary_btn().removeClass("btn-primary").addClass("btn-danger");
	dialog.show();
}
