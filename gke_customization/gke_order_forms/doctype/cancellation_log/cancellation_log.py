import frappe
from frappe import _
from frappe.model.document import Document


class CancellationLog(Document):
    pass


@frappe.whitelist()
def log_cancellation(doctype, name, reason):
    if not (reason or "").strip():
        frappe.throw(_("Cancellation reason is mandatory"))

    frappe.get_doc({
        "doctype": "Cancellation Log",
        "reference_doctype": doctype,
        "reference_name": name,
        "reason": reason.strip(),
        "cancelled_by": frappe.session.user,
        "cancelled_on": frappe.utils.now_datetime(),
    }).insert(ignore_permissions=True)