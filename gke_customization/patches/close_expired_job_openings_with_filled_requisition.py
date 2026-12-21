# Copyright (c) 2026, Gurukrupa Export
# License: GNU General Public License v3. See license.txt

import frappe
from frappe.utils import today


def execute():
    """Close expired Job Openings that the daily close_expired_job_openings job cannot save.

    The "GK Job Opening" Server Script rejects the save when the opening has no Job Requisition
    or its requisition is no longer Open & Approved, which stops the whole scheduler run.
    Setting the values directly skips that validation. The fields are set the same way
    JobOpening.update_closing_date does on close. These requisitions are already Filled or
    missing, so the requisition update done by HRMS on close is not needed.
    """
    stuck_job_openings = frappe.db.sql_list(
        """
		SELECT jo.name
		FROM `tabJob Opening` jo
		LEFT JOIN `tabJob Requisition` jr ON jr.name = jo.job_requisition
		WHERE jo.status = 'Open'
			AND jo.closes_on < %s
			AND (IFNULL(jo.job_requisition, '') = '' OR jr.status != 'Open & Approved')
		""",
        frappe.utils.today(),
    )

    if not stuck_job_openings:
        return

    frappe.db.set_value(
        "Job Opening",
        {"name": ["in", stuck_job_openings], "closed_on": ["is", "not set"]},
        "closed_on",
        today(),
    )
    frappe.db.set_value(
        "Job Opening",
        {"name": ["in", stuck_job_openings]},
        {"status": "Closed", "closes_on": None},
    )
