# Copyright (c) 2026, Gurukrupa Export
# License: GNU General Public License v3. See license.txt

from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def execute():
    """Add the roles that may create a duplicate Job Requisition to HR Settings."""
    create_custom_fields(
        {
            "HR Settings": [
                dict(
                    fieldname="custom_roles_allowed_to_create_duplicate_job_requisition",
                    label="Roles Allowed to Create Duplicate Job Requisition",
                    fieldtype="Table MultiSelect",
                    options="Has Role",
                    insert_after="check_vacancies",
                    description="Users with these roles can create a Job Requisition even when an open one already exists for the same post. Other users are blocked.",
                ),
            ],
        }
    )
