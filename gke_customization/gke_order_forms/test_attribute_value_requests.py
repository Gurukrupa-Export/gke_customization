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

    NEW_SIZE = "97.53 MM"

    def test_finding_request_weight_is_optional(self):
        # Left empty, the approver enters it; a typed weight is kept.
        if frappe.db.exists("Attribute Value", self.NEW_SIZE):
            self.skipTest("The test size exists on this site.")
        size = avr.SIZE_FIELDS[self.FINDING]
        values = avr.validate_size_request(
            size, None, self.NEW_SIZE, self.row.parent, "ZZQB", self.metal, None
        )
        self.assertIsNone(values["weight"])
        self.assertEqual(values["metal_touch"], self.row.metal_touch)
        values = avr.validate_size_request(
            size, None, self.NEW_SIZE, self.row.parent, "ZZQB", self.metal, 1.25
        )
        self.assertEqual(values["weight"], 1.25)
        with self.assertRaises(frappe.ValidationError):
            avr.validate_size_request(
                size, None, self.NEW_SIZE, self.row.parent, "ZZQB", self.metal, -1
            )
        frappe.clear_messages()

    def test_finding_approval_needs_weight(self):
        size = avr.SIZE_FIELDS[self.FINDING]
        doc = frappe._dict(
            parent_attribute_value=self.row.parent,
            new_size=self.NEW_SIZE,
            weight=None,
            **self.metal,
        )
        with self.assertRaises(frappe.ValidationError) as e:
            avr.approve_size(doc, size, "ZZQB", None)
        self.assertIn("weight", str(e.exception))
        frappe.clear_messages()

    def test_only_finding_weight_is_required(self):
        self.assertTrue(avr.weight_required(avr.SIZE_FIELDS[self.FINDING]))
        self.assertFalse(
            avr.weight_required(avr.SIZE_FIELDS[("diamond_detail", "size_in_mm")])
        )
        self.assertFalse(
            avr.weight_required(avr.SIZE_FIELDS[("gemstone_detail", "gemstone_size")])
        )
        self.assertFalse(avr.weight_required(None))

    def test_diamond_size_without_weight_writes_no_weight(self):
        size = avr.SIZE_FIELDS[("diamond_detail", "size_in_mm")]
        parent = unittest.mock.MagicMock()
        with patch.object(avr.frappe, "get_doc", return_value=parent):
            avr.link_size_to_parent(size, "Oval", "6.00*4.00 MM", None)
        row = parent.append.call_args.args[1]
        self.assertNotIn("weight", row)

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


