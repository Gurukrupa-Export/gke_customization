import frappe
from frappe.permissions import add_permission, update_permission_property

from gke_customization.gke_order_forms.doctype.item_request.item_request import (
	APPROVER_STATES,
	VERIFIED_RAW_MATERIALS,
)

DOCTYPE = "Item Request"
ROLE = "Raw Material Approver"
ATTRIBUTE_APPROVER_ROLE = "Attribute Value Approver"
START_STATE = "Send to Account"
SEND_FOR_APPROVAL = "Send For Approval"
ON_HOLD = "On Hold"
# A step tried earlier in development; removed if a site still has it.
DROPPED_STATE = "Pending Verification"

NOT_RAW = "not doc.select_raw_material"
RAW_STEP_CONDITION = "doc.select_raw_material"
TYPES = "({})".format(", ".join(f'"{t}"' for t in VERIFIED_RAW_MATERIALS))
# Finding, Diamond, Gemstone: approved by the Raw Material Approver (IT team).
IS_VERIFIED = f"doc.select_raw_material in {TYPES}"
# Everything else keeps its current approver (Test Role for Metal, Alloy, Other).
NOT_VERIFIED = f"doc.select_raw_material not in {TYPES}"

# The IT team's actions: (state, action, next state).
APPROVER_TRANSITIONS = (
	(SEND_FOR_APPROVAL, "Approve", "Approved"),
	(SEND_FOR_APPROVAL, "Reject", "Rejected"),
	(SEND_FOR_APPROVAL, "On Hold", ON_HOLD),
	(ON_HOLD, "Approve", "Approved"),
	(ON_HOLD, "Reject", "Rejected"),
)


def execute():
	"""Let the IT team approve Finding, Diamond and Gemstone Item Requests.

	The Item Request workflow keeps its states and steps. Finding, Diamond and Gemstone
	requests stop in Send to Account (the Accounts ToDo and email fire there); the existing
	"Approve" step (anyone) sends them on to Send For Approval. In Send For Approval and On Hold
	they are approved, rejected or held by the Raw Material Approver role (given to the
	Attribute Value Approvers, the IT team); the existing actions there get a "not Finding,
	Diamond or Gemstone" condition, so Metal, Alloy, Other and consumable requests keep their
	current approvers. Accounts' own Send to Account actions get a "not raw material" condition
	so they do not show on raw material requests. Other states are not changed. Safe to run
	again.
	"""
	workflow_name = frappe.db.get_value(
		"Workflow", {"document_type": DOCTYPE, "is_active": 1}
	)
	if not workflow_name:
		return

	workflow = frappe.get_doc("Workflow", workflow_name)
	states = {s.state for s in workflow.states}
	if not {START_STATE, SEND_FOR_APPROVAL, ON_HOLD} <= states:
		return

	setup_role()
	setup_masters()
	undo_earlier_builds(workflow)
	update_transitions(workflow)

	workflow.flags.ignore_permissions = True
	workflow.save()


def setup_role():
	if not frappe.db.exists("Role", ROLE):
		frappe.get_doc({"doctype": "Role", "role_name": ROLE, "desk_access": 1}).insert(
			ignore_permissions=True
		)

	if not frappe.db.exists(
		"Custom DocPerm", {"parent": DOCTYPE, "role": ROLE, "permlevel": 0}
	):
		add_permission(DOCTYPE, ROLE, 0)
	for ptype in ("read", "write", "submit"):
		update_permission_property(DOCTYPE, ROLE, 0, ptype, 1, validate=False)

	# The client wants the IT team (the attribute value approvers) to approve these requests.
	# Later changes are made by hand in User settings.
	users = frappe.get_all(
		"Has Role",
		{"role": ATTRIBUTE_APPROVER_ROLE, "parenttype": "User"},
		pluck="parent",
	)
	for user in set(users):
		if user in ("Administrator", "Guest") or not frappe.db.get_value(
			"User", user, "enabled"
		):
			continue
		frappe.get_doc("User", user).add_roles(ROLE)


def setup_masters():
	for action in ("Approve", "Reject", "On Hold"):
		if not frappe.db.exists("Workflow Action Master", action):
			frappe.get_doc(
				{"doctype": "Workflow Action Master", "workflow_action_name": action}
			).insert(ignore_permissions=True)


def undo_earlier_builds(workflow):
	"""Earlier development builds added a Pending Verification step and IT actions on Send to
	Account; take them off and put the existing raw material step back as it was."""
	workflow.states = [s for s in workflow.states if s.state != DROPPED_STATE]
	workflow.transitions = [
		t
		for t in workflow.transitions
		if DROPPED_STATE not in (t.state, t.next_state)
		and not (t.state == START_STATE and t.allowed == ROLE)
	]
	for t in workflow.transitions:
		if (
			t.state == START_STATE
			and t.next_state == SEND_FOR_APPROVAL
			and "select_raw_material" in (t.condition or "")
		):
			t.condition = RAW_STEP_CONDITION


def update_transitions(workflow):
	transitions = workflow.transitions

	# Accounts' own actions in Send to Account: not for raw material requests (only Finding,
	# Diamond and Gemstone stop there, and they go on with the existing Approve step).
	for t in transitions:
		if t.state == START_STATE and t.next_state != SEND_FOR_APPROVAL:
			t.condition = add_prefix(t.condition, NOT_RAW)

	# Existing actions in Send For Approval and On Hold: not for Finding, Diamond, Gemstone.
	for t in transitions:
		if t.state in APPROVER_STATES and t.allowed != ROLE:
			t.condition = add_prefix(t.condition, NOT_VERIFIED)

	# The IT team's actions for Finding, Diamond, Gemstone.
	for state, action, next_state in APPROVER_TRANSITIONS:
		row = next(
			(
				t
				for t in transitions
				if t.state == state
				and t.action == action
				and t.next_state == next_state
				and t.allowed == ROLE
			),
			None,
		)
		if row:
			row.condition = IS_VERIFIED
			row.allow_self_approval = 1
		else:
			workflow.append(
				"transitions",
				{
					"state": state,
					"action": action,
					"next_state": next_state,
					"allowed": ROLE,
					"condition": IS_VERIFIED,
					"allow_self_approval": 1,
				},
			)

	# Keep each state's rows together, in the order the states first appear.
	order = list(dict.fromkeys(t.state for t in workflow.transitions))
	workflow.transitions = sorted(
		workflow.transitions, key=lambda t: order.index(t.state)
	)
	renumber(workflow.transitions)
	renumber(workflow.states)


def add_prefix(condition, prefix):
	condition = (condition or "").strip()
	if condition.startswith(prefix):
		return condition
	if not condition:
		return prefix
	return f"{prefix} and ({condition})"


def renumber(rows):
	for i, row in enumerate(rows, start=1):
		row.idx = i
