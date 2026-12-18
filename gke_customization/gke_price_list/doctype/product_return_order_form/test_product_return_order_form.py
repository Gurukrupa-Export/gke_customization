# Copyright (c) 2026, Gurukrupa Export and Contributors
# See license.txt

from unittest.mock import patch

import frappe
from frappe.tests import UnitTestCase

from gke_customization.gke_price_list.doctype.product_return_order.test_product_return_order import (
	_json_response,
	_settings,
)
from gke_customization.gke_price_list.doctype.product_return_order_form import (
	product_return_order_form as prof,
)

MOD = "gke_customization.gke_price_list.doctype.product_return_order_form.product_return_order_form"


class TestProductReturnOrderForm(UnitTestCase):
	pass


class TestKGRefFormPush(UnitTestCase):
	"""on_submit queues the push of a KG-ref form to the KGGK site only once PRF To Site is set.

	The push runs after the submit commits, so on_submit only queues it (patched out here); past
	it, on_submit's own checks run, and a form without items stops at the first of them, which
	shows the local submit carried on.
	"""

	def setUp(self):
		self.doc = frappe.get_doc(
			{"doctype": "Product Return Order Form", "name": "PROF-S1-TEST", "ref_company": "KG"}
		)
		self.settings = _settings()
		self._patch("frappe.get_single", side_effect=lambda doctype: self.settings)
		self.push = self._patch(f"{MOD}.push_after_commit")

	def _patch(self, target, **kwargs):
		patcher = patch(target, **kwargs)
		self.addCleanup(patcher.stop)
		return patcher.start()

	def submit(self):
		with self.assertRaisesRegex(frappe.ValidationError, "Items are mandatory"):
			self.doc.on_submit()

	def test_blank_prf_to_site_submits_locally(self):
		self.settings = _settings(prf_to_site=None)
		self.submit()
		self.push.assert_not_called()

	def test_configured_site_gets_the_kg_form(self):
		self.submit()
		self.push.assert_called_once_with(
			"Product Return Order Form",
			"PROF-S1-TEST",
			[(f"{MOD}.sync_product_return_form_to_remote", "Product Return Order Form", "PROF-S1-TEST", {})],
		)

	def test_gk_ref_form_is_never_pushed(self):
		self.doc.ref_company = "GK"
		self.submit()
		self.push.assert_not_called()


class TestKGRefFormPushSettings(UnitTestCase):
	def test_missing_credentials_stop_before_any_request(self):
		doc = frappe.get_doc({"doctype": "Product Return Order Form", "name": "PROF-S1-TEST", "ref_company": "KG"})
		with patch(f"{MOD}.requests.post") as post, patch("frappe.log_error"):
			for missing in ("api_key", "api_secret"):
				with self.subTest(missing=missing), patch(
					"frappe.get_single", return_value=_settings(**{missing: None})
				):
					with self.assertRaises(frappe.ValidationError) as ctx:
						prof.sync_product_return_form_to_remote(doc)
					# msgprint strips the <b> tags when stdin is a TTY: match plain text only.
					self.assertIn("PRF To Site", str(ctx.exception))
			post.assert_not_called()


FORM_URL = "https://kg.example.invalid/api/resource/Product%20Return%20Order%20Form/PROF-S1-TEST"


