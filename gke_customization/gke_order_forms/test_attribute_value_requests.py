# Copyright (c) 2026, Gurukrupa Export and contributors
# For license information, please see license.txt

"""Rules of the Attribute Value Request that need no database records.

Run on a site with:
    bench --site <site> run-tests --module gke_customization.gke_order_forms.test_attribute_value_requests
"""

import unittest
import unittest.mock
from unittest.mock import patch

import frappe

from gke_customization.gke_order_forms import attribute_value_requests as avr


class TestCanonicalSize(unittest.TestCase):
    def test_written_like_existing_sizes(self):
        for typed in (
            "6.3*4.3",
            "6.3 x 4.3mm",
            "6.30*4.30 MM",
            "6.3X4.3",
            "6.3×4.3 mm",
        ):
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
        self.assertEqual(avr.suggest_batch_abbreviation("18.00 INCH"), "AH00")


class TestRequestSize(unittest.TestCase):
    def test_size_found_from_table_label_and_field(self):
        doc = frappe._dict(
            is_size=1, order_table="Gemstone Detail", order_field="gemstone_size"
        )
        self.assertIs(
            avr.get_request_size(doc),
            avr.SIZE_FIELDS[("gemstone_detail", "gemstone_size")],
        )

    def test_list_value_has_no_size(self):
        doc = frappe._dict(
            is_size=0, order_table="Metal Detail", order_field="metal_type"
        )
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
                self.check(
                    "approver@example.com",
                    [avr.APPROVER_ROLE],
                    self.request(status=status),
                )


class TestSieveSize(unittest.TestCase):
    """Sieve Size requests. Reads the site's existing sieve sizes; writes nothing."""

    def test_sieve_written_without_spaces(self):
        self.assertEqual(avr.canonical_sieve("+11-11.5"), "+11-11.5")
        self.assertEqual(avr.canonical_sieve(" + 11 - 11.5 "), "+11-11.5")
        self.assertEqual(avr.canonical_sieve("+000-00"), "+000-00")
        self.assertEqual(avr.canonical_sieve("+11"), "+11")

    def test_not_a_sieve(self):
        for typed in ("", None, "11-11.5", "3.60*1.70", "+11-", "+a-b", "+1-2-3"):
            self.assertIsNone(avr.canonical_sieve(typed), typed)

    def test_sieve_field_offered_on_diamond_detail_only(self):
        diamond = {f["fieldname"]: f for f in avr.get_request_fields("diamond_detail")}
        self.assertTrue(diamond["diamond_sieve_size"].get("is_sieve"))
        self.assertEqual(
            diamond["diamond_sieve_size"]["item_attribute"], "Diamond Sieve Size"
        )
        for table in ("metal_detail", "finding_detail", "gemstone_detail"):
            names = [f["fieldname"] for f in avr.get_request_fields(table)]
            self.assertNotIn("diamond_sieve_size", names, table)

    def test_new_sieve_needs_unused_diameter(self):
        sieve = frappe.db.get_value(
            "Attribute Value",
            {"is_diamond_sieve_size": 1, "diameter": (">", 0)},
            ["name", "diameter", "sieve_size_range"],
            as_dict=True,
        )
        if not sieve:
            self.skipTest("No sieve size with a diameter on this site.")
        with self.assertRaises(frappe.ValidationError):
            avr.check_new_sieve("+99-99.5", sieve.diameter, sieve.sieve_size_range)

    def test_new_sieve_needs_diameter_and_known_range(self):
        ranges = avr.get_sieve_size_ranges()
        if not ranges:
            self.skipTest("No sieve size ranges on this site.")
        with self.assertRaises(frappe.ValidationError):
            avr.check_new_sieve("+99-99.5", 0, ranges[0])
        with self.assertRaises(frappe.ValidationError):
            avr.check_new_sieve("+99-99.5", 98.765, "")
        with self.assertRaises(frappe.ValidationError):
            avr.check_new_sieve("+99-99.5", 98.765, "Not A Range")
        self.assertEqual(
            avr.check_new_sieve("+99-99.5", 98.765, ranges[0]),
            {"diameter": 98.765, "sieve_size_range": ranges[0]},
        )

    def test_sieve_request_is_told_apart_from_size_request(self):
        sieve = frappe._dict(
            order_table="Diamond Detail", order_field="diamond_sieve_size"
        )
        size = frappe._dict(order_table="Diamond Detail", order_field="size_in_mm")
        self.assertTrue(avr.is_sieve_request(sieve))
        self.assertFalse(avr.is_sieve_request(size))

    def test_sieve_batch_abbreviation_follows_existing_ones(self):
        cases = {
            "+11.5-12": "K05L00",
            "+16-16.5": "P00P05",
            "+1-1.5": "A00A05",
            "+15.5-16": "O05P00",
            "+000-00": "X30X20",
            "+000000-00000": "X60X50",
        }
        for name, expected in cases.items():
            self.assertEqual(avr.suggest_sieve_batch_abbreviation(name), expected, name)

    def test_no_sieve_batch_suggestion_outside_the_pattern(self):
        for name in ("+27-28", "+11.125-12"):
            self.assertEqual(avr.suggest_sieve_batch_abbreviation(name), "", name)

    def test_only_set_up_sieves_join_the_sieve_list(self):
        # A Sieve Size Range or a shape typed into Sieve Size is not a sieve size.
        for value in ("+8-11", "Pear"):
            if not frappe.db.exists("Attribute Value", value):
                continue
            with self.assertRaises(frappe.ValidationError, msg=value):
                avr.check_is_sieve(value)
        sieve = frappe.db.get_value(
            "Attribute Value",
            {"is_diamond_sieve_size": 1, "sieve_size_range": ("is", "set")},
            "name",
        )
        if sieve:
            avr.check_is_sieve(sieve)

    def test_range_typed_in_sieve_size_is_blocked(self):
        if not frappe.db.exists("Attribute Value", "+8-11"):
            self.skipTest("No +8-11 on this site.")
        user = frappe.session.user
        frappe.session.user = "Administrator"
        try:
            result = avr.preview_request(
                "diamond_detail", "diamond_sieve_size", "+8-11"
            )
        finally:
            frappe.session.user = user
        self.assertTrue(result.get("blocked"))


