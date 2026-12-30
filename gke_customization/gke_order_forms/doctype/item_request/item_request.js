// Copyright (c) 2025, Gurukrupa Export and contributors
// For license information, please see license.txt

// Finding, Diamond and Gemstone requests rejected by the Raw Material Approver need a reason
// (the server refuses a reject without one): ask for it before the Reject is applied.
(() => {
	const VERIFIED_RAW_MATERIALS = ["Finding", "Diamond", "Gemstone"];
	const APPROVER_STATES = ["Send For Approval", "On Hold"];

	frappe.ui.form.on("Item Request", {
		before_workflow_action(frm) {
			if (
				frm.selected_workflow_action !== "Reject" ||
				!VERIFIED_RAW_MATERIALS.includes(frm.doc.select_raw_material) ||
				!APPROVER_STATES.includes(frm.doc.workflow_state)
			) {
				return;
			}
			return ask_rejection_reason(frm);
		},
	});

	function ask_rejection_reason(frm) {
		// The workflow freezes the screen before this runs; lift it so the prompt can be used.
		frappe.dom.unfreeze();

		return new Promise((resolve, reject) => {
			let saved = false;
			const dialog = new frappe.ui.Dialog({
				title: __("Rejection Reason"),
				fields: [
					{
						fieldname: "reason",
						fieldtype: "Small Text",
						label: __("Reason"),
						reqd: 1,
					},
				],
				primary_action_label: __("Reject"),
				primary_action(values) {
					const reason = (values.reason || "").trim();
					if (!reason) {
						frappe.msgprint(__("Enter a rejection reason."));
						return;
					}
					frappe
						.xcall(
							"gke_customization.gke_order_forms.doctype.item_request.item_request.set_rejection_reason",
							{ name: frm.doc.name, reason }
						)
						.then(() => {
							saved = true;
							dialog.hide();
							frappe.dom.freeze();
							resolve();
						});
				},
			});
			dialog.onhide = () => {
				// Closed without saving a reason: the Reject is not applied.
				if (!saved) reject();
			};
			dialog.show();
		});
	}
})();
