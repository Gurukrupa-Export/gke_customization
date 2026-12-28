"""Date-based single-DocType ledger for Security Duty Management.

Each guard assignment is one Duty Assignment Log document. There is no batch
record and no Draft/Submit lifecycle. New records are created as Active and
are read-only except for the controlled Leave Duty and Switch Places actions.
"""

from __future__ import annotations

from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import getdate, now_datetime, today

from .core import AllocationError, SHIFT_WINDOWS
from .snapshot import pack_snapshot

LEDGER_DOCTYPE = "Duty Assignment Log"


def _service_fn(name):
    """Resolve services lazily to avoid circular imports at module load."""
    from . import services

    return getattr(services, name)


def assert_ledger_contract():
    if not frappe.db.exists("DocType", LEDGER_DOCTYPE):
        raise AllocationError("Duty Assignment Log DocType is missing.")

    meta = frappe.get_meta(LEDGER_DOCTYPE)
    if meta.is_submittable:
        raise AllocationError(
            "Duty Assignment Log must be a non-submittable DocType. Disable Is Submittable in the DocType configuration."
        )

    fields = {
        "company": "Link",
        "branch": "Link",
        "assignment_date": "Date",
        "assignment_type": "Select",
        "employee": "Link",
        "employee_name": "Data",
        "gender": "Data",
        "department": "Link",
        "building": "Select",
        "floor": "Select",
        "shift": "Select",
        "duty_status": "Select",
        "record_status": "Select",
        "left_duty_at": "Datetime",
        "leave_reason": "Small Text",
        "action": "Select",
        "reason": "Small Text",
        "previous_building": "Select",
        "previous_floor": "Select",
        "event_history": "Long Text",
        "assigned_by": "Link",
        "assignment_timestamp": "Datetime",
    }
    for fieldname, fieldtype in fields.items():
        field = meta.get_field(fieldname)
        if not field or field.fieldtype != fieldtype:
            raise AllocationError(
                f"Duty Assignment Log.{fieldname} must be a {fieldtype} field."
            )


def _get_snapshot(company, branch, day, allocation_type):
    if allocation_type == "Regular Duty":
        return _service_fn("regular_guard_pool")(company, day, branch)
    if allocation_type == "OT Allocation":
        return _service_fn("get_ot_snapshot")(company, day, branch)
    raise AllocationError("Select Regular Duty or OT Allocation.")