class TestFindingMetal(unittest.TestCase):
    """Finding weights are kept per metal in the Finding Sub-Category's size table."""

    FINDING = ("finding_detail", "finding_size")

    def setUp(self):
        # An existing size row with its metal, e.g. Round Box Hinge | 2.10 MM | Gold 18KT Yellow.
        self.row = frappe.db.sql(
            """select parent, custom_finding_size as size, custom_metal_type as metal_type,
                custom_metal_touch as metal_touch, custom_metal_colour as metal_colour
            from `tabAttribute Value Finding Type Weight`
            where parenttype = 'Attribute Value' and parentfield = 'finding_size_and_weights'
                and ifnull(custom_finding_size, '') != '' and ifnull(custom_metal_type, '') != ''
                and ifnull(custom_metal_touch, '') != '' and ifnull(custom_metal_colour, '') != ''
            limit 1""",
            as_dict=True,
        )
        if not self.row:
            self.skipTest("No finding size row with metal on this site.")
        self.row = self.row[0]
        self.metal = {
            "metal_type": self.row.metal_type,
            "metal_touch": self.row.metal_touch,
            "metal_colour": self.row.metal_colour,
        }

    def preview(self, **metal):
        return avr.preview_request(
            "finding_detail",
            "finding_size",
            self.row.size,
            parent_attribute_value=self.row.parent,
            **metal,
        )

    def test_only_finding_size_asks_for_metal(self):
        fields = {f["fieldname"]: f for f in avr.get_request_fields("finding_detail")}
        self.assertEqual(
            fields["finding_size"]["metal_fields"],
            ["metal_type", "metal_touch", "metal_colour"],
        )
        diamond = {f["fieldname"]: f for f in avr.get_request_fields("diamond_detail")}
        self.assertEqual(diamond["size_in_mm"]["metal_fields"], [])

    def test_row_without_metal_is_blocked(self):
        result = self.preview(metal_type=self.row.metal_type)
        self.assertTrue(result.get("blocked"))
        self.assertIn("Metal Touch", result["message"])
        self.assertIn("Metal Colour", result["message"])

    def test_same_size_and_metal_is_already_available(self):
        result = self.preview(**self.metal)
        self.assertTrue(result.get("blocked"))
        self.assertIn("already available", result["message"])

    def test_same_size_for_another_metal_can_be_requested(self):
        used = frappe.db.sql_list(
            """select custom_metal_touch from `tabAttribute Value Finding Type Weight`
            where parent = %s and custom_finding_size = %s and custom_metal_type = %s
                and custom_metal_colour = %s""",
            (
                self.row.parent,
                self.row.size,
                self.row.metal_type,
                self.row.metal_colour,
            ),
        )
        other = frappe.db.sql_list(
            """select distinct custom_metal_touch from `tabAttribute Value Finding Type Weight`
            where ifnull(custom_metal_touch, '') != ''"""
        )
        other = [touch for touch in other if touch not in used]
        if not other:
            self.skipTest("No other metal touch on this site.")
        result = self.preview(**{**self.metal, "metal_touch": other[0]})
        self.assertEqual(result.get("case"), "link_size", result)
        self.assertEqual(result["metal_touch"], other[0])
        self.assertIn(other[0], result["summary"])

    def test_finding_request_needs_weight(self):
        size = avr.SIZE_FIELDS[self.FINDING]
        with self.assertRaises(frappe.ValidationError) as e:
            avr.validate_size_request(
                size, self.row.size, None, self.row.parent, None, self.metal, 0
            )
        self.assertIn("weight", str(e.exception))
        frappe.clear_messages()

    def test_approval_writes_metal_and_weight_on_the_size_row(self):
        size = avr.SIZE_FIELDS[self.FINDING]
        parent = unittest.mock.MagicMock()
        with patch.object(avr.frappe, "get_doc", return_value=parent):
            avr.link_size_to_parent(
                size, "Round Box Hinge", "6.00 MM", 0.75, self.metal
            )
        parent.append.assert_called_once_with(
            "finding_size_and_weights",
            {
                "custom_finding_size": "6.00 MM",
                "custom_metal_type": self.row.metal_type,
                "custom_metal_touch": self.row.metal_touch,
                "custom_metal_colour": self.row.metal_colour,
                "weight": 0.75,
            },
        )
        parent.save.assert_called_once()

    def test_request_without_metal_keeps_old_behaviour(self):
        size = avr.SIZE_FIELDS[self.FINDING]
        old = frappe._dict(metal_type=None, metal_touch=None, metal_colour=None)
        self.assertEqual(avr.get_request_metal(old, size), {})
        new = frappe._dict(self.metal)
        self.assertEqual(avr.get_request_metal(new, size), self.metal)
