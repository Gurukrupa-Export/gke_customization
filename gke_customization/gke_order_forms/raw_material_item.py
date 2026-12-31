# Copyright (c) 2026, Gurukrupa Export and contributors
# For license information, please see license.txt

"""Item Request values for Finding, Diamond and Gemstone items.

The approver approves a request only when its values can make the item: every mandatory
value is filled, no value is a new or customer value, and every value is in its attribute's
list exactly as written there (ERPNext creates a variant only from exact list values).
"""

import frappe
from erpnext.controllers.item_variant import create_variant, get_variant
from frappe import _
from frappe.utils import escape_html

# Raw material type -> variant template.
TEMPLATES = {"Finding": "F", "Diamond": "D", "Gemstone": "G"}

# Template attribute -> Item Request field, per raw material type (templates F, D, G).
ATTRIBUTE_FIELDS = {
	"Finding": {
		"Metal Type": "metal_type",
		"Metal Touch": "metal_touch",
		"Metal Purity": "metal_purity",
		"Metal Colour": "metal_colour",
		"Finding Category": "finding_category",
		"Finding Sub-Category": "finding_subcategory",
		"Finding Size": "finding_size",
	},
	"Diamond": {
		"Diamond Type": "diamond_type",
		"Stone Shape": "diamond_stone_shape",
		"Diamond Grade": "diamond_grade",
		"Diamond Sieve Size": "diamond_sieve_size",
		"Diamond Sieve Size Range": "diamond_sieve_size_range",
	},
	"Gemstone": {
		"Gemstone Type": "gemstone_type",
		"Stone Shape": "stone_shape",
		"Gemstone Quality": "gemstone_quality",
		"Gemstone Grade": "gemstone_grade",
		"Gemstone Size": "gemstone_size",
		"Cut or Cab": "cut_or_cab",
		"Gemstone PR": "gemstone_pr",
		"Per Pc or Per Carat": "per_pc_or_per_carat",
	},
}

# Attributes used only when filled (agreed with the client).
OPTIONAL_ATTRIBUTES = {"Gemstone Grade", "Gemstone PR", "Per Pc or Per Carat"}

SIEVE_SIZE = "Diamond Sieve Size"
SIEVE_SIZE_RANGE = "Diamond Sieve Size Range"

# "New / customer value" boxes on the form: box -> (typed value field, attribute), per type.
NEW_VALUE_BOXES = {
	"Finding": {
		"is_new_finding_category": ("new_finding_category", "Finding Category"),
		"is_new_f_subcategory": ("new_f_subcategory", "Finding Sub-Category"),
	},
	"Diamond": {
		"is_customer_diamond_grade": ("customer_diamond_grade", "Diamond Grade"),
	},
	"Gemstone": {
		"is_new_gemstone_type": ("new_gemstone_type", "Gemstone Type"),
		"is_customer_grade": ("customer_grade", "Gemstone Grade"),
	},
}


def get_request_attributes(doc):
	"""[(attribute, field, value, mandatory)] the request gives for its item, in template order.

	For a Diamond only the size chosen in Select Diamond Size is used (Sieve Size when
	nothing is chosen).
	"""
	raw_material = doc.select_raw_material
	result = []
	for attribute, field in ATTRIBUTE_FIELDS[raw_material].items():
		if raw_material == "Diamond" and attribute in (SIEVE_SIZE, SIEVE_SIZE_RANGE):
			chosen = (
				SIEVE_SIZE_RANGE
				if doc.get("select_diamond_size") == SIEVE_SIZE_RANGE
				else SIEVE_SIZE
			)
			if attribute != chosen:
				continue
		value = doc.get(field)
		if isinstance(value, str):
			value = value.strip()
		result.append((attribute, field, value, attribute not in OPTIONAL_ATTRIBUTES))
	return result


