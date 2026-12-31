"""Move the OT Request workflow to the OT Allowance Entry style states.

Adds the states "Verify OT", "Create OT" and "Update OT" with their transitions, and drops
the "Send to Manager" and "Send to HR" states. Those two states are kept when a live OT Request
is still sitting in one of them.
"""

import frappe

DOCUMENT_TYPE = "OT Request"
REMOVED_STATES = ("Send to Manager", "Send to HR")
MANAGER_ROLE = "GK MFG Department HOD"
HR_ROLE = "GK HR Hod"
CANCELLED_STATE = "Cancelled"

NEW_STATES = (
    {"state": "Verify OT", "allow_edit": MANAGER_ROLE},
    {"state": "Create OT", "allow_edit": HR_ROLE},
    {"state": "Update OT", "allow_edit": HR_ROLE},
)

NEW_TRANSITIONS = (
    {
        "state": "Approved",
        "action": "Verify OT",
        "next_state": "Verify OT",
        "allowed": MANAGER_ROLE,
    },
    {
        "state": "Verify OT",
        "action": "Create OT",
        "next_state": "Create OT",
        "allowed": HR_ROLE,
    },
    {
        "state": "Create OT",
        "action": "Update",
        "next_state": "Update OT",
        "allowed": HR_ROLE,
    },
    {
        "state": "Update OT",
        "action": "Create OT",
        "next_state": "Create OT",
        "allowed": HR_ROLE,
    },
    {
        "state": "Approved",
        "action": "Cancel",
        "next_state": "Cancelled",
        "allowed": HR_ROLE,
    },
    {
        "state": "Verify OT",
        "action": "Cancel",
        "next_state": "Cancelled",
        "allowed": HR_ROLE,
    },
    {
        "state": "Create OT",
        "action": "Cancel",
        "next_state": "Cancelled",
        "allowed": HR_ROLE,
    },
    {
        "state": "Update OT",
        "action": "Cancel",
        "next_state": "Cancelled",
        "allowed": HR_ROLE,
    },
)


def execute():
    workflow_name = frappe.db.get_value("Workflow", {"document_type": DOCUMENT_TYPE})
    if not workflow_name:
        return

    create_missing_masters()

    workflow = frappe.get_doc("Workflow", workflow_name)
    states_to_remove = get_removable_states()

    workflow.states = [
        row for row in workflow.states if row.state not in states_to_remove
    ]
    workflow.transitions = [
        row
        for row in workflow.transitions
        if row.state not in states_to_remove and row.next_state not in states_to_remove
    ]

    if not any(row.next_state == "Approved" for row in workflow.transitions):
        frappe.log_error(
            title="OT Request workflow patch",
            message="Workflow {0} not changed because no transition leads to Approved.".format(
                workflow_name
            ),
        )
        return

    existing_states = {row.state for row in workflow.states}
    for state in NEW_STATES:
        if state["state"] not in existing_states:
            workflow.append("states", {**state, "doc_status": "1"})

    if CANCELLED_STATE not in existing_states:
        workflow.append(
            "states",
            {"state": CANCELLED_STATE, "doc_status": "2", "allow_edit": HR_ROLE},
        )

    existing_transitions = {
        (row.state, row.action, row.next_state) for row in workflow.transitions
    }
    for transition in NEW_TRANSITIONS:
        key = (transition["state"], transition["action"], transition["next_state"])
        if key not in existing_transitions:
            workflow.append("transitions", transition)

    workflow.save(ignore_permissions=True)


def create_missing_masters():
    for state in [state["state"] for state in NEW_STATES] + [CANCELLED_STATE]:
        if not frappe.db.exists("Workflow State", state):
            frappe.get_doc(
                {"doctype": "Workflow State", "workflow_state_name": state}
            ).insert(ignore_permissions=True)

    for action in ("Verify OT", "Create OT", "Update", "Cancel"):
        if not frappe.db.exists("Workflow Action Master", action):
            frappe.get_doc(
                {"doctype": "Workflow Action Master", "workflow_action_name": action}
            ).insert(ignore_permissions=True)


def get_removable_states():
    """Return the old states that no live OT Request uses any more."""
    states_in_use = frappe.get_all(
        DOCUMENT_TYPE,
        filters={"workflow_state": ["in", REMOVED_STATES]},
        pluck="workflow_state",
        distinct=True,
    )

    for state in states_in_use:
        frappe.log_error(
            title="OT Request workflow patch",
            message="State {0} kept because OT Requests are still in it.".format(state),
        )

    return [state for state in REMOVED_STATES if state not in states_in_use]
