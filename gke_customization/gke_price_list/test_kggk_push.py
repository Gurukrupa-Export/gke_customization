# Copyright (c) 2026, Gurukrupa Export and Contributors
# See license.txt

from unittest.mock import MagicMock, patch

import frappe
import requests
from frappe.tests import UnitTestCase

from gke_customization.gke_price_list import kggk_push

MOD = "gke_customization.gke_price_list.kggk_push"
ITEM = "gke_customization.gke_order_forms.doc_events.item"


class TestRunPush(UnitTestCase):
	"""run_push runs the queued steps in order and stops at the first failure."""

	def setUp(self):
		self.calls = []
		self.reference = MagicMock()
		self._patch("frappe.get_doc", side_effect=self.get_doc)
		self.realtime = self._patch("frappe.publish_realtime")
		self.log_error = self._patch("frappe.log_error")

	def _patch(self, target, **kwargs):
		patcher = patch(target, **kwargs)
		self.addCleanup(patcher.stop)
		return patcher.start()

	def get_doc(self, doctype, name):
		if doctype == "Product Return Order":
			return self.reference
		return frappe._dict(doctype=doctype, name=name)

	def push(self, doc, **kwargs):
		self.calls.append((doc.name, kwargs))
		if doc.name == "FAIL":
			frappe.throw("remote said no")

	def run_steps(self, *names):
		real_get_attr = frappe.get_attr
		get_attr = lambda path: self.push if path == "m" else real_get_attr(path)  # noqa: E731
		with patch("frappe.get_attr", side_effect=get_attr):
			kggk_push.run_push(
				"Product Return Order",
				"PRO-1",
				[("m", "Item", name, {"k": 1}) for name in names],
				user="u@example.invalid",
			)

	def test_steps_run_in_order(self):
		self.run_steps("A", "B")
		self.assertEqual(self.calls, [("A", {"k": 1}), ("B", {"k": 1})])
		self.reference.add_comment.assert_not_called()
		self.realtime.assert_not_called()

	def test_failure_stops_the_rest_and_is_reported(self):
		self.run_steps("A", "FAIL", "B")
		self.assertEqual([name for name, _ in self.calls], ["A", "FAIL"])
		self.log_error.assert_called_once()
		self.reference.add_comment.assert_called_once()
		self.assertIn("remote said no", self.reference.add_comment.call_args.args[1])
		self.assertEqual(self.realtime.call_args.kwargs["user"], "u@example.invalid")


class TestPushAfterCommit(UnitTestCase):
	def test_queues_one_job_after_commit(self):
		with patch("frappe.enqueue") as enqueue:
			kggk_push.push_after_commit("Product Return Order", "PRO-1", [("m", "BOM", "B", {})])
		enqueue.assert_called_once()
		self.assertTrue(enqueue.call_args.kwargs["enqueue_after_commit"])
		self.assertEqual(enqueue.call_args.args[0], f"{MOD}.run_push")

	def test_nothing_to_push_queues_nothing(self):
		with patch("frappe.enqueue") as enqueue:
			kggk_push.push_after_commit("Product Return Order", "PRO-1", [])
		enqueue.assert_not_called()


def _response(body=None, status=417, text=None):
	response = requests.Response()
	response.status_code = status
	response._content = (text if text is not None else frappe.as_json(body)).encode()
	return response


class TestRemoteErrorText(UnitTestCase):
	"""The remote site's own reason, which a bare raise_for_status() message leaves out."""

	def test_server_messages_win(self):
		response = _response(
			{
				"exception": "frappe.exceptions.LinkValidationError: Could not find Return Subtype: X",
				"_server_messages": frappe.as_json(
					[frappe.as_json({"message": "Could not find <strong>Return Subtype</strong>: X"})]
				),
			}
		)
		self.assertEqual(kggk_push.remote_error_text(response), "Could not find Return Subtype: X")

	def test_exception_without_its_class(self):
		response = _response({"exception": "frappe.exceptions.ValidationError: New BOM is not set"})
		self.assertEqual(kggk_push.remote_error_text(response), "New BOM is not set")

	def test_plain_body_is_cut(self):
		response = _response(text="<html>" + "x" * 1000 + "</html>", status=502)
		self.assertEqual(len(kggk_push.remote_error_text(response)), 500)

	def test_no_response(self):
		self.assertEqual(kggk_push.remote_error_text(None), "")


class TestBomPushGate(UnitTestCase):
	"""create_bom_kggk skipped Product Return Order BOMs silently; now it says why."""

	def setUp(self):
		self.sites = {"from_site": "https://gk.example.invalid", "to_site": "https://kg.example.invalid"}
		self._patch(
			"frappe.db.get_single_value", side_effect=lambda doctype, field: self.sites.get(field)
		)
		self.get_single = self._patch("frappe.get_single")
		self.requests = self._patch(f"{ITEM}.requests")

	def _patch(self, target, **kwargs):
		patcher = patch(target, **kwargs)
		self.addCleanup(patcher.stop)
		return patcher.start()

	def bom(self, **fields):
		bom = frappe._dict(
			doctype="BOM",
			name="BOM-G-1",
			setting_type="Nova Glow",
			custom_kggk_source_doctype="Product Return Order",
			custom_kggk_source_name="PRO-G-1",
		)
		bom.update(fields)
		return bom

	def test_bom_of_another_source_is_left_alone(self):
		from gke_customization.gke_order_forms.doc_events.item import create_bom_kggk

		self.assertIsNone(create_bom_kggk(self.bom(custom_kggk_source_doctype=None), "PRO-G-1"))
		self.requests.get.assert_not_called()
		self.requests.post.assert_not_called()

	def test_return_bom_that_is_not_nova_glow_is_reported(self):
		from gke_customization.gke_order_forms.doc_events.item import create_bom_kggk

		for setting_type in (None, "Open"):
			with self.subTest(setting_type=setting_type):
				with self.assertRaisesRegex(frappe.ValidationError, "not sent to KGGK"):
					create_bom_kggk(self.bom(setting_type=setting_type), "PRO-G-1")
		self.requests.get.assert_not_called()

	def test_blank_sites_are_reported(self):
		from gke_customization.gke_order_forms.doc_events.item import create_bom_kggk

		self.sites["to_site"] = None
		with self.assertRaisesRegex(frappe.ValidationError, "To Site"):
			create_bom_kggk(self.bom(), "PRO-G-1")
		self.requests.get.assert_not_called()
