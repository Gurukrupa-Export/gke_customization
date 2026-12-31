# Copyright (c) 2025, Gurukrupa Export and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.model.naming import make_autoname
from frappe.model.workflow import apply_workflow

from gke_customization.gke_order_forms.raw_material_item import (
	check_for_approval,
	find_open_request,
	make_item,
)

# Finding, Diamond and Gemstone requests stop in "Send to Account"; the existing "Approve" step
# sends them on to "Send For Approval", where (and in "On Hold") the Raw Material Approver
# (IT team) approves, rejects or holds them. Other raw materials (Metal, Alloy, Other) move on
# to "Send For Approval" at once and are approved by Test Role, as before.
# Set up by patches/item_request_raw_material_workflow.py.
VERIFIED_RAW_MATERIALS = ("Finding", "Diamond", "Gemstone")
START_STATE = "Send to Account"
RAW_MATERIAL_ACTION = "Approve"
APPROVER_STATES = ("Send For Approval", "On Hold")
RAW_MATERIAL_APPROVER_ROLE = "Raw Material Approver"

# Where a request came from, in Request Source. A PMO request carries the PMO as its record
# (pmo_item_requests.insert_item_request). A web form submission has no record of its own,
# so its Ref Doctype Record stays blank.
PMO_REF_NAME = "Parent Manufacturing Order"
WEB_FORM_REF_NAMES = {"raw-material-request": "Raw Material Request"}


class ItemRequest(Document):
	def before_insert(self):
		self.set_web_form_ref()

	def set_web_form_ref(self):
		if not frappe.flags.in_web_form:
			return
		ref_name = WEB_FORM_REF_NAMES.get((frappe.form_dict or {}).get("web_form"))
		if ref_name:
			self.ref_doctype_name = ref_name
			self.ref_doctype_record = None

	def validate(self):
		self.validate_duplicate()
		self.validate_rejection_reason()
		self.validate_approval()

	def after_insert(self):
		if (
			self.select_raw_material
			and self.select_raw_material not in VERIFIED_RAW_MATERIALS
			and self.workflow_state == START_STATE
		):
			apply_workflow(self, RAW_MATERIAL_ACTION)

	def validate_duplicate(self):
		"""One open request per Finding, Diamond or Gemstone item: a new one is allowed only
		after the earlier one is rejected."""
		if not self.is_new() or self.select_raw_material not in VERIFIED_RAW_MATERIALS:
			return
		existing = find_open_request(self)
		if existing:
			frappe.throw(
				_(
					"This item is already requested in {0} ({1}). A new request is allowed only "
					"after that one is rejected."
				).format(existing.name, _(existing.workflow_state)),
				title=_("Duplicate Item Request"),
			)

	def is_approver_action(self, next_state):
		"""True when the approver moves a Finding, Diamond or Gemstone request to next_state."""
		if (
			self.select_raw_material not in VERIFIED_RAW_MATERIALS
			or self.workflow_state != next_state
		):
			return False
		before = self.get_doc_before_save()
		return bool(before and before.workflow_state in APPROVER_STATES)

	def validate_approval(self):
		"""The approver can approve only a request whose values can make the item."""
		if self.is_approver_action("Approved"):
			check_for_approval(self)

	def validate_rejection_reason(self):
		"""A Finding, Diamond or Gemstone request rejected by the approver must say why."""
		if (
			self.is_approver_action("Rejected")
			and not (self.rejection_reason or "").strip()
		):
			frappe.throw(_("Enter a rejection reason before rejecting this request."))

	def before_submit(self):
		# before_save does not run on submit, and the workflow submits on Approved.
		if self.workflow_state == "Approved":
			self.status = "Approved"
		self.create_item_on_approval()

	def create_item_on_approval(self):
		"""When the approver approves a Finding, Diamond or Gemstone request, create its item
		(or link the existing one) in the same save: if creation fails, nothing is saved and
		the request stays where it was."""
		if not self.is_approver_action("Approved") or self.raw_item_code:
			return
		item_code, created = make_item(self)
		self.raw_item_code = item_code
		message = _("Item {0} created.") if created else _("Existing item {0} linked.")
		frappe.msgprint(message.format(item_code), alert=True, indicator="green")

	def before_save(self):
		if self.workflow_state == "Approved":
			self.status = "Approved"

	def autoname(self):
		type_code_map = {
			"Finding": "F",
			"Diamond": "D",
			"Metal": "M",
			"Gemstone": "G",
			"Alloy": "A",
			"Other": "O",
		}

		# Separate series for consumables
		if self.is_consumable:
			self.name = make_autoname("IRQ-.#####")
			return
		if self.is_asset:
			self.name = make_autoname("IRQ-AS-.#####")
			return

		type_code = type_code_map.get(self.select_raw_material)
		if not type_code:
			frappe.throw("Invalid raw material type selected.")

		# One shared counter for ALL raw material types
		shared_number = make_autoname("IRQ-RAW-.#####")  # one key in tabSeries
		number_part = shared_number.split("-")[-1]  # get just the number

		series = f"IRQ-{type_code}-{number_part}"

		# Final name with type code
		self.name = series


@frappe.whitelist(methods=["POST"])
def set_rejection_reason(name, reason):
	"""Save the reason before the Raw Material Approver rejects a Finding, Diamond or Gemstone
	request (called by the Reject prompt in item_request.js). Written directly: in On Hold only
	the Accounts role may edit the form."""
	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("Enter a rejection reason."))
	if RAW_MATERIAL_APPROVER_ROLE not in frappe.get_roles():
		frappe.throw(
			_("Only the Raw Material Approver can reject this request."),
			frappe.PermissionError,
		)

	doc = frappe.get_doc("Item Request", name)
	if (
		doc.select_raw_material not in VERIFIED_RAW_MATERIALS
		or doc.workflow_state not in APPROVER_STATES
	):
		frappe.throw(_("This request cannot be rejected with a reason here."))
	doc.db_set("rejection_reason", reason)