def _clean_assignments(
    data, snapshot, allocation_type, day, *, allow_multi_department_ot=False
):
    incoming = data.get("assignments") or []
    if not isinstance(incoming, list) or not incoming:
        frappe.throw(_("Select at least one guard before creating the allocation."))

    # A rest-day exception is a specific manager approval, not a browser-only
    # checkbox. The employee must be present in the server-generated D-1 OT list.
    raw_overrides = data.get("rest_day_overrides") or []
    if not isinstance(raw_overrides, list):
        frappe.throw(_("Invalid OT rest-day approval information."))
    rest_day_candidates = {
        row.get("employee"): row
        for row in snapshot.get("rest_day_guards", [])
        if row.get("employee")
    }
    override_reasons = {}
    for override in raw_overrides:
        if not isinstance(override, dict):
            frappe.throw(_("Invalid OT rest-day approval entry."))
        employee = str(override.get("employee") or "").strip()
        reason = str(override.get("reason") or "").strip()
        if not employee or not reason:
            frappe.throw(
                _(
                    "Select a guard and enter a manager approval reason for the OT rest-day exception."
                )
            )
        if employee in override_reasons:
            frappe.throw(_("Duplicate OT rest-day approval for {0}.").format(employee))
        if employee not in rest_day_candidates:
            frappe.throw(
                _("{0} is not eligible for a previous-day OT exception.").format(
                    employee
                )
            )
        if allocation_type != "OT Allocation":
            frappe.throw(
                _("OT rest-day exceptions can only be used for OT Allocation.")
            )
        override_reasons[employee] = reason

    guards = {row.get("employee"): row for row in snapshot.get("guards", [])}
    for employee, reason in override_reasons.items():
        guards[employee] = rest_day_candidates[employee]
    departments = {
        row.get("department"): row for row in snapshot.get("departments", [])
    }
    # In manual OT mode, one selected guard may generate more than one ledger
    # row, but only for different departments and always at the same location.
    # Regular Duty and automatic OT continue to require one row per guard.
    seen_by_employee = {}
    cleaned = []
    for index, item in enumerate(incoming, start=1):
        if not isinstance(item, dict):
            frappe.throw(_("Assignment row {0} is invalid.").format(index))

        employee_id = str(item.get("employee") or "").strip()
        if not employee_id:
            frappe.throw(_("Select an employee in row {0}.").format(index))
        guard = guards.get(employee_id)
        if not guard:
            frappe.throw(
                _(
                    "{0} is no longer eligible for this branch, date and allocation type. Refresh the guard list."
                ).format(employee_id)
            )

        building = str(item.get("building") or "").strip()
        floor = str(item.get("floor") or "").strip()
        shift = str(item.get("shift") or "").strip()
        if not building or not floor:
            frappe.throw(_("Complete Building and Floor for {0}.").format(employee_id))
        if allocation_type == "Regular Duty":
            if not shift:
                frappe.throw(
                    _("A Shift is required for Regular Duty guard {0}.").format(
                        employee_id
                    )
                )
            if shift not in SHIFT_WINDOWS:
                frappe.throw(_("Unsupported Shift for {0}.").format(employee_id))
        else:
            # OT assignments are date-based; Shift is intentionally not used.
            shift = ""

        _service_fn("validate_select_option")(LEDGER_DOCTYPE, "building", building)
        _service_fn("validate_select_option")(LEDGER_DOCTYPE, "floor", floor)
        if shift:
            _service_fn("validate_select_option")(LEDGER_DOCTYPE, "shift", shift)
        department = guard.get("department")
        if allocation_type == "OT Allocation":
            department = str(item.get("department") or "").strip()
            if not department:
                frappe.throw(_("Select an OT Department for {0}.").format(employee_id))
            if department not in departments:
                frappe.throw(
                    _("{0} is not a Department in the approved OT Requests.").format(
                        department
                    )
                )
            # A partial OT selection is valid. In manual mode, a guard may be
            # assigned to several different departments in the same request.
            # Each department becomes a separate Duty Assignment Log record.

        previous_for_guard = seen_by_employee.get(employee_id)
        if previous_for_guard:
            if not (allocation_type == "OT Allocation" and allow_multi_department_ot):
                frappe.throw(_("{0} is selected more than once.").format(employee_id))
            if department in previous_for_guard["departments"]:
                frappe.throw(
                    _("{0} is assigned to {1} more than once.").format(
                        employee_id, department
                    )
                )
            if previous_for_guard["location"] != (building, floor):
                frappe.throw(
                    _(
                        "All OT department records for {0} must use the same Building and Floor."
                    ).format(employee_id)
                )
            if previous_for_guard["gender"] != (guard.get("gender") or ""):
                frappe.throw(
                    _(
                        "Gender must be consistent across OT department records for {0}."
                    ).format(employee_id)
                )
            previous_for_guard["departments"].add(department)
        else:
            seen_by_employee[employee_id] = {
                "departments": {department}
                if allocation_type == "OT Allocation"
                else set(),
                "location": (building, floor),
                "gender": guard.get("gender") or "",
            }

        # Shift stores the planned duty window. Separate from_time/to_time
        # columns are intentionally not stored in this date-based ledger.
        is_rest_day_override = employee_id in override_reasons
        cleaned.append(
            frappe._dict(
                _ot_rest_day_override=is_rest_day_override,
                _ot_rest_day_override_reason=override_reasons.get(employee_id),
                _ot_previous_ot_date=str(day - timedelta(days=1))
                if is_rest_day_override
                else None,
                employee=employee_id,
                employee_name=guard.get("employee_name") or employee_id,
                gender=guard.get("gender") or "",
                department=department,
                building=building,
                floor=floor,
                shift=shift or None,
                duty_status="On Duty",
                record_status="Active",
                assignment_date=day,
                assignment_type=allocation_type,
                company=data.get("company"),
                branch=data.get("branch"),
            )
        )

    selected_ids = {row.employee for row in cleaned}
    unused_overrides = sorted(set(override_reasons) - selected_ids)
    if unused_overrides:
        frappe.throw(
            _(
                "OT rest-day approval was provided for guards not selected in this allocation: {0}."
            ).format(", ".join(unused_overrides[:20]))
        )
    return cleaned


