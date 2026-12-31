# Copyright (c) 2025, Gurukrupa Export and Contributors
# See license.txt

"""Item Request rules for Finding, Diamond and Gemstone requests, and the flows they must not
change (Metal, consumable).

Run on a site that has the Item Request workflow and the F, D and G templates with their
attribute values (a GK / KGGK site, not a fresh one); the class is skipped otherwise. Every
test runs in its own transaction, commits are switched off and everything is rolled back, so
nothing is left on the site:

    cd sites && ../env/bin/python -m unittest \
        gke_customization.gke_order_forms.doctype.item_request.test_item_request \
        gke_customization.gke_order_forms.test_pmo_item_requests

(with FRAPPE_SITE or the default site set to that site).
"""

import itertools
import os
import unittest
from unittest.mock import patch

import frappe
from erpnext.controllers.item_variant import get_variant
from frappe.model.workflow import apply_workflow

from gke_customization.gke_order_forms import pmo_item_requests
from gke_customization.gke_order_forms.doctype.item_request.item_request import (
    set_rejection_reason,
)
from gke_customization.patches import move_item_request_pmo_to_ref_fields as move_pmo_patch
from gke_customization.gke_order_forms.raw_material_item import (
    ATTRIBUTE_FIELDS,
    check_for_approval,
    find_open_request,
)

STATES = {"Send to Account", "Send For Approval", "On Hold", "Approved", "Rejected"}
APPROVER_ROLE = "Raw Material Approver"


def connect():
    """Connect when run with plain unittest (bench run-tests connects already)."""
    if getattr(frappe.local, "db", None):
        return
    site = os.environ.get("FRAPPE_SITE") or frappe.get_file_json(
        "common_site_config.json"
    ).get("default_site")
    frappe.init(site=site)
    frappe.connect()


def values(attribute):
    return frappe.get_all(
        "Item Attribute Value",
        {"parent": attribute, "parenttype": "Item Attribute"},
        pluck="attribute_value",
        order_by="idx asc",
    )


def free_combination(raw_material, template, choices):
    """Request fields for an item that does not exist yet and is not requested yet."""
    field_map = ATTRIBUTE_FIELDS[raw_material]
    attributes = list(choices)
    for combo in itertools.product(*(choices[a] for a in attributes)):
        args = dict(zip(attributes, combo, strict=True))
        fields = {field_map[a]: v for a, v in args.items()}
        fields["select_raw_material"] = raw_material
        if raw_material == "Diamond":
            fields["select_diamond_size"] = "Diamond Sieve Size"
        if not get_variant(template, args) and not find_open_request(
            frappe._dict(fields)
        ):
            return fields
    return None


