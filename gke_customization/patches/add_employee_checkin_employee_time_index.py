# Copyright (c) 2026, Gurukrupa Export
# License: GNU General Public License v3. See license.txt

import frappe


def execute():
    """Index Employee Checkin on (employee, time) for the biometric sync range query."""
    index_name = "employee_time_index"
    existing_indexes = frappe.db.sql(
        "SHOW INDEX FROM `tabEmployee Checkin` WHERE Key_name = %s", index_name
    )
    if not existing_indexes:
        frappe.db.add_index("Employee Checkin", ["employee", "time"], index_name)
