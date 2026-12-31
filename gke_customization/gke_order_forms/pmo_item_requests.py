# Copyright (c) 2026, Gurukrupa Export and contributors
# For license information, please see license.txt

"""Item codes missing for a Parent Manufacturing Order's raw materials.

Submitting a PMO looks up an item code for every Finding and Diamond row of its Tracking BOM
(jewellery_erpnext parent_manufacturing_order: ``get_bom_raw_materials`` for the Material
Requests, ``create_manufacturing_work_order`` for findings) and stops at the first row with no
item code. ``get_missing_items`` looks the rows up the same way but collects every miss, so the
user sees all of them at once and can raise an Item Request for each.

The lookup must find exactly the item code submit looks for, so it copies submit's rules:

- Which rows: Finding rows always; Diamond rows only when submit raises Material Requests
  (Order form type, not Finding Manufacturing). Nothing for a PMO without a Sales Order.
- Metal purity: ``submit_bom`` sets Finding purity from the manufacturer's Metal Criteria while
  the Tracking BOM is still a draft (Order form type only).
- Diamond grade: the grade ``before_submit`` resolves for the PMO replaces the row's grade.
- Attributes: the template's attributes that have a value on the row, matched with ERPNext's
  ``get_variant`` (the same import submit uses).

Metal rows are not covered: the request flow is for Finding and Diamond items.
"""

import json

import frappe
from erpnext.controllers.item_variant import get_variant
from frappe import _
from frappe.utils import escape_html, flt, get_absolute_url, strip_html
from jewellery_erpnext.jewellery_erpnext.doctype.parent_manufacturing_order.doc_events.filters_query import (
    resolve_diamond_grade,
)
from jewellery_erpnext.jewellery_erpnext.doctype.parent_manufacturing_order.parent_manufacturing_order import (
    _BOM_TABLE_FIELDS,
    _get_item_variant_info,
    _get_variant_attribute_value,
)

from gke_customization.gke_order_forms.doctype.item_request.item_request import (
    PMO_REF_NAME,
)
from gke_customization.gke_order_forms.raw_material_item import (
    ATTRIBUTE_FIELDS,
    find_open_request,
)

FINDING_TABLE = "BOM Finding Detail"
DIAMOND_TABLE = "BOM Diamond Detail"

# BOM table -> raw material type on the Item Request and the label shown to the user.
TABLE_INFO = {
    FINDING_TABLE: {"raw_material": "Finding", "label": "Finding Detail"},
    DIAMOND_TABLE: {"raw_material": "Diamond", "label": "Diamond Detail"},
}

DIAMOND_GRADE = "Diamond Grade"

# Weight-per-piece columns read with the BOM rows (not in _BOM_TABLE_FIELDS).
EXTRA_ROW_FIELDS = {
    FINDING_TABLE: ["quantity", "qty"],
    DIAMOND_TABLE: ["weight_per_pcs"],
}

# Template attribute -> Item Request field for the types a PMO raises.
REQUEST_FIELDS = {
    raw_material: ATTRIBUTE_FIELDS[raw_material]
    for raw_material in ("Finding", "Diamond")
}
WEIGHT_FIELD = {"Finding": "finding_weight", "Diamond": "diamond_weight"}


