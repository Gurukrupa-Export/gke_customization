"""Tests for crediting the GK editor on KGGK (`kggk_editor.credit_gk_editor`).

The record, its Version row and the timeline comment are real and rolled back after each test.
Two things are patched: the request the sync would make, and which users exist here - so no
User is ever created.
"""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import frappe

from . import kggk_editor as e

API_USER = "Administrator"  # the test session's user stands in for the sync's API user
RAMESH, SURESH, NOBODY = "ramesh@example.com", "suresh@example.com", "nobody@example.com"
HERE = {RAMESH, SURESH}
GK = "gurukrupa-uat.example.com"


class _CreditTest(unittest.TestCase):
	def setUp(self):
		frappe.set_user(API_USER)
		self.record = frappe.get_doc({"doctype": "ToDo", "description": "kggk editor credit"}).insert()
		local = patch.object(e, "_local_user", side_effect=lambda email: email if email in HERE else None)
		local.start()
		self.addCleanup(local.stop)
		self.addCleanup(self._forget_request)
		self.addCleanup(frappe.db.rollback)

	def _forget_request(self):
		frappe.local.request = None
		frappe.local.form_dict = frappe._dict()
		frappe.local.flags.pop("kggk_editor_noted", None)

	def _request(self, method="PUT", path=None, token=True, **form):
		path = path or f"/api/resource/ToDo/{self.record.name}"
		frappe.local.request = SimpleNamespace(
			path=path, method=method, headers={"Authorization": "token key:secret"} if token else {}
		)
		frappe.local.form_dict = frappe._dict(form)

	def _gk_edit(self, user=RAMESH, owner=SURESH, **request):
		"""A sync PUT of this record by ``user``, and the Version row its save wrote."""
		self._request(**{"kggk_source_user": user, "kggk_source_owner": owner, e.SOURCE_SITE: GK, **request})
		self.record.reload()
		self.record.description = "changed on GK"
		self.record.save()
		e.credit_gk_editor(self.record)

	def _value(self, field):
		return frappe.db.get_value("ToDo", self.record.name, field)

	def _versions(self):
		return frappe.get_all(
			"Version", filters={"ref_doctype": "ToDo", "docname": self.record.name}, pluck="owner"
		)

	def _notes(self):
		return frappe.get_all(
			"Comment",
			filters={"reference_doctype": "ToDo", "reference_name": self.record.name, "comment_type": "Info"},
			pluck="content",
		)


class TestTheGkEditorIsCredited(_CreditTest):
	def test_an_update_is_credited_in_modified_by_and_in_the_history(self):
		self._gk_edit()
		self.assertEqual(self._value("modified_by"), RAMESH)
		self.assertEqual(self._versions(), [RAMESH])
		# An update does not change who created it.
		self.assertEqual(self._value("owner"), API_USER)

	def test_a_create_is_credited_to_its_creator(self):
		stamp = {e.SOURCE_SITE: GK, e.SOURCE_DOCTYPE: "ToDo", e.SOURCE_NAME: "TD-GK-1"}
		self.record.update(stamp)
		self._request(method="POST", path="/api/resource/ToDo", kggk_source_user=RAMESH, kggk_source_owner=SURESH, **stamp)
		e.credit_gk_editor(self.record)
		self.assertEqual((self._value("owner"), self._value("modified_by")), (SURESH, RAMESH))

	def test_a_creator_who_is_not_here_falls_back_to_the_editor(self):
		stamp = {e.SOURCE_SITE: GK, e.SOURCE_DOCTYPE: "ToDo", e.SOURCE_NAME: "TD-GK-1"}
		self.record.update(stamp)
		self._request(method="POST", path="/api/resource/ToDo", kggk_source_user=RAMESH, kggk_source_owner=NOBODY, **stamp)
		e.credit_gk_editor(self.record)
		self.assertEqual(self._value("owner"), RAMESH)

	def test_only_this_saves_version_row_changes(self):
		self.record.description = "an earlier edit made here"
		self.record.save()
		frappe.db.sql("update `tabVersion` set creation = '2020-01-01' where docname = %s", self.record.name)
		self._gk_edit()
		self.assertEqual(sorted(self._versions()), sorted([API_USER, RAMESH]))

	def test_the_answer_to_the_request_says_the_same(self):
		self._gk_edit()
		self.assertEqual(self.record.modified_by, RAMESH)


