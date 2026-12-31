# Copyright (c) 2026, Gurukrupa Export and contributors
# For license information, please see license.txt

"""Requests for values missing from the dropdowns in the Order BOM tables.

A user who cannot find a value raises an Attribute Value Request from the Order form; an
approver then adds the value where the dropdown reads it from. Two kinds of field exist:

- List fields read the Item Attribute's value list (jewellery_erpnext.query.item_attribute_query).
  Approving adds the value to that list. For the attributes in NEW_VALUE_FLAGS the value may
  also be new: approving creates it first.
- Size fields read the size table on the row's parent record (Stone Shape or Finding
  Sub-Category). Approving links the size there, creating it first if it is new.
- Sieve Size (Diamond Detail) reads the Diamond Sieve Size list. Approving adds an existing
  sieve size to that list, or creates a new one with its diameter, range and weight first.

Only sizes, sieve sizes and values of the NEW_VALUE_FLAGS attributes are ever created. A new
Stone Shape or Finding Sub-Category may be asked for with its first size, created with it on
approval. Diamond Type, Metal Type, Metal Colour and Finding Category take existing values only:
a new one also needs price lists and set-up that only IT does.

Gemstone Type and Finding Sub-Category dropdowns list values by their checkbox (and, for a
sub-category, its parent Finding Category), not by the Item Attribute's list: only new values can
be requested for them (FLAG_DROPDOWNS). Metal Touch, Metal Purity and Gemstone Grade have no
request option.
"""

import re

import frappe
from frappe import _
from frappe.utils import escape_html

STATUS_PENDING = "Pending"

# Order table fieldname -> label stored on the request, and the list fields of that table with
# the Item Attribute their dropdown reads (as set up by the "GK - Order" client script).
LIST_FIELDS = {
    "metal_detail": {
        "metal_type": "Metal Type",
        "metal_colour": "Metal Colour",
    },
    "diamond_detail": {
        "diamond_type": "Diamond Type",
        "stone_shape": "Stone Shape",
        "quality": "Diamond Quality",
        "diamond_grade": "Diamond Grade",
        "sub_setting_type": "Sub Setting Type",
    },
    "gemstone_detail": {
        "gemstone_type": "Gemstone Type",
        "stone_shape": "Stone Shape",
        "cut_or_cab": "Cut or Cab",
        "gemstone_quality": "Gemstone Quality",
        "sub_setting_type": "Sub Setting Type",
    },
    "finding_detail": {
        "metal_type": "Metal Type",
        "finding_category": "Finding Category",
        "finding_type": "Finding Sub-Category",
        "metal_colour": "Metal Colour",
    },
}

# List attributes whose new values a request can create, with the Attribute Value checkbox that
# marks a value as one of them (Cut or Cab values have none).
NEW_VALUE_FLAGS = {
    "Stone Shape": "is_stone_shape",
    "Diamond Quality": "is_diamond_quality",
    "Diamond Grade": "is_diamond_grade",
    "Sub Setting Type": "is_sub_setting_type",
    "Cut or Cab": None,
    "Gemstone Quality": "custom_is_gemstone_quality",
    "Gemstone Type": "is_gemstone_type",
    "Finding Sub-Category": "is_finding_type",
}

# Batch names of items are built from these values' Batch Abbreviation, so a new one needs it.
NEW_VALUE_BATCH = ("Stone Shape", "Gemstone Type", "Finding Sub-Category")

# Dropdowns that list values by their checkbox (set_query in the "GK - Order" and "Order Filters"
# client scripts), not by the Item Attribute's list. Value: the Order row field holding the parent
# the dropdown also filters on (Attribute Value.parent_attribute_value) and its label, or None.
FLAG_DROPDOWNS = {
    "Gemstone Type": None,
    "Finding Sub-Category": ("finding_category", "Finding Category"),
}

TABLE_LABELS = {
    "metal_detail": "Metal Detail",
    "finding_detail": "Finding Detail",
    "diamond_detail": "Diamond Detail",
    "gemstone_detail": "Gemstone Detail",
}

# Finding weights are kept per metal: each row of a Finding Sub-Category's size table holds the
# size with its Metal Type, Metal Touch and Metal Colour, and the Order's finding weight lookup
# (get_order_finding_weight server script) matches all of them. Order row / request field ->
# column of that table.
FINDING_METAL_COLUMNS = {
    "metal_type": "custom_metal_type",
    "metal_touch": "custom_metal_touch",
    "metal_colour": "custom_metal_colour",
}
METAL_LABELS = {
    "metal_type": "Metal Type",
    "metal_touch": "Metal Touch",
    "metal_colour": "Metal Colour",
}

# Size fields: where the dropdown reads its values from.
# parent_field: the field on the Order row naming the parent Attribute Value.
# table / column: the parent's child table and the column holding the size.
# flags: Attribute Value checkboxes that mark a value as this kind of size (the first is set
#        on a new size; all are searched for duplicates).
SIZE_FIELDS = {
    ("diamond_detail", "size_in_mm"): {
        "item_attribute": "Diamond Sieve Size",
        "parent_field": "stone_shape",
        "parent_label": "Stone Shape",
        "table": "diamond_sieve_size",
        "column": "diamond_sieve_size",
        "flags": ("is_diamond_sieve_size", "is_diamond_size_in_mm"),
        "has_weight": True,
    },
    ("gemstone_detail", "gemstone_size"): {
        "item_attribute": "Gemstone Size",
        "parent_field": "stone_shape",
        "parent_label": "Stone Shape",
        "table": "gemstone_type",
        "column": "gemstone_size",
        "flags": ("is_gemstone_size",),
        "has_weight": False,
    },
    ("finding_detail", "finding_size"): {
        "item_attribute": "Finding Size",
        "parent_field": "finding_type",
        "parent_label": "Finding Sub-Category",
        "table": "finding_size_and_weights",
        "column": "custom_finding_size",
        "flags": ("is_finding_size",),
        "has_weight": True,
        # Requested with the row's metal and the weight, which the requester enters.
        "metal_columns": FINDING_METAL_COLUMNS,
    },
}

# Round diamonds keep their mm size in the size_in_mm column of the Stone Shape's table
# (the "order diamond detail" client script reads it from there); other shapes use
# diamond_sieve_size.
ROUND_SHAPE = "Round"
ROUND_COLUMN = "size_in_mm"

SIZE_PATTERN = re.compile(
    r"^(\d+(?:\.\d+)?)(?:\*(\d+(?:\.\d+)?))?(?:\*(\d+(?:\.\d+)?))?(MM|INCH)?$"
)

# Sieve Size on the Diamond Detail row. Its dropdown lists the Diamond Sieve Size values (sieve
# numbers such as +11-11.5), not a shape's size table. A sieve size record also holds the
# diameter, range and weight per piece that the Order fills in for Round diamonds: picking
# Size In MM 2.80 MM finds the sieve size whose diameter is 2.80.
SIEVE_FIELD = ("diamond_detail", "diamond_sieve_size")
SIEVE_ATTRIBUTE = "Diamond Sieve Size"
SIEVE_RANGE_ATTRIBUTE = "Diamond Sieve Size Range"
SIEVE_PATTERN = re.compile(r"^\+\d+(?:\.\d+)?(?:-\d+(?:\.\d+)?)?$")


@frappe.whitelist()
def get_request_fields(order_table):
    """Fields of one Order BOM table that a request can be raised for, for the dialog."""
    check_table(order_table)
    child_doctype = frappe.get_meta("Order").get_field(order_table).options
    meta = frappe.get_meta(child_doctype)

    fields = []
    for fieldname, item_attribute in LIST_FIELDS[order_table].items():
        field = {
            "fieldname": fieldname,
            "label": _(meta.get_label(fieldname)).strip(),
            "item_attribute": item_attribute,
            "is_size": 0,
            "allows_new": 1 if item_attribute in NEW_VALUE_FLAGS else 0,
            "needs_batch": 1 if item_attribute in NEW_VALUE_BATCH else 0,
            # Only a new value can be requested: existing ones are set up by IT.
            "only_new": 1 if item_attribute in FLAG_DROPDOWNS else 0,
        }
        parent = FLAG_DROPDOWNS.get(item_attribute)
        if parent:
            field["parent_field"] = parent[0]
            field["parent_label"] = _(parent[1])
        size_fieldname, size = get_first_size(order_table, fieldname)
        if size and item_attribute in NEW_VALUE_FLAGS:
            # A new value of this field may be asked for with its first size.
            field["first_size"] = {
                "fieldname": size_fieldname,
                "label": _(meta.get_label(size_fieldname)).strip(),
                "metal_fields": list(size.get("metal_columns") or {}),
                "has_weight": 1 if size["has_weight"] else 0,
            }
        fields.append(field)
    for (table, fieldname), size in SIZE_FIELDS.items():
        if table != order_table:
            continue
        fields.append(
            {
                "fieldname": fieldname,
                "label": _(meta.get_label(fieldname)).strip(),
                "item_attribute": size["item_attribute"],
                "is_size": 1,
                "parent_field": size["parent_field"],
                "parent_label": _(size["parent_label"]),
                "flags": size["flags"],
                "metal_fields": list(size.get("metal_columns") or {}),
            }
        )
    if order_table == SIEVE_FIELD[0]:
        fields.append(
            {
                "fieldname": SIEVE_FIELD[1],
                "label": _(meta.get_label(SIEVE_FIELD[1])).strip(),
                "item_attribute": SIEVE_ATTRIBUTE,
                "is_size": 0,
                "is_sieve": 1,
                "sieve_range_attribute": SIEVE_RANGE_ATTRIBUTE,
            }
        )
    return fields


