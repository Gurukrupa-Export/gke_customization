import frappe


def execute():
    """Remove the watermark of the retired flag_recent_attendances cron."""
    frappe.db.delete("DefaultValue", {"defkey": "gke_flag_recent_attendances_last_run"})
