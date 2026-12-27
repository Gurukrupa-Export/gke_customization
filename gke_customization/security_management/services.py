"""Company-scoped, batch-query data access for the security module.

Public callers must go through api.py. Internal get_all/query-builder reads are
intentional: conflict checks must include assignments hidden by user permissions.
The service checks the manager's company access and refuses partial OT-request
visibility rather than silently under-counting a floor.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, time, timedelta
from time import perf_counter

import frappe
from frappe import _
from frappe.utils import cint, getdate, get_datetime, now_datetime
from frappe.query_builder.functions import Max

from .config import get_settings

from .core import (
    AllocationError,
    SHIFT_WINDOWS,
    aggregate_workers,
    canonical_gender,
    duration_hours,
    exclusion_reason,
    interval,
    normalize_location,
    normalized_text,
)

MANAGER_ROLES = {"System Manager", "Security"}
BATCH_SIZE = 500


def chunks(values, size=BATCH_SIZE):
    values = list(values)
    for index in range(0, len(values), size):
        yield values[index : index + size]


def assert_manager(company=None, *, write=False):
    """Authorize trusted Security Managers for controlled module APIs.

    A Security Manager can use the dedicated web portal without receiving Desk
    permissions on the Duty Assignment Log DocType. System Manager keeps
    the normal Frappe permission path. Company read permission is still checked
    to respect company-level access restrictions.
    """
    roles = set(frappe.get_roles())
    if frappe.session.user == "Guest" or not (MANAGER_ROLES & roles):
        frappe.throw(
            _("Security Manager or System Manager access is required."),
            frappe.PermissionError,
        )

    # Security Manager is the explicit authorization boundary for this custom
    # portal. Do not grant this role DocType permissions merely to make API
    # methods work; standard Desk/REST access remains controlled by Frappe.
    if "Security Manager" not in roles and not frappe.has_permission(
        "Duty Assignment Log", "write" if write else "read"
    ):
        frappe.throw(
            _("You do not have access to Duty Assignment Log."), frappe.PermissionError
        )

    if company:
        frappe.get_doc("Company", company).check_permission("read")


def settings():
    return get_settings()


def required_field(meta, name, types=None):
    field = meta.get_field(name) if name else None
    if not field or (types and field.fieldtype not in types):
        expected = "/".join(types or ["a stored field"])
        raise AllocationError(
            f"Security Management requires {meta.name}.{name or '(blank)'} to be {expected}."
        )
    return field


def assert_checkin_fields():
    """Validate Employee Checkin fields required by branch-wise guard sourcing."""
    meta = frappe.get_meta("Employee Checkin")
    branch = required_field(meta, "custom_branch", {"Link"})
    if branch.options != "Branch":
        raise AllocationError("Employee Checkin.custom_branch must link to Branch.")
    department = required_field(meta, "custom_department", {"Link"})
    if department.options != "Department":
        raise AllocationError(
            "Employee Checkin.custom_department must link to Department."
        )


def validate_select_option(doctype, fieldname, value):
    """Reject values not configured in a module-owned Select field."""
    meta = frappe.get_meta(doctype)
    field = required_field(meta, fieldname, {"Select"})
    allowed = {
        line.strip() for line in (field.options or "").splitlines() if line.strip()
    }
    value = str(value or "").strip()
    if not value or value not in allowed:
        raise AllocationError(
            f"{value or '(blank)'} is not a valid {doctype}.{fieldname} option. "
            "Update the Select options before using this value."
        )
    return value


def resolve_schema(config=None):
    """Validate custom mappings against real metadata, not assumed SQL columns."""
    config = config or settings()
    if not frappe.db.exists("DocType", "OT Request"):
        raise AllocationError(
            "OT Request is not installed. Its DocType was not included in the supplied module."
        )
    parent = frappe.get_meta("OT Request")
    required_field(parent, config.request_date_field, {"Date"})
    required_field(parent, config.request_branch_field, {"Link"})
    department_field = required_field(parent, config.request_department_field, {"Link"})
    if parent.get_field(config.request_branch_field).options != "Branch":
        raise AllocationError("The OT Request Branch field must link to Branch.")
    if department_field.options != "Department":
        raise AllocationError(
            "The OT Request Department field must link to Department."
        )
    assert_checkin_fields()
    company_field = required_field(parent, config.request_company_field, {"Link"})
    if company_field.options != "Company":
        raise AllocationError("The OT Request company mapping must link to Company.")
    table = required_field(parent, config.request_table_field, {"Table"})
    child = frappe.get_meta(table.options)
    employee_field = config.request_employee_field
    if not employee_field:
        candidates = [
            name
            for name in ("employee", "emp_id", "employee_id")
            if child.has_field(name)
        ]
        if len(candidates) != 1:
            raise AllocationError(
                f"Set the exact employee field in security_management/config.py. Found: {', '.join(candidates) or 'none'}."
            )
        employee_field = candidates[0]
    emp_field = required_field(child, employee_field, {"Link", "Data"})
    if emp_field.fieldtype == "Link" and emp_field.options != "Employee":
        raise AllocationError("The mapped child employee field must link to Employee.")
    if config.request_hours_field:
        required_field(
            parent, config.request_hours_field, {"Time", "Duration", "Float", "Int"}
        )
    if bool(config.request_start_field) != bool(config.request_end_field):
        raise AllocationError(
            "Configure both request start/end fields, or leave both blank."
        )
    for name in (config.request_start_field, config.request_end_field):
        if name:
            required_field(parent, name, {"Time"})
    states = [
        line.strip()
        for line in (config.approved_status_values or "").splitlines()
        if line.strip()
    ]
    if config.request_status_field:
        required_field(parent, config.request_status_field, {"Data", "Select", "Link"})
        if not states:
            raise AllocationError("Configure at least one exact Approved Status Value.")
    elif not parent.is_submittable:
        raise AllocationError(
            "A non-submittable OT Request needs an approval status field and approved values. Draft requests are never treated as approved."
        )
    source = config.location_source
    if source == "OT row":
        required_field(child, config.location_field, {"Data", "Small Text", "Link"})
    elif source == "Employee":
        required_field(
            frappe.get_meta("Employee"),
            config.location_field,
            {"Data", "Small Text", "Link"},
        )
    elif source == "OT row then check-in":
        if child.has_field(config.location_field):
            required_field(child, config.location_field, {"Data", "Small Text", "Link"})
        required_field(
            frappe.get_meta("Employee Checkin"),
            config.location_field,
            {"Data", "Small Text", "Link"},
        )
    elif source == "Check-in":
        required_field(
            frappe.get_meta("Employee Checkin"),
            config.location_field,
            {"Data", "Small Text", "Link"},
        )
    else:
        raise AllocationError("Select a valid Worker Location Source.")
    return frappe._dict(
        parent=parent,
        child=child,
        child_type=table.options,
        employee_field=employee_field,
        states=states,
    )


def fetch_employees(
    ids=None,
    *,
    company=None,
    security_only=False,
    active_only=False,
    location_field=None,
):
    fields = [
        "name",
        "employee_name",
        "gender",
        "department",
        "status",
        "company",
    ]
    if location_field and location_field not in fields:
        fields.append(location_field)
    filters = {"company": company} if company else {}
    if security_only:
        filters.update(
            status="Active",
            department=["like", f"{settings().security_department_prefix}%"],
        )
    elif active_only:
        filters["status"] = "Active"
    result = {}
    batches = chunks(sorted(set(ids))) if ids is not None else [None]
    for batch in batches:
        current = dict(filters)
        if batch is not None:
            current["name"] = ["in", batch]
        for row in frappe.get_all(
            "Employee", filters=current, fields=fields, limit_page_length=0
        ):
            row["employee"] = row.name
            row["gender"] = canonical_gender(row.gender)
            result[row.name] = row
    return result


def _history_record(row):
    """Normalize one active Duty Assignment Log record for conflict checks."""
    day = getdate(row.assignment_date)
    start_at = end_at = None
    if row.assignment_type == "Regular Duty":
        shift_window = SHIFT_WINDOWS.get(row.get("shift"))
        if shift_window:
            start_at, end_at = interval(day, *shift_window)

    return frappe._dict(
        employee=row.employee,
        allocation_date=day,
        allocation_type=row.assignment_type,
        source_document=None,
        start_at=start_at,
        end_at=end_at,
        is_cancelled=0,
        counts_for_rest=row.assignment_type == "OT Allocation",
        unknown_window=False,
    )


def _assignment_history_rows(
    employee_ids,
    *,
    from_date=None,
    to_date=None,
    overtime_only=False,
    exclude_doc=None,
    lock=False,
):
    """Batch-read active Duty Assignment Log rows for conflict validation."""
    employee_ids = sorted(set(employee_ids or []))
    if not employee_ids:
        return []

    Ledger = frappe.qb.DocType("Duty Assignment Log")
    output = []
    for batch in chunks(employee_ids):
        condition = Ledger.employee.isin(batch) & (Ledger.record_status == "Active")
        if from_date is not None:
            condition = condition & (Ledger.assignment_date >= from_date)
        if to_date is not None:
            condition = condition & (Ledger.assignment_date <= to_date)
        if overtime_only:
            condition = condition & (Ledger.assignment_type == "OT Allocation")
        if exclude_doc:
            condition = condition & (Ledger.name != exclude_doc)

        query = (
            frappe.qb.from_(Ledger)
            .select(
                Ledger.employee,
                Ledger.assignment_date,
                Ledger.assignment_type,
                Ledger.shift,
                Ledger.duty_status,
                Ledger.record_status,
            )
            .where(condition)
            .orderby(Ledger.assignment_date)
            .orderby(Ledger.employee)
        )
        if lock:
            query = query.for_update()

        for row in query.run(as_dict=True):
            # A Left Duty record remains in the day's audit/register but does not
            # reserve future duty dates or impose the OT rest-day restriction.
            if (row.get("duty_status") or "On Duty") == "Left Duty":
                continue
            output.append(_history_record(row))

    return output


def booking_history(employee_ids, day, *, exclude_doc=None, lock=False):
    """Adjacent dates include overnight overlap and the no-consecutive-OT rule."""
    return _assignment_history_rows(
        employee_ids,
        from_date=day - timedelta(days=1),
        to_date=day + timedelta(days=1),
        exclude_doc=exclude_doc,
        lock=lock,
    )


def last_ot_dates(employee_ids, day):
    """Return each guard's latest historical active OT date from the ledger."""
    result = {}
    employee_ids = sorted(set(employee_ids or []))
    cutoff = getdate(day) - timedelta(days=1)
    if not employee_ids:
        return result

    Ledger = frappe.qb.DocType("Duty Assignment Log")
    for batch in chunks(employee_ids):
        ledger_is_active = Ledger.duty_status.isnull() | (
            Ledger.duty_status != "Left Duty"
        )
        rows = (
            frappe.qb.from_(Ledger)
            .select(Ledger.employee, Max(Ledger.assignment_date).as_("last_ot_date"))
            .where(
                Ledger.employee.isin(batch)
                & (Ledger.assignment_type == "OT Allocation")
                & (Ledger.record_status == "Active")
                & ledger_is_active
                & (Ledger.assignment_date <= cutoff)
            )
            .groupby(Ledger.employee)
            .run(as_dict=True)
        )
        for row in rows:
            result[row.employee] = getdate(row.last_ot_date)

    return result