def get_first_size(order_table, fieldname):
    """The size field on the same row whose dropdown is filled from this field's value.

    E.g. Size In MM for a Diamond Detail Stone Shape, Finding Size for a Finding Sub-Category.
    Returns (size fieldname, SIZE_FIELDS entry), or (None, None).
    """
    for (table, size_fieldname), size in SIZE_FIELDS.items():
        if table == order_table and size["parent_field"] == fieldname:
            return size_fieldname, size
    return None, None


@frappe.whitelist()
def get_request_field_map():
    """Request fields of all four tables, keyed by table, for the Order form to load once."""
    return {table: get_request_fields(table) for table in LIST_FIELDS}


@frappe.whitelist()
def preview_request(
    order_table,
    fieldname,
    typed_value,
    parent_attribute_value=None,
    order=None,
    metal_type=None,
    metal_touch=None,
    metal_colour=None,
):
    """Work out what a request for the typed value would do, without saving anything.

    Returns the case (add_to_list, new_value, link_size, new_size or new_sieve), a one-line summary and
    the values create_request needs; or {"blocked": 1, "message": ...} when it cannot be raised.
    """
    check_table(order_table)
    check_order_permission(order)

    size = SIZE_FIELDS.get((order_table, fieldname))
    sieve = (order_table, fieldname) == SIEVE_FIELD
    if not size and not sieve and fieldname not in LIST_FIELDS[order_table]:
        frappe.throw(_("A request cannot be raised for this field."))

    typed_value = (typed_value or "").strip()
    try:
        if size:
            result = preview_size(
                size,
                typed_value,
                parent_attribute_value,
                {
                    "metal_type": metal_type,
                    "metal_touch": metal_touch,
                    "metal_colour": metal_colour,
                },
            )
        elif sieve:
            result = preview_sieve(typed_value)
        else:
            result = preview_list(
                LIST_FIELDS[order_table][fieldname],
                typed_value,
                parent_attribute_value,
            )
        check_open_request(result)
    except frappe.ValidationError as e:
        # The reason goes back in the result; drop the message frappe.throw queued so the
        # form does not show it twice.
        frappe.clear_messages()
        return {"blocked": 1, "message": str(e)}

    return result


def preview_list(item_attribute, typed_value, parent_attribute_value=None):
    if not typed_value:
        frappe.throw(_("Type the value you need in the field first."))

    parent = get_new_value_parent(item_attribute, parent_attribute_value)
    attribute_value = find_attribute_value(typed_value)
    if not attribute_value:
        check_allows_new(item_attribute, typed_value)
        return preview_new_value(item_attribute, typed_value, parent)
    if item_attribute in FLAG_DROPDOWNS:
        check_flag_dropdown_value(item_attribute, attribute_value, parent)
    if frappe.db.exists(
        "Item Attribute Value",
        {"parent": item_attribute, "attribute_value": attribute_value},
    ):
        frappe.throw(
            _(
                "{0} is already available in {1}. Refresh the Order form and pick it."
            ).format(frappe.bold(attribute_value), frappe.bold(item_attribute))
        )

    abbreviation = (
        frappe.db.get_value("Attribute Value", attribute_value, "abbreviation") or ""
    ).strip()
    if abbreviation and frappe.db.exists(
        "Item Attribute Value", {"parent": item_attribute, "abbr": abbreviation}
    ):
        # Taken in this list already: the user has to give another one.
        abbreviation = ""

    return {
        "case": "add_to_list",
        "summary": _("Add {0} to the {1} list").format(
            frappe.bold(attribute_value), frappe.bold(item_attribute)
        ),
        "item_attribute": item_attribute,
        "attribute_value": attribute_value,
        "item_attribute_abbreviation": abbreviation,
        "needs_abbreviation": 0 if abbreviation else 1,
    }


def preview_new_value(item_attribute, typed_value, parent=None):
    name = clean_value(typed_value)
    check_new_value_name(name)
    return {
        "case": "new_value",
        "summary": new_value_summary(item_attribute, name, parent),
        "item_attribute": item_attribute,
        "new_size": name,
        "parent_attribute_value": parent,
        "item_attribute_abbreviation": "",
        "needs_abbreviation": 1,
        "needs_batch": 1 if item_attribute in NEW_VALUE_BATCH else 0,
    }


def new_value_summary(item_attribute, name, parent=None):
    # The name is typed by the requester and shown as HTML to the approver.
    name = escape_html(name)
    if parent:
        return _("Create {0} as a new {1} under {2} and add it to the list").format(
            frappe.bold(name), frappe.bold(item_attribute), frappe.bold(parent)
        )
    return _("Create {0} as a new {1} and add it to the list").format(
        frappe.bold(name), frappe.bold(item_attribute)
    )


def get_new_value_parent(item_attribute, parent_attribute_value):
    """The row's Finding Category for a Finding Sub-Category; None for other list fields."""
    spec = FLAG_DROPDOWNS.get(item_attribute)
    if not spec:
        return None
    parent = (parent_attribute_value or "").strip()
    if not parent:
        frappe.throw(_("Select the {0} on the row first.").format(_(spec[1])))
    if not frappe.db.exists("Attribute Value", parent):
        frappe.throw(
            _("{0} {1} does not exist.").format(_(spec[1]), frappe.bold(parent))
        )
    return parent


def check_flag_dropdown_value(item_attribute, attribute_value, parent):
    """An existing value cannot be requested for a checkbox-driven dropdown: say why it is missing.

    Ticking the checkbox or moving it to another category would change a value in use, which is
    left to IT.
    """
    values = frappe.db.get_value(
        "Attribute Value",
        attribute_value,
        [NEW_VALUE_FLAGS[item_attribute], "parent_attribute_value"],
        as_dict=True,
    )
    if not values[NEW_VALUE_FLAGS[item_attribute]]:
        frappe.throw(
            _(
                "{0} already exists but is not set up as a {1}. Contact IT to set it up, or request a different name."
            ).format(frappe.bold(attribute_value), frappe.bold(item_attribute))
        )
    if parent and values.parent_attribute_value != parent:
        frappe.throw(
            _(
                "{0} already exists under {1}. Select {1} on the row to pick it, or request a different name."
            ).format(
                frappe.bold(attribute_value),
                frappe.bold(values.parent_attribute_value or _("no category")),
            )
        )
    frappe.throw(
        _(
            "{0} is already available in {1}. Refresh the Order form and pick it."
        ).format(frappe.bold(attribute_value), frappe.bold(item_attribute))
    )


def check_flag_dropdown_value_for_approval(item_attribute, attribute_value, parent):
    """Approving links an existing value only if its dropdown would show it: the checkbox is
    ticked and, for a Finding Sub-Category, it sits under the row's category."""
    values = frappe.db.get_value(
        "Attribute Value",
        attribute_value,
        [NEW_VALUE_FLAGS[item_attribute], "parent_attribute_value"],
        as_dict=True,
    )
    wrong_parent = parent and values.parent_attribute_value != parent
    if values[NEW_VALUE_FLAGS[item_attribute]] and not wrong_parent:
        return
    message = _("{0} already exists but is not set up as a {1}").format(
        frappe.bold(attribute_value), frappe.bold(item_attribute)
    )
    if wrong_parent:
        message = _("{0} already exists but is not a {1} under {2}").format(
            frappe.bold(attribute_value),
            frappe.bold(item_attribute),
            frappe.bold(parent),
        )
    frappe.throw(message + ". " + _("Reject this request or enter a different name."))


def weight_required(size):
    """Only a finding size needs its weight, and only to be approved: the Order fills the row's
    finding weight from it. Diamond, sieve and gemstone weights are optional."""
    return bool(size and size.get("metal_columns"))


def clean_weight(weight):
    """The weight to 3 decimals, or None when none was given."""
    weight = frappe.utils.flt(weight, 3)
    if weight < 0:
        frappe.throw(_("The weight cannot be negative."))
    return weight or None


SIZE_FORMAT_MESSAGE = (
    "Enter the size as numbers with * between them and the unit at the end, "
    "e.g. 6.30*4.30 MM, 1.65 MM or 18.00 INCH."
)


