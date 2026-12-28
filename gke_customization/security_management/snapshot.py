"""Store the approved OT-demand snapshot on Duty Assignment Log records."""

import json

from .core import AllocationError


# Version 2 adds Department-wise OT workforce demand.
# Version 1 remains supported for existing saved allocations.
SNAPSHOT_VERSION = 2
SUPPORTED_VERSIONS = {1, 2}

LIST_KEYS = (
    "workers",
    "floors",
    "departments",
    "sources",
    "excluded",
    "warnings",
)


def pack_snapshot(snapshot):
    """
    Store a server-generated allocation snapshot.

    Client-supplied JSON must never be treated as authoritative.
    The snapshot is generated and validated by the server.
    """
    payload = {
        "version": SNAPSHOT_VERSION,
    }

    for key in LIST_KEYS:
        value = snapshot.get(key, [])

        if not isinstance(value, list):
            raise AllocationError(f"Invalid OT snapshot data: '{key}' must be a list.")

        payload[key] = value

    return json.dumps(
        payload,
        ensure_ascii=False,
        default=str,
        separators=(",", ":"),
    )


def read_snapshot(raw, *, required=False):
    """
    Read a stored OT snapshot.

    Supports old version 1 snapshots so existing allocations remain readable.
    Version 1 snapshots will return an empty departments list.
    """
    if not raw:
        if required:
            raise AllocationError(
                "This legacy allocation has no verified OT workforce "
                "snapshot. Cancel/amend it to change its floor coverage."
            )

        return {key: [] for key in LIST_KEYS}

    try:
        payload = json.loads(raw)

    except (TypeError, ValueError) as exc:
        raise AllocationError(
            "Invalid stored OT snapshot; ask an administrator "
            "to inspect this allocation."
        ) from exc

    if not isinstance(payload, dict):
        raise AllocationError("Stored OT snapshot must contain a JSON object.")

    version = payload.get("version")

    if version not in SUPPORTED_VERSIONS:
        raise AllocationError("Unsupported OT snapshot version.")

    # Version 1 did not contain Department-wise demand.
    # Add an empty departments list without changing the stored record.
    if version == 1:
        payload["departments"] = []

    for key in LIST_KEYS:
        value = payload.get(key, [])

        if not isinstance(value, list):
            raise AllocationError(
                f"Stored OT snapshot contains an invalid '{key}' list."
            )

    if required:
        if version == 1 and not payload.get("floors"):
            raise AllocationError(
                "Legacy OT floor demand is missing; a floor move cannot be verified."
            )

    # Regular Duty snapshots legitimately have no OT Department demand.
    # Only callers validating an OT allocation should require this list.
    if required and version == 2 and not payload.get("departments"):
        raise AllocationError(
            "Department-wise OT demand is missing; the allocation cannot be submitted."
        )

    return {
        **payload,
        **{key: payload.get(key, []) for key in LIST_KEYS},
    }