def _assert_no_active_duplicate(rows):
    """Prevent a guard from receiving the same duty type twice on one date."""
    employee_ids = sorted({row.employee for row in rows})
    if not employee_ids:
        return

    existing = frappe.get_all(
        LEDGER_DOCTYPE,
        filters={
            "assignment_date": rows[0].assignment_date,
            "assignment_type": rows[0].assignment_type,
            "record_status": "Active",
            "employee": ["in", employee_ids],
        },
        fields=["name", "employee"],
        limit_page_length=0,
    )
    if existing:
        by_employee = {row.employee: row.name for row in existing}
        employee_id = sorted(by_employee)[0]
        frappe.throw(
            _("{0} already has an active {1} assignment on {2} ({3}).").format(
                employee_id,
                rows[0].assignment_type,
                rows[0].assignment_date,
                by_employee[employee_id],
            )
        )


def _expected_available_regular_guard_ids(snapshot, day):
    """Return the available regular guard IDs after same-day assignments."""
    candidate_ids = {
        row.get("employee")
        for row in (snapshot.get("guards") or [])
        if row.get("employee")
    }
    if not candidate_ids:
        return set()

    unavailable = set(
        frappe.get_all(
            LEDGER_DOCTYPE,
            filters={
                "assignment_date": day,
                "assignment_type": "Regular Duty",
                "record_status": "Active",
                "employee": ["in", sorted(candidate_ids)],
            },
            pluck="employee",
            limit_page_length=0,
        )
    )
    return candidate_ids - unavailable


