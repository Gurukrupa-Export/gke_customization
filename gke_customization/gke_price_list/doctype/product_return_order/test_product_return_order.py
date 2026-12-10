# Copyright (c) 2026, Gurukrupa Export and Contributors
# See license.txt

from unittest.mock import MagicMock, patch

import frappe
import requests
from frappe.tests import UnitTestCase

from gke_customization.gke_price_list.doctype.product_return_order.product_return_order import (
	MAX_SERIAL_TRIES,
)

MOD = "gke_customization.gke_price_list.doctype.product_return_order.product_return_order"
SERIAL = "SN-F02-TEST"
URL = "https://kg.example.invalid/api/method/serial_product_return_order"

# Answers for genrate_serial_no's lookups, shaped like frappe.db.get_value's; no site data is read.
SERIES_START = "S"
MANUFACTURER_ABBR = "L"
ABBREVIATIONS = {"_Test Gold": "G", "_Test VS": "V", "_Test Grade No Abbr": None}


def fake_get_value(doctype, filters=None, fieldname=None, *args, **kwargs):
	if doctype == "Manufacturing Setting":
		return SERIES_START
	if doctype == "Manufacturer":
		return MANUFACTURER_ABBR
	if doctype == "Attribute Value":
		return ABBREVIATIONS.get(filters)
	raise AssertionError(f"unexpected get_value({doctype!r}, {filters!r})")


def make_bom(metal=(), diamond=(), gemstone=()):
	"""BOM stand-in: like a loaded BOM, each child table is a list, [] when empty."""
	return frappe._dict(
		metal_detail=[frappe._dict(metal_type=m) for m in metal],
		diamond_detail=[frappe._dict(diamond_grade=g) for g in diamond],
		gemstone_detail=[frappe._dict(gemstone_type=g) for g in gemstone],
	)


class TestProductReturnOrder(UnitTestCase):
	"""genrate_serial_no names a returned piece's serial from its BOM."""

	def compose(self, bom):
		doc = frappe.new_doc("Product Return Order")  # before frappe.get_doc is patched
		# 2026 gives the year code "2F"; is_utc skips the System Settings time zone read.
		with self.freeze_time("2026-06-15 12:00:00", is_utc=True), patch(
			"frappe.get_doc", return_value=bom
		), patch.object(frappe.db, "get_value", side_effect=fake_get_value):
			return doc.genrate_serial_no("BOM-TEST")

	def test_metal_only_bom_takes_zero_grade(self):
		"""A plain-metal return raised IndexError on diamond_detail[0] at Approve."""
		self.assertEqual(self.compose(make_bom(metal=["_Test Gold"])), "SLG02FPR.1244")

	def test_metal_and_gemstone_bom_takes_zero_grade(self):
		bom = make_bom(metal=["_Test Gold"], gemstone=["_Test Ruby"])
		self.assertEqual(self.compose(bom), "SLG02FPR.1244")

	def test_diamond_bom_keeps_first_row_grade(self):
		bom = make_bom(metal=["_Test Gold"], diamond=["_Test VS", "_Test Grade No Abbr"])
		self.assertEqual(self.compose(bom), "SLGV2FPR.1244")

	def test_grade_without_abbreviation_is_rejected(self):
		# (<b>)? because msgprint strips HTML from the message when stdin is a TTY.
		with self.assertRaisesRegex(frappe.ValidationError, "Diamond Grade:(<b>)?_Test Grade No Abbr"):
			self.compose(make_bom(metal=["_Test Gold"], diamond=["_Test Grade No Abbr"]))

	def test_ungraded_diamond_row_is_rejected_not_named_zero(self):
		"""Diamonds without a grade are a data error, not a diamond-free piece."""
		with self.assertRaisesRegex(frappe.ValidationError, "Diamond Grade:(<b>)?None"):
			self.compose(make_bom(metal=["_Test Gold"], diamond=[None]))

	def test_diamond_without_metal_reports_only_the_metal(self):
		with self.assertRaises(frappe.ValidationError) as ctx:
			self.compose(make_bom(diamond=["_Test VS"]))
		self.assertIn("Metal Type", str(ctx.exception))
		self.assertNotIn("Diamond Grade", str(ctx.exception))