def lock_guards(employee_ids):
    """Serialize submissions/cancellations per employee until DB commit/rollback.

    Sorted acquisition minimizes deadlocks. Redis/worker availability is not used
    as a substitute for transaction-level scheduling protection.
    """
    Employee = frappe.qb.DocType("Employee")
    for batch in chunks(sorted(set(employee_ids))):
        (
            frappe.qb.from_(Employee)
            .select(Employee.name)
            .where(Employee.name.isin(batch))
            .orderby(Employee.name)
            .for_update()
            .run()
        )


def fetch_latest_company_checkins(
    company, branch, day, cutoff, config, employee_ids=None
):
    """Fetch each employee's latest qualifying IN punch on the allocation date.

    The source query is intentionally bounded to the selected date. Company is
    applied through the Employee join because the standard Employee Checkin
    DocType does not have a company field. The latest-IN check is also bounded
    to that same date, so older check-in history is never scanned for this pool.

    When employee_ids is supplied, the query is additionally restricted to that
    small OT-request candidate set.
    """
    prefix = str(config.security_department_prefix or "Security").strip()
    if not prefix:
        return {}

    day = getdate(day)
    start_at = datetime.combine(day, time.min)
    cutoff = min(cutoff, datetime.combine(day, time.max))
    if cutoff < start_at:
        return {}

    if cint(config.accept_blank_log_type):
        checkin_type = "(c.log_type = 'IN' OR c.log_type IS NULL OR c.log_type = '')"
        newer_type = (
            "(newer.log_type = 'IN' OR newer.log_type IS NULL OR newer.log_type = '')"
        )
    else:
        checkin_type = "c.log_type = 'IN'"
        newer_type = "newer.log_type = 'IN'"

    employee_ids = sorted(set(employee_ids or [])) if employee_ids is not None else None
    if employee_ids is not None and not employee_ids:
        return {}

    employee_batches = chunks(employee_ids) if employee_ids is not None else [None]
    latest = {}
    total_rows = 0
    started = perf_counter()

    for employee_batch in employee_batches:
        employee_condition = ""
        params = [company, branch, prefix + "%", start_at, cutoff]
        if employee_batch is not None:
            placeholders = ", ".join(["%s"] * len(employee_batch))
            employee_condition = f"AND c.employee IN ({placeholders})"
            params.extend(employee_batch)
        params.extend([start_at, cutoff])

        query = f"""
        SELECT
            e.name AS employee,
            e.employee_name,
            e.gender,
            e.department AS employee_department,
            e.status,
            e.company,
            c.name AS checkin_name,
            c.time,
            c.custom_branch,
            c.custom_department
        FROM `tabEmployee Checkin` AS c
        INNER JOIN `tabEmployee` AS e
            ON e.name = c.employee
        WHERE
            e.company = %s
            AND e.status = 'Active'
            AND c.custom_branch = %s
            AND c.custom_department LIKE %s
            AND c.time >= %s
            AND c.time <= %s
            AND {checkin_type}
            {employee_condition}
            AND NOT EXISTS (
                SELECT 1
                FROM `tabEmployee Checkin` AS newer
                WHERE newer.employee = c.employee
                    AND newer.time >= %s
                    AND newer.time <= %s
                    AND {newer_type}
                    AND (
                        newer.time > c.time
                        OR (newer.time = c.time AND newer.name > c.name)
                    )
            )
        """

        rows = frappe.db.sql(query, tuple(params), as_dict=True)
        total_rows += len(rows)
        for row in rows:
            department = str(row.custom_department or "").strip()
            if row.custom_branch != branch or not department.casefold().startswith(
                prefix.casefold()
            ):
                continue
            row["name"] = row.employee
            row["gender"] = canonical_gender(row.gender)
            row["department"] = department
            row["first_checkin_time"] = row.time
            latest[row.employee] = row

    elapsed_ms = round((perf_counter() - started) * 1000)

    timing_bucket = getattr(frappe.flags, "security_management_timings", None)
    if not isinstance(timing_bucket, dict):
        timing_bucket = {}
        frappe.flags.security_management_timings = timing_bucket
    timing_bucket["checkin_query_ms"] = elapsed_ms
    timing_bucket["checkin_rows_returned"] = total_rows
    timing_bucket["checkin_date_window"] = str(day)
    timing_bucket["checkin_candidate_filter"] = "company + branch + allocation date"
    return latest