def create_assignments(data):
    """Create final, read-only guard assignments directly; no draft or submit."""
    assert_ledger_contract()
    if not isinstance(data, dict):
        frappe.throw(_("Invalid allocation payload."))

    company = str(data.get("company") or "").strip()
    branch = str(data.get("branch") or "").strip()
    allocation_type = str(data.get("allocation_type") or "").strip()
    day = getdate(data.get("allocation_date") or today())

    if not company or not branch:
        frappe.throw(_("Company and Branch are required."))
    if allocation_type not in {"Regular Duty", "OT Allocation"}:
        frappe.throw(_("Select Regular Duty or OT Allocation."))

    _service_fn("assert_manager")(company, write=True)
    if not frappe.db.exists("Branch", branch):
        frappe.throw(_("Branch does not exist."))
    branch_meta = frappe.get_meta("Branch")
    if branch_meta.has_field("company"):
        branch_company = frappe.db.get_value("Branch", branch, "company")
        if branch_company and branch_company != company:
            frappe.throw(_("The selected Branch does not belong to this Company."))

    allocation_mode = "Manual"
    if allocation_type == "OT Allocation":
        allocation_mode = (
            str(data.get("ot_allocation_mode") or "Manual").strip().title()
        )
        if allocation_mode not in {"Manual", "Automatic"}:
            frappe.throw(_("Invalid OT allocation mode."))

    allow_multi_department_ot = (
        allocation_type == "OT Allocation" and allocation_mode == "Manual"
    )
    snapshot = _get_snapshot(company, branch, day, allocation_type)
    rows = _clean_assignments(
        data,
        snapshot,
        allocation_type,
        day,
        allow_multi_department_ot=allow_multi_department_ot,
    )

    if allocation_type == "Regular Duty" and data.get("assign_all_eligible"):
        expected = _expected_available_regular_guard_ids(snapshot, day)
        selected = {row.employee for row in rows}
        missing = sorted(expected - selected)
        unexpected = sorted(selected - expected)
        if missing or unexpected:
            details = []
            if missing:
                details.append("Not included: " + ", ".join(missing[:20]))
            if unexpected:
                details.append("Not available: " + ", ".join(unexpected[:20]))
            frappe.throw(
                _(
                    "Random Allocation must include every eligible guard exactly once. {0}"
                ).format("; ".join(details))
            )

    # Serialize allocations to this guard set before checking daily quotas.
    _service_fn("lock_guards")([row.employee for row in rows])

    if allocation_type == "OT Allocation":
        # Gender is required for every OT assignment, whether the assignment is
        # made manually or through Random Allocation.
        invalid_gender = [
            row.employee for row in rows if row.gender not in {"Male", "Female"}
        ]
        if invalid_gender:
            frappe.throw(
                _(
                    "The following guards must have a valid Male/Female gender for OT allocation: {0}."
                ).format(", ".join(invalid_gender[:20]))
            )

        # Manual assignment is an explicit manager decision. It must not be
        # blocked because the calculated department quota is already reached or
        # was exceeded by historical records. Random Allocation still observes
        # the approved OT Request quotas and is validated server-side.
        if allocation_mode == "Automatic":
            # Lock the approved OT Request documents that define this department/day
            # demand. Concurrent automatic submissions calculate remaining quota
            # after the previous transaction commits.
            request_names = sorted(
                {
                    str(source.get("ot_request"))
                    for source in (snapshot.get("sources") or [])
                    if source.get("ot_request")
                }
            )
            if request_names:
                OTRequest = frappe.qb.DocType("OT Request")
                for batch in _service_fn("chunks")(request_names):
                    (
                        frappe.qb.from_(OTRequest)
                        .select(OTRequest.name)
                        .where(OTRequest.name.isin(batch))
                        .orderby(OTRequest.name)
                        .for_update()
                        .run()
                    )

            quota = {
                row.get("department"): {
                    "Male": int(row.get("required_male_guards") or 0),
                    "Female": int(row.get("required_female_guards") or 0),
                }
                for row in snapshot.get("departments", [])
            }

            existing_rows = frappe.get_all(
                LEDGER_DOCTYPE,
                filters={
                    "company": company,
                    "branch": branch,
                    "assignment_date": day,
                    "assignment_type": "OT Allocation",
                    "record_status": "Active",
                },
                fields=["employee", "department", "gender"],
                limit_page_length=0,
            )
            assigned = {}
            for existing in existing_rows:
                department = existing.get("department")
                gender = str(existing.get("gender") or "").strip().title()
                if department and gender in {"Male", "Female"}:
                    assigned.setdefault(department, {"Male": 0, "Female": 0})
                    assigned[department][gender] += 1

            for row in rows:
                assigned.setdefault(row.department, {"Male": 0, "Female": 0})
                assigned[row.department][row.gender] += 1

            overfilled = []
            for department, counts in assigned.items():
                expected = quota.get(department, {"Male": 0, "Female": 0})
                for gender in ("Male", "Female"):
                    if counts[gender] > expected[gender]:
                        overfilled.append(
                            f"{department}: {counts[gender]} {gender} guard(s) assigned, "
                            f"but only {expected[gender]} required"
                        )
            if overfilled:
                frappe.throw(
                    _(
                        "OT automatic allocation exceeds the department requirements: {0}."
                    ).format("; ".join(overfilled))
                )

    # Check same-date duplicates and adjacent-day OT conflicts after acquiring locks.
    _assert_no_active_duplicate(rows)
    _service_fn("assert_ledger_conflicts")(
        rows,
        lock=False,
        allow_multi_department_ot=allow_multi_department_ot,
    )

    ot_snapshot_json = None
    if allocation_type == "OT Allocation":
        ot_snapshot_json = pack_snapshot(
            {
                "workers": [],
                "floors": [],
                "departments": snapshot.get("departments", []),
                "sources": snapshot.get("sources", []),
                "excluded": [],
                "warnings": [],
            }
        )

    created = []
    for row in rows:
        doc = frappe.new_doc(LEDGER_DOCTYPE)
        doc.update(
            {key: value for key, value in row.items() if not str(key).startswith("_")}
        )
        doc.ot_snapshot_json = ot_snapshot_json
        if row.get("_ot_rest_day_override"):
            doc.flags.security_ot_rest_day_override = True
            doc.flags.security_ot_rest_day_override_reason = row.get(
                "_ot_rest_day_override_reason"
            )
            doc.flags.security_ot_previous_ot_date = row.get("_ot_previous_ot_date")
        doc.record_status = "Active"
        doc.duty_status = "On Duty"
        doc.action = "Assigned"
        doc.assigned_by = frappe.session.user
        doc.assignment_timestamp = now_datetime()
        doc.flags.security_internal_write = True
        doc.insert(ignore_permissions=True)
        created.append(
            {
                "name": doc.name,
                "employee": doc.employee,
                "employee_name": doc.employee_name,
                "building": doc.building,
                "floor": doc.floor,
                "shift": doc.shift,
                "department": doc.department,
                "duty_status": doc.duty_status,
                "record_status": doc.record_status,
                "rest_day_override": bool(row.get("_ot_rest_day_override")),
            }
        )

    return {
        "status": "success",
        "allocation_date": str(day),
        "allocation_type": allocation_type,
        "company": company,
        "branch": branch,
        "record_count": len(created),
        "records": created,
    }


