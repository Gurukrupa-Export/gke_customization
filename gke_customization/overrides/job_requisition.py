import frappe
from frappe import _
from frappe.utils import get_link_to_form
from hrms.hr.doctype.job_requisition.job_requisition import JobRequisition


def can_create_duplicate_job_requisition():
    hr_settings = frappe.get_cached_doc("HR Settings")
    allowed_roles = {
        row.role
        for row in hr_settings.get(
            "custom_roles_allowed_to_create_duplicate_job_requisition"
        )
        or []
    }
    return bool(allowed_roles.intersection(frappe.get_roles()))


class CustomJobRequisition(JobRequisition):
    def autoname(self):
        if self.custom_branch:
            parts = self.custom_branch.split("-")
            branch_prefix = "-".join(parts[:2])

            series_number = frappe.model.naming.make_autoname("HIREQ-.#####")
            series = f"{branch_prefix}-HIREQ-{series_number.split('-')[-1]}"

            self.name = series
        else:
            company_abbr = frappe.db.get_value("Company", self.company, "abbr")
            series = f"{company_abbr}-HIREQ-.#####"

            self.name = frappe.model.naming.make_autoname(series)

    def validate(self):
        if self.is_new() or self.has_duplicate_check_fields_changed():
            self.validate_duplicates()
        self.set_time_to_fill()

    def has_duplicate_check_fields_changed(self):
        return any(
            self.has_value_changed(fieldname)
            for fieldname in (
                "designation",
                "department",
                "requested_by",
                "custom_branch",
            )
        )

    def get_open_duplicate_job_requisition(self):
        return frappe.db.exists(
            "Job Requisition",
            {
                "designation": self.designation,
                "department": self.department,
                "requested_by": self.requested_by,
                "custom_branch": self.custom_branch or ("is", "not set"),
                "status": ("not in", ["Rejected", "Cancelled", "Filled"]),
                "name": ("!=", self.name),
            },
        )

    def validate_duplicates(self):
        duplicate = self.get_open_duplicate_job_requisition()

        if duplicate and not can_create_duplicate_job_requisition():
            frappe.throw(
                _(
                    "A Job Requisition already exists for this post: {0}. Please contact HR."
                ).format(get_link_to_form("Job Requisition", duplicate)),
                title=_("Duplicate Job Requisition"),
            )

    @frappe.whitelist()
    def check_duplicate_job_requisition(self):
        """Return the duplicate only to users allowed to create one, so that core asks them to confirm."""
        if can_create_duplicate_job_requisition():
            return self.get_open_duplicate_job_requisition()
