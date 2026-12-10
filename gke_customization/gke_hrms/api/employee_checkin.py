import frappe
from frappe.utils import add_days, getdate, today

SUMMARY_SHIFT = "8:15 TO 18:30"


@frappe.whitelist()
def get_employee_checkin_summary(from_date=None, to_date=None):
    """Return daily first IN, last OUT and total time per employee for the summary shift."""
    to_date = getdate(to_date or today())
    from_date = getdate(from_date or add_days(to_date, -30))

    return frappe.db.sql(
        """
        SELECT
            emp.employee_name,
            ec.employee,
            ec.shift,
            DATE(ec.time) AS login_date,
            MIN(CASE WHEN ec.log_type = 'IN' THEN TIME(ec.time) END) AS in_time,
            MAX(CASE WHEN ec.log_type = 'OUT' THEN TIME(ec.time) END) AS out_time,
            TIME_FORMAT(
                TIMEDIFF(
                    MAX(CASE WHEN ec.log_type = 'OUT' THEN ec.time END),
                    MIN(CASE WHEN ec.log_type = 'IN' THEN ec.time END)
                ),
                '%%H:%%i:%%s'
            ) AS total_time,
            TIME(ec.shift_start) AS actual_in,
            TIME(ec.shift_end) AS actual_out,
            pol.total_hours AS personal_out_hours
        FROM `tabEmployee Checkin` ec
        LEFT JOIN `tabEmployee` emp ON emp.employee = ec.employee
        LEFT JOIN `tabPersonal Out Log` pol ON pol.employee = ec.employee AND pol.date = DATE(ec.time)
        WHERE ec.shift = %(shift)s
            AND ec.time >= %(from_date)s
            AND ec.time < %(day_after_to_date)s
        GROUP BY ec.employee, DATE(ec.time)
        ORDER BY ec.employee
        """,
        {
            "shift": SUMMARY_SHIFT,
            "from_date": from_date,
            "day_after_to_date": add_days(to_date, 1),
        },
        as_dict=True,
    )
