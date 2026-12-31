# Copyright (c) 2026, Gurukrupa Export
# License: GNU General Public License v3. See license.txt

import random
import time

import frappe
from frappe import _
from frappe.utils import add_days, cint, getdate
from hrms.hr.doctype.shift_type.shift_type import ShiftType
from rq.timeouts import JobTimeoutException

DEFAULT_OVERLAP_DAYS = 7
MAX_ATTEMPTS = 3
FULL_ABSENT_RECONCILIATION_JOB_ID = "gke_full_absent_reconciliation"


class CustomShiftType(ShiftType):
    """Auto attendance that re-checks only recent days for absent marking.

    The standard run rebuilds absent dates from Process Attendance After to Last Sync of
    Checkin for every employee on every run. Here the hourly run starts from the date absent
    marking last completed, minus an overlap. The nightly run covers the full range.
    """

    @frappe.whitelist(methods=["POST"])
    def process_auto_attendance(
        self, is_manually_triggered: int | bool = False
    ) -> None | str:
        """Retry on deadlocks and keep one failed shift from stopping the others.

        Applies only to background jobs. The scheduled job of HRMS calls this for each shift
        without any error handling, so an uncaught error skips all the remaining shifts.
        """
        if is_manually_triggered or frappe.in_test or not frappe.job:
            return super().process_auto_attendance(is_manually_triggered)

        try:
            self.process_auto_attendance_with_deadlock_retry()
        except JobTimeoutException:
            raise
        except Exception:
            # The nightly run logs its own failures.
            if self.flags.get("full_absent_reconciliation"):
                raise

            frappe.db.rollback()
            frappe.log_error(
                title="Auto Attendance Failed",
                reference_doctype=self.doctype,
                reference_name=self.name,
            )
            frappe.db.commit()

    def process_auto_attendance_with_deadlock_retry(self):
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                super().process_auto_attendance()
                # Keep this shift's progress if a later shift is rolled back.
                frappe.db.commit()
                return
            except (frappe.QueryDeadlockError, frappe.QueryTimeoutError):
                frappe.db.rollback()
                if attempt == MAX_ATTEMPTS:
                    raise
                time.sleep(random.uniform(1, 3) * attempt)
                self.reload()

    def _process(self, logs):
        logs = self.remove_logs_with_missing_shift_timings(logs)
        original_start = self.process_attendance_after
        start_date = self.get_absent_marking_start_date()

        if start_date:
            self.process_attendance_after = start_date

        try:
            super()._process(logs)
        finally:
            self.process_attendance_after = original_start

        self.flag_punch_errors_for_processed_logs(logs)

        # Reached only when super()._process finished without raising, so a failed run
        # never moves the watermark.
        self.update_absent_reconciled_till()

    def remove_logs_with_missing_shift_timings(self, logs):
        """Drop logs that have a shift but no shift timings.

        HRMS sorts the logs by shift_start, so one such log fails the whole run for
        every employee of this shift. The skipped logs are logged for review.
        """
        valid_logs = []
        skipped_log_names = []
        for log in logs:
            if log.shift and not (log.shift_start and log.shift_actual_start):
                skipped_log_names.append(log.name)
            else:
                valid_logs.append(log)

        if skipped_log_names:
            frappe.log_error(
                title=_(
                    "Checkins skipped for missing shift timings in Shift Type {0}"
                ).format(self.name),
                message=", ".join(skipped_log_names),
            )

        return valid_logs

    def flag_punch_errors_for_processed_logs(self, logs):
        """Flag punch errors on the attendances these logs were linked to.

        HRMS links the checkins after submitting the attendance, so this is the first
        point where the punches can be checked. A failure here must not block attendance
        marking. The nightly punch reconciliation flags anything missed.
        """
        from gke_customization.gke_hrms.attendance_flags import (
            flag_punch_errors_for_attendance_rows,
        )
        from gke_customization.gke_hrms.utils import _log_exc

        if not logs:
            return

        try:
            attendances = self.get_submitted_attendances_of_logs(logs)
            flag_punch_errors_for_attendance_rows(attendances)
        except Exception:
            _log_exc("Punch error flagging failed for Shift Type {0}".format(self.name))

    def get_submitted_attendances_of_logs(self, logs):
        """Return the submitted attendances the logs are linked to, in one query.

        The `attendance` link is read from the database because HRMS sets it with a
        direct update after the attendance is submitted, so the in-memory logs do not
        have it.
        """
        checkin = frappe.qb.DocType("Employee Checkin")
        attendance = frappe.qb.DocType("Attendance")

        return (
            frappe.qb.from_(checkin)
            .inner_join(attendance)
            .on(attendance.name == checkin.attendance)
            .select(
                attendance.name,
                attendance.employee,
                attendance.employee_name,
                attendance.attendance_date,
                attendance.docstatus,
                attendance.in_time,
                attendance.punch_error,
            )
            .distinct()
            .where(checkin.name.isin([log.name for log in logs]))
            .where(attendance.docstatus == 1)
            .run(as_dict=True)
        )

    def get_absent_marking_start_date(self):
        """Return the clamped start date, or None when the full range must be processed."""
        if self.flags.get("full_absent_reconciliation"):
            return None

        settings = get_incremental_settings()
        if not settings.enabled or not self.get("custom_absent_reconciled_till"):
            return None

        start_date = add_days(
            getdate(self.custom_absent_reconciled_till), -settings.overlap_days
        )
        return max(getdate(self.process_attendance_after), getdate(start_date))

    def update_absent_reconciled_till(self):
        if not self.last_sync_of_checkin:
            return

        reconciled_till = add_days(getdate(self.last_sync_of_checkin), -1)
        current_value = self.get("custom_absent_reconciled_till")
        if current_value and getdate(current_value) >= reconciled_till:
            return

        self.custom_absent_reconciled_till = reconciled_till
        frappe.db.set_value(
            "Shift Type",
            self.name,
            "custom_absent_reconciled_till",
            reconciled_till,
            update_modified=False,
        )