@frappe.whitelist()
def preview_first_size(order_table, fieldname, size):
    """The first size typed with a new shape or sub-category: written the standard way, whether
    it exists already, and a Batch Abbreviation suggestion when it does not."""
    check_table(order_table)
    _size_fieldname, size_config = get_first_size(order_table, fieldname)
    if not size_config:
        frappe.throw(_("A size cannot be requested with this field."))
    canonical = canonical_size(size)
    if not canonical:
        return {"valid": 0, "message": _(SIZE_FORMAT_MESSAGE)}
    existing = find_existing_size(size_config, canonical)
    return {
        "valid": 1,
        "size": existing or canonical,
        "is_new": 0 if existing else 1,
        "batch_abbreviation": "" if existing else suggest_batch_abbreviation(canonical),
    }


def clean_value(text):
    """Trim and collapse spaces, so "Pear  Shape " is requested as "Pear Shape"."""
    return " ".join((text or "").split())


def find_attribute_value(text):
    """The existing Attribute Value for text, ignoring case and spaces, or None.

    "pear shape", "Pear  Shape" and "PearShape" all find Pear Shape, so a value is not created
    a second time under another spelling.
    """
    name = clean_value(text)
    if not name:
        return None
    existing = frappe.db.get_value("Attribute Value", name, "name")
    if existing:
        return existing
    key = name.replace(" ", "").lower()
    found = frappe.db.sql(
        """select name from `tabAttribute Value`
        where replace(lower(name), ' ', '') = %s limit 1""",
        key,
    )
    return found[0][0] if found else None


def check_allows_new(item_attribute, value):
    if item_attribute not in NEW_VALUE_FLAGS:
        frappe.throw(
            _(
                "{0} does not exist in the system. A new {1} cannot be requested here; contact IT."
            ).format(frappe.bold(value), frappe.bold(item_attribute))
        )


def check_new_value_name(name):
    if not name:
        frappe.throw(_("Enter the name of the new value."))
    if len(name) > 140:
        frappe.throw(_("The name of the new value can be at most 140 characters."))


def preview_size(size, typed_value, parent_attribute_value, metal_input=None):
    parent_attribute_value = (parent_attribute_value or "").strip()
    if not parent_attribute_value:
        frappe.throw(
            _("Select the {0} on the row first.").format(_(size["parent_label"]))
        )
    if not frappe.db.exists("Attribute Value", parent_attribute_value):
        frappe.throw(
            _("{0} {1} does not exist.").format(
                _(size["parent_label"]), parent_attribute_value
            )
        )
    if not typed_value:
        frappe.throw(_("Type the size you need in the field first."))
    metal = get_metal(size, metal_input)

    canonical = canonical_size(typed_value)
    existing = frappe.db.get_value("Attribute Value", typed_value, "name")
    if (
        existing
        and not canonical_size(existing)
        and not is_flagged_size(size, existing)
    ):
        # Typed something that exists but is not a size (e.g. a shape name).
        existing = None
    if not existing and canonical:
        existing = find_existing_size(size, canonical)

    values = {
        "item_attribute": size["item_attribute"],
        "parent_attribute_value": parent_attribute_value,
        **metal,
    }
    if existing:
        check_size_not_linked(size, parent_attribute_value, existing, metal)
        values.update(
            {
                "case": "link_size",
                "summary": _("Link {0} to {1}").format(
                    frappe.bold(existing),
                    frappe.bold(parent_with_metal(parent_attribute_value, metal)),
                ),
                "attribute_value": existing,
            }
        )
        return values

    if not canonical:
        frappe.throw(
            _(
                "Enter the size as numbers with * between them and the unit at the end, e.g. 6.30*4.30 MM, 1.65 MM or 18.00 INCH."
            )
        )
    check_item_attribute_abbreviation(size["item_attribute"], canonical)
    values.update(
        {
            "case": "new_size",
            "summary": _("Create {0} and link it to {1}").format(
                frappe.bold(canonical),
                frappe.bold(parent_with_metal(parent_attribute_value, metal)),
            ),
            "new_size": canonical,
            "batch_abbreviation": suggest_batch_abbreviation(canonical),
        }
    )
    return values


def get_metal(size, metal_input):
    """The row's metal for a size kept per metal (findings); {} for other sizes."""
    columns = size.get("metal_columns")
    if not columns:
        return {}
    metal_input = metal_input or {}
    metal = {field: (metal_input.get(field) or "").strip() for field in columns}
    missing = [_(METAL_LABELS[field]) for field, value in metal.items() if not value]
    if missing:
        frappe.throw(
            _(
                "Select {0} on the row first. The finding weight is kept per metal."
            ).format(
                " and ".join(missing)
                if len(missing) < 3
                else "{0} and {1}".format(", ".join(missing[:-1]), missing[-1])
            )
        )
    for field, value in metal.items():
        if not frappe.db.exists("Attribute Value", value):
            frappe.throw(
                _("{0} {1} does not exist.").format(_(METAL_LABELS[field]), value)
            )
    return metal


def get_request_metal(doc, size):
    """The metal saved on a request. Empty for other sizes and for requests raised without it."""
    columns = size.get("metal_columns") if size else None
    if not columns:
        return {}
    metal = {field: doc.get(field) for field in columns}
    return metal if all(metal.values()) else {}


def parent_with_metal(parent_attribute_value, metal):
    """'Round Box Hinge' or, for a finding, 'Round Box Hinge (Gold 22KT Yellow)'."""
    if not metal:
        return parent_attribute_value
    return "{0} ({1})".format(parent_attribute_value, " ".join(metal.values()))


def is_flagged_size(size, attribute_value):
    flags = (
        frappe.db.get_value(
            "Attribute Value", attribute_value, list(size["flags"]), as_dict=True
        )
        or {}
    )
    return any(flags.values())


def suggest_batch_abbreviation(canonical):
    """The pattern most existing sizes follow: digits 1-9 become A-I, 0 stays, the rest is dropped.

    "6.30*4.30 MM" -> "FC0DC0". Only a suggestion: about a third of existing sizes differ.
    """
    numbers = canonical.rsplit(" ", 1)[0]
    return "".join(
        chr(ord("A") + int(c) - 1) if c in "123456789" else c
        for c in numbers
        if c.isdigit()
    )


def preview_sieve(typed_value):
    if not typed_value:
        frappe.throw(_("Type the sieve size you need in the field first."))

    name = canonical_sieve(typed_value) or typed_value
    existing = frappe.db.get_value("Attribute Value", name, "name")
    if existing:
        check_sieve_not_listed(existing)
        check_is_sieve(existing)
        check_item_attribute_abbreviation(SIEVE_ATTRIBUTE, existing)
        return {
            "case": "add_to_list",
            "summary": _("Add {0} to the {1} list").format(
                frappe.bold(existing), frappe.bold(SIEVE_ATTRIBUTE)
            ),
            "item_attribute": SIEVE_ATTRIBUTE,
            "attribute_value": existing,
            # Sieve sizes are listed under their own name.
            "item_attribute_abbreviation": existing,
            "needs_abbreviation": 0,
        }

    if not canonical_sieve(typed_value):
        frappe.throw(sieve_format_message())
    check_item_attribute_abbreviation(SIEVE_ATTRIBUTE, name)
    return {
        "case": "new_sieve",
        "summary": _("Create sieve size {0} and add it to the {1} list").format(
            frappe.bold(name), frappe.bold(SIEVE_ATTRIBUTE)
        ),
        "item_attribute": SIEVE_ATTRIBUTE,
        "new_size": name,
        "batch_abbreviation": suggest_sieve_batch_abbreviation(name),
        "sieve_range_attribute": SIEVE_RANGE_ATTRIBUTE,
    }


def suggest_sieve_batch_abbreviation(name):
    """The pattern existing sieve sizes follow, or "" when a number does not fit it.

    Each sieve number becomes a letter for the whole part (1 = A ... 26 = Z) and two digits for
    the fraction (.5 -> 05, none -> 00): "+11.5-12" -> "K05L00". Numbers written only with
    zeros become X and the count of zeros: "+000-00" -> "X30X20". Only a suggestion.
    """
    parts = []
    for number in name.lstrip("+").split("-"):
        if number and set(number) == {"0"}:
            parts.append(f"X{len(number)}0")
            continue
        whole, _dot, fraction = number.partition(".")
        whole = int(whole)
        if not 1 <= whole <= 26 or len(fraction) > 2:
            return ""
        parts.append(chr(ord("A") + whole - 1) + fraction.rjust(2, "0"))
    return "".join(parts)


def sieve_format_message():
    return _(
        "Enter the sieve size as + and the sieve numbers with - between them, e.g. +11-11.5 or +000-00."
    )


def canonical_sieve(text):
    """A sieve size without spaces ("+ 11 - 11.5" -> "+11-11.5"), or None if it is not one."""
    compact = re.sub(r"\s+", "", text or "")
    return compact if SIEVE_PATTERN.match(compact) else None


def get_sieve_size_ranges():
    """The Diamond Sieve Size Range list (e.g. +8-11), in its own order."""
    return frappe.get_all(
        "Item Attribute Value",
        filters={"parent": SIEVE_RANGE_ATTRIBUTE, "parenttype": "Item Attribute"},
        pluck="attribute_value",
        order_by="idx",
    )


