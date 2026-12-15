# Copyright (c) 2026, Gurukrupa Export and contributors
# For license information, please see license.txt

"""Rules of the Attribute Value Request that need no database records.

Run on a site with:
    bench --site <site> run-tests --module gke_customization.gke_order_forms.test_attribute_value_requests
"""

import unittest
from unittest.mock import patch

import frappe

from gke_customization.gke_order_forms import attribute_value_requests as avr


class TestCanonicalSize(unittest.TestCase):
    def test_written_like_existing_sizes(self):
        for typed in ("6.3*4.3", "6.3 x 4.3mm", "6.30*4.30 MM", "6.3X4.3", "6.3×4.3 mm"):
            self.assertEqual(avr.canonical_size(typed), "6.30*4.30 MM", typed)

    def test_one_and_three_numbers(self):
        self.assertEqual(avr.canonical_size("1.65"), "1.65 MM")
        self.assertEqual(avr.canonical_size("5*4.4*2.5 mm"), "5.00*4.40*2.50 MM")

    def test_inch(self):
        for typed in ("18 inch", "18INCHES", "18 in", '18"'):
            self.assertEqual(avr.canonical_size(typed), "18.00 INCH", typed)

    def test_not_a_size(self):
        for typed in ("", None, "abc", "Pear", "6.3*", "1*2*3*4", "6.3 CM"):
            self.assertIsNone(avr.canonical_size(typed), typed)


class TestBatchAbbreviation(unittest.TestCase):
    def test_digits_become_letters(self):
        # 1-9 become A-I, 0 stays, everything else is dropped.
        self.assertEqual(avr.suggest_batch_abbreviation("6.30*4.30 MM"), "FC0DC0")
        self.assertEqual(avr.suggest_batch_abbreviation("1.65 MM"), "AFE")

    def test_inch_sizes_end_in_in(self):
        # Same numbers in MM and INCH must not get the same suggestion.
        self.assertEqual(avr.suggest_batch_abbreviation("2.00 MM"), "B00")
        self.assertEqual(avr.suggest_batch_abbreviation("2.00 INCH"), "B00IN")
        self.assertEqual(avr.suggest_batch_abbreviation("18.00 INCH"), "AH00IN")
        self.assertEqual(avr.suggest_batch_abbreviation("1.50*2.00 INCH"), "AE0B00IN")


class TestRequestSize(unittest.TestCase):
    def test_size_found_from_table_label_and_field(self):
        doc = frappe._dict(is_size=1, order_table="Gemstone Detail", order_field="gemstone_size")
        self.assertIs(
            avr.get_request_size(doc), avr.SIZE_FIELDS[("gemstone_detail", "gemstone_size")]
        )

    def test_list_value_has_no_size(self):
        doc = frappe._dict(is_size=0, order_table="Metal Detail", order_field="metal_type")
        self.assertIsNone(avr.get_request_size(doc))


class TestWhoCanDecide(unittest.TestCase):
    def request(self, requested_by="maker@example.com", status="Pending"):
        return frappe._dict(requested_by=requested_by, status=status)

    def check(self, user, roles, doc):
        previous_user = frappe.session.user
        frappe.session.user = user
        try:
            with patch.object(avr.frappe, "get_roles", return_value=roles):
                avr.check_can_decide(doc)
        finally:
            frappe.session.user = previous_user

    def test_approver_decides_others_request(self):
        self.check("approver@example.com", [avr.APPROVER_ROLE], self.request())

    def test_user_without_role_cannot_decide(self):
        with self.assertRaises(frappe.PermissionError):
            self.check("someone@example.com", ["Sales User"], self.request())

    def test_approver_cannot_decide_own_request(self):
        with self.assertRaises(frappe.PermissionError):
            self.check(
                "maker@example.com",
                [avr.APPROVER_ROLE],
                self.request(requested_by="maker@example.com"),
            )

    def test_system_manager_can_decide_own_request(self):
        self.check(
            "maker@example.com",
            ["System Manager"],
            self.request(requested_by="maker@example.com"),
        )

    def test_decided_request_cannot_be_decided_again(self):
        for status in ("Approved", "Rejected"):
            with self.assertRaises(frappe.ValidationError):
                self.check("approver@example.com", [avr.APPROVER_ROLE], self.request(status=status))