def get_incremental_settings():
    values = frappe.db.get_singles_dict("HR Settings")
    overlap_days = cint(values.get("custom_absent_reconciliation_overlap_days"))
    return frappe._dict(
        enabled=cint(values.get("custom_enable_incremental_absent_marking")),
        overlap_days=overlap_days if overlap_days > 0 else DEFAULT_OVERLAP_DAYS,
    )


def enqueue_full_absent_reconciliation():
    """Queue the full absent reconciliation on the long queue. A run that is
    already queued or running is not queued a second time."""
    job = frappe.enqueue(
        "gke_customization.overrides.shift_type.process_full_absent_reconciliation",
        queue="long",
        job_id=FULL_ABSENT_RECONCILIATION_JOB_ID,
        deduplicate=True,
        timeout=3600,
    )
    if not job:
        frappe.logger("full_absent_reconciliation").info(
            "Full absent reconciliation not queued, a previous run is still queued or running"
        )


def process_full_absent_reconciliation():
    """Nightly job: process absent marking for the full range, as the standard run does.

    Each shift is committed on its own, so a failure in one shift does not undo the others.
    """
    shift_names = frappe.get_all(
        "Shift Type", filters={"enable_auto_attendance": 1}, pluck="name"
    )
    for shift_name in shift_names:
        try:
            shift = frappe.get_doc("Shift Type", shift_name)
            shift.flags.full_absent_reconciliation = True
            shift.process_auto_attendance()
            frappe.db.commit()
        except Exception:
            # The watermark was not advanced for this shift. Continue with the others.
            frappe.db.rollback()
            frappe.log_error(
                title="Full absent reconciliation failed for Shift Type {0}".format(
                    shift_name
                ),
                message=frappe.get_traceback(),
            )
