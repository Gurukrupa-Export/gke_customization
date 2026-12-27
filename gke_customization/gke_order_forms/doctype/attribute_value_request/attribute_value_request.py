# Copyright (c) 2026, Gurukrupa Export and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.desk.doctype.notification_log.notification_log import make_notification_logs
from frappe.model.document import Document

APPROVER_ROLE = "Attribute Value Approver"


class AttributeValueRequest(Document):
    def before_insert(self):
        self.status = "Pending"
        self.requested_by = frappe.session.user
        self.requested_on = frappe.utils.now_datetime()

    def validate(self):
        # Once a request is approved or rejected it is a record of what was done:
        # editing it afterwards would no longer match the values it added.
        before = self.get_doc_before_save()
        if before and before.status != "Pending":
            frappe.throw(
                _("This request is already {0} and cannot be changed.").format(
                    _(before.status)
                )
            )
        if before and self.status != before.status and not self.flags.deciding:
            # Approving adds the value and rejecting records a reason; setting the status by hand
            # would skip both.
            frappe.throw(_("Use the Approve or Reject button to decide this request."))

    def after_insert(self):
        approvers = [user for user in get_approvers() if user != self.requested_by]
        self.notify(
            approvers,
            _("{0} requested {1} for {2}").format(
                frappe.bold(frappe.utils.get_fullname(self.requested_by)),
                frappe.bold(self.requested_value()),
                frappe.bold(self.item_attribute),
            ),
        )

    def on_update(self):
        before = self.get_doc_before_save()
        if not before or before.status == self.status or self.status == "Pending":
            return
        if self.status == "Approved":
            subject = _(
                "Your request for {0} was approved. You can now pick it in the Order."
            ).format(frappe.bold(self.requested_value()))
        else:
            subject = _("Your request for {0} was rejected: {1}").format(
                frappe.bold(self.requested_value()), self.rejection_reason
            )
        if self.requested_by != frappe.session.user:
            # A System Manager deciding their own request needs no alert about it.
            self.notify([self.requested_by], subject)

    def requested_value(self):
        value = self.new_size or self.attribute_value
        if self.parent_attribute_value:
            return _("{0} ({1})").format(value, self.parent_attribute_value)
        return value

    def notify(self, users, subject):
        """Bell-icon notification only. Type Alert is never emailed by Frappe."""
        emails = frappe.get_all(
            "User", filters={"name": ("in", users), "enabled": 1}, pluck="email"
        )
        if not emails:
            return
        make_notification_logs(
            frappe._dict(
                {
                    "type": "Alert",
                    "document_type": self.doctype,
                    "document_name": self.name,
                    "subject": subject,
                    "from_user": frappe.session.user,
                }
            ),
            emails,
        )

    def on_trash(self):
        if self.status == "Approved":
            frappe.throw(_("An approved request cannot be deleted."))


def get_approvers():
    return frappe.get_all(
        "Has Role",
        filters={"role": APPROVER_ROLE, "parenttype": "User"},
        pluck="parent",
        distinct=True,
    )