class _Settings(frappe._dict):
	"""Data Migration in KGGK as on_submit reads it.

	get_password behaves like BaseDocument.get_password for a Data field with no __Auth row:
	the value when set, otherwise "Password not found" (None with raise_exception=False).
	"""

	def get_password(self, fieldname="password", raise_exception=True):
		self.setdefault("password_reads", []).append(fieldname)
		if self.get(fieldname):
			return self.get(fieldname)
		if raise_exception:
			frappe.throw(f"Password not found for Data Migration in KGGK Data Migration in KGGK {fieldname}")


def _settings(**overrides):
	base = {"prf_to_site": "https://kg.example.invalid/", "api_key": "key", "api_secret": "secret"}
	base.update(overrides)
	return _Settings(base)


class _Serial(frappe._dict):
	def insert(self, ignore_permissions=False):
		# Serial No is named by its serial_no field.
		self.name = self.get("serial_no") or self.name
		self.inserted = True
		return self


def _json_response(body, status=200):
	response = requests.Response()
	response.status_code = status
	response._content = frappe.as_json(body).encode()
	return response


def _count_response(count):
	"""frappe.client.get_count's answer, as requests.get returns it."""
	return _json_response({"message": count})


KGGK_BOM = "BOM-KG-F02"
COUNT_URL = "https://kg.example.invalid/api/method/frappe.client.get_count"
BOM_CHECK_URL = "https://kg.example.invalid/api/method/frappe.client.get_value"


