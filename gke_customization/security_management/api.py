"""Authenticated APIs for the single-DocType Security Duty Management portal."""

from functools import wraps
from time import perf_counter
import json

import frappe
from frappe import _
from frappe.utils import getdate, strip_html_tags, today

from .core import AllocationError, SHIFT_WINDOWS

PORTAL_DEFAULT_COMPANY = "Gurukrupa Export Private Limited"
PORTAL_DEFAULT_BRANCH = "GEPL-ST-0002"


def _service_fn(name):
    """Resolve service functions only when an API request runs.

    Keeping this import lazy prevents API/services/ledger import cycles during
    Frappe's dotted-method resolution.
    """
    from . import services

    return getattr(services, name)


def _ledger_fn(name):
    """Resolve ledger functions only when an API request runs."""
    from . import ledger

    return getattr(ledger, name)


def _portal_api(function):
    """Return expected portal errors as data so the page can render its own modal."""

    @wraps(function)
    def wrapped(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except Exception as exc:
            # frappe.throw() queues a global Desk/Web Message before raising.
            # Clear it and return a structured response for this dedicated page.
            try:
                frappe.clear_messages()
            except Exception:
                pass

            message = strip_html_tags(str(exc or "")).strip()
            if not message or message.lower() in {
                "[object object]",
                "internal server error",
            }:
                message = _(
                    "The request could not be completed. Please contact your administrator."
                )

            # Business-rule and permission errors are expected user-facing cases.
            expected = isinstance(
                exc, (ValueError, frappe.ValidationError, frappe.PermissionError)
            )
            if not expected:
                frappe.log_error(
                    title="Security Management Portal API Error",
                    message=frappe.get_traceback(),
                )
                message = _(
                    "An unexpected error occurred. Please contact your administrator and check the Error Log."
                )

            return {"ok": False, "message": message}

    return wrapped


def _validate_portal_scope(company, branch, allocation_date=None):
    """Limit non-System-Managers to the fixed company, branch and current date."""
    requested_date = getdate(allocation_date or today())
    if "System Manager" in set(frappe.get_roles()):
        return requested_date

    if (
        company != PORTAL_DEFAULT_COMPANY
        or branch != PORTAL_DEFAULT_BRANCH
        or requested_date != getdate(today())
    ):
        frappe.throw(
            _(
                "Only a System Manager can change the Company, Branch or Allocation Date. "
                "The standard allocation is restricted to Gurukrupa Export Private Limited, "
                "GEPL-ST-0002 and today's date."
            ),
            frappe.PermissionError,
        )
    return requested_date


def _validate_branch(company, branch):
    if not company or not branch:
        frappe.throw(_("Company and Branch are required."))
    if not frappe.db.exists("Branch", branch):
        frappe.throw(_("Branch does not exist: {0}").format(branch))
    branch_meta = frappe.get_meta("Branch")
    if branch_meta.has_field("company"):
        branch_company = frappe.db.get_value("Branch", branch, "company")
        if branch_company and branch_company != company:
            frappe.throw(_("The selected Branch does not belong to this Company."))


def _manager(company=None, write=False):
    if frappe.session.user == "Guest":
        frappe.throw(_("Please sign in."), frappe.AuthenticationError)
    _service_fn("assert_manager")(company, write=write)


def _remaining_ot_requirements(snapshot, existing):
    """Add assigned/remaining male and female quota counts for incremental OT."""
    assigned = {}
    for row in existing:
        department = row.get("department")
        gender = str(row.get("gender") or "").strip().title()
        if not department or gender not in {"Male", "Female"}:
            continue
        assigned.setdefault(department, {"Male": 0, "Female": 0})
        assigned[department][gender] += 1

    remaining_total = 0
    for department in snapshot.get("departments", []):
        counts = assigned.get(department.get("department"), {})
        assigned_male = int(counts.get("Male", 0))
        assigned_female = int(counts.get("Female", 0))
        required_male = int(department.get("required_male_guards") or 0)
        required_female = int(department.get("required_female_guards") or 0)
        remaining_male = max(0, required_male - assigned_male)
        remaining_female = max(0, required_female - assigned_female)

        department["assigned_male_guards"] = assigned_male
        department["assigned_female_guards"] = assigned_female
        department["remaining_male_guards"] = remaining_male
        department["remaining_female_guards"] = remaining_female
        department["remaining_required_guards"] = remaining_male + remaining_female
        remaining_total += remaining_male + remaining_female

    snapshot["assigned_ot_guards"] = len(existing)
    snapshot["remaining_required_guards"] = remaining_total
    # Keep this key for the existing metric and random-allocation UI.
    snapshot["required_guards"] = remaining_total
    return existing


@frappe.whitelist()
@_portal_api
def get_web_options():
    """Return lookup values and role-based defaults for the Security Web Page."""
    _manager()
    _ledger_fn("assert_ledger_contract")()

    roles = set(frappe.get_roles())
    can_edit_filters = "System Manager" in roles

    if not frappe.db.exists("Company", PORTAL_DEFAULT_COMPANY):
        frappe.throw(
            _("Default Company '{0}' was not found.").format(PORTAL_DEFAULT_COMPANY)
        )
    if not frappe.db.exists("Branch", PORTAL_DEFAULT_BRANCH):
        frappe.throw(
            _("Default Branch '{0}' was not found.").format(PORTAL_DEFAULT_BRANCH)
        )

    branch_meta = frappe.get_meta("Branch")
    if branch_meta.has_field("company"):
        branch_company = frappe.db.get_value("Branch", PORTAL_DEFAULT_BRANCH, "company")
        if branch_company and branch_company != PORTAL_DEFAULT_COMPANY:
            frappe.throw(
                _("Default Branch '{0}' does not belong to Company '{1}'.").format(
                    PORTAL_DEFAULT_BRANCH, PORTAL_DEFAULT_COMPANY
                )
            )

    if can_edit_filters:
        company_meta = frappe.get_meta("Company")
        company_fields = ["name"]
        if company_meta.has_field("company_name"):
            company_fields.append("company_name")
        if company_meta.has_field("company_logo"):
            company_fields.append("company_logo")
        companies = frappe.get_list(
            "Company", fields=company_fields, limit_page_length=0, order_by="name asc"
        )
        branch_fields = ["name"]
        if branch_meta.has_field("company"):
            branch_fields.append("company")
        branches = frappe.get_list(
            "Branch", fields=branch_fields, limit_page_length=0, order_by="name asc"
        )
    else:
        companies = [{"name": PORTAL_DEFAULT_COMPANY}]
        branches = [{"name": PORTAL_DEFAULT_BRANCH, "company": PORTAL_DEFAULT_COMPANY}]

    ledger_meta = frappe.get_meta("Duty Assignment Log")

    def select_options(meta, fieldname):
        field = meta.get_field(fieldname)
        return (
            [
                line.strip()
                for line in (field.options or "").splitlines()
                if line.strip()
            ]
            if field and field.fieldtype == "Select"
            else []
        )

    shifts = select_options(ledger_meta, "shift")
    buildings = select_options(ledger_meta, "building")
    floors = select_options(ledger_meta, "floor")
    locations = [
        {"building": building, "floor": floor}
        for building in buildings
        for floor in floors
    ]

    return {
        "date": today(),
        "default_company": PORTAL_DEFAULT_COMPANY,
        "default_branch": PORTAL_DEFAULT_BRANCH,
        "can_edit_filters": can_edit_filters,
        "companies": companies,
        "branches": branches,
        "shifts": shifts,
        "buildings": buildings,
        "floors": floors,
        "locations": locations,
        "web_page_route": _service_fn("settings")().web_page_route,
    }


@frappe.whitelist()
@_portal_api
def prepare_allocation(
    company, branch, allocation_date=None, allocation_type="OT Allocation"
):
    """Return eligible guards, previous assignments and remaining OT demand."""
    started_at = perf_counter()
    frappe.flags.security_management_timings = {}
    _manager(company, write=True)
    day = _validate_portal_scope(company, branch, allocation_date)
    _validate_branch(company, branch)
    _ledger_fn("assert_ledger_contract")()

    if allocation_type == "OT Allocation":
        snapshot = _service_fn("get_ot_snapshot")(company, day, branch)
    elif allocation_type == "Regular Duty":
        snapshot = _service_fn("regular_guard_pool")(company, day, branch)
    else:
        raise AllocationError("Unsupported allocation type.")

    result = dict(snapshot)
    result.pop("workers", None)

    # Read the existing register first. These rows are also used to calculate
    # remaining OT quotas so users can allocate guards department-by-department.
    register_started = perf_counter()
    existing_rows = frappe.get_all(
        "Duty Assignment Log",
        filters={
            "company": company,
            "branch": branch,
            "assignment_date": day,
            "assignment_type": allocation_type,
            "record_status": "Active",
        },
        fields=["employee", "department", "gender"],
        limit_page_length=0,
    )
    timing_bucket = getattr(frappe.flags, "security_management_timings", None)
    if not isinstance(timing_bucket, dict):
        timing_bucket = {}
        frappe.flags.security_management_timings = timing_bucket
    timing_bucket["daily_register_ms"] = round(
        (perf_counter() - register_started) * 1000
    )
    already_assigned = {row.employee for row in existing_rows if row.employee}
    result["already_assigned_count"] = len(already_assigned)

    if allocation_type == "OT Allocation":
        _remaining_ot_requirements(result, existing_rows)

    result["guards"] = [
        row
        for row in result.get("guards", [])
        if row.get("employee") not in already_assigned
    ]
    result["rest_day_guards"] = [
        row
        for row in result.get("rest_day_guards", [])
        if row.get("employee") not in already_assigned
    ]

    for guard in list(result.get("guards", [])) + list(
        result.get("rest_day_guards", [])
    ):
        for field in ("user_id", "company", "status"):
            guard.pop(field, None)

    result["yesterday_ot_count"] = len(result.get("rest_day_guards", []))
    result["site_today"] = today()
    # Helps distinguish slow database work from network/rendering delay in the page.
    result["server_elapsed_ms"] = round((perf_counter() - started_at) * 1000)
    result["server_timings"] = dict(
        getattr(frappe.flags, "security_management_timings", {}) or {}
    )
    return result


def _parse_web_payload(payload):
    try:
        data = frappe.parse_json(payload) if isinstance(payload, str) else payload
    except Exception:
        frappe.throw(_("The allocation data is not valid JSON."))
    if not isinstance(data, dict):
        frappe.throw(_("Allocation data must be an object."))
    return data


@frappe.whitelist(methods=["POST"])
@_portal_api
def create_web_assignments(payload):
    """Create final dated guard assignments through the single-DocType ledger."""
    data = _parse_web_payload(payload)
    _manager(data.get("company"), write=True)
    _validate_portal_scope(
        data.get("company"), data.get("branch"), data.get("allocation_date")
    )
    _validate_branch(data.get("company"), data.get("branch"))
    return _ledger_fn("create_assignments")(data)


@frappe.whitelist()
@_portal_api
def get_day_assignments(
    company, branch, allocation_date=None, allocation_type="Regular Duty"
):
    """Return saved assignment rows for the selected date and duty type."""
    _manager(company)
    day = _validate_portal_scope(company, branch, allocation_date)
    _validate_branch(company, branch)
    if allocation_type not in {"Regular Duty", "OT Allocation"}:
        frappe.throw(_("Select Regular Duty or OT Allocation."))
    assignments = _ledger_fn("get_day_assignments")(
        company, branch, day, allocation_type
    )
    return {
        "allocation_date": str(day),
        "allocation_type": allocation_type,
        "assignments": assignments,
        "count": len(assignments),
    }


@frappe.whitelist()
@_portal_api
def get_assignment_history(record_name):
    """Fetch an assignment's event history only when the user opens its log."""
    doc = frappe.get_doc("Duty Assignment Log", record_name)
    _manager(doc.company)
    _validate_portal_scope(doc.company, doc.branch, doc.assignment_date)
    try:
        history = json.loads(doc.event_history or "[]")
    except (TypeError, ValueError):
        history = []
    if not isinstance(history, list):
        history = []
    return {
        "name": doc.name,
        "employee": doc.employee,
        "employee_name": doc.employee_name,
        "assignment_date": str(doc.assignment_date),
        "event_history": history,
    }


@frappe.whitelist(methods=["POST"])
@_portal_api
def reassign_guard_web(record_name, new_building, new_floor, reason):
    doc = frappe.get_doc("Duty Assignment Log", record_name)
    _manager(doc.company, write=True)
    _validate_portal_scope(doc.company, doc.branch, doc.assignment_date)
    return _ledger_fn("reassign_guard")(record_name, new_building, new_floor, reason)


@frappe.whitelist(methods=["POST"])
@_portal_api
def switch_places_web(first_record, second_record, reason):
    first = frappe.get_doc("Duty Assignment Log", first_record)
    second = frappe.get_doc("Duty Assignment Log", second_record)
    _manager(first.company, write=True)
    _manager(second.company, write=True)
    _validate_portal_scope(first.company, first.branch, first.assignment_date)
    _validate_portal_scope(second.company, second.branch, second.assignment_date)
    return _ledger_fn("switch_places")(first_record, second_record, reason)


@frappe.whitelist(methods=["POST"])
@_portal_api
def leave_duty_web(record_name, reason):
    doc = frappe.get_doc("Duty Assignment Log", record_name)
    _manager(doc.company, write=True)
    _validate_portal_scope(doc.company, doc.branch, doc.assignment_date)
    return _ledger_fn("leave_duty")(record_name, reason)
