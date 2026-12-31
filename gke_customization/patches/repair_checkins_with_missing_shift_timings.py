# Copyright (c) 2026, Gurukrupa Export
# License: GNU General Public License v3. See license.txt

import frappe
from frappe.utils import add_days


def execute():
    """Repair checkins that have a shift but no shift timings.

    These rows fail the auto attendance run for the whole shift. Each affected
    employee is re-paired over the affected dates, with one day on each side so
    open sessions are seen. Rows that still have a shift without timings after
    that (for example punches linked to a submitted attendance) get the shift
    cleared, so they are treated as checkins without a shift.
    """
    from gke_customization.gke_hrms.punch_pairing import (
        is_session_pairing_enabled,
        reclassify_employee_checkins,
    )

    affected_employees = frappe.db.sql(
        """
        SELECT employee, MIN(time) AS from_time, MAX(time) AS to_time
        FROM `tabEmployee Checkin`
        WHERE IFNULL(shift, '') != ''
            AND (shift_start IS NULL OR shift_actual_start IS NULL)
            AND skip_auto_attendance = 0
            AND offshift = 0
            AND IFNULL(attendance, '') = ''
        GROUP BY employee
        """,
        as_dict=True,
    )
    if not affected_employees:
        return

    if is_session_pairing_enabled():
        for row in affected_employees:
            reclassify_employee_checkins(
                row.employee, add_days(row.from_time, -1), add_days(row.to_time, 1)
            )

    frappe.db.sql(
        """
        UPDATE `tabEmployee Checkin`
        SET shift = NULL
        WHERE IFNULL(shift, '') != ''
            AND (shift_start IS NULL OR shift_actual_start IS NULL)
            AND skip_auto_attendance = 0
            AND offshift = 0
            AND IFNULL(attendance, '') = ''
        """
    )