def check_is_sieve(attribute_value):
    """Only values set up as sieve sizes may join the Sieve Size list.

    The Order fills Sieve Size Range from the picked sieve size, so a value without one (e.g. the
    range +8-11 or a shape name typed into Sieve Size) would leave the row half filled.
    """
    is_sieve, sieve_size_range = frappe.db.get_value(
        "Attribute Value",
        attribute_value,
        ["is_diamond_sieve_size", "sieve_size_range"],
    ) or (0, None)
    if not is_sieve or not sieve_size_range:
        frappe.throw(
            _(
                "{0} exists but is not set up as a sieve size (Is Diamond Sieve Size with a Sieve Size Range). Pick a sieve size like +11-11.5, or contact IT."
            ).format(frappe.bold(attribute_value))
        )


def check_sieve_not_listed(attribute_value):
    if frappe.db.exists(
        "Item Attribute Value",
        {"parent": SIEVE_ATTRIBUTE, "attribute_value": attribute_value},
    ):
        frappe.throw(
            _(
                "{0} is already available in {1}. Refresh the Order form and pick it."
            ).format(frappe.bold(attribute_value), frappe.bold(SIEVE_ATTRIBUTE))
        )


def check_new_sieve(name, diameter, sieve_size_range):
    """Diameter and range for a new sieve size; throws if either is missing or clashes.

    A Round size finds its sieve size by diameter, so two records with the same diameter would
    make the Order pick one of them at random.
    """
    diameter = frappe.utils.flt(diameter, 3)
    if diameter <= 0:
        frappe.throw(
            _("Enter the diameter in mm of sieve size {0}.").format(frappe.bold(name))
        )
    used_by = frappe.db.get_value(
        "Attribute Value", {"diameter": diameter, "name": ("!=", name)}, "name"
    )
    if used_by:
        frappe.throw(
            _(
                "Diameter {0} is already used by {1}. A Round size finds its sieve size by diameter, so each diameter can belong to one sieve size only."
            ).format(frappe.bold(diameter), frappe.bold(used_by))
        )

    sieve_size_range = (sieve_size_range or "").strip()
    if not sieve_size_range:
        frappe.throw(
            _("Select the Sieve Size Range of sieve size {0}.").format(
                frappe.bold(name)
            )
        )
    if not frappe.db.exists(
        "Item Attribute Value",
        {"parent": SIEVE_RANGE_ATTRIBUTE, "attribute_value": sieve_size_range},
    ):
        frappe.throw(
            _("{0} is not a Sieve Size Range. Pick one of {1}.").format(
                frappe.bold(sieve_size_range), ", ".join(get_sieve_size_ranges())
            )
        )
    return {"diameter": diameter, "sieve_size_range": sieve_size_range}


@frappe.whitelist()
def create_request(
    order_table,
    fieldname,
    order=None,
    row_no=None,
    attribute_value=None,
    new_size=None,
    parent_attribute_value=None,
    batch_abbreviation=None,
    item_attribute_abbreviation=None,
    remarks=None,
    diameter=None,
    sieve_size_range=None,
    metal_type=None,
    metal_touch=None,
    metal_colour=None,
    weight=None,
    size=None,
    size_batch_abbreviation=None,
):
    """Raise a request for a value missing from a dropdown in an Order BOM table.

    Returns the request name. Throws if the value can already be picked, if an open request
    exists for it, or if a detail needed to add it is missing.
    """
    check_table(order_table)
    check_order_permission(order)

    size_field = SIZE_FIELDS.get((order_table, fieldname))
    sieve = (order_table, fieldname) == SIEVE_FIELD
    if not size_field and not sieve and fieldname not in LIST_FIELDS[order_table]:
        frappe.throw(_("A request cannot be raised for this field."))

    values = {
        "order": order if order and frappe.db.exists("Order", order) else None,
        "order_table": TABLE_LABELS[order_table],
        "row_no": frappe.utils.cint(row_no) or None,
        "order_field": fieldname,
        "remarks": remarks,
    }
    if size_field:
        values.update(
            validate_size_request(
                size_field,
                attribute_value,
                new_size,
                parent_attribute_value,
                batch_abbreviation,
                {
                    "metal_type": metal_type,
                    "metal_touch": metal_touch,
                    "metal_colour": metal_colour,
                },
                weight,
            )
        )
    elif sieve:
        values.update(
            validate_sieve_request(
                attribute_value,
                new_size,
                diameter,
                sieve_size_range,
                batch_abbreviation,
            )
        )
    else:
        values.update(
            validate_list_request(
                LIST_FIELDS[order_table][fieldname],
                attribute_value,
                item_attribute_abbreviation,
                new_size,
                parent=parent_attribute_value,
                batch_abbreviation=batch_abbreviation,
                first_size=get_first_size(order_table, fieldname)[1],
                size=size,
                size_batch_abbreviation=size_batch_abbreviation,
                metal_input={
                    "metal_type": metal_type,
                    "metal_touch": metal_touch,
                    "metal_colour": metal_colour,
                },
                weight=weight,
            )
        )

    check_open_request(values)

    request = frappe.get_doc({"doctype": "Attribute Value Request", **values})
    # Users raising requests only need to edit the Order (checked above); the request form itself
    # is not open to them for creation.
    request.insert(ignore_permissions=True)
    return request.name


def validate_list_request(
    item_attribute,
    attribute_value,
    abbreviation,
    new_value=None,
    parent=None,
    batch_abbreviation=None,
    first_size=None,
    size=None,
    size_batch_abbreviation=None,
    metal_input=None,
    weight=None,
):
    """A list field: an existing value not in the Item Attribute's list yet, or a new value."""
    attribute_value = (attribute_value or "").strip()
    new_value = clean_value(new_value)
    if attribute_value and new_value:
        frappe.throw(_("Either pick an existing value or enter a new one."))
    if new_value:
        return validate_new_value_request(
            item_attribute,
            new_value,
            abbreviation,
            parent=parent,
            batch_abbreviation=batch_abbreviation,
            first_size=first_size,
            size=size,
            size_batch_abbreviation=size_batch_abbreviation,
            metal_input=metal_input,
            weight=weight,
        )
    if not attribute_value:
        frappe.throw(_("Select the value you need."))
    if not frappe.db.exists("Attribute Value", attribute_value):
        check_allows_new(item_attribute, attribute_value)
        frappe.throw(
            _("{0} does not exist yet. Request it as a new value.").format(
                frappe.bold(attribute_value)
            )
        )
    if item_attribute in FLAG_DROPDOWNS:
        check_flag_dropdown_value(
            item_attribute,
            attribute_value,
            get_new_value_parent(item_attribute, parent),
        )

    if frappe.db.exists(
        "Item Attribute Value",
        {"parent": item_attribute, "attribute_value": attribute_value},
    ):
        frappe.throw(
            _(
                "{0} is already available in {1}. Refresh the Order form and pick it."
            ).format(frappe.bold(attribute_value), frappe.bold(item_attribute))
        )

    abbreviation = (
        abbreviation
        or frappe.db.get_value("Attribute Value", attribute_value, "abbreviation")
        or ""
    ).strip()
    if not abbreviation:
        frappe.throw(
            _("Enter the Item Attribute Abbreviation for {0}.").format(
                frappe.bold(attribute_value)
            )
        )
    check_item_attribute_abbreviation(item_attribute, abbreviation)

    return {
        "item_attribute": item_attribute,
        "is_size": 0,
        "attribute_value": attribute_value,
        "item_attribute_abbreviation": abbreviation,
    }


def validate_new_value_request(
    item_attribute,
    name,
    abbreviation,
    parent=None,
    batch_abbreviation=None,
    first_size=None,
    size=None,
    size_batch_abbreviation=None,
    metal_input=None,
    weight=None,
):
    """A new value: not in the system under any spelling, with an abbreviation free in the list.

    Shapes, gemstone types and sub-categories also need a Batch Abbreviation; a shape or
    sub-category may come with its first size (first_size: the SIZE_FIELDS entry it goes to).
    """
    check_allows_new(item_attribute, name)
    check_new_value_name(name)
    parent = get_new_value_parent(item_attribute, parent)
    existing = find_attribute_value(name)
    if existing:
        frappe.throw(
            _(
                "{0} already exists as {1}. Pick it as an existing value instead."
            ).format(frappe.bold(name), frappe.bold(existing))
        )

    abbreviation = (abbreviation or "").strip()
    if not abbreviation:
        frappe.throw(
            _("Enter the Item Attribute Abbreviation for {0}.").format(
                frappe.bold(name)
            )
        )
    check_item_attribute_abbreviation(item_attribute, abbreviation)

    values = {
        "item_attribute": item_attribute,
        "is_size": 0,
        "new_size": name,
        "parent_attribute_value": parent,
        "item_attribute_abbreviation": abbreviation,
    }
    if item_attribute in NEW_VALUE_BATCH:
        batch_abbreviation = (batch_abbreviation or "").strip().upper()
        if not batch_abbreviation:
            frappe.throw(
                _(
                    "Enter the Batch Abbreviation for {0}. Batch names are built from it."
                ).format(frappe.bold(name))
            )
        warn_batch_abbreviation_in_use(batch_abbreviation)
        values["batch_abbreviation"] = batch_abbreviation

    if (size or "").strip():
        if not first_size:
            frappe.throw(
                _("A size cannot be requested with a new {0}.").format(
                    frappe.bold(item_attribute)
                )
            )
        values.update(
            validate_first_size(
                first_size, size, size_batch_abbreviation, metal_input, weight
            )
        )
    return values


