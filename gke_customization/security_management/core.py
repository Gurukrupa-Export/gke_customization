"""Pure allocation rules. No Frappe/database dependencies."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta
import re
from typing import Iterable, Mapping


class AllocationError(ValueError):
    """An actionable source-data or business-rule error."""


SHIFT_WINDOWS = {
    "7:30 TO 19:30": ("07:30:00", "19:30:00"),
    "7:45 TO 18:45": ("07:45:00", "18:45:00"),
    "20:00 TO 08:00": ("20:00:00", "08:00:00"),
}


def normalized_text(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip()).upper()


def normalize_location(
    raw: str,
    aliases: Mapping | None = None,
) -> tuple[str, str]:

    key = normalized_text(raw)

    if not key:
        raise AllocationError("Location / device_id is missing.")

    if aliases and key in aliases:
        building, floor = aliases[key]

        if not str(building).strip() or not str(floor).strip():
            raise AllocationError(f"Incomplete location mapping: {raw}")

        return str(building).strip(), str(floor).strip()

    match = re.fullmatch(
        r"(.+?)\s+(GRD|GROUND|G|\d{1,2}(?:ST|ND|RD|TH)?)(?:\s+(?:FLOOR|FLR|FL))?",
        key,
    )

    if not match:
        raise AllocationError(
            f"Unrecognized device location '{raw}'. Add an exact mapping in config.py."
        )

    building, token = match.groups()

    if building in {"BUILDING", "BLDG", "BLOCK"}:
        raise AllocationError(f"No floor in device location '{raw}'.")

    building = building.title()
    number = re.sub(r"(?:ST|ND|RD|TH)$", "", token)

    floor = (
        "Ground Floor"
        if number in {"GRD", "GROUND", "G", "0", "00"}
        else f"{int(number)} Floor"
    )

    return building, floor


def canonical_gender(value: object) -> str:
    """Do not infer gender from an employee's name."""

    text = str(value or "").strip()

    return {
        "male": "Male",
        "female": "Female",
    }.get(text.casefold(), text)


def required_guards(
    worker_count: int,
    female_count: int,
) -> tuple[int, int]:

    if worker_count < 0 or female_count < 0:
        raise AllocationError("Invalid workforce counts.")

    if female_count > worker_count:
        raise AllocationError("Female count exceeds workforce count.")

    if worker_count == 0:
        return 0, 0

    male_guards = 2 if worker_count >= 30 else 1
    female_guards = 1 if female_count > 0 else 0

    return male_guards, female_guards


def to_time(value: object) -> time:

    if isinstance(value, time):
        return value.replace(microsecond=0)

    if isinstance(value, timedelta):
        seconds = int(value.total_seconds())

        if not 0 <= seconds < 86400:
            raise AllocationError("A clock time must be between 00:00 and 23:59:59.")

        return time(
            seconds // 3600,
            seconds // 60 % 60,
            seconds % 60,
        )

    try:
        text = str(value).strip()

        if re.fullmatch(
            r"\d:\d{2}(?::\d{2}(?:\.\d{1,6})?)?",
            text,
        ):
            text = "0" + text

        return time.fromisoformat(text).replace(microsecond=0)

    except (ValueError, TypeError) as exc:
        raise AllocationError(f"Invalid clock time: {value!r}") from exc


def interval(
    day: date | str,
    start: object,
    end: object,
) -> tuple[datetime, datetime]:

    if not isinstance(day, date):
        day = date.fromisoformat(str(day))

    start_time = to_time(start)
    end_time = to_time(end)

    if start_time == end_time:
        raise AllocationError("Start and end cannot be equal.")

    start_at = datetime.combine(day, start_time)

    end_day = day + timedelta(days=int(end_time < start_time))

    end_at = datetime.combine(end_day, end_time)

    return start_at, end_at


def duration_hours(
    value: object,
    fieldtype: str = "Time",
) -> float:

    if value in (None, ""):
        return 0.0

    if isinstance(value, timedelta):
        return value.total_seconds() / 3600

    if fieldtype == "Duration":
        return float(value) / 3600

    if isinstance(value, time):
        return (value.hour * 3600 + value.minute * 60 + value.second) / 3600

    if ":" in str(value):
        parts = [float(part) for part in str(value).split(":")]

        if (
            len(parts) not in (2, 3)
            or not 0 <= parts[1] < 60
            or (len(parts) == 3 and not 0 <= parts[2] < 60)
        ):
            raise AllocationError(f"Invalid OT duration: {value}")

        return parts[0] + parts[1] / 60 + (parts[2] / 3600 if len(parts) == 3 else 0)

    return float(value)


