(function () {
	const original_savecancel = frappe.ui.form.Form.prototype.savecancel;

	// Ask for the reason before the core cancel flow starts, so that linked
	// documents are not cancelled when the user closes the reason dialog.
	frappe.ui.form.Form.prototype.savecancel = function (btn, callback, on_error) {
		const frm = this;

		if (frm.doctype === "Cancellation Log") {
			return original_savecancel.call(frm, btn, callback, on_error);
		}

		frm.validate_form_action("Cancel");

		const dialog = new frappe.ui.Dialog({
			title: __("Cancellation Reason"),
			fields: [
				{
					fieldname: "reason",
					fieldtype: "Small Text",
					label: __("Reason"),
					reqd: 1,
				},
			],
			primary_action_label: __("Cancel Document"),
			primary_action(values) {
				const reason = (values.reason || "").trim();
				if (!reason) {
					frappe.msgprint(__("Reason is mandatory"));
					return;
				}
				dialog.hide();

				const log_cancellation_reason = function (r) {
					frappe.call({
						method: "gke_customization.gke_order_forms.doctype.cancellation_log.cancellation_log.log_cancellation",
						args: {
							doctype: frm.doctype,
							name: frm.docname,
							reason: reason,
						},
					});
					if (callback) callback(r);
				};

				original_savecancel.call(frm, btn, log_cancellation_reason, on_error);
			},
		});
		dialog.show();
	};
})();
