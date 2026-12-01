"""Tests for `item.create_bom_kggk`, the BOM before_validate hook that posts BOMs to the
site in "Data Migration in KGGK".

Only Nova Glow Template BOMs sync. A Serial Number Creator FG BOM carries the production
findings, whose sizes may not exist on the target site; posting it failed the SNC submit
with a 417 LinkValidationError.
"""

import unittest
from unittest.mock import MagicMock, patch

import frappe

from . import item

SETTINGS = {"from_site": "https://kggk.example", "to_site": "https://gk.example", "api_key": "k"}


class _Doc:
	"""A BOM double: unset fields read as None. Not a frappe._dict, whose ``items`` is the
	dict method rather than the BOM's child table."""

	def __init__(self, **fields):
		self.__dict__.update(fields)

	def __getattr__(self, name):
		return None


def _bom(bom_type):
	return _Doc(
		doctype="BOM",
		name="BOM-TEST-001",
		item="TEST-ITEM",
		setting_type="Nova Glow",
		bom_type=bom_type,
	)


class TestCreateBomKggk(unittest.TestCase):
	def setUp(self):
		settings = MagicMock()
		settings.get_password.return_value = "s"
		for target, kwargs in (
			(
				"frappe.db.get_single_value",
				{"side_effect": lambda doctype, field: SETTINGS.get(field)},
			),
			("frappe.get_single", {"return_value": settings}),
			("frappe.logger", {"return_value": MagicMock()}),
		):
			patcher = patch(target, **kwargs)
			patcher.start()
			self.addCleanup(patcher.stop)
		patcher = patch.object(
			item.requests, "post", return_value=MagicMock(status_code=200, text="{}")
		)
		self.post = patcher.start()
		self.addCleanup(patcher.stop)

	def test_fg_bom_from_serial_number_creator_is_not_posted(self):
		item.create_bom_kggk(_bom("Finished Goods"), "before_validate")
		self.post.assert_not_called()

	def test_template_bom_is_posted(self):
		item.create_bom_kggk(_bom("Template"), "before_validate")
		self.post.assert_called_once()
		self.assertEqual(self.post.call_args.args[0], "https://gk.example/api/resource/BOM")