def aggregate_workers(
    records: Iterable[dict],
) -> tuple[list[dict], list[dict]]:
    """
    Legacy floor-wise aggregation.

    Retained for compatibility with old snapshots and reports.
    New OT workforce demand must use aggregate_department_workers().
    """

    workers = {}

    for record in records:
        row = dict(record)

        employee = row.get("employee")

        if not employee or not row.get("building") or not row.get("floor"):
            raise AllocationError(
                "An OT workforce row has no employee, building, or floor."
            )

        row["gender"] = canonical_gender(row.get("gender"))

        if row["gender"] not in {"Male", "Female"}:
            raise AllocationError(f"Employee {employee} has no valid gender.")

        previous = workers.get(employee)

        if previous:
            if (
                previous["building"],
                previous["floor"],
                previous["gender"],
            ) != (
                row["building"],
                row["floor"],
                row["gender"],
            ):
                raise AllocationError(
                    f"Employee {employee} has conflicting OT locations/gender."
                )

            previous["source_requests"] = sorted(
                set(previous["source_requests"]) | set(row.get("source_requests", []))
            )

        else:
            row["source_requests"] = sorted(set(row.get("source_requests", [])))

            workers[employee] = row

    floors = {}

    for row in workers.values():
        key = row["building"], row["floor"]

        floor = floors.setdefault(
            key,
            {
                "building": key[0],
                "floor": key[1],
                "worker_count": 0,
                "female_count": 0,
            },
        )

        floor["worker_count"] += 1
        floor["female_count"] += int(row["gender"] == "Female")

    for floor in floors.values():
        (
            floor["required_male"],
            floor["required_female"],
        ) = required_guards(
            floor["worker_count"],
            floor["female_count"],
        )

        floor["required_total"] = floor["required_male"] + floor["required_female"]

    return (
        sorted(
            workers.values(),
            key=lambda row: row["employee"],
        ),
        sorted(
            floors.values(),
            key=lambda row: (
                row["building"],
                row["floor"],
            ),
        ),
    )


def aggregate_department_workers(
    records: Iterable[dict],
) -> tuple[list[dict], list[dict]]:
    """
    New OT aggregation.

    Employees are grouped by the Department on the parent OT Request.
    Employees are counted only once.
    An employee appearing under two Departments is rejected.
    """

    employees = {}

    for record in records:
        row = dict(record)

        employee = row.get("employee")
        department = row.get("department")

        if not employee:
            raise AllocationError("OT employee is missing.")

        if not department:
            raise AllocationError(f"Department is missing for employee {employee}.")

        row["gender"] = canonical_gender(row.get("gender"))

        if row["gender"] not in {"Male", "Female"}:
            raise AllocationError(f"Employee {employee} has invalid or missing gender.")

        previous = employees.get(employee)

        if previous:
            if previous["department"] != department:
                raise AllocationError(
                    f"Employee {employee} appears under multiple "
                    "OT Request Departments."
                )

            previous["source_requests"] = sorted(
                set(previous.get("source_requests", []))
                | set(row.get("source_requests", []))
            )

            continue

        row["source_requests"] = sorted(set(row.get("source_requests", [])))

        employees[employee] = row

    departments = {}

    for row in employees.values():
        department = row["department"]

        group = departments.setdefault(
            department,
            {
                "department": department,
                "worker_count": 0,
                "female_count": 0,
            },
        )

        group["worker_count"] += 1

        if row["gender"] == "Female":
            group["female_count"] += 1

    for group in departments.values():
        male, female = required_guards(
            group["worker_count"],
            group["female_count"],
        )

        group["required_male"] = male
        group["required_female"] = female
        group["required_total"] = male + female

    return (
        sorted(
            employees.values(),
            key=lambda row: row["employee"],
        ),
        sorted(
            departments.values(),
            key=lambda row: row["department"],
        ),
    )


def exclusion_reason(
    guard: dict,
    history: Iterable[dict],
    day: date,
    start: datetime,
    end: datetime,
    *,
    overtime: bool,
    require_checkin: bool = True,
) -> str:
    """
    Eligibility rules:

    - A guard may perform Regular Duty and OT on the same date.
    - An active OT assignment blocks OT on the same date,
      previous date and next date.
    - OT on the previous date does not block Regular Duty.
    - Cancelled allocations do not reserve duty.
    - Same-type overlapping duties are blocked.
    """

    if guard.get("status") != "Active":
        return "Employee is not Active"

    if canonical_gender(guard.get("gender")) not in {
        "Male",
        "Female",
    }:
        return "Invalid guard gender"

    if require_checkin and not guard.get("first_checkin_time"):
        return "No qualifying IN check-in for this date"

    candidate_type = "OT Allocation" if overtime else "Regular Duty"

    for existing in history:
        if existing.get("employee") != guard["employee"]:
            continue

        if existing.get("is_cancelled"):
            continue

        existing_type = existing.get("allocation_type")

        existing_day = existing.get("allocation_date")

        if not isinstance(existing_day, date):
            existing_day = date.fromisoformat(str(existing_day))

        # Consecutive-day restriction applies only when
        # the candidate is OT and existing duty is OT.
        if (
            overtime
            and existing_type == "OT Allocation"
            and abs((existing_day - day).days) <= 1
        ):
            return (
                f"OT already assigned on {existing_day}. "
                "Same-day and consecutive-day OT are not allowed."
            )

        # Regular Duty and OT can coexist on the same date.
        # Do not apply cross-type time overlap.
        if existing_type != candidate_type:
            continue

        existing_start = existing.get("start_at")
        existing_end = existing.get("end_at")

        if not existing_start or not existing_end:
            continue

        if not isinstance(existing_start, datetime):
            existing_start = datetime.fromisoformat(str(existing_start))

        if not isinstance(existing_end, datetime):
            existing_end = datetime.fromisoformat(str(existing_end))

        if start < existing_end and existing_start < end:
            return "Overlaps an existing submitted duty"

    return ""