class TestJewelexSerialPush(UnitTestCase):
	"""on_submit's push of a Jewelex serial to the KGGK site.

	Boundaries are patched, as in test_kggk_sync: nothing is written and no request leaves
	the process.
	"""

	def setUp(self):
		self.doc = frappe.get_doc(
			{
				"doctype": "Product Return Order",
				"name": "PRO-F02-TEST",
				"customer": "_F02 Customer",
				"company": "_F02 Company",
				"item_code": "_F02 Item",
				"is_jewelex_tag": 1,
				"ref_company": "KG",
				"jewelex_tag": "F02-TAG",
				"new_bom": "BOM-F02-TEST",
			}
		)
		self.serial = _Serial(name=SERIAL)
		self.settings = _settings()
		self.post = self._patch(f"{MOD}.requests.post")
		# requests.get answers by URL: KGGK's BOM check, then the serial-number check.
		self.kggk_boms = [KGGK_BOM]  # successive answers; the last one repeats
		self.counts = 0  # an int answers every count; a list gives successive answers
		self.count_error = None
		self.count_calls = []
		self.bom_checks = []
		self.get = self._patch(f"{MOD}.requests.get", side_effect=self.fake_get)
		self.create_bom = self._patch(f"{MOD}.create_bom_kggk")
		self.exists = self._patch("frappe.db.exists", return_value=None)
		self.new_doc = self._patch("frappe.new_doc", return_value=self.serial)
		self.get_single = self._patch("frappe.get_single", side_effect=lambda doctype: self.settings)
		# Nothing may reach the database: run-tests commits when it finishes.
		self.autoname = self._patch(f"{MOD}.make_autoname", return_value=SERIAL)
		self._patch(f"{MOD}.ProductReturnOrder.genrate_serial_no", return_value="SNF02.1244")
		self.db_set = self._patch(f"{MOD}.ProductReturnOrder.db_set")
		self.log_error = self._patch("frappe.log_error")

	def _patch(self, target, **kwargs):
		patcher = patch(target, **kwargs)
		self.addCleanup(patcher.stop)
		return patcher.start()

	def fake_get(self, url, **kwargs):
		if url == BOM_CHECK_URL:
			self.bom_checks.append(kwargs)
			bom = self.kggk_boms.pop(0) if len(self.kggk_boms) > 1 else self.kggk_boms[0]
			return _json_response({"message": {"new_bom": bom}})
		if url == COUNT_URL:
			self.count_calls.append((url, kwargs))
			if self.count_error:
				raise self.count_error
			count = self.counts.pop(0) if isinstance(self.counts, list) else self.counts
			return _count_response(count)
		raise AssertionError(f"unexpected GET {url}")

	def test_blank_prf_to_site_keeps_the_serial_local(self):
		"""README step 5: with PRF To Site blank the serial is created and nothing is sent."""
		self.settings = _settings(prf_to_site=None)
		self.doc.on_submit()
		self.assertTrue(self.serial.inserted)
		self.db_set.assert_called_once_with("serial_no", SERIAL, update_modified=False)
		self.post.assert_not_called()
		self.assertNotIn("password_reads", self.settings)

	def test_unconfigured_settings_do_not_block_approval(self):
		"""All blank: reading api_secret before the switch used to raise 'Password not found'."""
		self.settings = _Settings()
		self.doc.on_submit()
		self.assertTrue(self.serial.inserted)
		self.post.assert_not_called()

	def test_configured_site_gets_exactly_one_post(self):
		self.doc.on_submit()
		self.post.assert_called_once_with(
			URL,
			headers={
				"Authorization": "token key:secret",
				"Content-Type": "application/json",
				"Accept": "application/json",
			},
			json={"name": "PRO-F02-TEST", "serial_no": SERIAL, "customer": "_F02 Customer"},
			timeout=30,
		)

	def test_missing_credentials_stop_approval_before_any_request(self):
		for missing in ("api_key", "api_secret"):
			with self.subTest(missing=missing):
				self.settings = _settings(**{missing: None})
				with self.assertRaises(frappe.ValidationError) as ctx:
					self.doc.on_submit()
				# msgprint strips the <b> tags when stdin is a TTY: match plain text only.
				self.assertIn("PRF To Site", str(ctx.exception))
				self.post.assert_not_called()

	def test_remote_error_stops_approval(self):
		self.post.side_effect = requests.exceptions.ConnectionError("refused")
		with self.assertRaises(frappe.ValidationError) as ctx:
			self.doc.on_submit()
		self.assertIn("Remote Serial No synchronization failed", str(ctx.exception))
		self.post.assert_called_once()

	def test_remote_http_error_stops_approval(self):
		self.post.return_value.raise_for_status.side_effect = requests.exceptions.HTTPError("500")
		with self.assertRaises(frappe.ValidationError) as ctx:
			self.doc.on_submit()
		self.assertIn("Remote Serial No synchronization failed", str(ctx.exception))

	def test_remote_timeout_stops_approval(self):
		self.post.side_effect = requests.exceptions.ReadTimeout("read timed out")
		with self.assertRaises(frappe.ValidationError) as ctx:
			self.doc.on_submit()
		self.assertIn("timed out", str(ctx.exception))

	def test_remote_rejection_body_is_logged(self):
		"""A 4xx Response is falsy, so its body used to be logged as null."""
		rejected = requests.Response()
		rejected.status_code = 417
		rejected._content = b'{"exception": "Serial No SN-F02-TEST already exists"}'
		self.post.return_value.raise_for_status.side_effect = requests.exceptions.HTTPError(
			"417", response=rejected
		)
		with self.assertRaises(frappe.ValidationError):
			self.doc.on_submit()
		self.assertIn("already exists", self.log_error.call_args.kwargs["message"])

	def test_number_taken_on_kggk_is_skipped(self):
		"""KLH...00002 existed only on KGGK: every approval failed on it until it was skipped."""
		self.autoname.side_effect = ["SN-00002", "SN-00003"]
		self.counts = [1, 0]
		self.doc.on_submit()
		self.assertEqual(self.serial.name, "SN-00003")
		self.db_set.assert_called_once_with("serial_no", "SN-00003", update_modified=False)
		self.assertEqual(self.post.call_args.kwargs["json"]["serial_no"], "SN-00003")

	def test_kggk_is_asked_for_that_exact_name(self):
		self.doc.on_submit()
		self.assertEqual(len(self.count_calls), 1)
		url, kwargs = self.count_calls[0]
		self.assertEqual(url, COUNT_URL)
		self.assertEqual(kwargs["params"], {"doctype": "Serial No", "filters": '{"name": "SN-F02-TEST"}'})
		self.assertEqual(kwargs["headers"]["Authorization"], "token key:secret")

	def test_number_taken_locally_is_skipped_without_asking_kggk(self):
		self.autoname.side_effect = ["SN-00002", "SN-00003"]
		self.exists.side_effect = lambda doctype, name: name == "SN-00002"
		self.doc.on_submit()
		self.assertEqual(self.serial.name, "SN-00003")
		self.assertEqual(len(self.count_calls), 1)
		self.assertIn("SN-00003", self.count_calls[0][1]["params"]["filters"])

	def test_gives_up_when_every_number_is_taken(self):
		self.counts = 1
		with self.assertRaisesRegex(frappe.ValidationError, "No free Serial No"):
			self.doc.on_submit()
		self.assertEqual(self.autoname.call_count, MAX_SERIAL_TRIES)
		self.assertNotIn("inserted", self.serial)
		self.post.assert_not_called()

	def test_failed_kggk_check_stops_before_the_serial_is_created(self):
		self.count_error = requests.exceptions.ConnectionError("refused")
		with self.assertRaisesRegex(frappe.ValidationError, "Could not check Serial No"):
			self.doc.on_submit()
		self.assertNotIn("inserted", self.serial)
		self.post.assert_not_called()

	def test_local_only_serial_does_not_ask_kggk(self):
		self.settings = _settings(prf_to_site=None)
		self.doc.on_submit()
		self.get.assert_not_called()

	def test_create_item_path_without_bom_is_skipped(self):
		self.doc.new_bom = None
		self.doc.on_submit()
		self.new_doc.assert_not_called()
		self.get_single.assert_not_called()
		self.post.assert_not_called()

	def test_non_jewelex_return_gets_a_local_serial_only(self):
		self.doc.is_jewelex_tag = 0
		self.doc.on_submit()
		self.assertTrue(self.serial.inserted)
		self.get_single.assert_not_called()
		self.post.assert_not_called()


	# --- KGGK must hold the order's BOM before the serial is sent (KG-PRF-2026-4174384-1) ---

	def bom_doc(self, **fields):
		bom = frappe._dict(
			doctype="BOM",
			name="BOM-F02-TEST",
			custom_kggk_source_doctype="Product Return Order",
			custom_kggk_source_name="PRO-F02-TEST",
		)
		bom.update(fields)
		bom.db_set = MagicMock()
		self._patch("frappe.get_doc", return_value=bom)
		return bom

	def test_bom_already_on_kggk_is_not_pushed_again(self):
		self.doc.on_submit()
		self.assertEqual(len(self.bom_checks), 1)
		self.assertEqual(
			self.bom_checks[0]["params"],
			{"doctype": "Product Return Order", "filters": '{"name": "PRO-F02-TEST"}', "fieldname": "new_bom"},
		)
		self.create_bom.assert_not_called()
		self.post.assert_called_once()

	def test_bom_missing_on_kggk_is_pushed_before_the_serial(self):
		self.kggk_boms = [None, KGGK_BOM]
		bom = self.bom_doc()
		self.doc.on_submit()
		self.create_bom.assert_called_once_with(bom, pro_name="PRO-F02-TEST")
		bom.db_set.assert_not_called()
		self.assertTrue(self.serial.inserted)
		self.post.assert_called_once()

	def test_bom_without_source_fields_is_linked_to_the_order_first(self):
		"""KG-PRF-2026-4171807-2: its BOM had blank source fields, so the push skipped it."""
		self.kggk_boms = [None, KGGK_BOM]
		bom = self.bom_doc(custom_kggk_source_doctype=None, custom_kggk_source_name=None)
		self.doc.on_submit()
		bom.db_set.assert_called_once_with(
			{"custom_kggk_source_doctype": "Product Return Order", "custom_kggk_source_name": "PRO-F02-TEST"},
			update_modified=False,
		)
		self.create_bom.assert_called_once()

	def test_bom_still_missing_stops_before_the_serial(self):
		self.kggk_boms = [None]
		self.bom_doc()
		with self.assertRaisesRegex(frappe.ValidationError, "is not on KGGK"):
			self.doc.on_submit()
		self.assertNotIn("inserted", self.serial)
		self.post.assert_not_called()

	def test_failed_bom_push_stops_with_its_reason(self):
		self.kggk_boms = [None]
		self.bom_doc()
		self.create_bom.side_effect = frappe.ValidationError("API Error (417) bad BOM")
		with self.assertRaisesRegex(frappe.ValidationError, "bad BOM"):
			self.doc.on_submit()
		self.post.assert_not_called()

	def test_kggk_reason_is_shown_not_just_the_status(self):
		"""The 417 said only 'EXPECTATION FAILED'; KGGK's own message names the cause."""
		rejected = _json_response(
			{
				"exception": "frappe.exceptions.ValidationError: New BOM is not set",
				"_server_messages": frappe.as_json([frappe.as_json({"message": "New BOM is not set for PRO-F02-TEST"})]),
			},
			status=417,
		)
		self.post.return_value.raise_for_status.side_effect = requests.exceptions.HTTPError(
			"417 Client Error", response=rejected
		)
		with self.assertRaises(frappe.ValidationError) as ctx:
			self.doc.on_submit()
		self.assertIn("New BOM is not set for PRO-F02-TEST", str(ctx.exception))