def check_for_approval(doc):
	"""Stop with every problem listed when the request's values cannot make the item."""
	raw_material = doc.select_raw_material
	problems = []

	for box, (typed_field, attribute) in NEW_VALUE_BOXES[raw_material].items():
		if doc.get(box):
			problems.append(
				_(
					"{0}: a new or customer value ({1}) is asked for. Add it to the {0} list first."
				).format(_(attribute), escape_html(doc.get(typed_field) or ""))
			)

	for attribute, _field, value, mandatory in get_request_attributes(doc):
		if not value:
			if mandatory:
				problems.append(_("{0} is empty.").format(_(attribute)))
			continue
		problem = check_value(attribute, value)
		if problem:
			problems.append(problem)

	if problems:
		frappe.throw(
			"<p>{0}</p><ul>{1}</ul>".format(
				_("{0} cannot be approved until these are fixed:").format(
					escape_html(doc.name)
				),
				"".join(f"<li>{problem}</li>" for problem in problems),
			),
			title=_("Cannot Approve"),
		)


def make_item(doc):
	"""Item code for the request's values: the existing variant if there is one, else a new
	variant of the template. Returns (item_code, created).

	create_variant + insert runs every Item hook, so the item comes out as when IT creates it
	by hand (same code, attributes, group, UOM and batch settings). get_variant is the lookup
	PMO submit uses. The approval authorises the item, so the approver needs no Item rights.
	"""
	template = TEMPLATES[doc.select_raw_material]
	args = {
		attribute: value
		for attribute, _field, value, _mandatory in get_request_attributes(doc)
		if value
	}

	existing = get_variant(template, args)
	if existing:
		return existing, False

	item = create_variant(template, args)
	item.flags.ignore_permissions = True
	item.insert()
	return item.name, True


def find_open_request(doc):
	"""The latest other request for the same item that is not Rejected or cancelled, or None.

	``doc`` is an Item Request, or a dict with select_raw_material and the item's fields.
	The same item: same raw material type and the same value in every field that makes the
	item (an empty optional field matches only an empty one; for a Diamond, the size chosen
	in Select Diamond Size), and the same new or customer value asked for, if any. The
	database compares ignoring letter case and trailing spaces.
	"""
	filters = {
		"select_raw_material": doc.get("select_raw_material"),
		"docstatus": ("!=", 2),
		"workflow_state": ("!=", "Rejected"),
	}
	if doc.get("name"):
		filters["name"] = ("!=", doc.get("name"))
	if doc.get("select_raw_material") == "Diamond":
		if doc.get("select_diamond_size") == SIEVE_SIZE_RANGE:
			filters["select_diamond_size"] = SIEVE_SIZE_RANGE
		else:
			filters["select_diamond_size"] = ("!=", SIEVE_SIZE_RANGE)
	for _attribute, field, value, _mandatory in get_request_attributes(doc):
		filters[field] = value if value else ("is", "not set")
	# A request asking for a new or customer value is for that value: two requests asking
	# for different new values are different items.
	for box, (typed_field, _attribute) in NEW_VALUE_BOXES[
		doc.get("select_raw_material")
	].items():
		if doc.get(box):
			filters[box] = 1
			filters[typed_field] = (doc.get(typed_field) or "").strip()
		else:
			filters[box] = 0

	found = frappe.get_all(
		"Item Request",
		filters,
		["name", "workflow_state"],
		order_by="creation desc",
		limit=1,
	)
	return found[0] if found else None


def check_value(attribute, value):
	"""None when value is in the attribute's list exactly, else the problem."""
	if frappe.db.get_value("Item Attribute", attribute, "numeric_values"):
		return None
	allowed = get_allowed_values(attribute)
	if value in allowed:
		return None

	near = [
		v
		for v in allowed
		if v.replace(" ", "").lower() == str(value).replace(" ", "").lower()
	]
	if near:
		return _("{0}: {1} is not in the list. Did you mean {2}?").format(
			_(attribute), escape_html(value), escape_html(near[0])
		)
	return _("{0}: {1} is not in the list. Add it to the {0} list first.").format(
		_(attribute), escape_html(value)
	)


def get_allowed_values(attribute):
	cache = frappe.flags.setdefault("raw_material_attribute_values", {})
	if attribute not in cache:
		cache[attribute] = set(
			frappe.get_all(
				"Item Attribute Value",
				{"parent": attribute, "parenttype": "Item Attribute"},
				pluck="attribute_value",
			)
		)
	return cache[attribute]
