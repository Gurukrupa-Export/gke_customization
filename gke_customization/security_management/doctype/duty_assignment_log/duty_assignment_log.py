"""Read-only Duty Assignment Log with controlled portal actions.

The DocType is intentionally non-submittable. Each row is one dated guard
assignment. All creation and changes are made by validated portal APIs.
"""

import json

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime

from ...core import SHIFT_WINDOWS


class DutyAssignmentLog(Document):
    def before_insert(self):
        if not self.flags.get("security_internal_write"):
            frappe.throw(
                _(
                    "Duty Assignment Log records must be created through the Security Management portal."
                ),
                frappe.PermissionError,
            )
        self.record_status = "Active"
        self.duty_status = "On Duty"
        self.action = "Assigned"
        self.assigned_by = frappe.session.user
        self.assignment_timestamp = self.assignment_timestamp or now_datetime()
        assignment_details = {
            "building": self.building,
            "floor": self.floor,
            "shift": self.shift,
        }
        if self.flags.get("security_ot_rest_day_override"):
            approval_reason = str(
                self.flags.get("security_ot_rest_day_override_reason") or ""
            ).strip()
            if not approval_reason:
                frappe.throw(
                    _(
                        "A manager approval reason is required for the OT rest-day exception."
                    )
                )
            previous_ot_date = self.flags.get("security_ot_previous_ot_date")
            assignment_details.update(
                {
                    "rest_day_exception_approved": True,
                    "previous_ot_date": str(previous_ot_date or ""),
                    "approval_reason": approval_reason,
                    "approved_by": frappe.session.user,
                }
            )
        self._append_event("Assigned", assignment_details)
        if self.flags.get("security_ot_rest_day_override"):
            self._append_event(
                "OT Rest-Day Override Approved",
                {
                    "previous_ot_date": str(
                        self.flags.get("security_ot_previous_ot_date") or ""
                    ),
                    "approval_reason": str(
                        self.flags.get("security_ot_rest_day_override_reason") or ""
                    ).strip(),
                    "approved_by": frappe.session.user,
                },
            )

    def before_submit(self):
        frappe.throw(
            _(
                "Duty Assignment Log is non-submittable. Portal assignments are created as final read-only records."
            ),
            frappe.PermissionError,
        )

    def before_cancel(self):
        frappe.throw(
            _(
                "Duty Assignment Log cannot be cancelled through Desk. Use the controlled Security Management actions."
            ),
            frappe.PermissionError,
        )

    def validate(self):
        # Import services at runtime, after Frappe has finished resolving the
        # controller and portal modules. This avoids partial-module imports.
        from ...services import assert_manager, validate_select_option

        if not self.flags.get("security_internal_write"):
            frappe.throw(
                _(
                    "Duty Assignment Log is read-only. Use the Security Management portal actions."
                ),
                frappe.PermissionError,
            )

        assert_manager(self.company, write=True)

        required = (
            "company",
            "branch",
            "assignment_date",
            "assignment_type",
            "employee",
            "building",
            "floor",
        )
        missing = [field for field in required if not self.get(field)]
        if missing:
            frappe.throw(_("Missing required fields: {0}.").format(", ".join(missing)))

        if self.assignment_type not in {"Regular Duty", "OT Allocation"}:
            frappe.throw(_("Invalid allocation type."))
        if self.assignment_type == "Regular Duty":
            if not self.shift or self.shift not in SHIFT_WINDOWS:
                frappe.throw(_("A valid Shift is required for Regular Duty."))
        else:
            # OT allocations are date-based and do not use a shift.
            self.shift = None

        validate_select_option("Duty Assignment Log", "building", self.building)
        validate_select_option("Duty Assignment Log", "floor", self.floor)
        if self.shift:
            validate_select_option("Duty Assignment Log", "shift", self.shift)
        # No from_time/to_time fields are stored. The selected Shift is the
        # source for its configured time window when conflict checks need it.

        self.record_status = self.record_status or "Active"
        self.duty_status = self.duty_status or "On Duty"
        if self.record_status not in {"Active", "Cancelled", "Historical"}:
            frappe.throw(_("Invalid record status."))
        if self.duty_status not in {"On Duty", "Left Duty"}:
            frappe.throw(_("Invalid duty status."))

        if self.assignment_type == "Regular Duty":
            self.department = self.department or None
        elif not self.department:
            frappe.throw(_("OT Department is required."))

        # Existing records are immutable except for explicit, audited actions.
        if not self.is_new():
            self._validate_controlled_update()

    def _validate_controlled_update(self):
        action = self.flags.get("security_ledger_action")
        before = self.get_doc_before_save()
        if not before:
            frappe.throw(_("The previous assignment state could not be loaded."))
        if before.record_status != "Active":
            frappe.throw(_("Only active assignment records can be changed."))

        if action == "Reassigned":
            if before.duty_status != "On Duty":
                frappe.throw(_("Only guards currently On Duty can be reassigned."))
            if not (self.reason or "").strip():
                frappe.throw(_("Reassignment reason is required."))
            if (before.building, before.floor) == (self.building, self.floor):
                frappe.throw(_("Choose a different Building or Floor."))
            allowed = {
                "building",
                "floor",
                "previous_building",
                "previous_floor",
                "action",
                "reason",
                "event_history",
                "assigned_by",
                "assignment_timestamp",
            }
            self._assert_only_fields_changed(before, allowed)
            self._append_event(
                "Reassigned",
                {
                    "from_building": before.building,
                    "from_floor": before.floor,
                    "to_building": self.building,
                    "to_floor": self.floor,
                    "reason": self.reason,
                },
            )
        elif action == "Switched Places":
            if before.duty_status != "On Duty":
                frappe.throw(_("Only guards currently On Duty can switch places."))
            if not (self.reason or "").strip():
                frappe.throw(_("Switch Places reason is required."))
            if (before.building, before.floor) == (self.building, self.floor):
                frappe.throw(_("Choose a different Building or Floor."))
            allowed = {
                "building",
                "floor",
                "previous_building",
                "previous_floor",
                "action",
                "reason",
                "event_history",
                "assigned_by",
                "assignment_timestamp",
            }
            self._assert_only_fields_changed(before, allowed)
            self._append_event(
                "Switched Places",
                {
                    "from_building": before.building,
                    "from_floor": before.floor,
                    "to_building": self.building,
                    "to_floor": self.floor,
                    "reason": self.reason,
                },
            )
        elif action == "Left Duty":
            if before.duty_status == "Left Duty":
                frappe.throw(_("This guard is already marked Left Duty."))
            if (
                self.duty_status != "Left Duty"
                or not self.left_duty_at
                or not (self.leave_reason or "").strip()
            ):
                frappe.throw(_("Leave Duty requires a timestamp and reason."))
            allowed = {
                "duty_status",
                "left_duty_at",
                "leave_reason",
                "action",
                "reason",
                "event_history",
                "assigned_by",
                "assignment_timestamp",
            }
            self._assert_only_fields_changed(before, allowed)
            self._append_event(
                "Left Duty",
                {"at": str(self.left_duty_at), "reason": self.leave_reason},
            )
        elif action == "Cancelled":
            if not (self.reason or "").strip():
                frappe.throw(_("Cancellation reason is required."))
            self.record_status = "Cancelled"
            allowed = {
                "record_status",
                "action",
                "reason",
                "event_history",
                "assigned_by",
                "assignment_timestamp",
            }
            self._assert_only_fields_changed(before, allowed)
            self._append_event("Cancelled", {"reason": self.reason})
        else:
            frappe.throw(
                _(
                    "Assignment records are read-only. Use Reassign, Switch Places or Leave Duty."
                )
            )

        self.assignment_timestamp = now_datetime()
        self.assigned_by = frappe.session.user

    def _assert_only_fields_changed(self, before, allowed):
        ignored = set(allowed) | {"modified", "modified_by", "docstatus"}
        for field in self.meta.get_valid_columns():
            if field in ignored or field in {"name", "owner", "creation"}:
                continue
            if str(self.get(field) or "") != str(before.get(field) or ""):
                frappe.throw(
                    _("Field {0} cannot be changed after assignment creation.").format(
                        field
                    )
                )

    def on_trash(self):
        frappe.throw(
            _(
                "Duty Assignment Log records are retained for audit and cannot be deleted."
            )
        )

    def before_rename(self, old_name, new_name, merge=False):
        frappe.throw(_("Duty Assignment Log records cannot be renamed or merged."))

    def _append_event(self, event, details=None):
        try:
            history = json.loads(self.event_history or "[]")
            if not isinstance(history, list):
                history = []
        except (TypeError, ValueError):
            history = []
        history.append(
            {
                "event": event,
                "at": str(now_datetime()),
                "by": frappe.session.user,
                "details": details or {},
            }
        )
        self.event_history = json.dumps(history, ensure_ascii=False, default=str)
