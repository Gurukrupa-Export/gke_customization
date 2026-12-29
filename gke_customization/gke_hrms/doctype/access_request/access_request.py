# Copyright (c) 2025, Gurukrupa Export and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.model.naming import make_autoname
from frappe.utils import cint


class AccessRequest(Document):
    def autoname(self):
        company_abbr = frappe.db.get_value("Company", self.company, "abbr")
        if self.request_purpose == "Employee Access":
            type_code = "EA"
        else:
            type_code = "DA"

        self.name = make_autoname(f"{company_abbr}-{type_code}-")

    def validate(self):
        if self.workflow_state == "Send For Approval":
            self.set_request_status("Requested")
        elif self.workflow_state == "Approved":
            self.set_request_status("Approved")

    def set_request_status(self, status):
        self.status = status
        for row in self.platform_access:
            row.status = status

    def on_update_after_submit(self):
        self.db_set("status", "Completed")
        if self.platform_access:
            frappe.db.set_value(
                "Platform Access",
                {"parent": self.name, "parenttype": "Access Request"},
                "status",
                "Completed",
            )
            for row in self.platform_access:
                row.status = "Completed"


@frappe.whitelist()
def auto_department(user_id, request_purpose):
    if request_purpose == "Department Access":
        department = frappe.db.get_value("Employee", {"user_id": user_id}, "department")
        if department:
            return department
    return None


@frappe.whitelist()
def get_designation_query(doctype, txt, searchfield, start, page_len, filters):
    department = filters.get("department")
    search_text = f"%{txt}%"
    start = cint(start)
    page_len = cint(page_len)

    if department and frappe.db.exists("Designation Details", {"parent": department}):
        designation_details = frappe.qb.DocType("Designation Details")
        return (
            frappe.qb.from_(designation_details)
            .select(designation_details.designation)
            .where(designation_details.parent == department)
            .where(designation_details.designation.like(search_text))
            .orderby(designation_details.designation)
            .limit(page_len)
            .offset(start)
            .run()
        )

    designation = frappe.qb.DocType("Designation")
    return (
        frappe.qb.from_(designation)
        .select(designation.name)
        .where(designation.name.like(search_text))
        .orderby(designation.name)
        .limit(page_len)
        .offset(start)
        .run()
    )