class TestRetrySafePush(UnitTestCase):
	"""sync_product_return_form_to_remote can run again without harm ("Retry KGGK Sync").

	It used to POST every time, so a second try failed as a duplicate, and a form KGGK had
	submitted while answering 403 (Sales Taxes and Charges) was reported as failed.
	"""

	def setUp(self):
		self.doc = frappe.get_doc(
			{"doctype": "Product Return Order Form", "name": "PROF-S1-TEST", "ref_company": "KG", "docstatus": 1}
		)
		self.remote = []  # successive states of KGGK's copy: None (missing) or its docstatus
		self._patch("frappe.get_single", return_value=_settings())
		self.log_error = self._patch("frappe.log_error")
		self.get = self._patch(f"{MOD}.requests.get", side_effect=self.fake_get)
		self.post = self._patch(f"{MOD}.requests.post", return_value=_json_response({"data": {"name": "PROF-S1-TEST"}}))
		self.put = self._patch(f"{MOD}.requests.put", return_value=_json_response({"data": {"docstatus": 1}}))

	def _patch(self, target, **kwargs):
		patcher = patch(target, **kwargs)
		self.addCleanup(patcher.stop)
		return patcher.start()

	def fake_get(self, url, **kwargs):
		if url != FORM_URL:
			raise AssertionError(f"unexpected GET {url}")
		state = self.remote.pop(0) if len(self.remote) > 1 else self.remote[0]
		if state is None:
			return _json_response({"exc_type": "DoesNotExistError"}, status=404)
		return _json_response({"data": {"name": "PROF-S1-TEST", "docstatus": state, "workflow_state": "x"}})

	def test_missing_form_is_created_then_submitted(self):
		self.remote = [None, 0]
		result = prof.sync_product_return_form_to_remote(self.doc)
		self.post.assert_called_once()
		self.put.assert_called_once()
		self.assertEqual(self.put.call_args.args[0], FORM_URL)
		self.assertEqual(result, {"name": "PROF-S1-TEST", "created": True, "submitted": True})

	def test_existing_draft_is_only_submitted(self):
		self.remote = [0]
		result = prof.sync_product_return_form_to_remote(self.doc)
		self.post.assert_not_called()
		self.put.assert_called_once()
		self.assertFalse(result["created"])

	def test_existing_submitted_form_is_left_alone(self):
		self.remote = [1]
		prof.sync_product_return_form_to_remote(self.doc)
		self.post.assert_not_called()
		self.put.assert_not_called()

	def test_error_after_kggk_saved_the_submit_is_only_a_warning(self):
		"""KG-PRF-2026-4177845: 403 'No permission for Sales Taxes and Charges', yet submitted."""
		self.remote = [0, 1]
		self.put.return_value = _json_response({"_error_message": "No permission for Sales Taxes and Charges"}, status=403)
		result = prof.sync_product_return_form_to_remote(self.doc)
		self.assertTrue(result["submitted"])
		titles = [c.kwargs.get("title") for c in self.log_error.call_args_list]
		self.assertIn("Remote Product Return Form Submitted With Error", titles)

	def test_failed_submit_still_fails(self):
		self.remote = [0]
		self.put.return_value = _json_response(
			{"exception": "frappe.exceptions.ValidationError: Items are mandatory"}, status=417
		)
		with self.assertRaisesRegex(frappe.ValidationError, "KGGK said: Items are mandatory"):
			prof.sync_product_return_form_to_remote(self.doc)

	def test_refused_create_shows_kggk_reason(self):
		self.remote = [None]
		self.post.return_value = _json_response(
			{"exception": "frappe.exceptions.LinkValidationError: Could not find Return Subtype: X"}, status=417
		)
		with self.assertRaisesRegex(frappe.ValidationError, "Could not find Return Subtype: X"):
			prof.sync_product_return_form_to_remote(self.doc)
		self.put.assert_not_called()


class TestRetryKGGKSync(UnitTestCase):
	def setUp(self):
		self.doc = frappe.get_doc(
			{"doctype": "Product Return Order Form", "name": "PROF-S1-TEST", "ref_company": "KG", "docstatus": 1}
		)
		self.sync = patch(f"{MOD}.sync_product_return_form_to_remote", return_value={"created": False}).start()
		self.addCleanup(patch.stopall)

	def test_needs_system_manager(self):
		with patch("frappe.only_for", side_effect=frappe.PermissionError), self.assertRaises(frappe.PermissionError):
			prof.retry_kggk_sync("PROF-S1-TEST")
		self.sync.assert_not_called()

	def test_only_approved_kg_forms(self):
		for fields in ({"docstatus": 0}, {"ref_company": "GK"}):
			with self.subTest(**fields):
				doc = frappe.get_doc({**self.doc.as_dict(), **fields})
				with patch("frappe.only_for"), patch("frappe.get_doc", return_value=doc), self.assertRaises(
					frappe.ValidationError
				):
					prof.retry_kggk_sync("PROF-S1-TEST")
		self.sync.assert_not_called()

	def test_sends_the_form(self):
		with patch("frappe.only_for"), patch("frappe.get_doc", return_value=self.doc), patch(
			"frappe.db.get_single_value", return_value="https://kg.example.invalid"
		):
			self.assertEqual(prof.retry_kggk_sync("PROF-S1-TEST"), {"created": False})
		self.sync.assert_called_once_with(self.doc)