class TestNewListValue(unittest.TestCase):
    """New values for Stone Shape, Diamond Quality, Diamond Grade, Sub Setting Type, Cut or Cab
    and Gemstone Quality are created on approval; other list fields take existing values only."""

    NEW_NAME = "Zz Avr Unit Test Shape"

    def setUp(self):
        if frappe.db.exists("Attribute Value", self.NEW_NAME):
            self.skipTest("The test name exists on this site.")
        self.shape = frappe.db.get_value(
            "Item Attribute Value",
            {"parent": "Stone Shape", "abbr": ("!=", "")},
            ["attribute_value", "abbr"],
            as_dict=True,
        )
        if not self.shape:
            self.skipTest("No Stone Shape with an abbreviation on this site.")

    def tearDown(self):
        frappe.clear_messages()

    def test_new_values_offered_only_for_the_allowed_attributes(self):
        diamond = {f["fieldname"]: f for f in avr.get_request_fields("diamond_detail")}
        for fieldname in (
            "stone_shape",
            "quality",
            "diamond_grade",
            "sub_setting_type",
        ):
            self.assertEqual(diamond[fieldname]["allows_new"], 1, fieldname)
        self.assertEqual(diamond["diamond_type"]["allows_new"], 0)
        gemstone = {
            f["fieldname"]: f for f in avr.get_request_fields("gemstone_detail")
        }
        self.assertEqual(gemstone["cut_or_cab"]["allows_new"], 1)
        self.assertEqual(gemstone["gemstone_quality"]["allows_new"], 1)
        self.assertEqual(gemstone["gemstone_type"]["allows_new"], 1)
        finding = {f["fieldname"]: f for f in avr.get_request_fields("finding_detail")}
        self.assertEqual(finding["finding_type"]["allows_new"], 1)
        for fieldname in ("metal_type", "metal_colour", "finding_category"):
            self.assertFalse(finding[fieldname].get("allows_new"), fieldname)
        for f in avr.get_request_fields("metal_detail"):
            self.assertFalse(f.get("allows_new"), f["fieldname"])

    def test_unknown_value_is_previewed_as_new(self):
        result = avr.preview_request(
            "gemstone_detail", "stone_shape", "  Zz Avr  Unit Test Shape "
        )
        self.assertEqual(result.get("case"), "new_value", result)
        self.assertEqual(result["new_size"], self.NEW_NAME)
        self.assertEqual(result["needs_abbreviation"], 1)

    def test_unknown_value_blocked_where_only_it_can_add(self):
        result = avr.preview_request("diamond_detail", "diamond_type", self.NEW_NAME)
        self.assertTrue(result.get("blocked"))
        self.assertIn("contact IT", result["message"])

    def test_other_spelling_finds_the_existing_value(self):
        name = self.shape.attribute_value
        self.assertEqual(avr.find_attribute_value(f"  {name.upper()} "), name)
        self.assertEqual(avr.find_attribute_value(name.replace(" ", "")), name)

    def test_existing_value_cannot_be_requested_as_new(self):
        with self.assertRaises(frappe.ValidationError) as e:
            avr.validate_new_value_request(
                "Stone Shape", self.shape.attribute_value.lower(), "ZZQX"
            )
        self.assertIn("already exists", str(e.exception))

    def test_new_value_needs_a_free_abbreviation(self):
        with self.assertRaises(frappe.ValidationError):
            avr.validate_new_value_request("Stone Shape", self.NEW_NAME, "")
        with self.assertRaises(frappe.ValidationError) as e:
            avr.validate_new_value_request(
                "Stone Shape", self.NEW_NAME, self.shape.abbr
            )
        self.assertIn("already used", str(e.exception))

    def test_new_value_request_values(self):
        values = avr.validate_list_request(
            "Stone Shape", None, "ZZQX", self.NEW_NAME, batch_abbreviation="zzqb"
        )
        self.assertEqual(values["new_size"], self.NEW_NAME)
        self.assertEqual(values["batch_abbreviation"], "ZZQB")
        self.assertEqual(values["item_attribute_abbreviation"], "ZZQX")
        self.assertNotIn("attribute_value", values)

    def test_created_value_gets_its_flag(self):
        created = unittest.mock.MagicMock()
        created.name = self.NEW_NAME
        with patch.object(avr.frappe, "get_doc", return_value=created) as get_doc:
            avr.create_list_value("Stone Shape", self.NEW_NAME, "ZZQX")
            avr.create_list_value("Cut or Cab", self.NEW_NAME, "ZZQX")
        shape, cut = (c.args[0] for c in get_doc.call_args_list)
        self.assertEqual(shape["is_stone_shape"], 1)
        self.assertEqual(set(shape), {"doctype", "attribute_value", "is_stone_shape"})
        self.assertEqual(set(cut), {"doctype", "attribute_value"})

    def test_approver_is_told_a_new_shape_has_no_sizes(self):
        doc = frappe._dict(
            new_size=self.NEW_NAME,
            item_attribute="Stone Shape",
            item_attribute_abbreviation="ZZQX",
            order_table="Diamond Detail",
            order_field="stone_shape",
        )
        preview = avr.get_new_value_approval_preview(doc)
        self.assertEqual(preview["is_new_value"], 1)
        self.assertEqual(preview["needs_list_abbreviation"], 1)
        self.assertEqual(preview["needs_batch"], 1)
        self.assertIn("no sizes yet", preview["warning"])
        self.assertIn("Size In MM", preview["warning"])
        doc.update(item_attribute="Diamond Quality", order_field="quality")
        preview = avr.get_new_value_approval_preview(doc)
        self.assertIsNone(preview["warning"])
        self.assertEqual(preview["needs_batch"], 0)

    def test_approver_sees_the_first_size(self):
        doc = frappe._dict(
            new_size=self.NEW_NAME,
            item_attribute="Stone Shape",
            order_table="Diamond Detail",
            order_field="stone_shape",
            size="9.99*8.88 MM",
            size_batch_abbreviation="III0HHH",
        )
        preview = avr.get_new_value_approval_preview(doc)
        self.assertIsNone(preview["warning"])
        self.assertEqual(preview["has_size"], 1)
        self.assertEqual(preview["size_is_new"], 1)
        # A diamond size is approved without a weight.
        self.assertEqual(preview["needs_weight"], 0)
        self.assertIn("Then create", preview["summary"])


