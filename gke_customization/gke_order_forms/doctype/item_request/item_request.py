# Copyright (c) 2025, Gurukrupa Export and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.model.naming import make_autoname
from frappe.model.workflow import apply_workflow

# Raw material requests leave "Send to Account" for their own step, where the Raw Material
# Approver approves or rejects them. Set up by patches/item_request_raw_material_workflow.py.
RAW_MATERIAL_VERIFY_ACTION = "Send for Verification"
RAW_MATERIAL_VERIFY_STATE = "Pending Verification"


class ItemRequest(Document):
	def validate(self):
		self.validate_rejection_reason()

	def after_insert(self):
		if self.select_raw_material and self.workflow_state == "Send to Account":
			apply_workflow(self, RAW_MATERIAL_VERIFY_ACTION)

	def validate_rejection_reason(self):
		"""A raw material request rejected from Pending Verification must say why."""
		if not self.select_raw_material or self.workflow_state != "Rejected":
			return
		before = self.get_doc_before_save()
		if not before or before.workflow_state != RAW_MATERIAL_VERIFY_STATE:
			return
		if not (self.rejection_reason or "").strip():
			frappe.throw(_("Enter a rejection reason before rejecting this request."))

	def before_save(self):
		if self.workflow_state == 'Approved':
			self.status = 'Approved'
	
	def autoname(self):
		type_code_map = {
			'Finding': 'F',
			'Diamond': 'D',
			'Metal': 'M',
			'Gemstone': 'G',
			'Alloy': 'A',
			'Other': 'O'
		}

		# Separate series for consumables
		if self.is_consumable:
			self.name = make_autoname('IRQ-.#####')
			return
		if self.is_asset:
			self.name = make_autoname("IRQ-AS-.#####")
			return

		type_code = type_code_map.get(self.select_raw_material)
		if not type_code:
			frappe.throw("Invalid raw material type selected.")

		# One shared counter for ALL raw material types
		shared_number = make_autoname('IRQ-RAW-.#####')  # one key in tabSeries
		number_part = shared_number.split('-')[-1]       # get just the number

		series = f"IRQ-{type_code}-{number_part}"

		# Final name with type code
		self.name = series