(function () {
    const orig_cancel = frappe.ui.form.Form.prototype._cancel;

    frappe.ui.form.Form.prototype._cancel = function (btn, callback, on_error, skip_confirm) {
        const frm = this;

        if (frm.doctype === "Cancellation Log" || frm.__reason_given) {
            frm.__reason_given = false;
            return orig_cancel.call(frm, btn, callback, on_error, skip_confirm);
        }

        const d = new frappe.ui.Dialog({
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
                if (!values.reason || !values.reason.trim()) {
                    frappe.msgprint(__("Reason is mandatory"));
                    return;
                }
                const reason = values.reason.trim();
                d.hide();
                frm.__reason_given = true;
                orig_cancel.call(
                    frm,
                    btn,
                    function (r) {
                        frappe.call({
                            method: "gke_customization.gke_order_forms.doctype.cancellation_log.cancellation_log.log_cancellation",
                            args: {
                                doctype: frm.doctype,
                                name: frm.docname,
                                reason: reason,
                            },
                        });
                        if (callback) callback(r);
                    },
                    on_error,
                    skip_confirm
                );
            },
        });
        d.show();
    };
})();