class TestNewParentAndFirstSize(unittest.TestCase):
    """New Gemstone Type and Finding Sub-Category, and a first size asked for with a new shape or
    sub-category (the client's test cases FIND, DIA, GEM, E2E-01..03)."""

    NEW_NAME = "Zz Avr Unit Test Sub"

    def setUp(self):
        if frappe.db.exists("Attribute Value", self.NEW_NAME):
            self.skipTest("The test name exists on this site.")
        self.sub = frappe.db.get_value(
            "Attribute Value",
            {"is_finding_type": 1, "parent_attribute_value": ("is", "set")},
            ["name", "parent_attribute_value"],
            as_dict=True,
        )
        if not self.sub:
            self.skipTest("No Finding Sub-Category with a category on this site.")
        self.other_category = frappe.db.get_value(
            "Attribute Value",
            {"is_finding_category": 1, "name": ("!=", self.sub.parent_attribute_value)},
        )

    def tearDown(self):
        frappe.clear_messages()

    def preview(self, typed, category):
        return avr.preview_request(
            "finding_detail", "finding_type", typed, parent_attribute_value=category
        )

    def test_first_size_fields(self):
        self.assertEqual(
            avr.get_first_size("diamond_detail", "stone_shape")[0], "size_in_mm"
        )
        self.assertEqual(
            avr.get_first_size("gemstone_detail", "stone_shape")[0], "gemstone_size"
        )
        self.assertEqual(
            avr.get_first_size("finding_detail", "finding_type")[0], "finding_size"
        )
        self.assertEqual(
            avr.get_first_size("gemstone_detail", "gemstone_type"), (None, None)
        )
        finding = {f["fieldname"]: f for f in avr.get_request_fields("finding_detail")}
        self.assertEqual(finding["finding_type"]["parent_field"], "finding_category")
        self.assertEqual(
            finding["finding_type"]["first_size"]["metal_fields"],
            ["metal_type", "metal_touch", "metal_colour"],
        )

    def test_sub_category_needs_the_row_category(self):
        result = self.preview(self.NEW_NAME, None)
        self.assertTrue(result.get("blocked"))
        self.assertIn("Finding Category", result["message"])

    def test_new_sub_category_is_created_under_the_row_category(self):
        result = self.preview(self.NEW_NAME, self.sub.parent_attribute_value)
        self.assertEqual(result.get("case"), "new_value", result)
        self.assertEqual(
            result["parent_attribute_value"], self.sub.parent_attribute_value
        )
        self.assertEqual(result["needs_batch"], 1)

    def test_existing_sub_category(self):
        result = self.preview(self.sub.name, self.sub.parent_attribute_value)
        self.assertIn("already available", result["message"])
        if self.other_category:
            result = self.preview(self.sub.name, self.other_category)
            self.assertIn("already exists under", result["message"])

    def test_existing_gemstone_type(self):
        gem_type = frappe.db.get_value("Attribute Value", {"is_gemstone_type": 1})
        result = avr.preview_request("gemstone_detail", "gemstone_type", gem_type)
        self.assertIn("already available", result["message"])
        not_type = frappe.db.get_value(
            "Attribute Value", {"is_gemstone_type": 0, "is_stone_shape": 1}
        )
        result = avr.preview_request("gemstone_detail", "gemstone_type", not_type)
        self.assertIn("not set up as a", result["message"])

    def test_new_value_needs_batch_abbreviation(self):
        with self.assertRaises(frappe.ValidationError) as e:
            avr.validate_new_value_request("Gemstone Type", self.NEW_NAME, "ZZQX")
        self.assertIn("Batch Abbreviation", str(e.exception))

    def test_first_size_checks(self):
        size = avr.SIZE_FIELDS[("diamond_detail", "size_in_mm")]
        with self.assertRaises(frappe.ValidationError):
            avr.validate_first_size(size, "big", "X", None, None)
        with self.assertRaises(frappe.ValidationError) as e:
            avr.validate_first_size(size, "9.99*8.88 mm", "", None, None)
        self.assertIn("Size Batch Abbreviation", str(e.exception))
        values = avr.validate_first_size(size, "9.99*8.88 mm", "iii0hhh", None, None)
        self.assertEqual(values["size"], "9.99*8.88 MM")
        self.assertEqual(values["size_batch_abbreviation"], "III0HHH")

        existing = frappe.db.get_value("Attribute Value", {"is_finding_size": 1})
        finding = avr.SIZE_FIELDS[("finding_detail", "finding_size")]
        with self.assertRaises(frappe.ValidationError) as e:
            avr.validate_first_size(finding, existing, None, {}, None)
        self.assertIn("Metal", str(e.exception))
        metal = {"metal_type": "Gold", "metal_touch": "22KT", "metal_colour": "Yellow"}
        # The weight is optional when raising; the approver enters it if left empty.
        values = avr.validate_first_size(finding, existing, None, metal, 0)
        self.assertIsNone(values["weight"])
        values = avr.validate_first_size(finding, existing, None, metal, 0.5)
        self.assertIsNone(values["size_batch_abbreviation"])
        self.assertEqual(values["metal_touch"], "22KT")
        self.assertEqual(values["weight"], 0.5)

    def test_created_sub_category_gets_parent_and_batch(self):
        created = unittest.mock.MagicMock()
        created.name = self.NEW_NAME
        with patch.object(avr.frappe, "get_doc", return_value=created) as get_doc:
            avr.create_list_value(
                "Finding Sub-Category", self.NEW_NAME, "ZZQX", "ZZQB", "Chains"
            )
            avr.create_list_value(
                "Stone Shape", self.NEW_NAME, "ZZQX", "ZZQB", "Chains"
            )
        sub, shape = (c.args[0] for c in get_doc.call_args_list)
        self.assertEqual(sub["is_finding_type"], 1)
        self.assertEqual(sub["parent_attribute_value"], "Chains")
        self.assertEqual(sub["custom_batch_abbreviation"], "ZZQB")
        self.assertNotIn("parent_attribute_value", shape)

    def test_create_request_receives_the_first_size(self):
        # Through the whitelisted method itself, so the size argument reaches the checks.
        with self.assertRaises(frappe.ValidationError) as e:
            frappe.call(
                avr.create_request,
                order_table="gemstone_detail",
                fieldname="gemstone_type",
                new_size=self.NEW_NAME,
                item_attribute_abbreviation="ZZQX",
                batch_abbreviation="ZZQB",
                size="1.00 MM",
            )
        self.assertIn("cannot be requested", str(e.exception))

    def test_fields_that_take_only_new_values(self):
        gem = {f["fieldname"]: f for f in avr.get_request_fields("gemstone_detail")}
        self.assertEqual(gem["gemstone_type"]["only_new"], 1)
        self.assertEqual(gem["stone_shape"]["only_new"], 0)
        finding = {f["fieldname"]: f for f in avr.get_request_fields("finding_detail")}
        self.assertEqual(finding["finding_type"]["only_new"], 1)

    def approve_as(self, item_attribute, new_value, parent=None):
        doc = frappe._dict(
            item_attribute=item_attribute,
            new_size=self.NEW_NAME,
            parent_attribute_value=parent,
            item_attribute_abbreviation="ZZQX",
            batch_abbreviation="ZZQB",
        )
        avr.approve_list_value(doc, "ZZQX", new_value=new_value)

    def test_approval_refuses_a_value_the_dropdown_would_not_show(self):
        # The approver corrects the name to an existing value that is not set up for the field.
        not_type = frappe.db.get_value(
            "Attribute Value", {"is_gemstone_type": 0, "is_stone_shape": 1}
        )
        with self.assertRaises(frappe.ValidationError) as e:
            self.approve_as("Gemstone Type", not_type.lower())
        self.assertIn("not set up as a", str(e.exception))
        self.assertFalse(
            frappe.db.exists(
                "Item Attribute Value",
                {"parent": "Gemstone Type", "attribute_value": not_type},
            )
        )
        if self.other_category:
            with self.assertRaises(frappe.ValidationError) as e:
                self.approve_as(
                    "Finding Sub-Category", self.sub.name, self.other_category
                )
            self.assertIn("under", str(e.exception))

    def test_approval_accepts_a_value_the_dropdown_shows(self):
        self.assertIsNone(
            avr.check_flag_dropdown_value_for_approval(
                "Finding Sub-Category", self.sub.name, self.sub.parent_attribute_value
            )
        )

    def test_typed_name_is_escaped_in_the_summary(self):
        summary = avr.new_value_summary("Stone Shape", "<img src=x>")
        self.assertNotIn("<img", summary)
        self.assertIn("&lt;img", summary)