def checked_in_security_guard_pool(company, allocation_date, branch, config=None):
    """Return active Security guards checked in at this Branch on this date."""
    assert_checkin_fields()
    config = config or settings()
    day = getdate(allocation_date)
    cutoff = min(now_datetime(), datetime.combine(day, time.max))

    latest = fetch_latest_company_checkins(company, branch, day, cutoff, config)
    return latest


def filter_guard_candidates_by_checkin(
    guards, company, allocation_date, branch, config=None
):
    """Keep OT-request guard candidates with a qualifying IN punch on this date."""
    if not guards:
        return {}
    assert_checkin_fields()
    config = config or settings()
    day = getdate(allocation_date)
    cutoff = min(now_datetime(), datetime.combine(day, time.max))
    latest = fetch_latest_company_checkins(
        company,
        branch,
        day,
        cutoff,
        config,
        employee_ids=guards.keys(),
    )

    eligible = {}
    for employee_id, employee in guards.items():
        checkin = latest.get(employee_id)
        if not checkin:
            continue
        employee["department"] = checkin.custom_department
        employee["first_checkin_time"] = checkin.time
        eligible[employee_id] = employee
    return eligible


def get_ot_snapshot(company, allocation_date, branch, *, exclude_doc=None):
    """Build department-wise OT workforce demand for one company/branch/date.

    OT Request parent Department is authoritative. Employee.department is used
    only to identify security employees, never to group workforce demand.
    """
    pipeline_started = perf_counter()
    config = settings()
    schema = resolve_schema(config)
    day = getdate(allocation_date)
    filters = {
        config.request_date_field: day,
        config.request_company_field: company,
        config.request_branch_field: branch,
        "docstatus": 1 if schema.parent.is_submittable else 0,
    }
    if config.request_status_field:
        filters[config.request_status_field] = ["in", schema.states]

    request_query_started = perf_counter()
    requests = frappe.get_all(
        "OT Request",
        filters=filters,
        fields=["name", "modified", config.request_department_field],
        limit_page_length=0,
        order_by="name asc",
    )
    timing_bucket = getattr(frappe.flags, "security_management_timings", None)
    if not isinstance(timing_bucket, dict):
        timing_bucket = {}
        frappe.flags.security_management_timings = timing_bucket
    timing_bucket["ot_request_parent_query_ms"] = round(
        (perf_counter() - request_query_started) * 1000
    )
    timing_bucket["ot_request_parent_rows"] = len(requests)
    if not requests:
        raise AllocationError(
            f"No approved OT Requests for {company}, {branch} on {day}."
        )

    # Security Managers using the dedicated web portal may not have Desk read
    # permission on OT Request. The portal exposes only the approved aggregate
    # for the selected company, branch and date, not the source documents.
    security_manager_portal = "Security Manager" in set(
        frappe.get_roles()
    ) and not frappe.has_permission("OT Request", "read")
    if not security_manager_portal:
        visible = set(
            frappe.get_list(
                "OT Request", filters=filters, pluck="name", limit_page_length=0
            )
        )
        if visible != {r.name for r in requests}:
            frappe.throw(
                _(
                    "You cannot read every approved OT Request for this company/branch/date. Full visibility is required."
                ),
                frappe.PermissionError,
            )

    request_department = {}
    for request in requests:
        department = request.get(config.request_department_field)
        if not department:
            raise AllocationError(f"OT Request {request.name} has no Department.")
        request_department[request.name] = department

    child_query_started = perf_counter()
    child_fields = ["name", "parent", schema.employee_field]
    rows = []
    request_names = [r.name for r in requests]
    for batch in chunks(request_names):
        rows.extend(
            frappe.get_all(
                schema.child_type,
                filters={
                    "parent": ["in", batch],
                    "parenttype": "OT Request",
                    "parentfield": config.request_table_field,
                },
                fields=child_fields,
                limit_page_length=0,
                order_by="parent asc, idx asc",
            )
        )
    timing_bucket["ot_request_child_query_ms"] = round(
        (perf_counter() - child_query_started) * 1000
    )
    timing_bucket["ot_request_child_rows"] = len(rows)

    employee_query_started = perf_counter()
    employee_ids = {
        r.get(schema.employee_field) for r in rows if r.get(schema.employee_field)
    }
    employees = fetch_employees(employee_ids)
    timing_bucket["ot_request_employee_query_ms"] = round(
        (perf_counter() - employee_query_started) * 1000
    )
    timing_bucket["ot_request_unique_employees"] = len(employee_ids)
    prefix = (config.security_department_prefix or "Security").casefold()

    def is_security(employee):
        return (employee.department or "").casefold().startswith(prefix)

    workforce_by_id = {}
    guard_candidates = {}
    warnings = []
    rows_per_request = defaultdict(int)
    employee_departments = {}

    for row in rows:
        rows_per_request[row.parent] += 1
        employee_id = row.get(schema.employee_field)
        if not employee_id or employee_id not in employees:
            raise AllocationError(
                f"OT Request {row.parent}, row {row.name}: missing/unknown Employee."
            )
        employee = employees[employee_id]
        if employee.company != company:
            raise AllocationError(
                f"OT employee {employee.name} belongs to another company."
            )
        if employee.status != "Active":
            warnings.append(
                f"Excluded inactive employee {employee.name} from {row.parent}."
            )
            continue
        if is_security(employee):
            guard_candidates[employee.name] = employee
            continue

        department = request_department[row.parent]
        previous_department = employee_departments.get(employee.name)
        if previous_department and previous_department != department:
            raise AllocationError(
                f"Employee {employee.name} appears in OT Requests for multiple Departments ({previous_department}, {department}). Correct the OT Requests before allocation."
            )
        employee_departments[employee.name] = department
        workforce_by_id[employee.name] = frappe._dict(
            employee=employee.name,
            employee_name=employee.employee_name,
            gender=canonical_gender(employee.gender),
            department=department,
            source_requests=sorted(
                set(
                    workforce_by_id.get(employee.name, {}).get("source_requests", [])
                    + [row.parent]
                )
            ),
        )

    for request in requests:
        if not rows_per_request[request.name]:
            raise AllocationError(
                f"Approved OT Request {request.name} has no employee rows."
            )

    workers = list(workforce_by_id.values())
    timing_bucket = getattr(frappe.flags, "security_management_timings", None)
    if not isinstance(timing_bucket, dict):
        timing_bucket = {}
        frappe.flags.security_management_timings = timing_bucket
    timing_bucket["ot_request_and_workforce_ms"] = round(
        (perf_counter() - pipeline_started) * 1000
    )
    if not workers:
        raise AllocationError(
            "The approved OT Requests contain no active non-security employees. "
            "Check the request rows and employee status before allocating guards."
        )

    departments_map = defaultdict(list)
    for worker in workers:
        departments_map[worker.department].append(worker)

    departments = []
    for department, people in sorted(departments_map.items()):
        male_count = sum(person.gender == "Male" for person in people)
        female_count = sum(person.gender == "Female" for person in people)
        count = len(people)
        required = 1 if count < 30 else 2
        if female_count:
            required += 1
        departments.append(
            frappe._dict(
                department=department,
                total_employees=count,
                male_employees=male_count,
                female_employees=female_count,
                required_male_guards=1 if count < 30 else 2,
                required_female_guards=1 if female_count else 0,
                required_guards=required,
            )
        )

    guard_stage_started = perf_counter()
    if config.guard_source == "Checked-in Security Employees":
        guards = checked_in_security_guard_pool(company, day, branch, config)
    else:
        # Alternative source: only security employees listed in approved OT
        # requests, still validated against their latest IN check-in location.
        guards = filter_guard_candidates_by_checkin(
            guard_candidates, company, day, branch, config
        )
    timing_bucket = getattr(frappe.flags, "security_management_timings", None)
    if isinstance(timing_bucket, dict):
        timing_bucket["guard_pool_ms"] = round(
            (perf_counter() - guard_stage_started) * 1000
        )

    history_stage_started = perf_counter()
    branch_excluded = []
    history = booking_history(guards, day, exclude_doc=exclude_doc)
    grouped = defaultdict(list)
    for record in history:
        grouped[record.employee].append(record)
    last_dates = last_ot_dates(guards, day)
    timing_bucket = getattr(frappe.flags, "security_management_timings", None)
    if isinstance(timing_bucket, dict):
        timing_bucket["ot_ledger_history_ms"] = round(
            (perf_counter() - history_stage_started) * 1000
        )

    eligible, excluded, rest_day_guards = [], list(branch_excluded), []
    previous_day = day - timedelta(days=1)
    next_day = day + timedelta(days=1)
    for employee in guards.values():
        # The latest qualifying IN punch was attached by the shared check-in guard pool.
        employee["last_ot_date"] = last_dates.get(employee.name)
        employee_history = grouped[employee.name]
        active_ot_dates = {
            getdate(record.allocation_date)
            for record in employee_history
            if record.get("allocation_type") == "OT Allocation"
            and not record.get("is_cancelled")
        }
        has_yesterday_ot = previous_day in active_ot_dates
        has_same_day_ot = day in active_ot_dates
        has_next_day_ot = next_day in active_ot_dates

        # A manager may explicitly approve ONLY the D-1 rest-day exception.
        # Same-day duplicate OT and a known next-day OT booking remain blocked.
        reason = exclusion_reason(
            employee,
            employee_history,
            day,
            datetime.combine(day, time.min),
            datetime.combine(day, time.max),
            overtime=True,
            require_checkin=bool(cint(config.require_guard_checkin)),
        )

        guard_is_valid = (
            employee.get("status") == "Active"
            and canonical_gender(employee.get("gender")) in {"Male", "Female"}
            and (
                not cint(config.require_guard_checkin)
                or bool(employee.get("first_checkin_time"))
            )
        )
        if (
            reason
            and has_yesterday_ot
            and not has_same_day_ot
            and not has_next_day_ot
            and guard_is_valid
        ):
            rest_day_guards.append(
                dict(
                    employee=employee.name,
                    employee_name=employee.employee_name,
                    gender=canonical_gender(employee.get("gender")),
                    department=employee.get("department"),
                    last_ot_date=str(previous_day),
                    reason="OT was assigned on the previous calendar day.",
                    override_allowed=True,
                )
            )
            excluded.append(
                dict(
                    employee=employee.name,
                    employee_name=employee.employee_name,
                    reason="OT was assigned on the previous calendar day. Manager approval is required for an exception.",
                    exclusion_type="REST_DAY",
                    override_allowed=True,
                )
            )
        elif reason:
            excluded.append(
                dict(
                    employee=employee.name,
                    employee_name=employee.employee_name,
                    reason=reason,
                    exclusion_type="NOT_ELIGIBLE",
                    override_allowed=False,
                )
            )
        else:
            eligible.append(dict(employee))

    total_female = sum(w.gender == "Female" for w in workers)
    return dict(
        workers=workers,
        departments=departments,
        floors=[],
        guards=eligible,
        excluded=excluded,
        rest_day_guards=sorted(
            rest_day_guards,
            key=lambda row: (row.get("employee_name") or "", row.get("employee") or ""),
        ),
        yesterday_ot_count=len(rest_day_guards),
        yesterday_ot_date=str(previous_day),
        sources=[
            dict(
                ot_request=r.name,
                request_modified=r.modified,
                department=request_department[r.name],
                employee_count=rows_per_request[r.name],
            )
            for r in requests
        ],
        total_ot_employees=len(workers),
        total_ot_female_employees=total_female,
        total_ot_security_employees=len(guard_candidates),
        total_ot_people=len(workers) + len(guard_candidates),
        required_guards=sum(d.required_guards for d in departments),
        warnings=sorted(set(warnings)),
    )


