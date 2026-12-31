# Copyright (c) 2026, Gurukrupa Export
# License: GNU General Public License v3. See license.txt

import frappe

MOVED_SERVER_SCRIPTS = (
    "Attendance Submit  -- Monthly in-out Log",
    "Attendance Cancel-- Monthly in-out Log",
    "Leave Application -- Monthly in-out Log",
)


def execute():
    """Disable the Monthly In-Out Log Server Scripts whose logic now lives in gke_customization hooks."""
    ServerScript = frappe.qb.DocType("Server Script")
    (
        frappe.qb.update(ServerScript)
        .set(ServerScript.disabled, 1)
        .where(
            ServerScript.name.isin(MOVED_SERVER_SCRIPTS) & (ServerScript.disabled == 0)
        )
    ).run()