def validate_first_size(size, text, size_batch_abbreviation, metal_input, weight):
    """The first size asked for with a new shape or sub-category.

    An existing size is linked as it is; a new one needs its Batch Abbreviation. Finding sizes
    also need the row's metal; the weight is optional, as in a Finding Size request.
    """
    canonical = canonical_size(text)
    if not canonical:
        frappe.throw(_(SIZE_FORMAT_MESSAGE))
    existing = find_existing_size(size, canonical)
    values = {"size": existing or canonical, "size_batch_abbreviation": None}
    if not existing:
        size_batch_abbreviation = (size_batch_abbreviation or "").strip().upper()
        if not size_batch_abbreviation:
            frappe.throw(
                _(
                    "Enter the Size Batch Abbreviation for the new size {0}. Batch names are built from it."
                ).format(frappe.bold(canonical))
            )
        values["size_batch_abbreviation"] = size_batch_abbreviation

    metal = get_metal(size, metal_input)
    if metal:
        values.update(metal)
        # Optional here; the approver enters it if it is left empty.
        values["weight"] = clean_weight(weight)
    return values


def validate_sieve_request(
    attribute_value, new_size, diameter, sieve_size_range, batch_abbreviation
):
    """Sieve Size: add an existing sieve size to the list, or ask for a new one."""
    attribute_value = (attribute_value or "").strip()
    new_size = (new_size or "").strip()
    if bool(attribute_value) == bool(new_size):
        frappe.throw(_("Either pick an existing sieve size or enter a new one."))

    values = {"item_attribute": SIEVE_ATTRIBUTE, "is_size": 0}

    if attribute_value:
        if not frappe.db.exists("Attribute Value", attribute_value):
            frappe.throw(
                _("Sieve size {0} does not exist. Enter it as a new one.").format(
                    frappe.bold(attribute_value)
                )
            )
        check_sieve_not_listed(attribute_value)
        check_is_sieve(attribute_value)
        check_item_attribute_abbreviation(SIEVE_ATTRIBUTE, attribute_value)
        values["attribute_value"] = attribute_value
        values["item_attribute_abbreviation"] = attribute_value
        return values

    name = canonical_sieve(new_size)
    if not name:
        frappe.throw(sieve_format_message())
    existing = frappe.db.get_value("Attribute Value", name, "name")
    if existing:
        frappe.throw(
            _("{0} already exists. Pick it as an existing sieve size instead.").format(
                frappe.bold(existing)
            )
        )
    values.update(check_new_sieve(name, diameter, sieve_size_range))

    batch_abbreviation = (batch_abbreviation or "").strip().upper()
    if not batch_abbreviation:
        frappe.throw(
            _(
                "Enter the Batch Abbreviation for the new sieve size. Batch names are built from it."
            )
        )
    warn_batch_abbreviation_in_use(batch_abbreviation)
    check_item_attribute_abbreviation(SIEVE_ATTRIBUTE, name)

    values["new_size"] = name
    values["batch_abbreviation"] = batch_abbreviation
    values["item_attribute_abbreviation"] = name
    return values


def validate_size_request(
    size,
    attribute_value,
    new_size,
    parent_attribute_value,
    batch_abbreviation,
    metal_input=None,
    weight=None,
):
    """A size field: link an existing size to the parent, or ask for a new one.

    A finding size is asked for with the row's metal and its weight for that metal.
    """
    parent_attribute_value = (parent_attribute_value or "").strip()
    if not parent_attribute_value:
        frappe.throw(
            _("Select the {0} on the row first.").format(_(size["parent_label"]))
        )
    if not frappe.db.exists("Attribute Value", parent_attribute_value):
        frappe.throw(
            _("{0} {1} does not exist.").format(
                _(size["parent_label"]), parent_attribute_value
            )
        )

    attribute_value = (attribute_value or "").strip()
    new_size = (new_size or "").strip()
    if bool(attribute_value) == bool(new_size):
        frappe.throw(_("Either pick an existing size or enter a new one."))

    metal = get_metal(size, metal_input)
    values = {
        "item_attribute": size["item_attribute"],
        "is_size": 1,
        "parent_attribute_value": parent_attribute_value,
        **metal,
    }
    if metal:
        # Optional here; the approver enters it if it is left empty.
        values["weight"] = clean_weight(weight)

    if attribute_value:
        if not frappe.db.exists("Attribute Value", attribute_value):
            frappe.throw(
                _("Size {0} does not exist. Enter it as a new size.").format(
                    attribute_value
                )
            )
        check_size_not_linked(size, parent_attribute_value, attribute_value, metal)
        values["attribute_value"] = attribute_value
        values["item_attribute_abbreviation"] = attribute_value
        return values

    canonical = canonical_size(new_size)
    if not canonical:
        frappe.throw(
            _(
                "Enter the size as numbers with * between them and the unit at the end, e.g. 6.30*4.30 MM, 1.65 MM or 18.00 INCH."
            )
        )

    existing = find_existing_size(size, canonical)
    if existing:
        frappe.throw(
            _(
                "Size {0} already exists as {1}. Pick it as an existing size instead."
            ).format(frappe.bold(new_size), frappe.bold(existing))
        )

    batch_abbreviation = (batch_abbreviation or "").strip().upper()
    if not batch_abbreviation:
        frappe.throw(
            _(
                "Enter the Batch Abbreviation for the new size. Batch names are built from it."
            )
        )
    warn_batch_abbreviation_in_use(batch_abbreviation)
    check_item_attribute_abbreviation(size["item_attribute"], canonical)

    values["new_size"] = canonical
    values["batch_abbreviation"] = batch_abbreviation
    # Size values are listed under their own name in the Item Attribute.
    values["item_attribute_abbreviation"] = canonical
    return values


def check_size_not_linked(size, parent_attribute_value, attribute_value, metal=None):
    if get_linked_size_row(size, parent_attribute_value, attribute_value, metal):
        frappe.throw(
            _(
                "{0} is already available for {1}. Refresh the Order form and pick it."
            ).format(
                frappe.bold(attribute_value),
                frappe.bold(parent_with_metal(parent_attribute_value, metal)),
            )
        )


def get_linked_size_row(size, parent_attribute_value, attribute_value, metal=None):
    """Name of the parent's size-table row holding this size, if there is one.

    For a finding the row must also be for the same metal: the same size with another touch or
    colour has its own row and weight.
    """
    columns = [size["column"]]
    if size["table"] == "diamond_sieve_size" and parent_attribute_value == ROUND_SHAPE:
        columns.append(ROUND_COLUMN)

    child_doctype = frappe.get_meta("Attribute Value").get_field(size["table"]).options
    for column in columns:
        row = frappe.db.get_value(
            child_doctype,
            {
                "parent": parent_attribute_value,
                "parenttype": "Attribute Value",
                "parentfield": size["table"],
                column: attribute_value,
                **{
                    size["metal_columns"][field]: value
                    for field, value in (metal or {}).items()
                },
            },
            "name",
        )
        if row:
            return row
    return None


def canonical_size(text):
    """Write a size the way existing sizes are written: two decimals, * between, unit last.

    "6.3*4.3", "6.3 x 4.3mm" and "6.30*4.30 MM" all become "6.30*4.30 MM". Returns None
    for text that is not a size.
    """
    compact = (
        re.sub(r"\s+", "", (text or "").upper()).replace("X", "*").replace("×", "*")
    )
    compact = re.sub(r"(INCHES|INCH|IN|\")$", "INCH", compact)
    match = SIZE_PATTERN.match(compact)
    if not match:
        return None

    numbers = [n for n in match.groups()[:3] if n is not None]
    unit = match.group(4) or "MM"
    return "{0} {1}".format("*".join(f"{float(n):.2f}" for n in numbers), unit)


def find_existing_size(size, canonical):
    """An existing size of this kind that is the same as `canonical`, however it is written."""
    if frappe.db.exists("Attribute Value", canonical):
        return canonical

    or_filters = {flag: 1 for flag in size["flags"]}
    for name in frappe.get_all("Attribute Value", or_filters=or_filters, pluck="name"):
        if canonical_size(name) == canonical:
            return name
    return None


def warn_batch_abbreviation_in_use(batch_abbreviation):
    used_by = frappe.get_all(
        "Attribute Value",
        filters={"custom_batch_abbreviation": batch_abbreviation},
        pluck="name",
        limit=5,
    )
    if used_by:
        frappe.msgprint(
            _(
                "Batch Abbreviation {0} is already used by {1}. Batches for these values will get the same name part. Check it is right before the request is approved."
            ).format(
                frappe.bold(batch_abbreviation),
                ", ".join(frappe.bold(v) for v in used_by),
            ),
            title=_("Batch Abbreviation in use"),
            indicator="orange",
        )