def get_missing_items(pmo):
    """Every Finding / Diamond item code the PMO's submit would not find.

    ``pmo`` is the Parent Manufacturing Order document. Returns a list of dicts, one per
    missing item (rows of the same table needing the same item are merged):

    - bom_table / bom_table_label / raw_material: where the item is used and its type
    - template: the template item (F or D)
    - attributes: [{"attribute", "value"}] used for the lookup, in the template's order
    - missing_attributes: template attributes with no value on the row
    - rows: BOM row numbers needing this item
    - can_request: False when the row has no attribute at all (submit stops with
      "Variant attributes are missing" there; there is nothing to request)
    - weight: weight per piece on the first of those rows, or None
    """
    if pmo.get("is_without_so") or not pmo.get("custom_tracking_bom"):
        # Submit makes no Material Request or BOM-based work order for these.
        return []

    order_flow = not pmo.get("order_form_type") or pmo.order_form_type == "Order"
    raises_material_requests = order_flow and pmo.get("type") != "Finding Manufacturing"

    tables = [FINDING_TABLE]
    if raises_material_requests:
        tables.append(DIAMOND_TABLE)

    purity_map = get_purity_map(pmo) if order_flow else {}
    grade = get_submit_diamond_grade(pmo)

    item_info = {}
    lookups = {}
    missing = {}
    for bom_table in tables:
        for row in get_bom_rows(pmo.custom_tracking_bom, bom_table):
            if bom_table == FINDING_TABLE:
                if purity_map:
                    purity = (purity_map.get(row.metal_type) or {}).get(row.metal_touch)
                    if purity:
                        row.metal_purity = purity
                if not raises_material_requests and row.get("item_variant"):
                    # Only the work order step reads findings here, and it takes a stored
                    # item_variant as it is.
                    continue

            miss = lookup_row(row, grade, item_info, lookups)
            if not miss:
                continue

            key = (bom_table, miss["template"], frozenset(miss["args"].items()))
            entry = missing.get(key)
            if entry:
                entry["rows"].append(row.idx)
                continue

            info = TABLE_INFO[bom_table]
            missing[key] = {
                "bom_table": bom_table,
                "bom_table_label": info["label"],
                "raw_material": info["raw_material"],
                "template": miss["template"],
                "attributes": [
                    {"attribute": attribute, "value": miss["args"][attribute]}
                    for attribute in miss["order"]
                    if attribute in miss["args"]
                ],
                "missing_attributes": [
                    attribute
                    for attribute in miss["order"]
                    if attribute in miss["missing"]
                ],
                "rows": [row.idx],
                "can_request": bool(miss["args"]),
                "weight": get_row_weight(bom_table, row),
            }

    return list(missing.values())


def get_bom_rows(tracking_bom, bom_table):
    columns = dict.fromkeys(_BOM_TABLE_FIELDS[bom_table] + EXTRA_ROW_FIELDS[bom_table])
    fields = ["name", "idx"] + [
        field for field in columns if frappe.db.has_column(bom_table, field)
    ]
    return frappe.get_all(
        bom_table, {"parent": tracking_bom}, fields, order_by="idx asc"
    )


def get_row_weight(bom_table, row):
    """Weight per piece: Finding Wt (gms) / Qty, Diamond Weight per piece (cts)."""
    if bom_table == FINDING_TABLE:
        qty = flt(row.get("qty"))
        weight = flt(row.get("quantity")) / qty if qty else 0
    else:
        weight = flt(row.get("weight_per_pcs"))
    return round(weight, 4) or None


def get_purity_map(pmo):
    """Metal type -> touch -> purity, as ``submit_bom`` applies it to Finding rows.

    Empty once the Tracking BOM is submitted: submit_bom has already stamped the purities
    and does not run again.
    """
    if frappe.db.get_value("Tracking Bom", pmo.custom_tracking_bom, "docstatus") == 1:
        return {}

    purity_map = {}
    for metal in frappe.db.get_all(
        "Metal Criteria",
        {"parent": pmo.manufacturer},
        ["metal_type", "metal_touch", "metal_purity"],
    ):
        # setdefault: the first purity read for a touch wins, as in submit_bom.
        purity_map.setdefault(metal.metal_type, {}).setdefault(
            metal.metal_touch, metal.metal_purity
        )
    return purity_map


def get_submit_diamond_grade(pmo):
    """The grade the PMO carries at submit: before_submit resolves it from the customer
    unless a custom grade is used, keeping the stored one when nothing resolves."""
    if pmo.get("use_custom_diamond_grade"):
        return pmo.get("diamond_grade")
    grade = resolve_diamond_grade(
        pmo.get("ref_customer") or pmo.get("customer"),
        pmo.get("diamond_quality"),
        pmo.get("is_customer_diamond"),
    )
    return grade or pmo.get("diamond_grade")