class TestAnEditorWhoIsNotHere(_CreditTest):
	def test_is_named_on_the_timeline_and_the_api_user_stays(self):
		self._gk_edit(user=NOBODY)
		self.assertEqual(self._value("modified_by"), API_USER)
		self.assertEqual(self._versions(), [API_USER])
		self.assertEqual(self._notes(), [f"Edited by {NOBODY} on {GK}"])

	def test_is_named_once_however_often_the_record_changes_in_the_request(self):
		self._gk_edit(user=NOBODY)
		e.credit_gk_editor(self.record)  # a db_set later in the same request runs on_change again
		self.assertEqual(len(self._notes()), 1)


class TestOnlyTheSyncsSaveIsTouched(_CreditTest):
	def _assert_untouched(self):
		self.assertEqual(self._value("modified_by"), API_USER)
		self.assertEqual(self._versions(), [API_USER])
		self.assertEqual(self._notes(), [])

	def test_a_save_made_here_is_left_alone(self):
		self._request(token=False, kggk_source_user=RAMESH)
		self.record.description = "edited in the KGGK form"
		self.record.save()
		e.credit_gk_editor(self.record)
		self._assert_untouched()

	def test_a_request_that_names_nobody_is_left_alone(self):
		self._gk_edit(user=None)
		self._assert_untouched()

	def test_another_record_saved_during_the_syncs_request_is_left_alone(self):
		self._gk_edit(path="/api/resource/ToDo/SOMETHING-ELSE")
		self._assert_untouched()

	def test_another_doctype_saved_during_the_syncs_request_is_left_alone(self):
		self._gk_edit(path=f"/api/resource/Item/{self.record.name}")
		self._assert_untouched()

	def test_a_record_created_alongside_the_pushed_one_is_left_alone(self):
		self._request(
			method="POST", path="/api/resource/ToDo", kggk_source_user=RAMESH,
			**{e.SOURCE_SITE: GK, e.SOURCE_DOCTYPE: "ToDo", e.SOURCE_NAME: "TD-GK-1"},
		)
		e.credit_gk_editor(self.record)  # carries no origin stamp: not the record the POST made
		self.assertEqual(self._value("owner"), API_USER)
		self.assertEqual(self._value("modified_by"), API_USER)

	def test_no_request_no_credit(self):
		"""Workers, patches and the console."""
		self.record.description = "changed by a job"
		self.record.save()
		e.credit_gk_editor(self.record)
		self._assert_untouched()

	def test_a_failure_never_fails_the_save(self):
		with patch.object(e, "_credit", side_effect=Exception("boom")), patch.object(frappe, "log_error") as logged:
			self._gk_edit()
		logged.assert_called_once()
		self.assertEqual(self._value("description"), "changed on GK")


class TestPieces(unittest.TestCase):
	def test_shared_accounts_are_named_not_credited(self):
		"""Administrator on GK is not KGGK's Administrator."""
		self.assertIsNone(e._local_user("Administrator"))
		self.assertIsNone(e._local_user("Guest"))
		self.assertIsNone(e._local_user("nobody-kggk-editor@example.com"))
		self.assertIsNone(e._local_user(None))

	def test_the_addressed_record_is_read_off_the_path(self):
		req = lambda path: SimpleNamespace(path=path)  # noqa: E731
		self.assertEqual(e._addressed(req("/api/resource/BOM/BOM-X-001")), ("BOM", "BOM-X-001"))
		self.assertEqual(e._addressed(req("/api/v1/resource/Item/A/B")), ("Item", "A/B"))
		self.assertEqual(e._addressed(req("/api/resource/Item")), ("Item", None))
		self.assertIsNone(e._addressed(req("/api/method/frappe.client.save")))

	def test_it_is_wired_on_item_and_bom(self):
		from gke_customization import hooks

		method = "gke_customization.gke_order_forms.doc_events.kggk_editor.credit_gk_editor"
		for doctype in ("Item", "BOM"):
			self.assertEqual(hooks.doc_events[doctype]["on_change"], method)

	def test_the_keys_match_what_the_gk_site_sends(self):
		self.assertEqual((e.EDITOR_USER_KEY, e.EDITOR_OWNER_KEY), ("kggk_source_user", "kggk_source_owner"))