class TestItemRequest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        connect()
        workflow = frappe.db.get_value(
            "Workflow", {"document_type": "Item Request", "is_active": 1}
        )
        if not workflow:
            raise unittest.SkipTest("No active Item Request workflow on this site.")
        states = {s.state for s in frappe.get_doc("Workflow", workflow).states}
        if not STATES <= states or not frappe.db.exists("Role", APPROVER_ROLE):
            raise unittest.SkipTest("Item Request workflow not set up (run the patch).")
        if not all(frappe.db.exists("Item", t) for t in ("F", "D", "G")):
            raise unittest.SkipTest("Templates F, D and G are not on this site.")

        cls.company = frappe.db.get_single_value("Global Defaults", "default_company")
        cls.diamond = free_combination(
            "Diamond",
            "D",
            {
                "Diamond Type": values("Diamond Type")[:2],
                "Stone Shape": values("Stone Shape")[:3],
                "Diamond Grade": values("Diamond Grade")[:3],
                "Diamond Sieve Size": values("Diamond Sieve Size")[5:60],
            },
        )
        cls.gemstone = free_combination(
            "Gemstone",
            "G",
            {
                "Gemstone Type": values("Gemstone Type")[:3],
                "Stone Shape": values("Stone Shape")[:2],
                "Gemstone Quality": values("Gemstone Quality")[:2],
                "Gemstone Size": values("Gemstone Size")[:40],
                "Cut or Cab": values("Cut or Cab")[:1],
            },
        )
        if not (cls.diamond and cls.gemstone):
            raise unittest.SkipTest(
                "No unused Diamond / Gemstone value combination found."
            )
        cls.finding = {
            "select_raw_material": "Finding",
            "metal_type": values("Metal Type")[0],
            "metal_touch": values("Metal Touch")[0],
            "metal_purity": values("Metal Purity")[0],
            "metal_colour": values("Metal Colour")[0],
            "finding_size": "TEST 9.87 MM",
        }

    def setUp(self):
        frappe.set_user("Administrator")
        frappe.flags.in_test = True
        frappe.db.rollback()
        commit = patch.object(frappe.db, "commit", lambda *args, **kwargs: None)
        commit.start()
        self.addCleanup(commit.stop)
        self.addCleanup(frappe.db.rollback)
        self.addCleanup(frappe.set_user, "Administrator")

    # helpers

    def make(self, fields):
        return frappe.get_doc(
            {"doctype": "Item Request", "company": self.company, **fields}
        ).insert()

    def act(self, doc, action):
        return apply_workflow(frappe.get_doc("Item Request", doc.name), action)

    def to_approver(self, fields):
        """A request in Send For Approval (Accounts' Approve done)."""
        doc = self.make(fields)
        self.assertEqual(doc.workflow_state, "Send to Account")
        return self.act(doc, "Approve")

    def make_from_web_form(self, web_form, fields):
        """Insert as Frappe's web form ``accept`` does: flag set, form name in the request."""
        frappe.flags.in_web_form = True
        frappe.local.form_dict = frappe._dict(web_form=web_form)
        self.addCleanup(setattr, frappe.flags, "in_web_form", False)
        self.addCleanup(setattr, frappe.local, "form_dict", frappe._dict())
        return self.make(fields)

    # where requests come from

    def test_raw_material_web_form_sets_ref(self):
        doc = self.make_from_web_form("raw-material-request", self.diamond)
        self.assertEqual(doc.ref_doctype_name, "Raw Material Request")
        self.assertFalse(doc.ref_doctype_record)

    def test_other_web_form_sets_no_ref(self):
        doc = self.make_from_web_form("asset-item-request", self.diamond)
        self.assertFalse(doc.ref_doctype_name)
        self.assertFalse(doc.ref_doctype_record)

    def test_desk_request_sets_no_ref(self):
        doc = self.make(self.diamond)
        self.assertFalse(doc.ref_doctype_name)
        self.assertFalse(doc.ref_doctype_record)

    def test_pmo_request_sets_ref(self):
        pmo = frappe._dict(name="PMO-TEST-REF-0001", company=self.company)
        request_values = {
            k: v for k, v in self.diamond.items() if k != "select_raw_material"
        }
        missing = {"raw_material": "Diamond", "bom_table_label": "Diamond Detail", "rows": [1, 3]}
        with patch.object(pmo_item_requests, "get_request_values", return_value=request_values):
            doc = pmo_item_requests.insert_item_request(pmo, missing)
        self.assertEqual(doc.ref_doctype_name, "Parent Manufacturing Order")
        self.assertEqual(doc.ref_doctype_record, "PMO-TEST-REF-0001")
        self.assertEqual(doc.bom_table, "Diamond Detail")
        self.assertEqual(doc.bom_rows, "1, 3")

    def test_patch_moves_pmo_into_ref_fields(self):
        if not frappe.db.has_column("Item Request", "pmo"):
            self.skipTest("This site never had the pmo column.")
        old = self.make(self.diamond)
        frappe.db.sql(
            "update `tabItem Request` set pmo = %s where name = %s",
            ("PMO-TEST-REF-0002", old.name),
        )
        move_pmo_patch.execute()
        move_pmo_patch.execute()  # a second run changes nothing
        self.assertEqual(
            frappe.db.get_value(
                "Item Request", old.name, ["ref_doctype_name", "ref_doctype_record"]
            ),
            ("Parent Manufacturing Order", "PMO-TEST-REF-0002"),
        )

    # where requests start

    def test_finding_diamond_gemstone_stop_in_send_to_account(self):
        for fields in (self.finding, self.diamond, self.gemstone):
            doc = self.make(fields)
            self.assertEqual(
                doc.workflow_state, "Send to Account", fields["select_raw_material"]
            )

    def test_metal_moves_on_as_before(self):
        doc = self.make({"select_raw_material": "Metal"})
        self.assertEqual(
            frappe.db.get_value("Item Request", doc.name, "workflow_state"),
            "Send For Approval",
        )

    def test_consumable_stays_with_accounts(self):
        doc = self.make({"is_consumable": 1, "item_name": "Test consumable"})
        self.assertEqual(doc.workflow_state, "Send to Account")
        self.assertTrue(doc.name.startswith("IRQ-") and "-AS-" not in doc.name)

    # duplicate check

    def test_same_item_twice_is_refused(self):
        first = self.make(self.diamond)
        with self.assertRaisesRegex(frappe.ValidationError, first.name):
            self.make(self.diamond)

    def test_duplicate_ignores_letter_case_and_spaces(self):
        self.make(self.finding)
        with self.assertRaises(frappe.ValidationError):
            self.make({**self.finding, "finding_size": " test 9.87 mm "})

    def test_different_new_values_are_different_items(self):
        new = {**self.finding, "is_new_finding_category": 1}
        self.make({**new, "new_finding_category": "Test Category A"})
        self.make({**new, "new_finding_category": "Test Category B"})  # must not raise
        self.make(self.finding)  # no new value: another item, must not raise
        with self.assertRaises(frappe.ValidationError):
            self.make({**new, "new_finding_category": "test category a"})

    def test_allowed_again_after_rejection(self):
        doc = self.to_approver(self.gemstone)
        frappe.db.set_value("Item Request", doc.name, "rejection_reason", "Wrong size")
        self.act(doc, "Reject")
        again = self.make(self.gemstone)  # must not raise
        self.assertEqual(again.workflow_state, "Send to Account")

    # approval

    def test_only_the_approver_acts_in_send_for_approval(self):
        doc = self.to_approver(self.diamond)
        self.assertEqual(doc.workflow_state, "Send For Approval")
        transitions = frappe.get_all(
            "Workflow Transition",
            {
                "parent": frappe.db.get_value(
                    "Workflow", {"document_type": "Item Request", "is_active": 1}
                ),
                "state": "Send For Approval",
            },
            ["allowed", "condition"],
        )
        allowed = {
            t.allowed
            for t in transitions
            if not t.condition or frappe.safe_eval(t.condition, None, {"doc": doc})
        }
        self.assertEqual(allowed, {APPROVER_ROLE})

    def test_approval_creates_the_item(self):
        doc = self.act(self.to_approver(self.diamond), "Approve")
        doc.reload()
        self.assertEqual(
            (doc.workflow_state, doc.status, doc.docstatus), ("Approved", "Approved", 1)
        )
        self.assertTrue(doc.raw_item_code)
        self.assertEqual(
            frappe.db.get_value("Item", doc.raw_item_code, "variant_of"), "D"
        )

    def test_approval_links_an_existing_item(self):
        item = frappe.get_all(
            "Item", {"variant_of": "G", "disabled": 0}, pluck="name", limit=50
        )
        for code in item:
            args = dict(
                frappe.get_all(
                    "Item Variant Attribute",
                    {"parent": code, "parenttype": "Item"},
                    ["attribute", "attribute_value"],
                    as_list=True,
                )
            )
            field_map = ATTRIBUTE_FIELDS["Gemstone"]
            if not set(args) <= set(field_map):
                continue
            fields = {
                "select_raw_material": "Gemstone",
                **{field_map[a]: v for a, v in args.items() if v},
            }
            if (
                find_open_request(frappe._dict(fields))
                or get_variant("G", {a: v for a, v in args.items() if v}) != code
            ):
                continue
            try:
                check_for_approval(frappe._dict(fields, name=code))
            except frappe.ValidationError:
                frappe.clear_last_message()
                continue
            before = frappe.db.count("Item", {"variant_of": "G"})
            doc = self.act(self.to_approver(fields), "Approve")
            self.assertEqual(
                frappe.db.get_value("Item Request", doc.name, "raw_item_code"), code
            )
            self.assertEqual(frappe.db.count("Item", {"variant_of": "G"}), before)
            return
        self.skipTest("No Gemstone item free to request.")

    def test_value_not_in_list_blocks_approval(self):
        doc = self.to_approver({**self.gemstone, "gemstone_size": "TEST 9.99 ZZ"})
        with self.assertRaisesRegex(frappe.ValidationError, "not in the list"):
            self.act(doc, "Approve")

    def test_new_value_blocks_approval(self):
        doc = self.to_approver(
            {
                **self.finding,
                "is_new_finding_category": 1,
                "new_finding_category": "Test Category",
            }
        )
        with self.assertRaisesRegex(frappe.ValidationError, "new or customer value"):
            self.act(doc, "Approve")

    def test_metal_approval_creates_no_item(self):
        doc = frappe.get_doc(
            "Item Request", self.make({"select_raw_material": "Metal"}).name
        )
        self.act(doc, "Approve")
        self.assertFalse(frappe.db.get_value("Item Request", doc.name, "raw_item_code"))

    # reject

    def test_reject_needs_a_reason(self):
        doc = self.to_approver(self.gemstone)
        with self.assertRaisesRegex(frappe.ValidationError, "rejection reason"):
            self.act(doc, "Reject")

    def test_reject_with_reason(self):
        doc = self.to_approver(self.gemstone)
        set_rejection_reason(doc.name, "  Wrong size  ")
        self.act(doc, "Reject")
        self.assertEqual(
            frappe.db.get_value(
                "Item Request", doc.name, ["workflow_state", "rejection_reason"]
            ),
            ("Rejected", "Wrong size"),
        )

    def test_only_the_approver_can_give_a_reason(self):
        doc = self.to_approver(self.gemstone)
        frappe.set_user("Guest")
        with self.assertRaises(frappe.PermissionError):
            set_rejection_reason(doc.name, "No")

    def test_consumable_reject_needs_no_reason(self):
        doc = self.make({"is_consumable": 1, "item_name": "Test consumable"})
        self.act(doc, "Reject")
        self.assertEqual(
            frappe.db.get_value("Item Request", doc.name, "workflow_state"), "Rejected"
        )
