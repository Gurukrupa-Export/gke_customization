import frappe

ROLE = "Attribute Value Approver"


def execute():
    """Role that approves or rejects Attribute Value Requests raised from the Order form.

    The client wants the Project Managers of the IT department to approve, so the role is
    given to them here. Later changes are made by hand in User settings.
    """
    if not frappe.db.exists("Role", ROLE):
        frappe.get_doc(
            {
                "doctype": "Role",
                "role_name": ROLE,
                "desk_access": 1,
            }
        ).insert(ignore_permissions=True)

    users = frappe.get_all(
        "Employee",
        filters={
            "status": "Active",
            "designation": "Project Manager",
            "department": ("like", "Information Technology%"),
            "user_id": ("is", "set"),
        },
        pluck="user_id",
    )

    for user in set(users):
        if not frappe.db.get_value("User", user, "enabled"):
            continue
        frappe.get_doc("User", user).add_roles(ROLE)