def get_day_assignments(company, branch, day, allocation_type):
    assert_ledger_contract()
    _service_fn("assert_manager")(company)
    filters = {
        "company": company,
        "branch": branch,
        "assignment_date": getdate(day),
        "assignment_type": allocation_type,
        "record_status": ["in", ["Active", "Cancelled"]],
    }
    rows = frappe.get_all(
        LEDGER_DOCTYPE,
        filters=filters,
        fields=[
            "name",
            "assignment_type",
            "assignment_date",
            "employee",
            "employee_name",
            "department",
            "building",
            "floor",
            "shift",
            "duty_status",
            "record_status",
            "action",
            "reason",
            "assigned_by",
            "assignment_timestamp",
        ],
        order_by="building asc, floor asc, employee_name asc",
        limit_page_length=0,
    )

    # Keep this list query small. Audit history is loaded on demand.
    return rows


def _load_active_assignment(record_name):
    doc = frappe.get_doc(LEDGER_DOCTYPE, record_name)
    _service_fn("assert_manager")(doc.company, write=True)
    if doc.record_status != "Active":
        frappe.throw(_("This assignment is not active."))
    if doc.duty_status != "On Duty":
        frappe.throw(_("Only guards currently On Duty can use this action."))
    return doc


def _related_active_assignment_docs(doc):
    """Load all live OT department rows for a guard/date as one physical post."""
    if doc.assignment_type != "OT Allocation":
        return [doc]

    names = frappe.get_all(
        LEDGER_DOCTYPE,
        filters={
            "company": doc.company,
            "branch": doc.branch,
            "assignment_date": doc.assignment_date,
            "assignment_type": "OT Allocation",
            "employee": doc.employee,
            "record_status": "Active",
            "duty_status": "On Duty",
        },
        pluck="name",
        order_by="name asc",
        limit_page_length=0,
    )
    return [_load_active_assignment(name) for name in names] or [doc]


def reassign_guard(record_name, new_building, new_floor, reason):
    """Reassign a guard; all same-day OT department logs move together."""
    record_name = str(record_name or "").strip()
    new_building = str(new_building or "").strip()
    new_floor = str(new_floor or "").strip()
    reason = str(reason or "").strip()

    if not record_name:
        frappe.throw(_("Select an assignment to reassign."))
    if not new_building or not new_floor:
        frappe.throw(_("Select both a new Building and Floor."))
    if not reason:
        frappe.throw(_("Reassignment reason is required."))

    doc = _load_active_assignment(record_name)
    employee = doc.employee
    _service_fn("lock_guards")([employee])
    # Reload after lock to avoid overwriting a concurrent Leave Duty or Switch Places action.
    doc = _load_active_assignment(record_name)
    related_docs = _related_active_assignment_docs(doc)

    if all(
        (row.building, row.floor) == (new_building, new_floor) for row in related_docs
    ):
        frappe.throw(_("The guard is already assigned to this Building and Floor."))

    _service_fn("validate_select_option")(LEDGER_DOCTYPE, "building", new_building)
    _service_fn("validate_select_option")(LEDGER_DOCTYPE, "floor", new_floor)
    old_building, old_floor = doc.building, doc.floor
    timestamp = now_datetime()
    for related in sorted(related_docs, key=lambda row: row.name):
        related.previous_building = related.building
        related.previous_floor = related.floor
        related.building = new_building
        related.floor = new_floor
        related.action = "Reassigned"
        related.reason = reason
        related.assigned_by = frappe.session.user
        related.assignment_timestamp = timestamp
        related.flags.security_internal_write = True
        related.flags.security_ledger_action = "Reassigned"
        related.save(ignore_permissions=True)

    return {
        "status": "success",
        "message": _("{0} was reassigned successfully.").format(
            doc.employee_name or doc.employee
        ),
        "name": doc.name,
        "employee": doc.employee,
        "previous_building": old_building,
        "previous_floor": old_floor,
        "building": new_building,
        "floor": new_floor,
        "updated_records": [row.name for row in related_docs],
    }


