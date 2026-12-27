"""OT schema mapping and policy configuration."""

from copy import deepcopy
import re


DEFAULTS = {
    # OT Request parent fields update
    "request_date_field": "date",
    "request_company_field": "company",
    "request_branch_field": "branch",
    "request_department_field": "department",
    # OT Request child table
    "request_table_field": "order_request",
    # Empty means detect exactly one of employee / emp_id / employee_id.
    "request_employee_field": "",
    "request_hours_field": "ot_hours",
    # Approval configuration
    "request_status_field": "",
    "approved_status_values": "Approved",
    # Retained for compatibility with existing source configuration.
    "request_start_field": "",
    "request_end_field": "",
    # Security guard configuration
    "security_department_prefix": "Security",
    "guard_source": "Checked-in Security Employees",
    "require_guard_checkin": 1,
    "accept_blank_log_type": 0,
    # Location configuration
    "location_source": "OT row then check-in",
    "location_field": "device_id",
    # OT hours are not combined for the new Department-wise demand.
    "default_ot_from_time": "",
    "default_ot_to_time": "",
    # Web Page route
    "web_page_route": "security-duty-management",
    "device_locations": [
        {
            "device_id": "SHUBH GRD FLR",
            "building": "Shubh",
            "floor": "Ground Floor",
        },
        {
            "device_id": "SHUBH 3RD FLOOR",
            "building": "Shubh",
            "floor": "3 Floor",
        },
        {
            "device_id": "SHUBH 1ST FLR",
            "building": "Shubh",
            "floor": "1 Floor",
        },
        {
            "device_id": "SHUBH 4TH FLOOR",
            "building": "Shubh",
            "floor": "4 Floor",
        },
        {
            "device_id": "BUILDING 02 3RD FLR",
            "building": "Building 02",
            "floor": "3 Floor",
        },
        {
            "device_id": "SHUBH 2ND FLR",
            "building": "Shubh",
            "floor": "2 Floor",
        },
        {
            "device_id": "LABH 3RD",
            "building": "Labh",
            "floor": "3 Floor",
        },
        {
            "device_id": "LABH GRD",
            "building": "Labh",
            "floor": "Ground Floor",
        },
    ],
}


def get_settings():
    import frappe
    from .core import AllocationError, normalized_text

    values = deepcopy(DEFAULTS)
    overrides = frappe.conf.get("security_management_config") or {}

    if not isinstance(overrides, dict):
        raise AllocationError("security_management_config must be an object.")

    unknown = set(overrides) - set(DEFAULTS)

    if unknown:
        raise AllocationError(
            "Unknown security management configuration keys: "
            + ", ".join(sorted(unknown))
        )

    values.update(overrides)

    if not str(values["security_department_prefix"] or "").strip():
        raise AllocationError("security_department_prefix cannot be empty.")

    if values["guard_source"] not in {
        "Approved OT Requests",
        "Checked-in Security Employees",
    }:
        raise AllocationError("Invalid guard_source configuration.")

    if not re.fullmatch(
        r"[a-zA-Z0-9][a-zA-Z0-9/_-]*",
        values["web_page_route"] or "",
    ):
        raise AllocationError("web_page_route must be a local route.")

    aliases = values.get("device_locations")

    if not isinstance(aliases, list):
        raise AllocationError("device_locations must be a list.")

    seen = set()

    for row in aliases:
        if not isinstance(row, dict):
            raise AllocationError("Every device location must be an object.")

        if any(
            not str(row.get(key) or "").strip()
            for key in ("device_id", "building", "floor")
        ):
            raise AllocationError(
                "Every device location needs device_id, building and floor."
            )

        key = normalized_text(row["device_id"])

        if key in seen:
            raise AllocationError("Duplicate device location alias: " + key)

        seen.add(key)

    values["device_locations"] = [frappe._dict(row) for row in aliases]

    return frappe._dict(values)