def check_item_attribute_abbreviation(item_attribute, abbreviation):
    """ERPNext refuses to save an Item Attribute whose list repeats an abbreviation."""
    used_by = frappe.db.get_value(
        "Item Attribute Value",
        {"parent": item_attribute, "abbr": abbreviation},
        "attribute_value",
    )
    if used_by:
        frappe.throw(
            _(
                "Abbreviation {0} is already used by {1} in {2}. Enter a different one."
            ).format(
                frappe.bold(abbreviation),
                frappe.bold(used_by),
                frappe.bold(item_attribute),
            )
        )


def check_open_request(values):
    """One pending request per value (and per parent, for sizes)."""
    filters = {
        "status": STATUS_PENDING,
        "item_attribute": values["item_attribute"],
    }
    if values.get("new_size"):
        filters["new_size"] = values["new_size"]
    else:
        filters["attribute_value"] = values["attribute_value"]
    if values["item_attribute"] not in NEW_VALUE_FLAGS:
        # Sizes: one pending request per size, parent and metal. A new list value is one name,
        # whatever parent or first size it comes with.
        if values.get("parent_attribute_value"):
            filters["parent_attribute_value"] = values["parent_attribute_value"]
        for field in FINDING_METAL_COLUMNS:
            if values.get(field):
                filters[field] = values[field]

    open_request = frappe.db.get_value("Attribute Value Request", filters, "name")
    if open_request:
        frappe.throw(
            _("Request {0} for this value is already waiting for approval.").format(
                frappe.utils.get_link_to_form("Attribute Value Request", open_request)
            )
        )


def check_table(order_table):
    if order_table not in LIST_FIELDS:
        frappe.throw(
            _(
                "Requests can only be raised from the Metal, Finding, Diamond or Gemstone Detail tables."
            )
        )


def check_order_permission(order):
    """Anyone who can fill an Order's BOM tables can ask for a missing value."""
    if order and frappe.db.exists("Order", order):
        allowed = frappe.has_permission("Order", "write", order)
    else:
        allowed = frappe.has_permission("Order", "create")
    if not allowed:
        frappe.throw(
            _("You need permission to edit the Order to request a value."),
            frappe.PermissionError,
        )


APPROVER_ROLE = "Attribute Value Approver"


@frappe.whitelist()
def get_approval_preview(request):
    """What approving the request will do, for the approver's dialog."""
    doc = frappe.get_doc("Attribute Value Request", request)
    check_can_decide(doc)

    if is_sieve_request(doc):
        return get_sieve_approval_preview(doc)

    size = get_request_size(doc)
    if not size and doc.new_size:
        return get_new_value_approval_preview(doc)
    parent = parent_with_metal(doc.parent_attribute_value, get_request_metal(doc, size))
    # A requested new size may have been created since (e.g. approved for another shape);
    # approving then links that one, so say so and do not ask for a Batch Abbreviation.
    created_since = (
        size
        and doc.new_size
        and find_existing_size(size, canonical_size(doc.new_size) or doc.new_size)
    )
    if created_since:
        summary = _("Link {0} to {1}. It was created after this request.").format(
            frappe.bold(created_since), frappe.bold(parent)
        )
    elif size and doc.new_size:
        summary = _("Create {0} and link it to {1}").format(
            frappe.bold(doc.new_size), frappe.bold(parent)
        )
    elif size:
        summary = _("Link {0} to {1}").format(
            frappe.bold(doc.attribute_value), frappe.bold(parent)
        )
    else:
        summary = _("Add {0} to the {1} list").format(
            frappe.bold(doc.attribute_value), frappe.bold(doc.item_attribute)
        )

    value = created_since or doc.new_size or doc.attribute_value
    in_list = frappe.db.exists(
        "Item Attribute Value", {"parent": doc.item_attribute, "attribute_value": value}
    )
    warning = None
    if (
        size
        and size["table"] == "diamond_sieve_size"
        and doc.parent_attribute_value == ROUND_SHAPE
    ):
        if round_size_without_sieve(value):
            warning = _(
                "Sieve Size, Sieve Size Range and Weight Per Pcs will not fill on the Order for {0} until a sieve size with diameter {1} exists. Ask for it with a request from the Sieve Size field."
            ).format(
                frappe.bold(value),
                frappe.bold(value.upper().replace(" MM", "").strip()),
            )
    if weight_required(size) and not doc.weight:
        warning = _("Weight not given by the requester. Enter it to approve.")
    return {
        "summary": summary,
        "warning": warning,
        "is_new_size": 1 if doc.new_size and not created_since else 0,
        "needs_list_abbreviation": 0 if (size or in_list) else 1,
        # The approver enters a weight for finding sizes only.
        "needs_weight": 1 if weight_required(size) else 0,
        "weight_required": 1 if weight_required(size) else 0,
        "batch_abbreviation": doc.batch_abbreviation,
        "item_attribute_abbreviation": doc.item_attribute_abbreviation,
        "weight": doc.weight,
    }


def get_new_value_approval_preview(doc):
    # The value may have been created since (e.g. by another request); approving then only adds
    # it to the list.
    created_since = find_attribute_value(doc.new_size)
    in_list = created_since and frappe.db.exists(
        "Item Attribute Value",
        {"parent": doc.item_attribute, "attribute_value": created_since},
    )
    warning = None
    size_label, size = get_request_first_size(doc)
    if in_list:
        summary = _("{0} is already in the {1} list. Reject this request.").format(
            frappe.bold(created_since), frappe.bold(doc.item_attribute)
        )
    elif created_since:
        summary = _(
            "Add {0} to the {1} list. It was created after this request."
        ).format(frappe.bold(created_since), frappe.bold(doc.item_attribute))
    else:
        summary = new_value_summary(
            doc.item_attribute, doc.new_size, doc.parent_attribute_value
        )
        if size and not doc.size:
            warning = _(
                "{0} has no sizes yet. Request its sizes from the {1} field."
            ).format(frappe.bold(escape_html(doc.new_size)), frappe.bold(size_label))

    first_size = {}
    if size and doc.size:
        existing_size = find_existing_size(size, canonical_size(doc.size) or doc.size)
        parent = parent_with_metal(
            created_since or doc.new_size, get_request_metal(doc, size)
        )
        if existing_size:
            summary += ". " + _("Then link {0} to {1}").format(
                frappe.bold(existing_size), frappe.bold(parent)
            )
        else:
            summary += ". " + _("Then create {0} and link it to {1}").format(
                frappe.bold(doc.size), frappe.bold(parent)
            )
        first_size = {
            "has_size": 1,
            "size": existing_size or doc.size,
            "size_label": size_label,
            "size_is_new": 0 if existing_size else 1,
            "size_batch_abbreviation": doc.size_batch_abbreviation,
            "needs_weight": 1 if weight_required(size) else 0,
            "weight_required": 1 if weight_required(size) else 0,
        }
        if weight_required(size) and not doc.weight:
            warning = _("Weight not given by the requester. Enter it to approve.")
    return {
        "summary": summary,
        "warning": warning,
        "is_new_size": 0,
        "is_new_value": 0 if created_since else 1,
        "new_value": doc.new_size,
        "needs_list_abbreviation": 0 if in_list else 1,
        "needs_batch": 1
        if not created_since and doc.item_attribute in NEW_VALUE_BATCH
        else 0,
        "needs_weight": 0,
        "has_size": 0,
        "batch_abbreviation": doc.batch_abbreviation,
        "item_attribute_abbreviation": doc.item_attribute_abbreviation,
        "weight": doc.weight,
        **first_size,
    }


def get_request_first_size(doc):
    """(label, SIZE_FIELDS entry) of the size field a new value of this request has, or (None, None)."""
    if doc.item_attribute not in NEW_VALUE_FLAGS:
        return None, None
    table = next(
        (key for key, label in TABLE_LABELS.items() if label == doc.order_table), None
    )
    size_fieldname, size = get_first_size(table, doc.order_field)
    if not size:
        return None, None
    child_doctype = frappe.get_meta("Order").get_field(table).options
    label = _(frappe.get_meta(child_doctype).get_label(size_fieldname)).strip()
    return label, size