class TestApprovalWeightField(unittest.TestCase):
    """The approver's dialog asks for a weight for finding sizes only."""

    def preview(self, **values):
        doc = frappe._dict(
            {"status": "Pending", "is_size": 1, "attribute_value": None, "weight": None}
        )
        doc.update(values)
        with (
            patch.object(avr.frappe, "get_doc", return_value=doc),
            patch.object(avr, "check_can_decide"),
        ):
            return avr.get_approval_preview("AVR-TEST")

    def test_diamond_size_has_no_weight_field(self):
        result = self.preview(
            order_table="Diamond Detail",
            order_field="size_in_mm",
            item_attribute="Diamond Sieve Size",
            parent_attribute_value="Oval",
            new_size="9.91*8.81 MM",
        )
        self.assertEqual(result["needs_weight"], 0)
        self.assertEqual(result["weight_required"], 0)

    def test_new_sieve_size_has_no_weight_field(self):
        result = self.preview(
            is_size=0,
            order_table="Diamond Detail",
            order_field=avr.SIEVE_FIELD[1],
            item_attribute=avr.SIEVE_ATTRIBUTE,
            new_size="+99-99.5",
        )
        self.assertEqual(result["needs_weight"], 0)

    def test_finding_size_keeps_a_required_weight(self):
        result = self.preview(
            order_table="Finding Detail",
            order_field="finding_size",
            item_attribute="Finding Size",
            parent_attribute_value="Round Box Hinge",
            new_size="9.91 MM",
            metal_type="Gold",
            metal_touch="22KT",
            metal_colour="Yellow",
        )
        self.assertEqual(result["needs_weight"], 1)
        self.assertEqual(result["weight_required"], 1)
        self.assertIn("Weight not given", result["warning"])

    def test_diamond_approval_ignores_a_weight(self):
        size = avr.SIZE_FIELDS[("diamond_detail", "size_in_mm")]
        doc = frappe._dict(parent_attribute_value="Oval", attribute_value="X", weight=5)
        with (
            patch.object(avr, "check_size_not_linked"),
            patch.object(avr, "add_to_item_attribute"),
            patch.object(avr, "mark_as_size"),
            patch.object(avr, "link_size_to_parent") as link,
            patch.object(avr, "set_fancy_diamond_weight") as fancy,
            patch.object(avr.frappe.db, "exists", return_value=True),
        ):
            avr.approve_size(doc, size, None, 2.5)
        self.assertIsNone(link.call_args.args[3])
        fancy.assert_not_called()
