# Copyright (c) 2026, Gurukrupa Export and Contributors
# See license.txt

"""PMO submit check: every missing Finding / Diamond item code listed, with the marker the
Create Item Request button looks for. Runs with test_item_request (see its docstring);
needs no data, and nothing is saved."""

import unittest
from unittest.mock import patch

import frappe

from gke_customization.gke_order_forms import pmo_item_requests as m
from gke_customization.gke_order_forms.doctype.item_request.test_item_request import (
    connect,
)


def item(raw_material, rows, values, can_request=True):
    return {
        "raw_material": raw_material,
        "bom_table": "BOM Finding Detail"
        if raw_material == "Finding"
        else "BOM Diamond Detail",
        "bom_table_label": raw_material + " Detail",
        "rows": rows,
        "attributes": [
            {"attribute": f"A{i}", "value": v} for i, v in enumerate(values)
        ],
        "can_request": can_request,
    }


class TestPMOItemRequests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        connect()

    def test_message_lists_every_item_and_marks_the_pmo(self):
        message = m.build_missing_items_message(
            "PMO-TEST-0001",
            [
                item("Finding", [3], ["Gold", "22KT", "Chains"]),
                {
                    **item("Diamond", [1, 4], ["Natural", "Round"]),
                    "request": {"name": "IRQ-D-1", "workflow_state": "Send to Account"},
                },
            ],
        )
        self.assertIn("2 item codes not found", message)
        self.assertIn("Gold, 22KT, Chains", message)
        self.assertIn("rows 1, 4", message)
        self.assertIn("IRQ-D-1", message)
        self.assertIn(
            "parent-manufacturing-order/PMO-TEST-0001?missing_items=request", message
        )

    def test_marker_says_none_when_nothing_can_be_requested(self):
        message = m.build_missing_items_message(
            "PMO-TEST-0002", [item("Finding", [2], [], can_request=False)]
        )
        self.assertIn("?missing_items=none", message)
        self.assertIn("1 item code not found", message)

    def test_values_are_escaped(self):
        message = m.build_missing_items_message(
            "PMO-TEST-0003", [item("Finding", [1], ["<b>x</b>"])]
        )
        self.assertNotIn("<b>x</b>", message)

    def test_submit_blocked_only_when_items_are_missing(self):
        pmo = frappe._dict(name="PMO-TEST-0004")
        with patch.object(m, "get_missing_items", return_value=[]):
            m.validate_pmo_items(pmo)  # must not raise
        missing = [item("Finding", [1], ["Gold"])]
        with patch.object(m, "get_missing_items", return_value=missing), patch.object(
            m, "find_request", return_value=None
        ):
            with self.assertRaises(m.MissingItemCodesError):
                m.validate_pmo_items(pmo)

    def test_request_values_pick_the_diamond_size(self):
        def diamond(attributes):
            return {
                "raw_material": "Diamond",
                "attributes": [{"attribute": a, "value": v} for a, v in attributes],
            }

        by_size = m.get_request_values(
            diamond([("Diamond Type", "Natural"), ("Diamond Sieve Size", "+3.5-4")])
        )
        by_range = m.get_request_values(
            diamond([("Diamond Type", "Natural"), ("Diamond Sieve Size Range", "6B")])
        )
        self.assertEqual(by_size["select_diamond_size"], "Diamond Sieve Size")
        self.assertEqual(by_range["select_diamond_size"], "Diamond Sieve Size Range")