def regular_guard_pool(company, allocation_date, branch, *, exclude_doc=None):
    """Return active Security employees by latest IN check-in Branch/Department."""
    config = settings()
    eligible = checked_in_security_guard_pool(company, allocation_date, branch, config)
    guards = [dict(employee) for employee in eligible.values()]
    guards.sort(key=lambda row: (row.get("employee_name") or "", row.get("name") or ""))

    return dict(
        guards=guards,
        excluded=[],
        workers=[],
        departments=[],
        floors=[],
        sources=[],
        warnings=[],
    )


def assert_ledger_conflicts(records, *, lock=False, allow_multi_department_ot=False):
    """Validate allocation history, optionally allowing manual multi-department OT rows.

    A manual OT request may contain several Duty Assignment Log rows for the
    same employee, one per different department. Such rows must share gender,
    Building and Floor. All other allocation types/modes remain one-row-per-guard.
    """
    records = [frappe._dict(row) for row in records]
    active = [
        row for row in records if (row.get("duty_status") or "On Duty") == "On Duty"
    ]
    if not active:
        raise AllocationError("No guards remain On Duty in this allocation.")

    grouped_rows = defaultdict(list)
    for row in active:
        if row.get("employee"):
            grouped_rows[row.employee].append(row)

    for employee, employee_rows in grouped_rows.items():
        if len(employee_rows) <= 1:
            continue
        if not allow_multi_department_ot or any(
            row.assignment_type != "OT Allocation" for row in employee_rows
        ):
            raise AllocationError(
                f"{employee} appears more than once in this allocation."
            )

        departments = [
            str(row.get("department") or "").strip() for row in employee_rows
        ]
        if not all(departments) or len(departments) != len(set(departments)):
            raise AllocationError(
                f"{employee} must have a different OT Department in each assignment record."
            )
        locations = {(row.get("building"), row.get("floor")) for row in employee_rows}
        genders = {str(row.get("gender") or "").strip() for row in employee_rows}
        if len(locations) != 1:
            raise AllocationError(
                f"All OT department records for {employee} must use the same Building and Floor."
            )
        if len(genders) != 1:
            raise AllocationError(
                f"Gender must be consistent across OT department records for {employee}."
            )

    employee_ids = sorted(grouped_rows)
    if lock:
        lock_guards(employee_ids)

    grouped = defaultdict(list)
    # A single create request represents one Company/Branch/Date/Type selection.
    # Reject malformed mixed-date requests rather than silently applying one
    # history window to records that belong to different days.
    days = {getdate(row.assignment_date) for row in active}
    if len(days) != 1:
        raise AllocationError(
            "All assignment records in one request must use the same date."
        )
    day = next(iter(days))
    for history in booking_history(employee_ids, day, lock=lock):
        grouped[history.employee].append(history)

    for row in active:
        # Existing history is still authoritative. The multiple rows permitted
        # above are all part of this new request and are not yet in booking_history.
        duplicate_same_day = next(
            (
                history
                for history in grouped[row.employee]
                if not history.is_cancelled
                and history.allocation_date == day
                and history.allocation_type == row.assignment_type
            ),
            None,
        )
        if duplicate_same_day:
            raise AllocationError(
                f"{row.employee} already has an active {row.assignment_type} assignment on {day}."
            )

        if row.assignment_type == "OT Allocation":
            # OT eligibility is based on allocation dates (same day and adjacent
            # calendar days), not on a Regular Duty shift. A full-day interval is
            # passed only to preserve the shared conflict function signature.
            start_at, end_at = interval(day, "00:00:00", "23:59:59")
        else:
            shift_window = SHIFT_WINDOWS.get(row.get("shift"))
            if not shift_window:
                raise AllocationError(
                    f"{row.employee}: selected Shift has no configured duty window."
                )
            start_at, end_at = interval(day, *shift_window)
        history_to_check = grouped[row.employee]
        if row.assignment_type == "OT Allocation" and row.get("_ot_rest_day_override"):
            # The manager-approved exception bypasses only the previous-day OT rest
            # block. Same-day duplicate and next-day OT restrictions stay enforced.
            history_to_check = [
                history
                for history in history_to_check
                if not (
                    history.get("allocation_type") == "OT Allocation"
                    and getdate(history.get("allocation_date"))
                    == day - timedelta(days=1)
                    and not history.get("is_cancelled")
                )
            ]

        reason = exclusion_reason(
            {
                "employee": row.employee,
                "gender": row.gender,
                "status": "Active",
            },
            history_to_check,
            day,
            start_at,
            end_at,
            overtime=row.assignment_type == "OT Allocation",
            require_checkin=False,
        )
        if reason:
            raise AllocationError(f"{row.employee}: {reason}.")
