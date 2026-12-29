import frappe
from frappe.permissions import add_permission, update_permission_property

DOCTYPE = "Item Request"
ROLE = "Raw Material Approver"
START_STATE = "Send to Account"
VERIFY_STATE = "Pending Verification"
VERIFY_ACTION = "Send for Verification"
OLD_RAW_STATE = "Send For Approval"
IS_RAW = "doc.select_raw_material"
NOT_RAW = "not doc.select_raw_material"


def execute():
	"""Give raw material Item Requests their own branch of the Item Request workflow.

	Frappe allows one workflow per doctype, so the branch lives in the same workflow:
	every request still starts in Send to Account (the Accounts email and ToDo fire there),
	then raw material requests move straight to Pending Verification, where the Raw Material
	Approver approves (-> Approved) or rejects (-> Rejected). The Send to Account actions
	get a "not raw material" condition so they never show on raw material requests.
	Transitions out of the other states are left as they are, so requests already in
	progress finish the way they started. Safe to run again.
	"""
	workflow_name = frappe.db.get_value("Workflow", {"document_type": DOCTYPE, "is_active": 1})
	if not workflow_name:
		return

	workflow = frappe.get_doc("Workflow", workflow_name)
	if not any(s.state == START_STATE for s in workflow.states):
		return

	setup_role()
	setup_masters()
	add_verify_state(workflow)
	update_transitions(workflow)

	workflow.flags.ignore_permissions = True
	workflow.save()


def setup_role():
	if not frappe.db.exists("Role", ROLE):
		frappe.get_doc({"doctype": "Role", "role_name": ROLE, "desk_access": 1}).insert(
			ignore_permissions=True
		)

	if not frappe.db.exists("Custom DocPerm", {"parent": DOCTYPE, "role": ROLE, "permlevel": 0}):
		add_permission(DOCTYPE, ROLE, 0)
	for ptype in ("read", "write", "submit"):
		update_permission_property(DOCTYPE, ROLE, 0, ptype, 1, validate=False)


def setup_masters():
	if not frappe.db.exists("Workflow State", VERIFY_STATE):
		frappe.get_doc(
			{"doctype": "Workflow State", "workflow_state_name": VERIFY_STATE, "style": "Warning"}
		).insert(ignore_permissions=True)

	for action in (VERIFY_ACTION, "Approve", "Reject"):
		if not frappe.db.exists("Workflow Action Master", action):
			frappe.get_doc({"doctype": "Workflow Action Master", "workflow_action_name": action}).insert(
				ignore_permissions=True
			)


def add_verify_state(workflow):
	if any(s.state == VERIFY_STATE for s in workflow.states):
		return
	start_idx = next(i for i, s in enumerate(workflow.states) if s.state == START_STATE)
	row = workflow.append("states", {"state": VERIFY_STATE, "doc_status": "0", "allow_edit": ROLE})
	# Show it right after Send to Account.
	workflow.states.remove(row)
	workflow.states.insert(start_idx + 1, row)
	renumber(workflow.states)


def update_transitions(workflow):
	transitions = workflow.transitions

	# Today's automatic raw material step (Send to Account -> Send For Approval) becomes
	# the step into Pending Verification.
	for t in transitions:
		if (
			t.state == START_STATE
			and t.next_state == OLD_RAW_STATE
			and "select_raw_material" in (t.condition or "")
		):
			t.action = VERIFY_ACTION
			t.next_state = VERIFY_STATE
			t.allowed = "All"
			t.condition = IS_RAW
			t.allow_self_approval = 1

	if not any(t.state == START_STATE and t.next_state == VERIFY_STATE for t in transitions):
		add_transition(workflow, START_STATE, VERIFY_ACTION, VERIFY_STATE, "All")

	# Accounts' own actions in Send to Account apply only to other requests.
	for t in transitions:
		if t.state == START_STATE and t.next_state != VERIFY_STATE:
			t.condition = add_not_raw(t.condition)

	for action, next_state in (("Approve", "Approved"), ("Reject", "Rejected")):
		if not any(t.state == VERIFY_STATE and t.action == action for t in transitions):
			add_transition(workflow, VERIFY_STATE, action, next_state, ROLE)

	# Keep the raw material rows together, right after the Send to Account rows.
	start = [t for t in transitions if t.state == START_STATE]
	verify = [t for t in transitions if t.state == VERIFY_STATE]
	rest = [t for t in transitions if t.state not in (START_STATE, VERIFY_STATE)]
	workflow.transitions = start + verify + rest
	renumber(workflow.transitions)


def add_transition(workflow, state, action, next_state, allowed):
	workflow.append(
		"transitions",
		{
			"state": state,
			"action": action,
			"next_state": next_state,
			"allowed": allowed,
			"condition": IS_RAW,
			"allow_self_approval": 1,
		},
	)


def add_not_raw(condition):
	condition = (condition or "").strip()
	if condition.startswith(NOT_RAW):
		return condition
	if not condition:
		return NOT_RAW
	return f"{NOT_RAW} and ({condition})"


def renumber(rows):
	for i, row in enumerate(rows, start=1):
		row.idx = i