def get_sieve_approval_preview(doc):
    # A requested new sieve size may have been created since; approving then only adds it to
    # the list.
    created_since = doc.new_size and frappe.db.get_value(
        "Attribute Value", doc.new_size, "name"
    )
    is_new = 1 if doc.new_size and not created_since else 0
    if is_new:
        summary = _(
            "Create sieve size {0} (diameter {1} mm, range {2}) and add it to the {3} list"
        ).format(
            frappe.bold(doc.new_size),
            frappe.bold(frappe.utils.flt(doc.diameter, 3)),
            frappe.bold(doc.sieve_size_range),
            frappe.bold(SIEVE_ATTRIBUTE),
        )
    elif created_since:
        summary = _(
            "Add {0} to the {1} list. It was created after this request."
        ).format(frappe.bold(created_since), frappe.bold(SIEVE_ATTRIBUTE))
    else:
        summary = _("Add {0} to the {1} list").format(
            frappe.bold(doc.attribute_value), frappe.bold(SIEVE_ATTRIBUTE)
        )
    return {
        "summary": summary,
        "warning": None,
        "is_new_size": is_new,
        "is_new_sieve": is_new,
        "needs_list_abbreviation": 0,
        "needs_weight": 0,
        "batch_abbreviation": doc.batch_abbreviation,
        "item_attribute_abbreviation": doc.item_attribute_abbreviation,
        "weight": doc.weight,
        "diameter": doc.diameter,
        "sieve_size_range": doc.sieve_size_range,
        "sieve_range_attribute": SIEVE_RANGE_ATTRIBUTE,
    }


@frappe.whitelist(methods=["POST"])
def approve_request(
    request,
    batch_abbreviation=None,
    item_attribute_abbreviation=None,
    weight=None,
    diameter=None,
    sieve_size_range=None,
    new_value=None,
    size=None,
    size_batch_abbreviation=None,
):
    """Add the requested value where the Order dropdown reads it from, then mark the request Approved.

    Runs as one request, so if any step fails nothing is saved.
    """
    doc = lock_pending_request(request)

    size_field = get_request_size(doc)
    if is_sieve_request(doc):
        approve_sieve(doc, batch_abbreviation, weight, diameter, sieve_size_range)
    elif size_field:
        approve_size(doc, size_field, batch_abbreviation, weight)
    else:
        approve_list_value(
            doc,
            item_attribute_abbreviation,
            new_value,
            batch_abbreviation=batch_abbreviation,
            size=size,
            size_batch_abbreviation=size_batch_abbreviation,
            weight=weight,
        )

    doc.status = "Approved"
    doc.decided_by = frappe.session.user
    doc.decided_on = frappe.utils.now_datetime()
    doc.flags.deciding = True
    doc.save(ignore_permissions=True)
    return doc.status


@frappe.whitelist(methods=["POST"])
def reject_request(request, reason=None):
    """Mark the request Rejected with the reason; nothing is added."""
    reason = (reason or "").strip()
    if not reason:
        frappe.throw(_("Enter the reason for rejecting the request."))

    doc = lock_pending_request(request)
    doc.status = "Rejected"
    doc.rejection_reason = reason
    doc.decided_by = frappe.session.user
    doc.decided_on = frappe.utils.now_datetime()
    doc.flags.deciding = True
    doc.save(ignore_permissions=True)
    return doc.status


def approve_list_value(
    doc,
    abbreviation,
    new_value=None,
    batch_abbreviation=None,
    size=None,
    size_batch_abbreviation=None,
    weight=None,
):
    abbreviation = (abbreviation or doc.item_attribute_abbreviation or "").strip()
    if doc.new_size:
        # The approver may have corrected the name in the dialog or on the form.
        name = clean_value(new_value or doc.new_size)
        check_new_value_name(name)
        doc.new_size = name
        existing = find_attribute_value(name)
        if existing:
            if doc.item_attribute in FLAG_DROPDOWNS:
                check_flag_dropdown_value_for_approval(
                    doc.item_attribute, existing, doc.parent_attribute_value
                )
            doc.attribute_value = existing
        else:
            if doc.item_attribute in NEW_VALUE_BATCH:
                batch_abbreviation = (
                    (batch_abbreviation or doc.batch_abbreviation or "").strip().upper()
                )
                if not batch_abbreviation:
                    frappe.throw(
                        _(
                            "Enter the Batch Abbreviation for {0}. Batch names are built from it."
                        ).format(frappe.bold(name))
                    )
                doc.batch_abbreviation = batch_abbreviation
            doc.attribute_value = create_list_value(
                doc.item_attribute,
                name,
                abbreviation,
                doc.batch_abbreviation,
                doc.parent_attribute_value,
            )
    attribute_value = doc.attribute_value
    if not frappe.db.exists("Attribute Value", attribute_value):
        frappe.throw(
            _("{0} no longer exists. Reject this request.").format(
                frappe.bold(attribute_value)
            )
        )
    if frappe.db.exists(
        "Item Attribute Value",
        {"parent": doc.item_attribute, "attribute_value": attribute_value},
    ):
        frappe.throw(
            _("{0} is already in the {1} list. Reject this request.").format(
                frappe.bold(attribute_value), frappe.bold(doc.item_attribute)
            )
        )

    if not abbreviation:
        frappe.throw(_("Enter the Item Attribute Abbreviation."))
    add_to_item_attribute(doc.item_attribute, attribute_value, abbreviation)
    doc.item_attribute_abbreviation = abbreviation

    if (size or doc.size or "").strip():
        approve_first_size(doc, size, size_batch_abbreviation, weight)


def approve_first_size(doc, size_text, size_batch_abbreviation, weight):
    """Create or link the first size asked for with a new shape or sub-category.

    Runs the same steps as a size request whose parent is the value just added.
    """
    _label, size = get_request_first_size(doc)
    if not size:
        frappe.throw(
            _("A size cannot be added to a {0}.").format(
                frappe.bold(doc.item_attribute)
            )
        )
    canonical = canonical_size(size_text or doc.size)
    if not canonical:
        frappe.throw(_(SIZE_FORMAT_MESSAGE))
    existing = find_existing_size(size, canonical)
    size_request = frappe._dict(
        parent_attribute_value=doc.attribute_value,
        new_size=None if existing else canonical,
        attribute_value=existing,
        batch_abbreviation=size_batch_abbreviation or doc.size_batch_abbreviation,
        weight=doc.weight,
        **{field: doc.get(field) for field in FINDING_METAL_COLUMNS},
    )
    approve_size(size_request, size, size_request.batch_abbreviation, weight)
    doc.size = size_request.attribute_value
    doc.size_batch_abbreviation = None if existing else size_request.batch_abbreviation
    if size["has_weight"]:
        doc.weight = size_request.weight


def create_list_value(
    item_attribute, name, abbreviation, batch_abbreviation=None, parent=None
):
    check_allows_new(item_attribute, name)
    if not abbreviation:
        frappe.throw(_("Enter the Item Attribute Abbreviation."))
    # Checked before the value is created, so a taken abbreviation leaves nothing behind.
    check_item_attribute_abbreviation(item_attribute, abbreviation)
    # The abbreviation goes on the Item Attribute's list row only: Attribute Value's own
    # Abbreviation field holds at most 3 characters and existing values leave it empty.
    values = {"doctype": "Attribute Value", "attribute_value": name}
    flag = NEW_VALUE_FLAGS[item_attribute]
    if flag:
        values[flag] = 1
    if batch_abbreviation:
        values["custom_batch_abbreviation"] = batch_abbreviation
    if parent and FLAG_DROPDOWNS.get(item_attribute):
        # The Finding Sub-Category dropdown lists sub-categories of the row's Finding Category.
        values["parent_attribute_value"] = parent
    # Approvers are not given create rights on Attribute Value; the role was checked already.
    attribute_value = frappe.get_doc(values)
    attribute_value.insert(ignore_permissions=True)
    return attribute_value.name


def approve_size(doc, size, batch_abbreviation, weight):
    parent = doc.parent_attribute_value
    if not parent or not frappe.db.exists("Attribute Value", parent):
        frappe.throw(
            _("{0} {1} no longer exists. Reject this request.").format(
                _(size["parent_label"]), parent
            )
        )

    # Only finding sizes take a weight; diamond sizes are approved without one.
    weight = (
        clean_weight(weight if weight not in (None, "") else doc.weight)
        if weight_required(size)
        else None
    )
    if weight_required(size) and not weight:
        frappe.throw(_("Enter the weight of this size for the selected metal."))
    metal = get_request_metal(doc, size)

    if doc.new_size:
        # The approver may have edited New Size on the form; write it the standard way again so
        # the duplicate check below finds an existing size however it was typed.
        canonical = canonical_size(doc.new_size)
        if not canonical:
            frappe.throw(
                _(
                    "Enter the size as numbers with * between them and the unit at the end, e.g. 6.30*4.30 MM, 1.65 MM or 18.00 INCH."
                )
            )
        doc.new_size = canonical
        existing = find_existing_size(size, doc.new_size)
        if existing:
            # The size was created after this request was raised, e.g. by approving the same
            # size for another shape. Link that one instead of creating it again.
            check_size_not_linked(size, parent, existing, metal)
            attribute_value = existing
        else:
            batch_abbreviation = (
                (batch_abbreviation or doc.batch_abbreviation or "").strip().upper()
            )
            if not batch_abbreviation:
                frappe.throw(
                    _(
                        "Enter the Batch Abbreviation for the new size. Batch names are built from it."
                    )
                )
            warn_batch_abbreviation_in_use(batch_abbreviation)
            attribute_value = create_size(size, doc.new_size, batch_abbreviation)
            doc.batch_abbreviation = batch_abbreviation
        doc.attribute_value = attribute_value
    else:
        attribute_value = doc.attribute_value
        if not frappe.db.exists("Attribute Value", attribute_value):
            frappe.throw(
                _("Size {0} no longer exists. Reject this request.").format(
                    frappe.bold(attribute_value)
                )
            )
        check_size_not_linked(size, parent, attribute_value, metal)

    if not frappe.db.exists(
        "Item Attribute Value",
        {"parent": size["item_attribute"], "attribute_value": attribute_value},
    ):
        # Sizes are listed under their own name.
        add_to_item_attribute(size["item_attribute"], attribute_value, attribute_value)
    doc.item_attribute_abbreviation = attribute_value

    mark_as_size(size, attribute_value)
    link_size_to_parent(size, parent, attribute_value, weight, metal)
    if weight and size["table"] == "diamond_sieve_size" and parent != ROUND_SHAPE:
        set_fancy_diamond_weight(attribute_value, parent, weight)
    if size["has_weight"]:
        doc.weight = weight