def switch_places(first_record, second_record, reason):
    """Swap physical posts; all OT department logs for each guard move together."""
    first_name = str(first_record or "").strip()
    second_name = str(second_record or "").strip()
    reason = str(reason or "").strip()
    if not first_name or not second_name or first_name == second_name:
        frappe.throw(_("Select two different guard assignments."))
    if not reason:
        frappe.throw(_("Enter a reason for switching places."))

    first = _load_active_assignment(first_name)
    second = _load_active_assignment(second_name)
    if first.employee == second.employee:
        frappe.throw(
            _(
                "Select two different guards, not two department records for the same guard."
            )
        )

    def scope(doc):
        return (
            doc.company,
            doc.branch,
            str(doc.assignment_date),
            doc.assignment_type,
        )

    if scope(first) != scope(second):
        frappe.throw(
            _(
                "You can switch places only between guards in the same Company, Branch, Date and Allocation Type."
            )
        )

    # Serialize place changes against assignment creation and Leave Duty.
    _service_fn("lock_guards")([first.employee, second.employee])
    first = _load_active_assignment(first_name)
    second = _load_active_assignment(second_name)
    if first.employee == second.employee:
        frappe.throw(
            _(
                "Select two different guards, not two department records for the same guard."
            )
        )
    if scope(first) != scope(second):
        frappe.throw(
            _(
                "You can switch places only between guards in the same Company, Branch, Date and Allocation Type."
            )
        )

    first_group = _related_active_assignment_docs(first)
    second_group = _related_active_assignment_docs(second)
    first_locations = {(row.building, row.floor) for row in first_group}
    second_locations = {(row.building, row.floor) for row in second_group}
    if len(first_locations) != 1 or len(second_locations) != 1:
        frappe.throw(
            _(
                "The selected guard has inconsistent department locations. Reassign that guard first."
            )
        )
    first_building, first_floor = next(iter(first_locations))
    second_building, second_floor = next(iter(second_locations))
    if (first_building, first_floor) == (second_building, second_floor):
        frappe.throw(
            _("Both guards already have the same place. Choose another guard.")
        )

    _service_fn("validate_select_option")(LEDGER_DOCTYPE, "building", second_building)
    _service_fn("validate_select_option")(LEDGER_DOCTYPE, "floor", second_floor)
    _service_fn("validate_select_option")(LEDGER_DOCTYPE, "building", first_building)
    _service_fn("validate_select_option")(LEDGER_DOCTYPE, "floor", first_floor)

    updates = []
    for related in first_group:
        updates.append(
            (related, second_building, second_floor, related.building, related.floor)
        )
    for related in second_group:
        updates.append(
            (related, first_building, first_floor, related.building, related.floor)
        )

    timestamp = now_datetime()
    for doc, new_building, new_floor, old_building, old_floor in sorted(
        updates, key=lambda item: item[0].name
    ):
        doc.previous_building = old_building
        doc.previous_floor = old_floor
        doc.building = new_building
        doc.floor = new_floor
        doc.action = "Switched Places"
        doc.reason = reason
        doc.assigned_by = frappe.session.user
        doc.assignment_timestamp = timestamp
        doc.flags.security_internal_write = True
        doc.flags.security_ledger_action = "Switched Places"
        doc.save(ignore_permissions=True)

    return {
        "status": "success",
        "message": _("Places switched successfully."),
        "records": [item[0].name for item in updates],
    }


def leave_duty(record_name, reason):
    doc = _load_active_assignment(record_name)
    # For OT, a guard is one physical post even when they cover several departments.
    # Mark every department log Left Duty together so no active department row remains.
    _service_fn("lock_guards")([doc.employee])
    doc = _load_active_assignment(record_name)
    reason = str(reason or "").strip()
    if not reason:
        frappe.throw(_("Leave Duty reason is required."))

    related_docs = _related_active_assignment_docs(doc)
    timestamp = now_datetime()
    for related in sorted(related_docs, key=lambda row: row.name):
        related.duty_status = "Left Duty"
        related.left_duty_at = timestamp
        related.leave_reason = reason
        related.action = "Left Duty"
        related.reason = reason
        related.assigned_by = frappe.session.user
        related.assignment_timestamp = timestamp
        related.flags.security_internal_write = True
        related.flags.security_ledger_action = "Left Duty"
        related.save(ignore_permissions=True)

    return {
        "status": "success",
        "name": doc.name,
        "duty_status": "Left Duty",
        "record_status": doc.record_status,
        "updated_records": [row.name for row in related_docs],
    }
