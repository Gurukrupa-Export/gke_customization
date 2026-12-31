// Copyright (c) 2026, Gurukrupa Export and contributors
// For license information, please see license.txt

frappe.ui.form.on('Supplier Invoice Update', {
    customer_reference_number(frm) {
        if (!frm.doc.customer_reference_number) {
            return;
        }

        frappe.db.get_value(
            "Supplier",
            frm.doc.customer_reference_number,
            "supplier_primary_address"
        ).then(r => {
            let address_name = r.message?.supplier_primary_address;

            if (!address_name) {
                frm.set_value("beneficiary_email_id", "");
                return;
            }

            frappe.db.get_value(
                "Address",
                address_name,
                "email_id"
            ).then(res => {
                let email = res.message?.email_id || "";

                frm.set_value("beneficiary_email_id", email);
            });
        });
    }
});