def lookup_row(row, pmo_diamond_grade, item_info, lookups):
    """None when submit finds an item code for the row, else what it looked for.

    Follows jewellery_erpnext ``_resolve_existing_variant_item_code`` step by step, returning
    the attributes instead of throwing. ``lookups`` memoises get_variant per template and
    attribute values.
    """
    item_code = row.get("item_variant") or row.get("item_code")
    item = _get_item_variant_info(item_code, item_info)
    item_template = row.get("item") or (item.variant_of if item else None)

    if item_code:
        item_has_variants = item.has_variants if item else None
        if not item_has_variants and not item_template:
            # Submit uses the stored code as it is (a code that does not exist fails later
            # with a different message, outside this check).
            return None

    if not item_template:
        return None

    template = _get_item_variant_info(item_template, item_info)
    if not (template.has_variants if template else None):
        return None

    order = get_template_attributes(item_template)
    args = {}
    missing = set()
    for attribute in order:
        value = _get_variant_attribute_value(row, attribute)
        if value:
            args[attribute] = value
        else:
            missing.add(attribute)

    if DIAMOND_GRADE in order:
        diamond_grade = pmo_diamond_grade or row.get("diamond_grade")
        if diamond_grade:
            args[DIAMOND_GRADE] = diamond_grade
            missing.discard(DIAMOND_GRADE)

    result = {
        "template": item_template,
        "args": args,
        "missing": missing,
        "order": order,
    }
    if not args:
        return result

    key = (item_template, frozenset(args.items()))
    if key not in lookups:
        lookups[key] = get_variant(item_template, args)
    if lookups[key]:
        return None
    return result


def get_template_attributes(template):
    """The template's attributes in their order on the template."""
    cache = frappe.flags.setdefault("pmo_item_request_attributes", {})
    if template not in cache:
        cache[template] = frappe.get_all(
            "Item Variant Attribute",
            {"parent": template, "parenttype": "Item"},
            pluck="attribute",
            order_by="idx asc",
        )
    return cache[template]


# The PMO name in the message links to the PMO with this query parameter: "request" when
# at least one item can be requested, else "none". The Create Item Request button
# (public/js/pmo_item_request.js) finds the PMOs by it, in the PMO form and in the bulk
# Workflow Status message. A link is used because msgprint strips every other attribute
# (frappe.utils.html_utils.clean_html keeps only href on <a>).
MESSAGE_MARKER_PARAM = "missing_items"


class MissingItemCodesError(frappe.ValidationError):
    pass


def validate_pmo_items(doc, method=None):
    """PMO before_submit: stop with every missing item code listed, before submit creates
    anything. Does nothing when nothing is missing."""
    items = get_missing_items(doc)
    if items:
        add_existing_requests(items)
        frappe.throw(
            build_missing_items_message(doc.name, items),
            MissingItemCodesError,
            title=_("Item Codes Not Found"),
        )


def build_missing_items_message(pmo_name, items):
    lines = []
    for item in items:
        rows = item["rows"]
        row_text = (
            _("row {0}").format(rows[0])
            if len(rows) == 1
            else _("rows {0}").format(", ".join(str(row) for row in rows))
        )
        if item["can_request"]:
            detail = ", ".join(
                escape_html(attribute["value"]) for attribute in item["attributes"]
            )
        else:
            detail = _(
                "cannot be requested: the row has no attributes. Fill the row in the BOM."
            )
        request = item.get("request")
        if request:
            detail += " &mdash; " + _("Item Request {0}: {1}").format(
                escape_html(request["name"]), _(request["workflow_state"])
            )
        lines.append(
            "<li><b>{0}</b> ({1}): {2}</li>".format(
                _(item["raw_material"]), row_text, detail
            )
        )

    can_request = any(item["can_request"] for item in items)
    pmo_link = '<a href="{0}?{1}={2}">{3}</a>'.format(
        get_absolute_url("Parent Manufacturing Order", pmo_name),
        MESSAGE_MARKER_PARAM,
        "request" if can_request else "none",
        escape_html(pmo_name),
    )
    count = len(items)
    heading = (
        _("{0}: 1 item code not found.").format(pmo_link)
        if count == 1
        else _("{0}: {1} item codes not found.").format(pmo_link, count)
    )
    return ("<div><p><b>{heading}</b> {blocked}</p><ul>{lines}</ul></div>").format(
        heading=heading,
        blocked=_("Submit is blocked until they are created."),
        lines="".join(lines),
    )


@frappe.whitelist()
def get_pmo_missing_items(pmo):
    """Read-only: the missing items of one PMO, for the PMO form."""
    doc = frappe.get_doc("Parent Manufacturing Order", pmo)
    doc.check_permission("read")
    return get_missing_items(doc)


