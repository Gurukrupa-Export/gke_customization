# Copyright (c) 2026, Gurukrupa Export
# License: GNU General Public License v3. See license.txt

import frappe


def execute():
    """Stop the core daily overdue task job. gke_customization queues the same core
    method on the long queue with a longer timeout instead."""
    scheduled_job = frappe.qb.DocType("Scheduled Job Type")
    (
        frappe.qb.update(scheduled_job)
        .set(scheduled_job.stopped, 1)
        .where(
            scheduled_job.method
            == "erpnext.projects.doctype.task.task.set_tasks_as_overdue"
        )
        .where(scheduled_job.stopped == 0)
    ).run()
