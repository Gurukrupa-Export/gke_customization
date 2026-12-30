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
    The old and new values are recorded in one Error Log.
    """
    stuck_job_openings = frappe.db.sql(
        """
		SELECT jo.name, jo.status, jo.closes_on, jo.closed_on, jo.job_requisition,
			jr.status AS requisition_status
		FROM `tabJob Opening` jo
		LEFT JOIN `tabJob Requisition` jr ON jr.name = jo.job_requisition
		WHERE jo.status = 'Open'
			AND jo.closes_on < %s
			AND (IFNULL(jo.job_requisition, '') = '' OR jr.status != 'Open & Approved')
		""",
        today(),
        as_dict=True,
    )

    if not stuck_job_openings:
        return

    job_opening_names = [job_opening.name for job_opening in stuck_job_openings]

    frappe.db.set_value(
        "Job Opening",
        {"name": ["in", job_opening_names], "closed_on": ["is", "not set"]},
        "closed_on",
        today(),
    )
    frappe.db.set_value(
        "Job Opening",
        {"name": ["in", job_opening_names]},
        {"status": "Closed", "closes_on": None},
    )

    log_closed_job_openings(stuck_job_openings)


def log_closed_job_openings(job_openings):
    updates = [
        f"{job_opening.name}\n"
        f"  Job Requisition: {job_opening.job_requisition or 'Not Set'}"
        f" (Status: {job_opening.requisition_status or 'Not Set'})\n"
        f"  status: {job_opening.status} -> Closed\n"
        f"  closes_on: {job_opening.closes_on} -> Not Set\n"
        f"  closed_on: {job_opening.closed_on or 'Not Set'} -> {job_opening.closed_on or today()}"
        for job_opening in job_openings
    ]
    frappe.log_error(
        title="Expired Job Openings Closed by Patch",
        message=f"Job Openings updated: {len(updates)}\n\n" + "\n\n".join(updates),
    )