def get_request_values(item):
    """Item Request fields for a missing item, or raise when one of its attributes has no
    field to go in (the item could not be created from the request)."""
    field_map = REQUEST_FIELDS[item["raw_material"]]
    values = {}
    for attribute in item["attributes"]:
        field = field_map.get(attribute["attribute"])
        if not field:
            frappe.throw(
                _("The Item Request has no field for the attribute {0}.").format(
                    attribute["attribute"]
                )
            )
        values[field] = attribute["value"]

    if item["raw_material"] == "Diamond":
        values["select_diamond_size"] = (
            "Diamond Sieve Size Range"
            if values.get("diamond_sieve_size_range")
            and not values.get("diamond_sieve_size")
            else "Diamond Sieve Size"
        )
    return values


def find_request(item):
    """The open (not Rejected) Item Request for this item, from any PMO or the web form."""
    return find_open_request(
        frappe._dict(
            select_raw_material=item["raw_material"], **get_request_values(item)
        )
    )


def add_existing_requests(items):
    """Set item["request"] to the open request for each item, for the message."""
    for item in items:
        if not item["can_request"]:
            continue
        try:
            item["request"] = find_request(item)
        except frappe.ValidationError:
            # An attribute with no request field: nothing could have been requested.
            frappe.clear_last_message()


def describe(item):
    return {
        "raw_material": item["raw_material"],
        "bom_table": item["bom_table_label"],
        "rows": item["rows"],
        "values": ", ".join(attribute["value"] for attribute in item["attributes"]),
    }


@frappe.whitelist(methods=["POST"])
def create_item_requests(pmos):
    """Raise one Item Request per missing item of each PMO (a name or a list of names).

    Missing items are worked out again here, never taken from the browser. An item that
    already has a request (from any PMO or the web form) in any state but Rejected is
    skipped. Each
    request is saved on its own, so one failure does not stop the others. Returns, per PMO,
    the requests created and the items skipped or failed.
    """
    if isinstance(pmos, str):
        pmos = json.loads(pmos) if pmos.strip().startswith("[") else [pmos]
    frappe.has_permission("Item Request", "create", throw=True)

    result = {}
    for pmo_name in dict.fromkeys(pmos):
        doc = frappe.get_doc("Parent Manufacturing Order", pmo_name)
        doc.check_permission("read")
        result[pmo_name] = outcome = {"created": [], "skipped": [], "failed": []}

        if doc.docstatus != 0:
            outcome["failed"].append({"reason": _("The PMO is not a draft.")})
            continue

        for item in get_missing_items(doc):
            entry = describe(item)
            if not item["can_request"]:
                outcome["failed"].append(
                    {
                        **entry,
                        "reason": _(
                            "The row has no attributes. Fill the row in the BOM."
                        ),
                    }
                )
                continue
            try:
                frappe.db.savepoint("pmo_item_request")
                existing = find_request(item)
                if existing:
                    outcome["skipped"].append(
                        {
                            **entry,
                            "request": existing.name,
                            "workflow_state": existing.workflow_state,
                        }
                    )
                    continue
                request = insert_item_request(doc, item)
                outcome["created"].append(
                    {
                        **entry,
                        "request": request.name,
                        "workflow_state": request.workflow_state,
                    }
                )
            except Exception as e:
                frappe.db.rollback(save_point="pmo_item_request")
                frappe.clear_last_message()
                outcome["failed"].append(
                    {**entry, "reason": strip_html(str(e)) or repr(e)}
                )
    return result


def insert_item_request(pmo, item):
    values = get_request_values(item)
    if item.get("weight"):
        values[WEIGHT_FIELD[item["raw_material"]]] = str(item["weight"])
    request = frappe.get_doc(
        {
            "doctype": "Item Request",
            "select_raw_material": item["raw_material"],
            "user_id": frappe.session.user,
            "company": pmo.company,
            "ref_doctype_name": PMO_REF_NAME,
            "ref_doctype_record": pmo.name,
            "bom_table": item["bom_table_label"],
            "bom_rows": ", ".join(str(row) for row in item["rows"]),
            **values,
        }
    )
    request.insert()  # stops in Send to Account
    return request
