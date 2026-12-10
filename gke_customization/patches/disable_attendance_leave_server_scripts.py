# Copyright (c) 2026, Gurukrupa Export
# License: GNU General Public License v3. See license.txt

import frappe

MOVED_SERVER_SCRIPTS = (
    "24 hr Allowed Approval For",
    "GK - Attendance Request Assign",
    "GK - Attendance Request Mail",
    "GK - Attendance Request",
    "GK Attendance Request",
    "Leave application Mail script",
    "GK - Leave Application",
    "GK Leave Application",
    "GK Leave  Application",
    "Leave Application - Date Validation",
    "Validation for Leave Type",
    "Attendance for leave",
    "Attendance Submit  -- Monthly in-out Log",
    "Attendance Cancel-- Monthly in-out Log",
    "Leave Application -- Monthly in-out Log",
    "Create Checkins From Attendance Tool",
)


def execute():
    """Disable the Attendance and Leave Server Scripts whose logic now lives in gke_customization hooks."""
    ServerScript = frappe.qb.DocType("Server Script")
    (
        frappe.qb.update(ServerScript)
        .set(ServerScript.disabled, 1)
        .where(
            ServerScript.name.isin(MOVED_SERVER_SCRIPTS) & (ServerScript.disabled == 0)
        )
    ).run()
