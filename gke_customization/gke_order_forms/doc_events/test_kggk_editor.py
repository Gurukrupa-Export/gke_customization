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
		# The test session's user is the sync's API user here. Rolled back with the rest.
		self._sync_user(API_USER)

	def _sync_user(self, user):
		frappe.db.set_single_value(e.SETTINGS, e.SYNC_USER_FIELD, user)

	def _forget_request(self):
		frappe.local.request = None
		frappe.local.form_dict = frappe._dict()
		frappe.local.flags.pop("kggk_editor_noted", None)

	def _request(self, method="PUT", path=None, **form):
		path = path or f"/api/resource/ToDo/{self.record.name}"
		frappe.local.request = SimpleNamespace(path=path, method=method, headers={})
		frappe.local.form_dict = frappe._dict(form)

	def _gk_edit(self, user=RAMESH, owner=SURESH, **request):
		"""A sync PUT of this record by ``user``, and the Version row its save wrote."""
		self._request(**{"kggk_source_user": user, "kggk_source_owner": owner, e.SOURCE_SITE: GK, **request})
		self.record.reload()
		self.record.description = "changed on GK"
		# Under tests Frappe writes no Version row unless asked: the credit is checked on that row.
		self.record.save(ignore_version=False)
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
		self.record.save(ignore_version=False)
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

	def test_a_shared_account_gets_no_note(self):
		"""GK's imports and scheduler save as Administrator: a note on every push would say nothing."""
		self._gk_edit(user="Administrator")
		self.assertEqual(self._value("modified_by"), API_USER)
		self.assertEqual(self._notes(), [])


class TestOnlyTheSyncUserMayNameTheEditor(_CreditTest):
	"""Anybody who can edit an Item can send the key. Only the sync's own requests may use it."""

	def _assert_untouched(self):
		self.assertEqual(self._value("modified_by"), API_USER)
		self.assertEqual(self._versions(), [API_USER])
		self.assertEqual(self._notes(), [])

	def test_a_kggk_user_cannot_record_their_edit_as_somebody_elses(self):
		self._sync_user("gk.sync@example.com")
		self._gk_edit()  # made as the test session's user, who is not the sync user
		self._assert_untouched()

	def test_nothing_is_credited_until_a_system_manager_picks_the_sync_user(self):
		self._sync_user(None)
		self._gk_edit()
		self._assert_untouched()

	def test_a_change_of_sync_user_applies_at_once(self):
		self._sync_user("gk.sync@example.com")
		self.assertEqual(e._sync_user(), "gk.sync@example.com")
		self._sync_user(API_USER)
		self._gk_edit()
		self.assertEqual(self._value("modified_by"), RAMESH)


class TestOnlyTheSyncsSaveIsTouched(_CreditTest):
	def _assert_untouched(self):
		self.assertEqual(self._value("modified_by"), API_USER)
		self.assertEqual(self._versions(), [API_USER])
		self.assertEqual(self._notes(), [])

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
		self.record.save(ignore_version=False)
		e.credit_gk_editor(self.record)
		self._assert_untouched()

	def test_a_failure_is_logged_not_raised(self):
		with patch.object(e, "_credit", side_effect=Exception("boom")), patch.object(frappe, "log_error") as logged:
			self._gk_edit()  # would raise if the failure escaped
		logged.assert_called_once()

	def test_a_lost_transaction_is_raised_so_the_sync_hears_of_it(self):
		"""A deadlock rolled the record's save back too: answering 200 would mark a lost edit synced."""
		for error in (frappe.QueryDeadlockError("deadlock"), frappe.QueryTimeoutError("lock wait")):
			with self.subTest(error=type(error).__name__):
				with patch.object(e, "_credit", side_effect=error), patch.object(frappe, "log_error") as logged:
					with self.assertRaises(type(error)):
						self._gk_edit()
				logged.assert_not_called()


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

	def test_a_lost_transaction_is_told_from_an_ordinary_failure(self):
		self.assertTrue(e._transaction_lost(frappe.QueryDeadlockError()))
		self.assertFalse(e._transaction_lost(Exception("boom")))
		self.assertFalse(e._transaction_lost(frappe.ValidationError("not a database failure")))
		if frappe.db.db_type == "mariadb":
			# What the driver raises: ER_LOCK_DEADLOCK 1213, ER_LOCK_WAIT_TIMEOUT 1205.
			self.assertTrue(e._transaction_lost(Exception(1213, "Deadlock found")))
			self.assertTrue(e._transaction_lost(Exception(1205, "Lock wait timeout exceeded")))

	def test_only_a_system_manager_can_pick_the_sync_user(self):
		"""Whoever can set it can name any editor: it must stay a System Manager's setting."""
		meta = frappe.get_meta(e.SETTINGS)
		field = meta.get_field(e.SYNC_USER_FIELD)
		self.assertEqual((field.fieldtype, field.options), ("Link", "User"))
		writers = {p.role for p in meta.permissions if p.write}
		self.assertEqual(writers, {"System Manager"})

	def test_the_keys_match_what_the_gk_site_sends(self):
		self.assertEqual((e.EDITOR_USER_KEY, e.EDITOR_OWNER_KEY), ("kggk_source_user", "kggk_source_owner"))