def approve_sieve(doc, batch_abbreviation, weight, diameter, sieve_size_range):
    if not doc.new_size:
        # An existing sieve size: only add it to the list.
        check_is_sieve(doc.attribute_value)
        approve_list_value(doc, doc.item_attribute_abbreviation or doc.attribute_value)
        return

    # The approver may have edited New Size on the form.
    name = canonical_sieve(doc.new_size)
    if not name:
        frappe.throw(sieve_format_message())
    doc.new_size = name

    attribute_value = frappe.db.get_value("Attribute Value", name, "name")
    if not attribute_value:
        # The weight per piece is not asked for at approval.
        weight = None
        details = check_new_sieve(
            name,
            diameter if diameter not in (None, "") else doc.diameter,
            sieve_size_range or doc.sieve_size_range,
        )
        batch_abbreviation = (
            (batch_abbreviation or doc.batch_abbreviation or "").strip().upper()
        )
        if not batch_abbreviation:
            frappe.throw(
                _(
                    "Enter the Batch Abbreviation for the new sieve size. Batch names are built from it."
                )
            )
        warn_batch_abbreviation_in_use(batch_abbreviation)
        attribute_value = create_sieve(name, details, weight, batch_abbreviation)
        doc.update(details)
        doc.weight = weight
        doc.batch_abbreviation = batch_abbreviation
    doc.attribute_value = attribute_value

    if not frappe.db.exists(
        "Item Attribute Value",
        {"parent": SIEVE_ATTRIBUTE, "attribute_value": attribute_value},
    ):
        # Sieve sizes are listed under their own name.
        add_to_item_attribute(SIEVE_ATTRIBUTE, attribute_value, attribute_value)
    doc.item_attribute_abbreviation = attribute_value


def create_sieve(name, details, weight, batch_abbreviation):
    """A sieve size set up like the existing ones (e.g. +11.5-12: Round, diameter 2.80)."""
    attribute_value = frappe.get_doc(
        {
            "doctype": "Attribute Value",
            "attribute_value": name,
            "is_diamond_sieve_size": 1,
            "diamond_shape": ROUND_SHAPE,
            "diameter": details["diameter"],
            "sieve_size_range": details["sieve_size_range"],
            "weight_in_cts": weight,
            "custom_batch_abbreviation": batch_abbreviation,
            "custom_batch_or_serial_no": "Batch",
        }
    )
    # Approvers are not given create rights on Attribute Value; the role was checked already.
    attribute_value.insert(ignore_permissions=True)
    return attribute_value.name


def is_sieve_request(doc):
    return (
        doc.order_table == TABLE_LABELS[SIEVE_FIELD[0]]
        and doc.order_field == SIEVE_FIELD[1]
    )


def mark_as_size(size, attribute_value):
    """Tick this kind of size's flag on an existing value linked through a request.

    A value may already be another kind of size, e.g. 10.00*9.00 MM set up as a Gemstone Size
    and now linked to a diamond shape; it then becomes both, like the shared sizes already are.
    """
    if not is_flagged_size(size, attribute_value):
        frappe.db.set_value("Attribute Value", attribute_value, size["flags"][0], 1)


def create_size(size, name, batch_abbreviation):
    attribute_value = frappe.get_doc(
        {
            "doctype": "Attribute Value",
            "attribute_value": name,
            size["flags"][0]: 1,
            "custom_batch_abbreviation": batch_abbreviation,
            "custom_batch_or_serial_no": "Batch",
        }
    )
    # Approvers are not given create rights on Attribute Value; the role was checked already.
    attribute_value.insert(ignore_permissions=True)
    return attribute_value.name


def add_to_item_attribute(item_attribute, attribute_value, abbreviation):
    check_item_attribute_abbreviation(item_attribute, abbreviation)
    item_attribute_doc = frappe.get_doc("Item Attribute", item_attribute)
    item_attribute_doc.append(
        "item_attribute_values",
        {"attribute_value": attribute_value, "abbr": abbreviation},
    )
    item_attribute_doc.save(ignore_permissions=True)


def link_size_to_parent(size, parent, attribute_value, weight, metal=None):
    row = {size["column"]: attribute_value}
    for field, value in (metal or {}).items():
        # The finding's metal, so the Order's weight lookup finds this row.
        row[size["metal_columns"][field]] = value
    if size["table"] == "diamond_sieve_size" and parent == ROUND_SHAPE:
        # The Order reads Round sizes from size_in_mm; fill both like the existing rows.
        row[ROUND_COLUMN] = attribute_value
    if size["has_weight"] and weight:
        row["weight"] = weight

    parent_doc = frappe.get_doc("Attribute Value", parent)
    parent_doc.append(size["table"], row)
    # Older rows of many shapes hold "0.000000000" in size_in_mm, which is not an Attribute
    # Value, so a link check of the whole record fails. The new row was checked above; the old
    # rows are left as they are.
    parent_doc.flags.ignore_links = True
    parent_doc.save(ignore_permissions=True)


def set_fancy_diamond_weight(attribute_value, shape, weight):
    """Store the weight where the Order reads it for fancy shapes.

    Picking a non-Round size runs the get_fancy_diamond_wt server script, which reads the weight
    from the size's own diamond_sieve_size table (the row whose diamond_shape is the shape), not
    from the shape's table. A row that already has a weight is left as it is.
    """
    size_doc = frappe.get_doc("Attribute Value", attribute_value)
    row = next(
        (
            r
            for r in size_doc.get("diamond_sieve_size") or []
            if r.diamond_shape == shape
        ),
        None,
    )
    if row and frappe.utils.flt(row.weight):
        return
    if row:
        row.weight = weight
    else:
        size_doc.append(
            "diamond_sieve_size", {"diamond_shape": shape, "weight": weight}
        )
    size_doc.flags.ignore_links = True
    size_doc.save(ignore_permissions=True)


def round_size_without_sieve(size_name):
    """True when picking this Round size on the Order will not find a sieve size.

    The Order fills Sieve Size, Sieve Size Range and Weight Per Pcs for Round from the
    Attribute Value whose diameter equals the mm number ("1.10 MM" -> diameter 1.10).
    """
    number = (size_name or "").upper().replace(" MM", "").strip()
    try:
        diameter = float(number)
    except ValueError:
        return True
    return not frappe.db.exists("Attribute Value", {"diameter": diameter})


def get_request_size(doc):
    if not doc.is_size:
        return None
    table = next(
        (key for key, label in TABLE_LABELS.items() if label == doc.order_table), None
    )
    size = SIZE_FIELDS.get((table, doc.order_field))
    if not size:
        frappe.throw(_("Cannot tell which size table this request is for."))
    return size


def lock_pending_request(request):
    """Load the request, holding its row so two approvers cannot decide it at the same time."""
    try:
        status = frappe.db.get_value(
            "Attribute Value Request", request, "status", for_update=True
        )
    except frappe.QueryDeadlockError:
        # MariaDB "Record has changed since last read" (Frappe raises it as a deadlock): another
        # approver decided this request while we waited for the lock.
        frappe.db.rollback()
        frappe.throw(
            _(
                "This request was just decided by someone else. Reload the form to see the result."
            )
        )
    if not status:
        frappe.throw(
            _("Attribute Value Request {0} does not exist.").format(request),
            frappe.DoesNotExistError,
        )
    doc = frappe.get_doc("Attribute Value Request", request)
    check_can_decide(doc)
    return doc


def check_can_decide(doc):
    roles = frappe.get_roles()
    is_manager = "System Manager" in roles
    if not is_manager and APPROVER_ROLE not in roles:
        frappe.throw(
            _("Only an Attribute Value Approver can decide this request."),
            frappe.PermissionError,
        )
    if not is_manager and doc.requested_by == frappe.session.user:
        frappe.throw(_("You cannot decide your own request."), frappe.PermissionError)
    if doc.status != STATUS_PENDING:
        frappe.throw(_("This request is already {0}.").format(_(doc.status)))