class TestSettingTypeRequiredForBOM(UnitTestCase):
	"""A KG return reaching "BOM Calculated" without a Setting Type built a BOM KGGK never got."""

	def make(self, **fields):
		doc = frappe.get_doc(
			{
				"doctype": "Product Return Order",
				"name": "PRO-ST-TEST",
				"workflow_state": "BOM Calculated",
				"ref_company": "KG",
				"setting_type": None,
				**fields,
			}
		)
		return doc

	def test_blank_setting_type_is_refused(self):
		doc = self.make()  # before frappe.get_doc is patched
		with patch("frappe.get_doc") as get_doc, self.assertRaisesRegex(frappe.ValidationError, "Setting Type"):
			doc.validate()
		get_doc.assert_not_called()  # refused before any BOM is loaded or built

	def test_gk_return_is_not_checked(self):
		doc = self.make(ref_company="GK", bom="BOM-ST-SRC")
		with patch("frappe.get_doc", side_effect=RuntimeError("past the check")), self.assertRaisesRegex(
			RuntimeError, "past the check"
		):
			doc.validate()


class TestKGGKPushAfterCommit(UnitTestCase):
	"""on_update queues the KGGK pushes for after commit, in the order they used to run inline."""

	def setUp(self):
		self.doc = frappe.get_doc(
			{
				"doctype": "Product Return Order",
				"name": "PRO-PUSH-TEST",
				"item_code": "_PUSH Item",
				"is_jewelex_tag": 1,
				"ref_company": "KG",
			}
		)
		self.push = self._patch(f"{MOD}.push_after_commit")
		self.get_single = self._patch("frappe.get_single", return_value=_settings(prf_to_site=None))
		self.variant_of = self._patch("frappe.db.get_value", return_value="_PUSH Template")

	def _patch(self, target, **kwargs):
		patcher = patch(target, **kwargs)
		self.addCleanup(patcher.stop)
		return patcher.start()

	def steps(self):
		self.push.assert_called_once()
		doctype, name, steps = self.push.call_args.args
		self.assertEqual((doctype, name), ("Product Return Order", "PRO-PUSH-TEST"))
		return steps

	def test_bom_then_template_then_item(self):
		self.doc.flags.kggk_push_steps = [("m", "BOM", "BOM-PUSH", {"pro_name": "PRO-PUSH-TEST"})]
		self.doc.on_update()
		self.assertEqual(
			[(doctype, name) for _, doctype, name, _ in self.steps()],
			[("BOM", "BOM-PUSH"), ("Item", "_PUSH Template"), ("Item", "_PUSH Item")],
		)

	def test_item_without_template_pushes_only_the_item(self):
		self.variant_of.return_value = None
		self.doc.on_update()
		self.assertEqual([name for _, _, name, _ in self.steps()], ["_PUSH Item"])

	def test_return_not_pushed_to_kggk_still_queues_its_bom(self):
		self.doc.is_jewelex_tag = 0
		self.doc.flags.kggk_push_steps = [("m", "BOM", "BOM-PUSH", {})]
		self.doc.on_update()
		self.assertEqual([name for _, _, name, _ in self.steps()], ["BOM-PUSH"])
		self.get_single.assert_not_called()
