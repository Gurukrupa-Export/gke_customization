"""Tests for the Item / BOM / Manufacturing Plan push to KGGK.

Unit tests against patched boundaries rather than integration tests: the things worth
proving are a set of refusals, a report, a batching contract, and the fact that nothing here
can break a save or a submit - all of which must be provable without a second site to push
at.

Runs that would otherwise open a KGGK Sync Log pass ``log=k.LOG_NEVER``, so the reporting
tests stay pure and do not litter the database with documents.
"""

import inspect
import io
import json
import unittest
from contextlib import ExitStack
from unittest.mock import ANY, MagicMock, patch

import frappe

from . import kggk_sync as k

MOD = "gke_customization.gke_order_forms.doc_events.kggk_sync"

# `_send` asks the target whether it runs the receiver. No test may make that call by accident:
# the default answer is "no", and the tests about the receiver say "yes" themselves.
_NO_RECEIVER = patch(f"{MOD}.receiver_available", return_value=False)

# Every run asks `plan_permitted` whether a plan still links what it was given. The records in
# these tests are not on any plan, so by default the answer is "all of it"; the tests about the
# plan rule put the real one back and say which records a plan links.
_REAL_PLAN_PERMITTED = k.plan_permitted
_EVERY_REQUEST_PLAN_LINKED = patch(
	f"{MOD}.plan_permitted",
	side_effect=lambda items, boms: (list(dict.fromkeys(items or [])), list(dict.fromkeys(boms or [])), []),
)


def setUpModule():
	_NO_RECEIVER.start()
	_EVERY_REQUEST_PLAN_LINKED.start()


def tearDownModule():
	_EVERY_REQUEST_PLAN_LINKED.stop()
	_NO_RECEIVER.stop()


def _settings(**overrides):
	base = {
		"from_site": "https://gk.example.com",
		"to_site": "https://kggk.example.com",
		"enable_sync": 1,
		"api_key": "key",
	}
	base.update(overrides)
	return frappe._dict(base)


def _run(**kwargs):
	kwargs.setdefault("log", k.LOG_NEVER)
	return k.SyncRun(**kwargs)


def _gaps(creatable=(), standard=(), informational=(), unreadable=(), expected_absent=()):
	"""The five-part answer `_field_gaps` gives.

	Named rather than spelled out as a bare tuple at each stub, so a test says which bucket it
	is filling and a sixth bucket is one edit here instead of a `ValueError` in every caller.
	"""
	return (
		list(creatable),
		list(standard),
		list(informational),
		list(unreadable),
		list(expected_absent),
	)


def _prefill_boundaries(enter, cfg, presence, plans=None, approved=None, recorded=None):
	"""Patch everything `run_prefill` asks the target or the database.

	``presence`` is ``{doctype: {name: True/False}}`` as the target would answer an identity
	lookup; a name missing from it is one whose batch could not be asked. ``approved`` is what a
	check stored for the push to act on.
	"""
	presence = presence or {}

	def identity_many(_cfg, doctype, names, run=None):
		answers = presence.get(doctype, {})
		asked = {n for n in names if n in answers}
		return {n: n for n in asked if answers[n]}, asked

	enter(patch.object(k, "get_sync_config", return_value=(cfg, None)))
	if plans is not None:
		enter(patch.object(k, "_plan_records", return_value=plans))
	enter(patch.object(k, "recorded_target_names", side_effect=lambda dt, names, t: dict((recorded or {}).get(dt, {}))))
	enter(patch.object(k, "_identity_ready", return_value=True))
	identity = enter(patch.object(k, "api_identity_many", side_effect=identity_many))
	enter(patch.object(k, "api_exists_many", return_value={}))
	enter(patch.object(k, "_stored_result", return_value=approved))
	enter(patch.object(frappe.db, "exists", return_value=True))
	return identity


def _approved(cfg, items=(), boms=(), **extra):
	out = {
		"target": cfg.to_site,
		"fingerprint": cfg.get("fingerprint"),
		"missing_items": list(items),
		"missing_boms": list(boms),
		"scope": {},
		"unchecked": 0,
	}
	out.update(extra)
	return out


class TestConfigGuards(unittest.TestCase):
	def _resolve(self, settings, secret="secret", hosts=("gk.example.com",)):
		with patch.object(frappe.db, "get_value", return_value=settings), patch(
			f"{MOD}._api_secret", return_value=secret
		), patch.object(k, "current_site_hosts", return_value=set(hosts)):
			return k.get_sync_config()

	def test_switch_off_refuses_even_when_fully_configured(self):
		"""The switch is the switch. A complete configuration does not override it."""
		cfg, reason = self._resolve(_settings(enable_sync=0))
		self.assertIsNone(cfg)
		self.assertEqual(reason, k.SKIP_DISABLED)

	def test_no_target_refuses(self):
		cfg, reason = self._resolve(_settings(to_site=None))
		self.assertEqual(reason, k.SKIP_NO_TARGET)

	def test_no_key_refuses(self):
		cfg, reason = self._resolve(_settings(api_key=None))
		self.assertEqual(reason, k.SKIP_NO_CREDS)

	def test_unreadable_secret_refuses(self):
		"""A secret that reads back empty must refuse, not send an empty token."""
		cfg, reason = self._resolve(_settings(), secret=None)
		self.assertEqual(reason, k.SKIP_NO_CREDS)

	def test_target_is_this_site_refuses(self):
		"""A Single travels with a database restore, so a clone arrives pointed at itself."""
		cfg, reason = self._resolve(_settings(), hosts=("kggk.example.com",))
		self.assertIn("refusing to sync a site to itself", reason)

	def test_target_equals_from_site_refuses(self):
		cfg, reason = self._resolve(_settings(from_site="https://kggk.example.com"))
		self.assertIn("refusing to sync a site to itself", reason)

	def test_success_targets_the_to_site(self):
		cfg, reason = self._resolve(_settings())
		self.assertIsNone(reason)
		self.assertEqual(cfg.to_site, "https://kggk.example.com")
		self.assertEqual(cfg.headers["Authorization"], "token key:secret")

	def test_userinfo_in_to_site_refuses(self):
		"""R21. `localhost:80@evil.com` used to pass the https guard as localhost."""
		cfg, reason = self._resolve(_settings(to_site="http://localhost:80@evil.com"))
		self.assertIsNone(cfg)
		self.assertEqual(reason, k.SKIP_USERINFO)

	def test_userinfo_in_from_site_refuses(self):
		cfg, reason = self._resolve(_settings(from_site="https://user:pw@gk.example.com"))
		self.assertIsNone(cfg)
		self.assertEqual(reason, k.SKIP_USERINFO)


class TestSiteUrlParsing(unittest.TestCase):
	"""R21. The host compared and checked must be the host a request actually goes to."""

	def test_the_host_of_ordinary_site_urls_is_unchanged(self):
		"""`host_of` keys several caches; the usual spellings must give what they gave before."""
		for url, host in (
			("https://kggk.frappe.cloud/", "kggk.frappe.cloud"),
			("https://kggk.frappe.cloud", "kggk.frappe.cloud"),
			("kggk.frappe.cloud:443", "kggk.frappe.cloud"),
			("http://localhost:8000", "localhost"),
			("gk.localhost", "gk.localhost"),
			("HTTPS://KGGK.Frappe.Cloud/app/item", "kggk.frappe.cloud"),
			("  https://kggk.frappe.cloud/  ", "kggk.frappe.cloud"),
			("", ""),
			(None, ""),
		):
			with self.subTest(url=url):
				self.assertEqual(k.host_of(url), host)

	def test_userinfo_does_not_hide_the_real_host(self):
		self.assertEqual(k.host_of("http://localhost:80@evil.com"), "evil.com")
		self.assertEqual(k.host_of("localhost@evil.com"), "evil.com")

	def test_ipv6_hosts_are_read_whole(self):
		self.assertEqual(k.host_of("http://[::1]:8000"), "::1")
		self.assertEqual(k.host_of("[::1]"), "::1")

	def test_an_unparseable_url_has_no_host(self):
		self.assertEqual(k.host_of("http://[::1"), "")

	def test_has_userinfo(self):
		for url, expected in (
			("http://localhost:80@evil.com", True),
			("https://user:pw@kggk.example.com", True),
			("user@kggk.example.com", True),
			("https://kggk.example.com", False),
			("https://kggk.example.com/path@x", False),
			("", False),
			(None, False),
		):
			with self.subTest(url=url):
				self.assertEqual(k.has_userinfo(url), expected)

	def test_is_secure_refuses_the_userinfo_bypass(self):
		self.assertFalse(k.is_secure("http://localhost:80@evil.com"))
		self.assertFalse(k.is_secure("https://user@kggk.example.com"))

	def _settings_doc(self, **values):
		base = {
			"doctype": k.SETTINGS,
			"enable_sync": 1,
			"to_site": "https://kggk.example.com",
			"api_key": "key",
			"api_secret": "secret",
		}
		base.update(values)
		return frappe.get_doc(base)

	def test_the_settings_form_refuses_userinfo_when_saved(self):
		"""Refused at save, not hours later as a skip line in the sync log. Nothing is saved."""
		for field, url in (("to_site", "http://localhost:80@evil.com"), ("from_site", "https://u:p@gk.example.com")):
			with self.subTest(field=field), patch.object(k, "current_site_hosts", return_value={"gk.example.com"}):
				with self.assertRaises(frappe.ValidationError) as caught:
					self._settings_doc(**{field: url}).validate_kggk_sync()
				self.assertIn("user name or password", str(caught.exception))

	def test_the_settings_form_accepts_a_bare_https_target(self):
		with patch.object(k, "current_site_hosts", return_value={"gk.example.com"}):
			self._settings_doc(from_site="https://gk.example.com").validate_kggk_sync()

	def test_is_secure_is_unchanged_for_ordinary_urls(self):
		self.assertTrue(k.is_secure("https://kggk.example.com"))
		self.assertTrue(k.is_secure("http://localhost:8000"))
		self.assertTrue(k.is_secure("http://gk.localhost"))
		self.assertTrue(k.is_secure("http://[::1]:8000"))
		self.assertFalse(k.is_secure("http://kggk.example.com"))


class TestSecretReading(unittest.TestCase):
	"""`api_secret` is a Data field today, but must survive becoming a Password."""

	def test_plain_value_is_used_as_is(self):
		with patch.object(frappe.db, "get_single_value", return_value="real"), patch(
			"frappe.utils.password.get_decrypted_password"
		) as gdp:
			self.assertEqual(k._api_secret(), "real")
		gdp.assert_not_called()

	def test_password_placeholder_falls_back_to_auth_table(self):
		"""'*****' in tabSingles authenticates as nothing; the 401 misleads completely."""
		with patch.object(frappe.db, "get_single_value", return_value="*****"), patch(
			"frappe.utils.password.get_decrypted_password", return_value="real"
		) as gdp:
			self.assertEqual(k._api_secret(), "real")
		gdp.assert_called_once()

	def test_failure_is_swallowed(self):
		with patch.object(frappe.db, "get_single_value", return_value=None), patch(
			"frappe.utils.password.get_decrypted_password", side_effect=Exception("boom")
		):
			self.assertIsNone(k._api_secret())


class TestBatchedExistence(unittest.TestCase):
	"""The fix for the timeout. One request per fifty names, not one per name."""

	def setUp(self):
		self.cfg = frappe._dict(to_site="https://t", headers={})

	def _ok(self, names):
		return k.Response(status_code=200, data={"data": [{"name": n} for n in names]})

	def test_limit_page_length_is_sent_explicitly(self):
		"""Without it the REST layer caps at 20 and thirty present records look missing."""
		with patch(f"{MOD}.api_get", return_value=self._ok(["I-1"])) as get:
			k.api_exists_many(self.cfg, "Item", ["I-1"])
		self.assertEqual(get.call_args.kwargs["params"]["limit_page_length"], 0)

	def test_names_are_batched_not_asked_one_by_one(self):
		names = [f"I-{i}" for i in range(120)]
		with patch(f"{MOD}.api_get", return_value=self._ok([])) as get:
			k.api_exists_many(self.cfg, "Item", names)
		# 120 names at 50 per request, versus 120 requests before.
		self.assertEqual(get.call_count, 3)

	def test_long_names_split_earlier_than_the_count_bound(self):
		"""Gunicorn refuses a request line over 4094 bytes; item codes are long."""
		names = [f"ITEM/{'X' * 120}/{i}" for i in range(50)]
		with patch(f"{MOD}.api_get", return_value=self._ok([])) as get:
			k.api_exists_many(self.cfg, "Item", names)
		self.assertGreater(get.call_count, 1)

	def test_present_and_absent_are_separated(self):
		with patch(f"{MOD}.api_get", return_value=self._ok(["I-1"])):
			found = k.api_exists_many(self.cfg, "Item", ["I-1", "I-2"])
		self.assertEqual(found, {"I-1": True, "I-2": False})

	def test_a_failed_batch_is_unknown_never_absent(self):
		"""A false 'absent' costs one redundant PUT. A false 'present' skips it forever."""
		run = _run(config=frappe._dict(to_site="https://t"))
		with patch(f"{MOD}.api_get", return_value=k.Response(status_code=500, text="nope")):
			found = k.api_exists_many(self.cfg, "Item", ["I-1", "I-2"], run=run)
		self.assertEqual(found, {})
		self.assertIn("LINK-UNKNOWN", " ".join(run.problems))

	def test_names_with_slashes_and_spaces_round_trip(self):
		"""Jewellery item codes legitimately contain both."""
		name = "GOLD RING/22K/01"
		with patch(f"{MOD}.api_get", return_value=self._ok([name])):
			self.assertEqual(k.api_exists_many(self.cfg, "Item", [name]), {name: True})

	def test_empty_input_asks_nothing(self):
		with patch(f"{MOD}.api_get") as get:
			self.assertEqual(k.api_exists_many(self.cfg, "Item", []), {})
		get.assert_not_called()


class TestConnectivityPreflight(unittest.TestCase):
	"""Three outcomes that look identical from inside a failed sync."""

	def setUp(self):
		self.cfg = frappe._dict(to_site="https://t", headers={})

	def test_unreachable_host(self):
		with patch(f"{MOD}.api_get", return_value=k.Response(error="connection failed: dns")):
			ok, message = k.check_connectivity(self.cfg)
		self.assertFalse(ok)
		self.assertIn("could not be reached", message)

	def test_bad_credentials_say_so(self):
		with patch(f"{MOD}.api_get", return_value=k.Response(status_code=401, text="no")):
			ok, message = k.check_connectivity(self.cfg)
		self.assertFalse(ok)
		self.assertIn("API Key", message)

	def test_success_names_the_user(self):
		reply = k.Response(status_code=200, data={"message": "sync@kggk"})
		with patch(f"{MOD}.api_get", return_value=reply):
			ok, message = k.check_connectivity(self.cfg)
		self.assertTrue(ok)
		self.assertIn("sync@kggk", message)

	def test_it_does_not_retry(self):
		"""Three attempts on a 30s timeout is 96 seconds - the thing being avoided."""
		with patch(f"{MOD}.api_get", return_value=k.Response(status_code=200, data={})) as get:
			k.check_connectivity(self.cfg)
		self.assertEqual(get.call_args.kwargs["attempts"], 1)


def _every_item_is_nova_glow(test):
	"""Plan rows here name items that are not in the database; let all of them through."""
	patcher = patch.object(k, "nova_glow_items", side_effect=lambda codes: {c for c in codes if c})
	patcher.start()
	test.addCleanup(patcher.stop)


class TestRowSelection(unittest.TestCase):
	def setUp(self):
		_every_item_is_nova_glow(self)

	def _plan(self, rows):
		return frappe._dict(name="MP-0001", manufacturing_plan_table=[frappe._dict(r) for r in rows])

	def test_a_subcontracting_row_that_is_not_nova_glow_sends_nothing(self):
		"""Not the item, and not its BOMs - a BOM whose item never arrived belongs to nothing."""
		with patch.object(k, "nova_glow_items", return_value={"I-1"}):
			items, boms, copy_boms = k.collect_plan_records(
				self._plan(
					[
						{"item_code": "I-1", "manufacturing_bom": "B-1", "subcontracting": 1},
						{"item_code": "I-2", "manufacturing_bom": "B-2", "copy_bom": "B-C", "subcontracting": 1},
					]
				)
			)
		self.assertEqual((items, boms, copy_boms), (["I-1"], ["B-1"], {}))

	def test_only_subcontracting_rows(self):
		items, boms = k.collect_records(
			self._plan(
				[
					{"item_code": "I-1", "manufacturing_bom": "B-1", "subcontracting": 1},
					{"item_code": "I-2", "manufacturing_bom": "B-2", "subcontracting": 0},
				]
			)
		)
		self.assertEqual((items, boms), (["I-1"], ["B-1"]))

	def test_manufacturing_bom_is_used_not_row_bom(self):
		"""row.bom is the Sales Order BOM and must never be selected."""
		items, boms = k.collect_records(
			self._plan([{"item_code": "I-1", "bom": "SO-BOM", "manufacturing_bom": "MFG", "subcontracting": 1}])
		)
		self.assertEqual(boms, ["MFG"])

	def test_duplicates_collapse(self):
		row = {"item_code": "I-1", "manufacturing_bom": "B-1", "subcontracting": 1}
		items, boms = k.collect_records(self._plan([row, dict(row)]))
		self.assertEqual((items, boms), (["I-1"], ["B-1"]))

	def test_the_copy_bom_travels_with_its_item(self):
		items, boms, copy_boms = k.collect_plan_records(
			self._plan(
				[{"item_code": "I-1", "manufacturing_bom": "B-1", "copy_bom": "B-C", "subcontracting": 1}]
			)
		)
		self.assertEqual(boms, ["B-1", "B-C"])
		self.assertEqual(copy_boms, {"I-1": "B-C"})

	def test_the_prefill_collects_the_copy_bom_too(self):
		"""A backfill must send what the submit would have; it used to read two columns."""
		plans = ["MP-1"]
		rows = [
			frappe._dict(
				parent="MP-1", idx=1, item_code="I-1", manufacturing_bom="B-1", copy_bom="B-C", subcontracting=1
			)
		]
		with patch.object(k, "_copy_bom_source_ready", return_value=True), patch.object(
			frappe, "get_all", side_effect=[plans, rows]
		) as get_all:
			_plans, items, boms = k._plan_records()
		self.assertIn("copy_bom", get_all.call_args.kwargs["fields"])
		self.assertEqual((items, boms), (["I-1"], ["B-1", "B-C"]))


class TestNovaGlowItems(unittest.TestCase):
	def test_the_previous_names_of_the_setting_type_still_qualify(self):
		"""This Attribute Value gets renamed - "Close Setting", then "Close", now "Nova Glow".

		A rename of the master does not rewrite the Items already carrying the old value, so
		dropping one has to be a deliberate act, not a silent consequence of a rename.
		"""
		with patch.object(frappe, "get_all", return_value=["I-1"]) as get_all:
			self.assertEqual(k.nova_glow_items(["I-1", "I-2", "I-1", None]), {"I-1"})
		filters = get_all.call_args.kwargs["filters"]
		self.assertEqual(filters["name"], ("in", ["I-1", "I-2"]))
		self.assertEqual(set(filters["setting_type"][1]), {"Nova Glow", "Close", "Close Setting"})

	def test_no_items_asks_nothing(self):
		with patch.object(frappe, "get_all") as get_all:
			self.assertEqual(k.nova_glow_items([None, ""]), set())
		get_all.assert_not_called()


class TestPlanLinked(unittest.TestCase):
	"""The gate for a later change: what a submitted plan sends, and nothing else."""

	def _linked(self, doctype, names, rows, nova_glow, variants=()):
		def get_all(doctype, filters=None, fields=None, pluck=None, **kwargs):
			if doctype == "Item" and "variant_of" in filters:
				return [frappe._dict(name=v, variant_of=t) for v, t in variants if t in filters["variant_of"][1]]
			if doctype == "Item":
				return [n for n in filters["name"][1] if n in nova_glow]
			self.assertEqual(doctype, "Manufacturing Plan Table")
			for key, value in k.SUBCONTRACTED_PLAN_ROWS.items():
				self.assertEqual(filters[key], value)
			column = next(c for c in ("item_code", "manufacturing_bom", "copy_bom") if c in filters)
			hits = [r for r in rows if r.get(column) in filters[column][1]]
			if pluck:
				return [r[pluck] for r in hits]
			return [frappe._dict(item_code=r["item_code"], bom=r[column]) for r in hits]

		with patch.object(frappe, "get_all", side_effect=get_all), patch.object(
			k, "_copy_bom_source_ready", return_value=True
		):
			return k.plan_linked(doctype, names)

	def test_an_item_on_a_nova_glow_subcontracting_row_is_linked(self):
		self.assertEqual(self._linked("Item", ["I-1"], [{"item_code": "I-1"}], {"I-1"}), {"I-1"})

	def test_an_item_whose_row_is_not_nova_glow_is_not_linked(self):
		self.assertEqual(self._linked("Item", ["I-1"], [{"item_code": "I-1"}], set()), set())

	def test_an_item_no_plan_names_is_not_linked(self):
		self.assertEqual(self._linked("Item", ["I-1"], [], {"I-1"}), set())

	def test_a_template_is_linked_through_its_variant(self):
		"""A variant takes its template to KGGK, so the template's later changes follow it."""
		linked = self._linked("Item", ["T-1"], [{"item_code": "V-1"}], {"V-1"}, variants=[("V-1", "T-1")])
		self.assertEqual(linked, {"T-1"})

	def test_a_bom_is_linked_as_a_rows_manufacturing_or_copy_bom(self):
		rows = [
			{"item_code": "I-1", "manufacturing_bom": "B-1", "copy_bom": "B-C"},
			{"item_code": "I-2", "manufacturing_bom": "B-2"},
		]
		linked = self._linked("BOM", ["B-1", "B-C", "B-2", "B-X"], rows, {"I-1"})
		self.assertEqual(linked, {"B-1", "B-C"})

	def test_nothing_asked_asks_nothing(self):
		with patch.object(frappe, "get_all") as get_all:
			self.assertEqual(k.plan_linked("Item", []), set())
		get_all.assert_not_called()


class TestPlanRecordsIsOneQuery(unittest.TestCase):
	def setUp(self):
		_every_item_is_nova_glow(self)

	def test_child_rows_are_fetched_once_not_once_per_plan(self):
		plans = [f"MP-{i}" for i in range(40)]
		rows = [frappe._dict(item_code="I-1", manufacturing_bom="B-1", subcontracting=1)]
		with patch.object(frappe, "get_all", side_effect=[plans, rows]) as get_all:
			out_plans, items, boms = k._plan_records()
		self.assertEqual(get_all.call_count, 2)
		self.assertEqual((out_plans, items, boms), (plans, ["I-1"], ["B-1"]))

	def test_no_plans_asks_nothing_further(self):
		with patch.object(frappe, "get_all", side_effect=[[]]) as get_all:
			self.assertEqual(k._plan_records(), ([], [], []))
		self.assertEqual(get_all.call_count, 1)


class TestSaveAndSubmitNeverRaise(unittest.TestCase):
	"""The whole point of replacing the before_validate hooks."""

	def test_enqueue_failure_does_not_reach_submit(self):
		"""Redis down must not roll back the Manufacturing Plan.

		enqueue_after_commit only defers the handoff - frappe.enqueue still opens redis and
		runs its queue-size check inside the submit transaction.
		"""
		doc = frappe._dict(
			name="MP-0001",
			manufacturing_plan_table=[frappe._dict(item_code="I-1", manufacturing_bom="B-1", subcontracting=1)],
		)
		with patch.object(k, "nova_glow_items", return_value={"I-1"}), patch.object(
			k, "get_sync_config", return_value=(frappe._dict(to_site="x"), None)
		), patch.object(
			k, "enqueue_sync", side_effect=ConnectionError("redis is down")
		) as enqueue:
			k.on_submit(doc)  # must not raise
		enqueue.assert_called_once()

	def test_enqueue_failure_does_not_reach_an_item_save(self):
		doc = frappe._dict(doctype="Item", name="I-1", setting_type="Nova Glow")
		with patch.object(k, "is_sync_enabled", return_value=True), patch.object(
			k, "setting", return_value=1
		), patch.object(
			k, "get_sync_config", return_value=(frappe._dict(to_site="https://t"), None)
		), patch.object(k, "is_on_target", return_value=True), patch.object(
			k, "plan_linked", return_value={"I-1"}
		), patch.object(k, "mark_state"), patch.object(
			k, "enqueue_sync", side_effect=ConnectionError("redis is down")
		) as enqueue:
			k.item_on_update(doc)  # must not raise
		enqueue.assert_called_once()


class TestUpdateEligibility(unittest.TestCase):
	"""Who gets pushed on save, and who is left alone."""

	def setUp(self):
		self.cfg = frappe._dict(to_site="https://kggk.example.com")

	def _save(self, doc, synced=False, enabled=True, sync_updates=1, linked=True):
		with patch.object(k, "is_sync_enabled", return_value=enabled), patch.object(
			k, "setting", return_value=sync_updates
		), patch.object(k, "get_sync_config", return_value=(self.cfg, None)), patch.object(
			k, "is_on_target", return_value=synced
		), patch.object(
			k, "plan_linked", return_value={doc.name} if linked else set()
		), patch.object(
			k, "enqueue_sync"
		) as enqueue, patch.object(
			k, "_queue_probe"
		):
			k._on_master_update(doc)
		return enqueue

	def test_a_nova_glow_item_kggk_has_never_seen_is_not_created_by_a_save(self):
		"""Only a submitted Manufacturing Plan creates a record on KGGK.

		The before_validate hook pushed every Nova Glow Item on its first save, so an Order that
		created a design put it on KGGK before any plan had subcontracted it.
		"""
		doc = frappe._dict(doctype="Item", name="I-1", setting_type="Nova Glow")
		self._save(doc, synced=False).assert_not_called()

	def test_a_nova_glow_item_kggk_already_has_is_updated(self):
		doc = frappe._dict(doctype="Item", name="I-1", setting_type="Nova Glow")
		enqueue = self._save(doc, synced=True)
		enqueue.assert_called_once()
		self.assertEqual(enqueue.call_args.kwargs["items"], ["I-1"])

	def test_an_unclosed_item_kggk_has_never_seen_is_left_alone(self):
		"""A live site holds tens of thousands KGGK has never asked for."""
		doc = frappe._dict(doctype="Item", name="I-1", setting_type="Open")
		self._save(doc, synced=False).assert_not_called()

	def test_a_change_to_a_record_no_plan_links_is_not_sent(self):
		"""On KGGK is not enough: a submitted plan must still link it on a Nova Glow
		subcontracting row. The old save hook put designs there that no plan ever asked for."""
		item = frappe._dict(doctype="Item", name="I-1", setting_type="Nova Glow")
		self._save(item, synced=True, linked=False).assert_not_called()

		bom = frappe._dict(doctype="BOM", name="B-1", setting_type="Nova Glow", bom_type="Template")
		self._save(bom, synced=True, linked=False).assert_not_called()

	def test_a_bom_is_created_only_by_a_plan_and_updated_once_kggk_has_it(self):
		template = frappe._dict(doctype="BOM", name="B-1", setting_type="Nova Glow", bom_type="Template")
		self._save(template, synced=False).assert_not_called()

		enqueue = self._save(template, synced=True)
		enqueue.assert_called_once()
		self.assertEqual(enqueue.call_args.kwargs["boms"], ["B-1"])

	def test_the_switch_stops_it_before_anything_is_read(self):
		doc = frappe._dict(doctype="Item", name="I-1", setting_type="Nova Glow")
		with patch.object(k, "is_sync_enabled", return_value=False), patch.object(
			k, "get_sync_config"
		) as config, patch.object(k, "enqueue_sync") as enqueue:
			k._on_master_update(doc)
		enqueue.assert_not_called()
		# The cheap gate comes first: no field reads, no password decrypt, on every save.
		config.assert_not_called()

	def test_the_inbound_leg_of_a_sync_does_not_push_back(self):
		doc = frappe._dict(doctype="Item", name="I-1", setting_type="Nova Glow")
		frappe.flags.in_kggk_sync = True
		try:
			with patch.object(k, "is_sync_enabled") as enabled, patch.object(k, "enqueue_sync") as enqueue:
				k._on_master_update(doc)
			enqueue.assert_not_called()
			enabled.assert_not_called()
		finally:
			frappe.flags.in_kggk_sync = False

	def test_the_switch_stops_every_save_driven_push(self):
		"""One switch, one meaning: off means a save sends nothing, not even an update."""
		item = frappe._dict(doctype="Item", name="I-1", setting_type="Nova Glow")
		self._save(item, synced=True, sync_updates=0).assert_not_called()

		bom = frappe._dict(doctype="BOM", name="B-1", setting_type="Nova Glow", bom_type="Template")
		self._save(bom, synced=True, sync_updates=0).assert_not_called()

		# And on, it still does its job.
		self._save(item, synced=True, sync_updates=1).assert_called_once()



def _saved(**values):
	"""A real Document, so `get_diff` compares it field by field. Which doctype does not matter."""
	base = {"doctype": "ToDo", "description": "Photoshop", "status": "Open"}
	base.update(values)
	doc = frappe.get_doc(base)
	doc.name = "I-1"
	return doc


class TestSaveWithoutChanges(unittest.TestCase):
	"""KGGK pushes its saves of an Item back here; sending that save on undoes KGGK's edit."""

	def _save(self, doc, state_status="Synced"):
		state = frappe._dict(name="S-1", status=state_status) if state_status else None
		with patch.object(k, "is_sync_enabled", return_value=True), patch.object(
			k, "setting", return_value=1
		), patch.object(
			k, "get_sync_config", return_value=(frappe._dict(to_site="https://kggk.example.com"), None)
		), patch.object(k, "is_on_target", return_value=True), patch.object(
			k, "plan_linked", return_value={doc.name}
		), patch.object(k, "mark_state"), patch.object(k, "enqueue_sync") as enqueue, patch.object(
			frappe.db, "get_value", return_value=state
		), patch.object(frappe.db, "set_value") as set_value:
			k._on_master_update(doc)
		return enqueue, set_value

	def test_a_save_that_changed_nothing_is_not_sent_and_stays_current(self):
		doc = _saved()
		doc._doc_before_save = _saved()
		doc.modified = "2026-12-16 12:13:44.743291"

		enqueue, set_value = self._save(doc)

		enqueue.assert_not_called()
		# Moved to this save, so the hourly reconciler does not send it either.
		set_value.assert_called_once_with(
			k.STATE_DOCTYPE, "S-1", "local_modified", doc.modified, update_modified=False
		)

	def test_a_save_that_changed_a_field_is_sent(self):
		doc = _saved(status="Closed")
		doc._doc_before_save = _saved(status="Open")

		enqueue, set_value = self._save(doc)

		enqueue.assert_called_once()
		set_value.assert_not_called()

	def test_a_record_that_still_owes_kggk_a_version_is_sent_even_unchanged(self):
		"""Saving is how a user asks for a Pending, Partial or Failed record to go again."""
		for status in ("Pending", "Partial", "Failed"):
			doc = _saved()
			doc._doc_before_save = _saved()
			enqueue, set_value = self._save(doc, state_status=status)
			enqueue.assert_called_once()
			set_value.assert_not_called()

	def test_a_doc_with_no_saved_copy_counts_as_changed(self):
		self.assertFalse(k._saved_without_changes(frappe._dict(doctype="Item", name="I-1")))


class TestFieldsSentOnlyWhenChangedHere(unittest.TestCase):
	"""Is Photoshop Images: ticked on GK it ticks on KGGK; unticked on KGGK it stays unticked."""

	SINCE = "2026-12-16 12:11:47"

	def _drop(self, data, local_modified, versions):
		with patch.object(frappe.db, "get_value", return_value=local_modified), patch.object(
			frappe, "get_all", return_value=versions
		) as get_all:
			k.drop_fields_not_changed_here(
				frappe._dict(doctype="Item", name="I-1"), data, "kggk.example.com"
			)
		return get_all

	def test_left_out_when_not_changed_here_since_kggk_last_received_it(self):
		data = {"custom_is_photoshop_images": 1, "item_name": "I-1"}
		get_all = self._drop(data, self.SINCE, versions=[])

		self.assertEqual(data, {"item_name": "I-1"})
		filters = get_all.call_args.kwargs["filters"]
		# The save that was sent writes its own Version a moment later; it must not count.
		self.assertEqual(
			filters["creation"],
			(">", k.add_to_date(self.SINCE, seconds=k.SENT_VERSION_WINDOW_SECONDS)),
		)
		self.assertEqual(filters["data"], ("like", '%"custom_is_photoshop_images"%'))

	def test_sent_when_changed_here_since_kggk_last_received_it(self):
		data = {"custom_is_photoshop_images": 1}
		self._drop(data, self.SINCE, versions=["V-1"])
		self.assertEqual(data, {"custom_is_photoshop_images": 1})

	def test_an_untick_here_is_sent_too(self):
		data = {"custom_is_photoshop_images": 0}
		self._drop(data, self.SINCE, versions=["V-1"])
		self.assertEqual(data, {"custom_is_photoshop_images": 0})

	def test_sent_when_kggk_has_not_received_any_version_yet(self):
		data = {"custom_is_photoshop_images": 1}
		get_all = self._drop(data, None, versions=[])
		self.assertEqual(data, {"custom_is_photoshop_images": 1})
		get_all.assert_not_called()


class _Response(frappe._dict):
	"""Just enough of the API response for the probe: ok / not_found / data / message()."""

	def message(self):
		return self.get("text") or "boom"


def _found(data):
	return _Response(ok=True, not_found=False, data={"data": data})


_NOT_FOUND = _Response(ok=False, not_found=True, data={})
_FAILED = _Response(ok=False, not_found=False, data={}, text="timeout")


class TestHandMadeRecordsOnKggk(unittest.TestCase):
	"""Items and BOMs made by hand on KGGK before the sync went live get their edits too.

	This site has no Sync State row for them, so the save path used to stop at `is_on_target`.
	A plan-linked record without a row is now asked about in the background and, if KGGK holds
	it, adopted and updated. A save still never creates anything on KGGK.
	"""

	def setUp(self):
		self.cfg = frappe._dict(to_site="https://kggk.example.com")

	def _save(self, doc, synced=False, linked=True):
		with patch.object(k, "is_sync_enabled", return_value=True), patch.object(
			k, "setting", return_value=1
		), patch.object(k, "get_sync_config", return_value=(self.cfg, None)), patch.object(
			k, "is_on_target", return_value=synced
		), patch.object(k, "plan_linked", return_value={doc.name} if linked else set()), patch.object(
			k, "enqueue_sync"
		) as enqueue, patch.object(k, "_queue_probe") as probe:
			k._on_master_update(doc)
		return enqueue, probe

	def test_a_plan_linked_record_without_sync_state_is_asked_about_not_pushed(self):
		enqueue, probe = self._save(frappe._dict(doctype="Item", name="I-1"))
		enqueue.assert_not_called()
		probe.assert_called_once_with("Item", "I-1", "kggk.example.com")

	def test_a_record_no_plan_links_is_not_even_asked_about(self):
		enqueue, probe = self._save(frappe._dict(doctype="Item", name="I-1"), linked=False)
		enqueue.assert_not_called()
		probe.assert_not_called()

	def test_a_record_kggk_already_has_takes_the_normal_path(self):
		with patch.object(k, "mark_state"):
			enqueue, probe = self._save(frappe._dict(doctype="BOM", name="B-1"), synced=True)
		probe.assert_not_called()
		self.assertEqual(enqueue.call_args.kwargs["boms"], ["B-1"])

	def test_a_recent_not_there_answer_is_not_asked_again(self):
		with patch.object(k.frappe, "cache") as cache, patch.object(k, "_dispatch") as dispatch:
			cache.return_value.get_value.return_value = 1
			k._queue_probe("Item", "I-1", "kggk.example.com")
			dispatch.assert_not_called()

			cache.return_value.get_value.return_value = None
			k._queue_probe("Item", "I-1", "kggk.example.com")
		self.assertEqual(dispatch.call_args.kwargs["method"], k.PROBE_METHOD)
		self.assertEqual(dispatch.call_args.kwargs["job_id"], "kggk_probe::Item::I-1")

	def _probe(self, doctype, name, identity=None, by_name=_NOT_FOUND, adopted=None, our_bom_item=None):
		with ExitStack() as stack:
			stack.enter_context(patch.object(k, "get_sync_config", return_value=(self.cfg, None)))
			stack.enter_context(patch.object(k, "is_on_target", return_value=False))
			stack.enter_context(patch.object(k, "lookup_by_identity", return_value=identity))
			get = stack.enter_context(patch.object(k, "api_get", return_value=by_name))
			adopt = stack.enter_context(patch.object(k, "_adopt_same_named", return_value=adopted))
			mark = stack.enter_context(patch.object(k, "mark_state"))
			enqueue = stack.enter_context(patch.object(k, "enqueue_sync"))
			cache = stack.enter_context(patch.object(k.frappe, "cache"))
			stack.enter_context(patch.object(k, "log_skip"))
			stack.enter_context(patch.object(k.frappe.db, "get_value", return_value=our_bom_item))
			k.adopt_and_update(doctype, name)
		return frappe._dict(api=get, adopt=adopt, mark=mark, enqueue=enqueue, cache=cache)

	def test_a_record_an_earlier_run_sent_is_found_by_identity_and_updated(self):
		r = self._probe("Item", "I-1", identity="I-1")
		r.api.assert_not_called()
		r.adopt.assert_not_called()
		r.mark.assert_called_once_with("Item", "I-1", "Pending", "kggk.example.com", target_name="I-1")
		self.assertEqual(r.enqueue.call_args.kwargs["items"], ["I-1"])
		self.assertEqual(r.enqueue.call_args.kwargs["trigger"], "Item Update")

	def test_a_hand_made_item_with_the_same_name_is_adopted_and_updated(self):
		r = self._probe("Item", "I-1", by_name=_found({"name": "I-1"}), adopted="I-1")
		r.adopt.assert_called_once_with(self.cfg, "Item", "I-1")
		r.mark.assert_called_once_with("Item", "I-1", "Pending", "kggk.example.com", target_name="I-1")
		self.assertEqual(r.enqueue.call_args.kwargs["items"], ["I-1"])

	def test_a_hand_made_bom_for_the_same_item_is_adopted_and_updated(self):
		r = self._probe(
			"BOM", "BOM-I-1-001", by_name=_found({"name": "BOM-I-1-001", "item": "I-1"}),
			adopted="BOM-I-1-001", our_bom_item="I-1",
		)
		r.adopt.assert_called_once_with(self.cfg, "BOM", "BOM-I-1-001")
		self.assertEqual(r.enqueue.call_args.kwargs["boms"], ["BOM-I-1-001"])

	def test_a_same_named_bom_for_another_item_is_left_alone(self):
		"""BOM names are numbered per site: KGGK's BOM-I-1-001 can be a different BOM."""
		r = self._probe(
			"BOM", "BOM-I-1-001", by_name=_found({"name": "BOM-I-1-001", "item": "OTHER"}),
			adopted="BOM-I-1-001", our_bom_item="I-1",
		)
		r.adopt.assert_not_called()
		r.mark.assert_not_called()
		r.enqueue.assert_not_called()

	def test_a_record_kggk_does_not_have_is_never_created_and_is_remembered(self):
		r = self._probe("Item", "I-1", by_name=_NOT_FOUND)
		r.adopt.assert_not_called()
		r.mark.assert_not_called()
		r.enqueue.assert_not_called()
		r.cache.return_value.set_value.assert_called_once_with(
			"kggk_sync::absent::kggk.example.com::Item::I-1", 1, expires_in_sec=k.ABSENT_TTL
		)

	def test_a_failed_question_neither_creates_nor_remembers_absence(self):
		for identity, by_name in ((k._LOOKUP_FAILED, _NOT_FOUND), (None, _FAILED)):
			r = self._probe("Item", "I-1", identity=identity, by_name=by_name)
			r.adopt.assert_not_called()
			r.enqueue.assert_not_called()
			r.cache.return_value.set_value.assert_not_called()

	def test_a_same_named_record_another_site_claims_is_not_updated(self):
		r = self._probe("Item", "I-1", by_name=_found({"name": "I-1"}), adopted=None)
		r.mark.assert_not_called()
		r.enqueue.assert_not_called()

	def test_the_probe_never_raises(self):
		with patch.object(k, "get_sync_config", side_effect=RuntimeError("redis down")):
			k.adopt_and_update("Item", "I-1")

class TestDeferredRelink(unittest.TestCase):
	"""Item.master_bom: dropped on the way out, and until now never put back."""

	def setUp(self):
		self.cfg = frappe._dict(to_site="https://t", headers={})
		self.run = _run(config=self.cfg)

	def test_a_dropped_link_is_remembered(self):
		doc = frappe._dict(doctype="Item", name="I-1")
		data = {"master_bom": "B-1", "item_group": "G-1"}
		with patch.object(k, "link_fields", return_value={"master_bom": ("BOM", False)}), patch.object(
			k, "_link_exists", return_value=False
		):
			blocking = k._strip_missing_links(self.cfg, doc, data, self.run, {})
		self.assertEqual(blocking, [])
		self.assertNotIn("master_bom", data)
		self.assertEqual(self.run.deferred, [("Item", "I-1", "master_bom", "B-1", "BOM")])

	def test_an_essential_link_blocks_instead_of_being_deferred(self):
		"""A BOM without its item is not a lesser BOM, it is a broken one."""
		doc = frappe._dict(doctype="BOM", name="B-1")
		data = {"item": "I-1"}
		with patch.object(k, "link_fields", return_value={"item": ("Item", True)}), patch.object(
			k, "_link_exists", return_value=False
		):
			blocking = k._strip_missing_links(self.cfg, doc, data, self.run, {})
		self.assertTrue(blocking)
		self.assertEqual(self.run.deferred, [])

	def test_the_link_is_put_back_once_the_bom_arrives(self):
		self.run.deferred = [("Item", "I-1", "master_bom", "B-1", "BOM")]
		with patch.object(k, "api_exists_many", return_value={"B-1": True}), patch.object(
			k, "target_name_if_known", side_effect=lambda dt, n, t: n
		), patch.object(k, "set_state_status"), patch.object(
			k, "api_put", return_value=k.Response(status_code=200)
		) as put:
			k._apply_deferred_links(self.cfg, self.run)

		# A one-key patch, not a re-push of the whole record.
		self.assertEqual(put.call_args.kwargs["json"], {"master_bom": "B-1"})
		self.assertEqual(self.run.deferred, [])

	def test_two_recovered_fields_on_one_record_cost_one_call(self):
		self.run.deferred = [
			("Item", "I-1", "master_bom", "B-1", "BOM"),
			("Item", "I-1", "other_bom", "B-2", "BOM"),
		]
		with patch.object(k, "api_exists_many", return_value={"B-1": True, "B-2": True}), patch.object(
			k, "target_name_if_known", side_effect=lambda dt, n, t: n
		), patch.object(k, "set_state_status"), patch.object(
			k, "api_put", return_value=k.Response(status_code=200)
		) as put:
			k._apply_deferred_links(self.cfg, self.run)
		self.assertEqual(put.call_count, 1)

	def test_what_is_still_missing_is_carried_to_the_next_chunk(self):
		self.run.deferred = [("Item", "I-1", "master_bom", "B-1", "BOM")]
		# The relink pass asks the target by identity for a BOM it has no mapping for; without
		# this the test dials out to `https://t` for real.
		with patch.object(k, "api_exists_many", return_value={"B-1": False}), patch.object(
			k, "target_name_if_known", return_value="B-1"
		), patch.object(k, "api_put") as put:
			k._apply_deferred_links(self.cfg, self.run)
		put.assert_not_called()
		self.assertEqual(len(self.run.deferred), 1)

	def test_a_failed_relink_requeues_the_source_name_not_the_targets(self):
		"""B-SOURCE is called B-TARGET over there. Requeueing B-TARGET makes the next attempt
		look up the target's name as if it were ours, and it never resolves."""
		self.run.deferred = [("Item", "I-1", "master_bom", "B-SOURCE", "BOM")]
		names = {"B-SOURCE": "B-TARGET", "I-1": "I-1"}
		with patch.object(
			k, "target_name_if_known", side_effect=lambda dt, n, t: names.get(n)
		), patch.object(k, "api_exists_many", return_value={"B-TARGET": True}), patch.object(
			k, "set_state_status"
		), patch.object(k, "api_put", return_value=k.Response(status_code=503)) as put:
			k._apply_deferred_links(self.cfg, self.run)
		self.assertEqual(put.call_args.kwargs["json"], {"master_bom": "B-TARGET"})
		self.assertEqual(self.run.deferred, [("Item", "I-1", "master_bom", "B-SOURCE", "BOM")])

		# ...and the next attempt, after the outage, resolves it.
		with patch.object(
			k, "target_name_if_known", side_effect=lambda dt, n, t: names.get(n)
		), patch.object(k, "api_exists_many", return_value={"B-TARGET": True}), patch.object(
			k, "set_state_status"
		), patch.object(k, "api_put", return_value=k.Response(status_code=200)) as put:
			k._apply_deferred_links(self.cfg, self.run)
		self.assertEqual(put.call_args.kwargs["json"], {"master_bom": "B-TARGET"})
		self.assertEqual(self.run.deferred, [])

	def test_a_dynamic_link_comes_back_with_its_doctype(self):
		"""It was dropped as a pair; re-applying only the docname leaves nothing to resolve
		it against."""
		self.run.deferred = [("BOM", "B-1", "custom_creation_docname", "B-0", "BOM")]
		with patch.object(
			k, "dynamic_link_fields",
			return_value={"custom_creation_docname": "custom_creation_doctype"},
		), patch.object(k, "target_name_if_known", side_effect=lambda dt, n, t: n), patch.object(
			k, "api_exists_many", return_value={"B-0": True}
		), patch.object(k, "set_state_status"), patch.object(
			k, "api_put", return_value=k.Response(status_code=200)
		) as put:
			k._apply_deferred_links(self.cfg, self.run)
		self.assertEqual(
			put.call_args.kwargs["json"],
			{"custom_creation_docname": "B-0", "custom_creation_doctype": "BOM"},
		)

	def test_deferred_links_survive_a_chunk_boundary(self):
		"""The item is in chunk 1 and its BOM in chunk 3; both must still be linked."""
		first = _run(config=self.cfg)
		first.defer_link("Item", "I-1", "master_bom", "B-1", "BOM")
		second = _run(config=self.cfg, deferred=first.deferred)
		self.assertEqual(second.deferred, [("Item", "I-1", "master_bom", "B-1", "BOM")])


class TestDynamicLinks(unittest.TestCase):
	"""BOM.custom_creation_docname points at the Manufacturing Plan that built the BOM.

	Plans are never copied to the target, so every plan-triggered BOM used to be rejected whole
	with `LinkValidationError: Could not find Creation Docname`. A Dynamic Link names its
	doctype in a sibling field rather than in the schema, which is why `link_fields` could not
	see it.
	"""

	def setUp(self):
		self.cfg = frappe._dict(to_site="https://t", headers={})
		self.run = _run(config=self.cfg)
		self.doc = frappe._dict(
			doctype="BOM",
			name="B-1",
			custom_creation_doctype="Manufacturing Plan",
			custom_creation_docname="MP-1",
		)
		self.data = {
			"item": "I-1",
			"custom_creation_doctype": "Manufacturing Plan",
			"custom_creation_docname": "MP-1",
		}

	def _strip(self, found=False):
		with patch.object(k, "link_fields", return_value={}), patch.object(
			k, "dynamic_link_fields", return_value={"custom_creation_docname": "custom_creation_doctype"}
		), patch.object(k, "_link_exists", return_value=found):
			return k._strip_missing_links(self.cfg, self.doc, self.data, self.run, {})

	def test_a_plan_the_target_does_not_have_drops_the_pair_instead_of_failing_the_bom(self):
		blocking = self._strip()
		self.assertEqual(blocking, [])
		self.assertNotIn("custom_creation_docname", self.data)
		self.assertNotIn("custom_creation_doctype", self.data)
		self.assertIn("LINK-MISSING", "\n".join(self.run.problems))

	def test_a_doctype_that_is_never_pushed_is_not_deferred(self):
		"""Deferring it would park the BOM at Partial for ever and give the hourly reconciler
		a record it can never finish."""
		self._strip()
		self.assertEqual(self.run.deferred, [])
		self.assertIn("never copied to the target", "\n".join(self.run.problems))

	def test_a_link_the_target_does_have_is_left_alone(self):
		self._strip(found=True)
		self.assertEqual(self.data["custom_creation_docname"], "MP-1")
		self.assertEqual(self.data["custom_creation_doctype"], "Manufacturing Plan")
		self.assertEqual(self.run.problems, [])

	def test_a_doctype_the_target_does_not_have_at_all_costs_one_call(self):
		"""A dynamic link's value differs per record, so the per-record answer cannot be
		cached. The doctype answer can, and settles every record at once."""
		cache = {}
		with patch.object(k, "link_fields", return_value={}), patch.object(
			k, "dynamic_link_fields", return_value={"custom_creation_docname": "custom_creation_doctype"}
		), patch.object(k, "api_exists", return_value=False) as exists:
			for name in ("B-1", "B-2", "B-3"):
				k._strip_missing_links(
					self.cfg,
					frappe._dict(
						doctype="BOM",
						name=name,
						custom_creation_doctype="Manufacturing Plan",
						custom_creation_docname=f"MP-{name}",
					),
					{"custom_creation_doctype": "Manufacturing Plan", "custom_creation_docname": f"MP-{name}"},
					self.run,
					cache,
				)

		self.assertEqual(exists.call_count, 1)
		self.assertEqual(exists.call_args.args[1:], ("DocType", "Manufacturing Plan"))

	def test_a_blank_doctype_half_is_not_checked(self):
		"""Frappe does not validate a dynamic link with no doctype, so neither do we."""
		self.doc.custom_creation_doctype = None
		self.data.pop("custom_creation_doctype")
		with patch.object(k, "link_fields", return_value={}), patch.object(
			k, "dynamic_link_fields", return_value={"custom_creation_docname": "custom_creation_doctype"}
		), patch.object(k, "_link_exists") as exists:
			k._strip_missing_links(self.cfg, self.doc, self.data, self.run, {})
		exists.assert_not_called()
		self.assertEqual(self.data["custom_creation_docname"], "MP-1")


class TestTaxTemplateRemap(unittest.TestCase):
	"""An Item's tax templates carry the company suffix: GST 12% - GEPL here, GST 12% - KGJPL there.

	They used to cross unchanged, so the target either refused the Item or kept a template for
	a company it is not.
	"""

	def _translate(self, value, abbr="KGJPL", company="Gurukrupa", source_abbr="GEPL", options="Item Tax Template"):
		with patch.object(k, "target_company_abbr", return_value=abbr), patch.object(
			frappe,
			"get_cached_value",
			side_effect=lambda doctype, name, field: company if doctype == "Item Tax Template" else source_abbr,
		):
			return k.translate_tax_template("Link", options, value)

	def test_the_source_suffix_becomes_the_targets(self):
		self.assertEqual(self._translate("GST 12% - GEPL"), "GST 12% - KGJPL")

	def test_a_name_already_on_the_target_suffix_is_unchanged(self):
		self.assertEqual(self._translate("GST 12% - KGJPL", source_abbr="KGJPL"), "GST 12% - KGJPL")

	def test_nothing_is_renamed_until_a_target_abbr_is_set(self):
		self.assertEqual(self._translate("GST 12% - GEPL", abbr=None), "GST 12% - GEPL")

	def test_a_name_without_its_companys_suffix_is_unchanged(self):
		self.assertEqual(self._translate("Custom Template"), "Custom Template")

	def test_only_item_tax_template_links_are_touched(self):
		self.assertEqual(self._translate("Gurukrupa - GEPL", options="Company"), "Gurukrupa - GEPL")

	def test_the_suffix_is_only_replaced_at_the_end(self):
		self.assertEqual(self._translate("GEPL - GEPL"), "GEPL - KGJPL")


class TestTargetSchemaFailuresAreReported(unittest.TestCase):
	"""Every route to `None` must say so - a silent one looks like a clean run."""

	def setUp(self):
		self.run = _run(config=frappe._dict(to_site="https://t", from_site="https://f"))
		self.cfg = frappe._dict(to_site="https://t", headers={})
		# The cache key carries the target host, so repointing To Site cannot serve the
		# previous target's schema. Clear the key this test will actually use.
		frappe.cache().delete_value("kggk_target_fields::t::Item")

	tearDown = setUp

	def _kinds(self):
		return [p.split("|")[0].strip() for p in self.run.problems]

	def test_doctype_get_failure_is_reported(self):
		with patch(f"{MOD}.api_get", return_value=k.Response(status_code=500, text="nope")):
			self.assertIsNone(k.get_target_fields(self.cfg, "Item", run=self.run))
		self.assertIn("SCHEMA-UNKNOWN", self._kinds())

	def test_doctype_with_no_fields_is_reported(self):
		empty = k.Response(status_code=200, data={"data": {"fields": []}})
		with patch(f"{MOD}.api_get", return_value=empty):
			self.assertIsNone(k.get_target_fields(self.cfg, "Item", run=self.run))
		self.assertIn("SCHEMA-UNKNOWN", self._kinds())

	def test_custom_field_failure_is_a_failure_not_a_partial_answer(self):
		"""Standard fields known, custom ones not, would be a confident wrong answer."""
		ok = k.Response(status_code=200, data={"data": {"fields": [{"fieldname": "item_code"}]}})
		bad = k.Response(status_code=403, text="forbidden")
		with patch(f"{MOD}.api_get", side_effect=[ok, bad]):
			self.assertIsNone(k.get_target_fields(self.cfg, "Item", run=self.run))
		self.assertIn("SCHEMA-UNKNOWN", self._kinds())

	def test_success_returns_union(self):
		ok = k.Response(status_code=200, data={"data": {"fields": [{"fieldname": "item_code"}]}})
		custom = k.Response(status_code=200, data={"data": [{"fieldname": "custom_thing"}]})
		setters = k.Response(status_code=200, data={"data": []})
		with patch(f"{MOD}.api_get", side_effect=[ok, custom, setters]):
			fields = k.get_target_fields(self.cfg, "Item", run=self.run)
		self.assertLessEqual({"item_code", "custom_thing"}, fields)
		self.assertEqual(self.run.problems, [])

	def test_reported_once_per_doctype(self):
		with patch(f"{MOD}.api_get", return_value=k.Response(status_code=500)):
			k.get_target_fields(self.cfg, "Item", run=self.run)
			k.get_target_fields(self.cfg, "Item", run=self.run)
		self.assertEqual(len(self.run.problems), 1)

	def test_the_cache_is_scoped_to_the_target(self):
		"""Repointing To Site must not serve the old target's field list."""
		ok = k.Response(status_code=200, data={"data": {"fields": [{"fieldname": "item_code"}]}})
		custom = k.Response(status_code=200, data={"data": []})
		setters = k.Response(status_code=200, data={"data": []})
		with patch(f"{MOD}.api_get", side_effect=[ok, custom, setters]):
			k.get_target_fields(self.cfg, "Item", run=self.run)
		self.assertIsNotNone(
			frappe.cache().get_value("kggk_target_fields::t::Item", expires=True)
		)

	def test_the_schema_is_fetched_once_not_once_per_record(self):
		"""`push_item` asks per record. Without a working cache that is two round trips
		to the target for every item in the run."""
		ok = k.Response(status_code=200, data={"data": {"fields": [{"fieldname": "item_code"}]}})
		custom = k.Response(status_code=200, data={"data": []})
		setters = k.Response(status_code=200, data={"data": []})
		with patch(f"{MOD}.api_get", side_effect=[ok, custom, setters]) as get:
			k.get_target_fields(self.cfg, "Item", run=self.run)
			second = k.get_target_fields(self.cfg, "Item", run=self.run)
		# DocType, Custom Field and Property Setter - once between the two calls.
		self.assertEqual(get.call_count, 3)
		self.assertIn("item_code", second)


class _Chunk:
	"""Drives `sync_records` with every boundary patched, and records what it re-enqueued."""

	def __init__(
		self,
		test,
		items=(),
		boms=(),
		clock=None,
		enqueue_error=None,
		push=None,
		copy_boms=None,
		chunk_index=0,
		fence_at=None,
	):
		self.test = test
		self.copy_boms = copy_boms
		self.chunk_index = chunk_index
		self.rows = []
		self.items = list(items)
		self.boms = list(boms)
		self.pushed = []
		self.enqueued = None
		self._clock = clock
		self._enqueue_error = enqueue_error
		self._push = push
		# The record whose push finds the run handed to a newer worker.
		self._fence_at = fence_at

	def _tick(self):
		"""`time.monotonic` values the chunk will see, then a value past any deadline."""
		return next(self._clock) if self._clock else 0

	def _push_item(self, code, cfg, run, seen=None):
		return self._record(code, run, "items_synced")

	def _push_bom(self, name, cfg, run):
		return self._record(name, run, "boms_synced")

	def _record(self, name, run, counter):
		self.pushed.append(name)
		if name == self._fence_at:
			# What `SyncRun._superseded` does when a flush finds a newer generation on the log.
			run.fenced = True
		if self._push:
			# Before the counter moves: a record that was killed did not sync.
			self._push(name)
		setattr(run, counter, getattr(run, counter) + 1)
		return True

	def _enqueue(self, *args, **kwargs):
		if self._enqueue_error:
			raise self._enqueue_error
		self.enqueued = kwargs

	def run(self):
		stack = ExitStack()
		p = stack.enter_context
		p(patch(f"{MOD}.get_sync_config", return_value=(_settings(fingerprint="f"), "")))
		p(patch(f"{MOD}._wrong_target", return_value=None))
		p(patch(f"{MOD}.verify_target_company", return_value=(True, "")))
		p(patch(f"{MOD}.copy_bom_map", return_value={}))
		p(patch(f"{MOD}._apply_deferred_links"))
		p(patch(f"{MOD}.push_item", side_effect=self._push_item))
		p(patch(f"{MOD}.push_bom", side_effect=self._push_bom))
		p(patch(f"{MOD}.time.monotonic", side_effect=lambda: self._tick()))
		p(patch("frappe.enqueue", side_effect=self._enqueue))
		p(patch.object(frappe.db, "savepoint"))
		p(patch.object(frappe.db, "rollback"))
		p(patch.object(frappe.db, "commit"))
		self.closed = []
		p(patch.object(
			k.SyncRun, "finish",
			autospec=True,
			side_effect=lambda run, status=None: self.closed.append(status or "auto") or (status or "auto"),
		))
		p(patch.object(k.SyncRun, "flush"))
		p(patch.object(k.SyncRun, "report"))
		p(patch.object(
			k.SyncRun, "row",
			autospec=True,
			side_effect=lambda run, doctype, name, status, message="", action="": self.rows.append(
				(doctype, name, status)
			),
		))
		p(patch(f"{MOD}.mark_state"))
		with stack:
			return k.sync_records(
				items=self.items,
				boms=self.boms,
				log_name="LOG-1",
				copy_boms=self.copy_boms,
				chunk_index=self.chunk_index,
			)


class TestChunkBudget(unittest.TestCase):
	"""A chunk is fifty records by count, which is not the same as fifty records by time.

	One that outruns `JOB_TIMEOUT` is killed by RQ where it stands, and a killed chunk cannot
	close its own log.
	"""

	def test_a_chunk_inside_its_budget_does_it_all_in_one_go(self):
		chunk = _Chunk(self, items=["I-1", "I-2"], boms=["B-1"], clock=iter([0] * 20))
		chunk.run()
		self.assertEqual(chunk.pushed, ["I-1", "I-2", "B-1"])
		self.assertIsNone(chunk.enqueued)

	def test_the_unpushed_tail_is_handed_to_the_next_chunk(self):
		# Time passes only after the first item.
		clock = iter([0, 0, 10**6, 10**6, 10**6])
		chunk = _Chunk(self, items=["I-1", "I-2", "I-3"], boms=["B-1"], clock=clock)
		chunk.run()

		self.assertEqual(chunk.pushed, ["I-1"])
		self.assertEqual(chunk.enqueued["items"], ["I-2", "I-3"])

	def test_the_boms_go_with_it_when_the_items_run_out_of_time(self):
		"""Every BOM in the batch waits on an item this chunk did not reach; pushing them now
		would fail them all for a reason the next chunk is about to fix."""
		clock = iter([0, 0, 10**6, 10**6, 10**6])
		chunk = _Chunk(self, items=["I-1", "I-2"], boms=["B-1", "B-2"], clock=clock)
		chunk.run()

		self.assertNotIn("B-1", chunk.pushed)
		self.assertEqual(chunk.enqueued["boms"], ["B-1", "B-2"])

	def test_a_budget_stop_in_the_bom_loop_keeps_the_items_done(self):
		# Ticks: the deadline, item 1, BOM 1, then past the budget.
		clock = iter([0, 0, 0, 10**6, 10**6])
		chunk = _Chunk(self, items=["I-1"], boms=["B-1", "B-2"], clock=clock)
		chunk.run()

		self.assertEqual(chunk.pushed, ["I-1", "B-1"])
		self.assertEqual(chunk.enqueued["items"], [])
		self.assertEqual(chunk.enqueued["boms"], ["B-2"])

	def test_the_run_is_not_closed_when_it_hands_over(self):
		"""It is still going, in another job. Closing it here is what would lose the rest."""
		clock = iter([0, 0, 10**6, 10**6, 10**6])
		chunk = _Chunk(self, items=["I-1", "I-2"], boms=[], clock=clock)
		result = chunk.run()
		self.assertEqual(result["status"], "Running")
		self.assertEqual(chunk.closed, [])


class TestAKilledChunkClosesItsLog(unittest.TestCase):
	"""`flush()` writes counters and progress but not status - see `if status:` in `flush`.

	So the recovery path used to leave the log at Running for ever, which no reaper under half
	an hour helps with and no Retry button reaches, because `retry_log` refuses a running log.
	"""

	def _killed(self, at):
		"""RQ's JobTimeoutException is not an Exception, so it escapes the per-record except."""

		def _boom(name):
			if name == at:
				raise BaseException("job exceeded maximum timeout value")

		return _boom

	def test_a_kill_after_some_records_closes_the_log_partially_completed(self):
		chunk = _Chunk(self, items=["I-1", "I-2"], boms=[], push=self._killed("I-2"))
		with self.assertRaises(BaseException):
			chunk.run()
		self.assertEqual(chunk.closed, [k.STATUS_PARTIAL])

	def test_a_kill_before_anything_landed_closes_the_log_failed(self):
		chunk = _Chunk(self, items=["I-1"], boms=[], push=self._killed("I-1"))
		with self.assertRaises(BaseException):
			chunk.run()
		self.assertEqual(chunk.closed, [k.STATUS_FAILED])


class TestASupersededChunkLeavesTheLogAlone(unittest.TestCase):
	"""R17. A worker fenced mid-chunk returns "Superseded" before its loops complete.

	The newer worker owns the log from then on. The killed-chunk cleanup used to run anyway and
	mark that still-running log ABORTED and Failed/Partially Completed.
	"""

	def _run_capturing_problems(self, chunk):
		kinds = []
		with patch.object(
			k.SyncRun,
			"problem",
			autospec=True,
			side_effect=lambda run, kind, *a, **kw: kinds.append(kind),
		):
			try:
				result = chunk.run()
			except BaseException as exc:
				result = exc
		return result, kinds

	def test_a_worker_fenced_in_the_item_loop_does_not_close_the_log(self):
		chunk = _Chunk(self, items=["I-1", "I-2"], boms=["B-1"], fence_at="I-1")
		result, kinds = self._run_capturing_problems(chunk)

		self.assertEqual(result, {"status": "Superseded"})
		self.assertEqual(chunk.pushed, ["I-1"])
		self.assertEqual(chunk.closed, [])
		self.assertNotIn("ABORTED", kinds)

	def test_a_worker_fenced_in_the_bom_loop_does_not_close_the_log(self):
		chunk = _Chunk(self, items=["I-1"], boms=["B-1", "B-2"], fence_at="B-1")
		result, kinds = self._run_capturing_problems(chunk)

		self.assertEqual(result, {"status": "Superseded"})
		self.assertEqual(chunk.closed, [])
		self.assertNotIn("ABORTED", kinds)

	def test_a_fenced_worker_that_is_then_killed_does_not_close_the_log_either(self):
		def _boom(name):
			raise BaseException("job exceeded maximum timeout value")

		chunk = _Chunk(self, items=["I-1"], boms=[], fence_at="I-1", push=_boom)
		result, kinds = self._run_capturing_problems(chunk)

		self.assertIsInstance(result, BaseException)
		self.assertEqual(chunk.closed, [])
		self.assertNotIn("ABORTED", kinds)

	def test_an_unfenced_kill_still_closes_the_log(self):
		"""The guard is for the fenced case only; a plain kill must still close its run."""

		def _boom(name):
			raise BaseException("job exceeded maximum timeout value")

		chunk = _Chunk(self, items=["I-1"], boms=[], push=_boom)
		result, kinds = self._run_capturing_problems(chunk)

		self.assertEqual(chunk.closed, [k.STATUS_FAILED])
		self.assertIn("ABORTED", kinds)


class TestLostHandoff(unittest.TestCase):
	"""The remainder lives only in the job kwargs - it is never written down."""

	def test_a_failed_continuation_closes_the_run_instead_of_stranding_it(self):
		clock = iter([0, 0, 10**6, 10**6, 10**6])
		chunk = _Chunk(
			self,
			items=["I-1", "I-2"],
			boms=[],
			clock=clock,
			enqueue_error=RuntimeError("redis is gone"),
		)
		result = chunk.run()

		self.assertNotEqual(result["status"], "Running")
		self.assertEqual(chunk.closed, [k.STATUS_PARTIAL])


class TestReaperIsScheduledOnItsOwn(unittest.TestCase):
	"""It was only ever called from `reconcile_changes`, which is `hourly_long` - the very
	queue a stranded run is usually stranded behind."""

	def test_the_reaper_has_its_own_cron_entry(self):
		from gke_customization import hooks

		cron = hooks.scheduler_events.get("cron", {})
		methods = [m for entry in cron.values() for m in entry]
		self.assertIn(
			"gke_customization.gke_order_forms.doc_events.kggk_sync.reap_stale_runs", methods
		)

	def test_it_cannot_be_called_over_http(self):
		"""It rewrites logs with permissions bypassed. Only the scheduler may run it."""
		self.assertNotIn(k.reap_stale_runs, frappe.whitelisted)
		with self.assertRaises(frappe.PermissionError):
			frappe.is_whitelisted(k.reap_stale_runs)

	def test_it_is_not_on_a_long_queue_schedule(self):
		"""Frappe puts a Cron frequency on `default`; anything with "Long" in the frequency
		goes to the queue that is already jammed."""
		from gke_customization import hooks

		for key, entry in hooks.scheduler_events.items():
			if key == "cron":
				continue
			self.assertNotIn(
				"gke_customization.gke_order_forms.doc_events.kggk_sync.reap_stale_runs",
				entry,
			)


class TestReporting(unittest.TestCase):
	def _run_with(self, n):
		run = _run(
			trigger="Manufacturing Plan",
			reference="MP-0001",
			config=frappe._dict(to_site="https://t", from_site="https://f", headers={}),
		)
		for i in range(n):
			run.mismatch("Item", f"I-{i}", "field 'x' does not exist on the target")
		return run

	def test_clean_run_writes_nothing(self):
		with patch(f"{MOD}.api_post") as post:
			self.assertFalse(self._run_with(0).report())
		post.assert_not_called()

	def test_many_problems_become_one_post(self):
		"""Per-record reporting would be hundreds of POSTs at the worst possible moment."""
		run = self._run_with(120)
		with patch(f"{MOD}.api_post", return_value=k.Response(status_code=200)) as post:
			self.assertTrue(run.report())
		self.assertEqual(post.call_count, 1)
		body = post.call_args.kwargs["json"]["error"]
		self.assertIn("I-0", body)
		self.assertIn("I-119", body)

	def test_report_is_capped(self):
		run = self._run_with(400)
		with patch(f"{MOD}.api_post", return_value=k.Response(status_code=200)) as post:
			run.report()
		body = post.call_args.kwargs["json"]["error"]
		self.assertIn("and 200 more", body)
		self.assertLessEqual(len(body), 60_000)

	def test_failed_report_falls_back_locally_without_raising(self):
		run = self._run_with(3)
		with patch(f"{MOD}.api_post", return_value=k.Response(status_code=403, text="denied")), patch(
			"frappe.log_error"
		) as log_error:
			self.assertFalse(run.report())
		self.assertIn("FALLBACK", log_error.call_args.args[0])

	def test_report_never_raises(self):
		run = self._run_with(1)
		with patch(f"{MOD}.api_post", side_effect=RuntimeError("boom")), patch("frappe.log_error"):
			self.assertFalse(run.report())


class _FakeLog:
	"""Just enough of a KGGK Sync Log, and of the database under it, for `flush` to write to.

	`flush` appends rows and updates fields without loading the log, so this stands in at those
	boundaries - row inserts, `set_value`, the savepoint - and keeps the transaction honest: rows
	inserted by a flush that then fails are rolled back with it.
	"""

	def __init__(self):
		self.problems = ""
		self.records = []
		self.status = ""
		self.summary = ""
		self.started_on = None
		self.ended_on = None
		self.progress = 0
		self.check_result = None
		self.flags = frappe._dict()
		self.saves = 0
		self.fail = False
		self._tx = []

	# The document itself, for the few callers that still load it (`_close_prefill`).
	def append(self, _fieldname, row):
		self.records.append(row)

	def set(self, fieldname, value):
		setattr(self, fieldname, value)

	def save(self, **_kwargs):
		self.saves += 1

	# The database boundaries `flush` uses.
	def _insert(self, _log_name, _idx, row):
		self._tx.append(row)

	def _get(self, _doctype, _name, field=None, *args, **kwargs):
		return getattr(self, field, None) if isinstance(field, str) else None

	def _set(self, _doctype, _name, values, *args, **kwargs):
		if self.fail:
			raise RuntimeError("boom")
		for key, value in values.items():
			setattr(self, key, value)

	def _commit(self, *args, **kwargs):
		self.records.extend(self._tx)
		self._tx = []

	def _rollback(self, *args, **kwargs):
		self._tx = []

	def patches(self):
		return [
			patch.object(frappe, "get_doc", return_value=self),
			patch.object(frappe.db, "exists", return_value=True),
			patch.object(frappe.db, "savepoint", side_effect=lambda *_a, **_k: self._rollback()),
			patch.object(frappe.db, "rollback", side_effect=self._rollback),
			patch.object(frappe.db, "commit", side_effect=self._commit),
			patch.object(frappe.db, "get_value", side_effect=self._get),
			patch.object(frappe.db, "set_value", side_effect=self._set),
			patch.object(k, "_insert_log_row", side_effect=self._insert),
			patch.object(k, "_log_row_count", side_effect=lambda _name: len(self.records)),
		]


def _with_log(log):
	stack = ExitStack()
	for patcher in log.patches():
		stack.enter_context(patcher)
	return stack


class TestProblemsAreWrittenOnce(unittest.TestCase):
	"""A chunk flushes several times: after the items, every ten records, and at the end.

	Each flush used to append the whole problem list, so the earliest lines were written once
	per flush. The counters said "1 failed" while the text listed the failure twice, which
	reads exactly like a record having been pushed twice.
	"""

	def setUp(self):
		self.doc = _FakeLog()
		# `_run` defaults to LOG_NEVER, which returns from `flush` before it writes anything.
		self.run = _run(
			config=frappe._dict(to_site="https://t", headers={}),
			log_name="LOG-1",
			log=k.LOG_ALWAYS,
		)

	def _flush(self, *statuses):
		with _with_log(self.doc):
			for status in statuses:
				self.run.flush(status)

	def test_a_problem_seen_by_two_flushes_is_written_once(self):
		self.run.item_failed("I-1", "HTTP 409: DuplicateEntryError")
		self._flush(None, k.STATUS_FAILED)
		self.assertEqual(self.doc.problems.count("I-1"), 1)

	def test_a_problem_raised_after_the_first_flush_is_still_written(self):
		self.run.item_failed("I-1", "nope")
		self._flush(None)
		self.run.bom_failed("B-1", "also nope")
		self._flush(k.STATUS_FAILED)
		self.assertEqual(self.doc.problems.count("I-1"), 1)
		self.assertEqual(self.doc.problems.count("B-1"), 1)

	def test_a_save_that_fails_leaves_the_problems_to_be_written_again(self):
		self.run.item_failed("I-1", "nope")
		self.doc.fail = True
		self._flush(None)

		self.doc = _FakeLog()
		self._flush(k.STATUS_FAILED)
		self.assertEqual(self.doc.problems.count("I-1"), 1)

	def test_report_still_sees_every_problem_after_a_flush(self):
		"""`problems` is the source for the target's Error Log and must not be consumed."""
		self.run.item_failed("I-1", "nope")
		self._flush(None)
		with patch(f"{MOD}.api_post", return_value=k.Response(status_code=200)) as post:
			self.run.report()
		self.assertIn("I-1", post.call_args.kwargs["json"]["error"])


class TestPartialRowsPersist(unittest.TestCase):
	"""An Item that arrives before its BOM is Partial, and the log must be able to say so.

	The row's Select once allowed only Pending/Synced/Failed/Skipped, so the save raised and -
	because the buffer was cleared before the save - the rows it was writing were lost.
	"""

	def setUp(self):
		self.doc = _FakeLog()
		self.run = _run(
			config=frappe._dict(to_site="https://t", headers={}),
			log_name="LOG-1",
			log=k.LOG_ALWAYS,
		)

	def _flush(self, status=None):
		with _with_log(self.doc):
			self.run.flush(status)

	def test_every_status_the_engine_writes_is_a_valid_row_status(self):
		import json
		import os

		path = os.path.join(
			os.path.dirname(k.__file__),
			"..",
			"doctype",
			"kggk_sync_log_record",
			"kggk_sync_log_record.json",
		)
		with open(path, encoding="utf-8") as handle:
			schema = json.load(handle)
		status = next(f for f in schema["fields"] if f["fieldname"] == "status")
		allowed = set(status["options"].split("\n"))
		for value in ("Pending", "Synced", "Partial", "Failed", "Skipped"):
			self.assertIn(value, allowed)

	def test_a_save_that_fails_keeps_its_rows_for_the_next_flush(self):
		self.run.row("Item", "I-1", "Partial", "master_bom waiting for its BOM")
		self.doc.fail = True
		self._flush()
		self.assertEqual(len(self.run.rows), 1)
		self.assertEqual(self.doc.records, [])

		self.doc = _FakeLog()
		self._flush(k.STATUS_PARTIAL)
		self.assertEqual([r["record_name"] for r in self.doc.records], ["I-1"])
		self.assertEqual(self.run.rows, [])

	def test_a_partial_row_survives_a_real_save(self):
		"""Through Frappe's own Select validation, not a fake."""
		if not frappe.db.table_exists(k.LOG_DOCTYPE) or not frappe.db.has_column(k.LOG_DOCTYPE, "generation"):
			self.skipTest("this site's KGGK Sync Log schema predates this change; migrate first")
		status = frappe.get_meta("KGGK Sync Log Record").get_field("status")
		if "Partial" not in (status.options or "").split("\n"):
			self.skipTest("this site's KGGK Sync Log Record schema predates Partial; migrate first")

		with patch.object(frappe.db, "commit"):
			try:
				run = _run(
					config=frappe._dict(to_site="https://t", headers={}),
					log=k.LOG_ALWAYS,
					trigger="Manual",
				)
				run.row("Item", "I-1", "Partial", "master_bom waiting for its BOM")
				run.flush(k.STATUS_PARTIAL)
				saved = frappe.get_all(
					"KGGK Sync Log Record",
					filters={"parent": run.log_name},
					pluck="status",
				)
				self.assertEqual(saved, ["Partial"])
				self.assertEqual(run.rows, [])
			finally:
				frappe.db.rollback()


class TestTheLogIsAppendedNotRewritten(unittest.TestCase):
	"""Each flush used to load the whole log and save it back - quadratic over a large run -
	and the 2,000-row cap counted only the current buffer, which every flush emptied."""

	def setUp(self):
		self.cfg = frappe._dict(to_site="https://t", headers={})

	def _run_on(self, log, counters=None):
		run = _run(config=self.cfg, log_name="LOG-1", log=k.LOG_ALWAYS, counters=counters)
		return run

	def test_the_cap_holds_across_flushes(self):
		log = _FakeLog()
		run = self._run_on(log)
		with patch.object(k, "MAX_LOG_ROWS", 2), _with_log(log):
			for name in ("I-1", "I-2", "I-3"):
				run.row("Item", name, "Synced")
				run.flush()
			run.flush(k.STATUS_COMPLETED)
		self.assertEqual([r["record_name"] for r in log.records], ["I-1", "I-2"])
		self.assertEqual(run.rows_dropped, 1)
		self.assertIn("1 more record(s) not listed", log.summary)

	def test_the_cap_holds_across_chunks(self):
		"""Every continuation builds a new SyncRun; the log it writes to is the same."""
		log = _FakeLog()
		log.records = [{"record_name": "I-1"}, {"record_name": "I-2"}]
		run = self._run_on(log, counters={"rows_dropped": 3})
		with patch.object(k, "MAX_LOG_ROWS", 2), _with_log(log):
			run.row("Item", "I-3", "Synced")
			run.flush(k.STATUS_COMPLETED)
		self.assertEqual(len(log.records), 2)
		self.assertEqual(run.rows_dropped, 4)

	def test_a_flush_never_loads_the_whole_log(self):
		log = _FakeLog()
		run = self._run_on(log)
		run.row("Item", "I-1", "Synced")
		with _with_log(log), patch.object(frappe, "get_doc") as get_doc:
			run.flush(k.STATUS_RUNNING)
		get_doc.assert_not_called()
		self.assertEqual(len(log.records), 1)
		self.assertEqual(log.status, k.STATUS_RUNNING)

	def test_rows_are_appended_to_a_real_log(self):
		if not frappe.db.table_exists(k.LOG_DOCTYPE) or not frappe.db.has_column(k.LOG_DOCTYPE, "generation"):
			self.skipTest("this site's KGGK Sync Log schema predates this change; migrate first")
		with patch.object(frappe.db, "commit"):
			try:
				run = _run(config=self.cfg, log=k.LOG_ALWAYS, trigger="Manual")
				run.items_total = 2
				run.row("Item", "I-1", "Synced")
				run.items_synced = 1
				run.flush()
				run.row("Item", "I-2", "Failed", "nope")
				run.items_failed = 1
				run.flush(k.STATUS_PARTIAL)
				rows = frappe.get_all(
					k.LOG_ROW_DOCTYPE,
					filters={"parent": run.log_name},
					fields=["record_name", "idx"],
					order_by="idx asc",
				)
				self.assertEqual([(r.record_name, r.idx) for r in rows], [("I-1", 1), ("I-2", 2)])
				saved = frappe.db.get_value(
					k.LOG_DOCTYPE, run.log_name, ["status", "items_synced", "items_failed", "progress"], as_dict=True
				)
				self.assertEqual((saved.status, saved.items_synced, saved.items_failed), (k.STATUS_PARTIAL, 1, 1))
				self.assertEqual(saved.progress, 100)
			finally:
				frappe.db.rollback()


class TestCounters(unittest.TestCase):
	def test_counters_carry_forward(self):
		"""Chunk state rides in the job kwargs, and must keep doing so.

		The log document is a projection of a run, not its memory: if a log save fails, a
		DB-authoritative design would restart the next chunk's counters at zero and the
		numbers would quietly lie.
		"""
		first = _run()
		first.item_ok("I-1")
		first.bom_failed("B-1", "nope")
		second = _run(counters=first.counters())
		second.item_ok("I-2")
		self.assertEqual(second.counters()["items_synced"], 2)
		self.assertEqual(second.counters()["boms_failed"], 1)


class TestLogging(unittest.TestCase):
	"""A run's diary must never be able to break the run."""

	def test_a_never_logging_run_does_not_touch_the_database(self):
		with patch.object(frappe, "get_doc") as get_doc:
			run = _run(config=frappe._dict(to_site="https://t"))
			run.mismatch("Item", "I-1", "x")
			run.flush(k.STATUS_COMPLETED)
		get_doc.assert_not_called()

	def test_a_single_record_push_opens_no_log_until_something_fails(self):
		"""One log document per Item save, forever, is not a diary - it is a landfill."""
		with patch.object(k.SyncRun, "_open_log", return_value="LOG-1") as open_log:
			run = k.SyncRun(config=frappe._dict(to_site="https://t"), log=k.LOG_ON_PROBLEM)
			self.assertIsNone(run.log_name)
			open_log.assert_not_called()

			run.item_failed("I-1", "target said no")
			self.assertEqual(run.log_name, "LOG-1")

	def test_rows_are_capped_so_a_huge_run_stays_openable(self):
		run = _run(config=frappe._dict(to_site="https://t"))
		for i in range(k.MAX_LOG_ROWS + 25):
			run.row("Item", f"I-{i}", "Synced")
		self.assertEqual(len(run.rows), k.MAX_LOG_ROWS)
		self.assertEqual(run.rows_dropped, 25)

	def test_a_failing_log_save_does_not_abort_the_run(self):
		run = _run(config=frappe._dict(to_site="https://t"))
		run.log_mode = k.LOG_ALWAYS
		run.log_name = "LOG-1"
		with patch.object(frappe, "get_doc", side_effect=RuntimeError("db is unhappy")):
			run.flush(k.STATUS_COMPLETED)  # must not raise


class TestSyncStateIsNotAFeedbackLoop(unittest.TestCase):
	def test_state_is_never_written_onto_the_record_itself(self):
		"""A field on Item would bump Item.modified, so the reconciler would see it as
		stale, re-push it, write the field again - forever."""
		with patch.object(frappe.db, "get_value", return_value=None), patch.object(
			frappe, "get_doc"
		) as get_doc, patch.object(frappe.db, "set_value") as set_value:
			k.mark_state("Item", "I-1", "Synced", "kggk.example.com")
		set_value.assert_not_called()
		self.assertEqual(get_doc.call_args.args[0]["doctype"], k.STATE_DOCTYPE)

	def test_no_target_means_no_row(self):
		with patch.object(frappe, "get_doc") as get_doc:
			k.mark_state("Item", "I-1", "Synced", "")
		get_doc.assert_not_called()

	def test_a_bookkeeping_failure_is_swallowed(self):
		with patch.object(frappe.db, "get_value", side_effect=RuntimeError("boom")):
			k.mark_state("Item", "I-1", "Synced", "kggk.example.com")  # must not raise


class TestReconciler(unittest.TestCase):
	def test_it_does_nothing_unless_switched_on(self):
		"""Hourly Change Check off: no drift is looked for. The supervisor still runs first - lost
		hand-offs are re-sent whatever this switch says - so it is kept out of this question."""
		with patch.object(k, "setting", return_value=0), patch.object(k, "reap_stale_runs"), patch.object(
			k, "get_sync_config"
		) as config, patch.object(k, "_drifted") as drifted, patch.object(k, "enqueue_sync") as enqueue:
			k.reconcile_changes()
		config.assert_not_called()
		drifted.assert_not_called()
		enqueue.assert_not_called()

	def test_resending_lost_hand_offs_still_obeys_enable_sync(self):
		with patch.object(k, "get_sync_config", return_value=(None, k.SKIP_DISABLED)), patch.object(
			frappe, "get_all"
		) as get_all, patch.object(k, "_safe_enqueue") as enqueue:
			self.assertEqual(k._redispatch_pending(), [])
		get_all.assert_not_called()
		enqueue.assert_not_called()

	def test_it_refuses_when_the_sync_is_not_configured(self):
		with patch.object(k, "setting", return_value=1), patch.object(
			k, "get_sync_config", return_value=(None, "switch is off")
		), patch.object(k, "enqueue_sync") as enqueue:
			k.reconcile_changes()
		enqueue.assert_not_called()

	def test_it_queues_what_drifted(self):
		with patch.object(k, "setting", side_effect=lambda f, d=None: 1 if f == "auto_reconcile" else 200), patch.object(
			k, "get_sync_config", return_value=(frappe._dict(to_site="https://kggk.example.com"), None)
		), patch.object(k, "_drifted", side_effect=[["I-1"], ["B-1"]]), patch.object(
			k, "enqueue_sync"
		) as enqueue:
			k.reconcile_changes()
		enqueue.assert_called_once_with(
			items=["I-1"], boms=["B-1"], trigger="Reconcile", reference=ANY, job_id="kggk_reconcile"
		)

	def test_the_bom_budget_is_what_the_items_left(self):
		"""One pass has a ceiling; items must not be able to spend the BOMs' share twice."""
		captured = []

		def drifted(doctype, target, limit):
			captured.append(limit)
			return ["I-1"] if doctype == "Item" else []

		with patch.object(k, "setting", side_effect=lambda f, d=None: 1 if f == "auto_reconcile" else 200), patch.object(
			k, "get_sync_config", return_value=(frappe._dict(to_site="https://kggk.example.com"), None)
		), patch.object(k, "_drifted", side_effect=drifted), patch.object(k, "enqueue_sync"):
			k.reconcile_changes()
		self.assertEqual(captured, [200, 199])

	def test_drift_counts_only_plan_linked_records_and_limits_after_filtering(self):
		"""Unlinked rows sort first here; limiting before the filter would starve I-3 forever."""
		rows = [("I-1", "2026-01-01"), ("I-2", "2026-01-02"), ("I-3", "2026-01-03"), ("I-4", "2026-01-04")]
		with patch.object(frappe.db, "sql", return_value=rows), patch.object(
			k, "plan_linked", return_value={"I-3", "I-4"}
		) as linked:
			self.assertEqual(k._drifted("Item", "kggk.example.com", 1), ["I-3"])
		linked.assert_called_once_with("Item", ["I-1", "I-2", "I-3", "I-4"])

	def test_drift_pages_past_unlinked_rows_and_stops_at_the_limit(self):
		"""A full page of unlinked rows must not end the pass, and a pass that has its budget
		must not read further pages."""
		pages = [
			[("U-1", "2026-01-01"), ("U-2", "2026-01-01")],
			[("I-1", "2026-01-02"), ("U-3", "2026-01-02")],
			[("I-2", "2026-01-03"), ("I-3", "2026-01-04")],
			[("I-4", "2026-01-05")],
		]
		with patch.object(k, "DRIFT_PAGE_SIZE", 2), patch.object(
			frappe.db, "sql", side_effect=pages
		) as sql, patch.object(k, "plan_linked", side_effect=lambda dt, names: {n for n in names if n.startswith("I")}):
			self.assertEqual(k._drifted("Item", "kggk.example.com", 2), ["I-1", "I-2"])
		self.assertEqual(sql.call_count, 3)
		# Each later page starts strictly after the last row of the one before.
		second = sql.call_args_list[1].args[1]
		self.assertEqual((second["after_modified"], second["after_name"]), ("2026-01-01", "U-2"))

	def test_nothing_drifted_queues_nothing(self):
		with patch.object(k, "setting", side_effect=lambda f, d=None: 1 if f == "auto_reconcile" else 200), patch.object(
			k, "get_sync_config", return_value=(frappe._dict(to_site="https://kggk.example.com"), None)
		), patch.object(k, "_drifted", return_value=[]), patch.object(k, "enqueue_sync") as enqueue:
			k.reconcile_changes()
		enqueue.assert_not_called()


class TestRetry(unittest.TestCase):
	def _log(self, rows, status="Partially Completed"):
		return frappe._dict(
			name="KGGK-SYNC-2026-00001",
			status=status,
			records=[frappe._dict(r) for r in rows],
		)

	def test_only_failed_and_pending_rows_are_retried(self):
		log = self._log(
			[
				{"record_doctype": "Item", "record_name": "I-1", "status": "Failed"},
				{"record_doctype": "Item", "record_name": "I-2", "status": "Synced"},
				{"record_doctype": "BOM", "record_name": "B-1", "status": "Pending"},
			]
		)
		new_log = frappe._dict(name="KGGK-SYNC-2026-00002", insert=lambda **kw: None)
		with patch("frappe.only_for"), patch.object(frappe, "get_doc", side_effect=[log, new_log]), patch.object(
			k, "get_sync_config", return_value=(frappe._dict(to_site="https://t"), None)
		), patch.object(k, "read_manifest", return_value=None), patch.object(k, "enqueue_sync") as enqueue:
			k.retry_log(log.name)

		self.assertEqual(enqueue.call_args.kwargs["items"], ["I-1"])
		self.assertEqual(enqueue.call_args.kwargs["boms"], ["B-1"])

	def test_a_clean_run_has_nothing_to_retry(self):
		log = self._log([{"record_doctype": "Item", "record_name": "I-1", "status": "Synced"}])
		with patch("frappe.only_for"), patch.object(frappe, "get_doc", return_value=log), patch.object(
			k, "get_sync_config", return_value=(frappe._dict(to_site="https://t"), None)
		), patch.object(k, "read_manifest", return_value=None):
			with self.assertRaises(frappe.ValidationError):
				k.retry_log(log.name)

	def test_a_running_log_cannot_be_retried(self):
		log = self._log([], status="Running")
		with patch("frappe.only_for"), patch.object(frappe, "get_doc", return_value=log):
			with self.assertRaises(frappe.ValidationError):
				k.retry_log(log.name)


class TestQueuedWorkMeetsThePlanRule(unittest.TestCase):
	"""GK-KGGK-RETRY-001. A list written down earlier - an old log's failed rows, a manifest, a
	job queued before the deploy - is evidence of what was once wanted, not of a plan linking it
	now. Retry Failed sent such a list to the worker, and the worker pushed it unasked."""

	def _plans_link(self, *names):
		"""The real `plan_permitted`, with a plan linking exactly ``names``."""
		stack = ExitStack()
		stack.enter_context(patch.object(k, "plan_permitted", _REAL_PLAN_PERMITTED))
		stack.enter_context(
			patch.object(k, "plan_linked", side_effect=lambda doctype, asked: set(asked) & set(names))
		)
		return stack

	def test_the_worker_sends_only_what_a_plan_links_and_logs_the_rest_as_skipped(self):
		chunk = _Chunk(self, items=["OLD", "I-1"], boms=["B-OLD", "B-1"], clock=iter([0] * 20))
		with self._plans_link("I-1", "B-1"):
			chunk.run()
		self.assertEqual(chunk.pushed, ["I-1", "B-1"])
		self.assertIn(("Item", "OLD", "Skipped"), chunk.rows)
		self.assertIn(("BOM", "B-OLD", "Skipped"), chunk.rows)

	def test_a_request_no_plan_links_sends_nothing_and_still_closes_its_run(self):
		"""An old Item Update log from before the rule - or a plan cancelled after its run was
		queued. Either way nothing may reach the target, and the log must not sit at Running."""
		chunk = _Chunk(self, items=["OLD"], clock=iter([0] * 20))
		with self._plans_link():
			chunk.run()
		self.assertEqual(chunk.pushed, [])
		self.assertEqual(chunk.rows, [("Item", "OLD", "Skipped")])
		self.assertEqual(chunk.closed, ["auto"])

	def test_a_continuation_chunk_is_not_asked_again(self):
		"""Later chunks carry what the run added itself - the Copy BOM an item pulled in - which
		no plan row names. Asking again would drop the very BOM the item now points at."""
		chunk = _Chunk(self, boms=["B-COPY"], clock=iter([0] * 20), chunk_index=1)
		with patch.object(k, "plan_permitted") as permitted:
			chunk.run()
		permitted.assert_not_called()
		self.assertEqual(chunk.pushed, ["B-COPY"])

	def _retry(self, rows):
		log = TestRetry._log(self, rows)
		new_log = frappe._dict(name="KGGK-SYNC-2026-00002", insert=lambda **kw: None)
		stack = ExitStack()
		stack.enter_context(patch("frappe.only_for"))
		stack.enter_context(patch.object(frappe, "get_doc", side_effect=[log, new_log]))
		stack.enter_context(
			patch.object(k, "get_sync_config", return_value=(frappe._dict(to_site="https://t"), None))
		)
		stack.enter_context(patch.object(k, "read_manifest", return_value=None))
		enqueue = stack.enter_context(patch.object(k, "enqueue_sync"))
		return stack, log, enqueue

	def test_retrying_an_old_log_no_plan_links_is_refused(self):
		stack, log, enqueue = self._retry(
			[{"record_doctype": "Item", "record_name": "SYNTH-NOVA-1", "status": "Failed"}]
		)
		with stack, self._plans_link():
			with self.assertRaises(frappe.ValidationError):
				k.retry_log(log.name)
		enqueue.assert_not_called()

	def test_retrying_a_log_with_some_eligible_records_still_queues(self):
		"""The worker then skips the rest row by row, on the new log, where it can be read."""
		stack, log, enqueue = self._retry(
			[
				{"record_doctype": "Item", "record_name": "OLD", "status": "Failed"},
				{"record_doctype": "Item", "record_name": "I-1", "status": "Failed"},
			]
		)
		with stack, self._plans_link("I-1"):
			k.retry_log(log.name)
		enqueue.assert_called_once()
		self.assertIn("I-1", enqueue.call_args.kwargs["items"])


class TestTheHandOffNeverFailsTheSave(unittest.TestCase):
	"""F21. `enqueue_after_commit` deferred the hand-off but not its errors: redis failing inside
	the after-commit callback raised after the document had committed, and the user was told a
	save failed that had not."""

	def test_a_queue_failure_after_commit_does_not_escape(self):
		calls = []
		try:
			with patch.object(frappe, "enqueue", side_effect=ConnectionError("redis is gone")) as enqueue:
				k._dispatch(method=k.SYNC_METHOD, job_id="kggk_item::I-1", items=["I-1"])
				calls.append("dispatched")
				frappe.db.after_commit.run()
			self.assertEqual(enqueue.call_count, 1)
		finally:
			frappe.db.after_commit.reset()
		self.assertEqual(calls, ["dispatched"])

	def test_nothing_is_queued_before_the_commit(self):
		try:
			with patch.object(frappe, "enqueue") as enqueue:
				k._dispatch(method=k.SYNC_METHOD, job_id="kggk_item::I-1")
				enqueue.assert_not_called()
				frappe.db.after_commit.run()
			enqueue.assert_called_once()
		finally:
			frappe.db.after_commit.reset()

	def test_a_run_writes_down_what_it_owes_before_it_is_queued(self):
		"""F11. The list of records lived only in the job kwargs; a lost hand-off lost it."""
		cfg = frappe._dict(to_site="https://t", fingerprint="fp")
		with patch.object(k, "get_sync_config", return_value=(cfg, None)), patch.object(
			k, "_open_queued_log", return_value="LOG-9"
		) as opened, patch.object(k, "_dispatch") as dispatch:
			k.enqueue_sync(
				items=["I-1"], boms=["B-1"], trigger="Manufacturing Plan", reference="MP-1",
				job_id="kggk_plan::MP-1", copy_boms={"I-1": "B-C"},
			)
		self.assertEqual(opened.call_args.args[1:3], (["I-1"], ["B-1"]))
		self.assertEqual(dispatch.call_args.kwargs["log_name"], "LOG-9")
		self.assertEqual(dispatch.call_args.kwargs["generation"], 1)

	def test_a_single_record_save_leans_on_its_pending_row_not_a_log(self):
		cfg = frappe._dict(to_site="https://t", fingerprint="fp")
		with patch.object(k, "get_sync_config", return_value=(cfg, None)), patch.object(
			k, "_open_queued_log"
		) as opened, patch.object(k, "_dispatch") as dispatch:
			k.enqueue_sync(items=["I-1"], trigger="Item Update", reference="I-1")
		opened.assert_not_called()
		self.assertIsNone(dispatch.call_args.kwargs["generation"])


class TestWhatARunStillOwes(unittest.TestCase):
	"""F11. Retry works from the list a run was given, not the rows it got round to writing."""

	def _owed(self, names, states, modified):
		def get_all(doctype, filters=None, fields=None, **_kw):
			if doctype == k.STATE_DOCTYPE:
				return [frappe._dict(record_name=n, **row) for n, row in states.items()]
			return [frappe._dict(name=n, modified=m) for n, m in modified.items()]

		with patch.object(frappe, "get_all", side_effect=get_all):
			return k.owed_records({"items": names, "boms": []}, "t")[0]

	def test_only_a_current_synced_record_is_settled(self):
		owed = self._owed(
			["I-SYNCED", "I-EDITED", "I-PARTIAL", "I-FAILED", "I-NEVER", "I-DELETED"],
			{
				"I-SYNCED": {"status": "Synced", "local_modified": "2026-10-05 10:00:00"},
				"I-EDITED": {"status": "Synced", "local_modified": "2026-10-05 10:00:00"},
				"I-PARTIAL": {"status": "Partial", "local_modified": "2026-10-05 10:00:00"},
				"I-FAILED": {"status": "Failed", "local_modified": None},
			},
			{
				"I-SYNCED": "2026-10-05 10:00:00",
				"I-EDITED": "2026-10-05 11:00:00",
				"I-PARTIAL": "2026-10-05 10:00:00",
				"I-FAILED": "2026-10-05 10:00:00",
				"I-NEVER": "2026-10-05 10:00:00",
			},
		)
		self.assertEqual(owed, ["I-EDITED", "I-PARTIAL", "I-FAILED", "I-NEVER"])

	def test_retry_includes_the_tail_a_lost_chunk_never_reached(self):
		log = frappe._dict(
			name="LOG-1",
			status="Partially Completed",
			trigger="Manufacturing Plan",
			reference="MP-1",
			records=[frappe._dict(record_doctype="Item", record_name="I-1", status="Failed")],
		)
		retry = frappe._dict(name="LOG-2", insert=lambda **kw: None)
		manifest = {"items": ["I-1", "I-2", "I-3"], "boms": ["B-1"], "copy_boms": {"I-2": "B-C"}}
		with patch("frappe.only_for"), patch.object(frappe, "get_doc", side_effect=[log, retry]), patch.object(
			k, "get_sync_config", return_value=(frappe._dict(to_site="https://t"), None)
		), patch.object(k, "read_manifest", return_value=manifest), patch.object(
			k, "owed_records", return_value=(["I-1", "I-2", "I-3"], ["B-1"])
		), patch.object(k, "enqueue_sync") as enqueue:
			k.retry_log("LOG-1")
		self.assertEqual(enqueue.call_args.kwargs["items"], ["I-1", "I-2", "I-3"])
		self.assertEqual(enqueue.call_args.kwargs["boms"], ["B-1"])
		self.assertEqual(enqueue.call_args.kwargs["copy_boms"], {"I-2": "B-C"})

	def test_an_old_plan_log_still_recovers_the_tail_from_the_plan(self):
		"""Written before manifests: one failed row listed, and the plan knows the rest."""
		log = frappe._dict(
			name="LOG-1",
			status="Partially Completed",
			trigger="Manufacturing Plan",
			reference="MP-1",
			records=[frappe._dict(record_doctype="Item", record_name="I-1", status="Failed")],
		)
		plan = frappe._dict(name="MP-1")
		retry = frappe._dict(name="LOG-2", insert=lambda **kw: None)
		with patch("frappe.only_for"), patch.object(frappe, "get_doc", side_effect=[log, plan, retry]), patch.object(
			k, "get_sync_config", return_value=(frappe._dict(to_site="https://t"), None)
		), patch.object(k, "read_manifest", return_value=None), patch.object(
			frappe.db, "exists", return_value=True
		), patch.object(
			k, "collect_plan_records", return_value=(["I-1", "I-2"], ["B-1"], {})
		), patch.object(k, "owed_records", return_value=(["I-2"], ["B-1"])), patch.object(
			k, "enqueue_sync"
		) as enqueue:
			k.retry_log("LOG-1")
		self.assertEqual(enqueue.call_args.kwargs["items"], ["I-1", "I-2"])
		self.assertEqual(enqueue.call_args.kwargs["boms"], ["B-1"])


class TestTheSupervisor(unittest.TestCase):
	"""F20. A quiet log is not a dead worker. The queue is asked, and a superseded worker is
	fenced off before anything else happens."""

	def _row(self, status="Queued", job_id="kggk_plan::MP-1", generation=1):
		return frappe._dict(
			name="LOG-1", status=status, trigger="Manufacturing Plan", reference="MP-1",
			job_id=job_id, generation=generation, heartbeat_on=None, modified="2026-10-05 09:00:00",
		)

	def _supervise(self, row, state, manifest=None):
		writes = []
		with ExitStack() as stack:
			enter = stack.enter_context
			enter(patch.object(frappe, "get_all", return_value=[row]))
			enter(patch.object(k, "_job_state", return_value=state))
			enter(patch.object(k, "read_manifest", return_value=manifest))
			enter(patch.object(frappe.db, "get_value", return_value=""))
			enter(patch.object(frappe.db, "set_value", side_effect=lambda *a, **kw: writes.append(a)))
			enter(patch.object(frappe.db, "commit"))
			enter(patch.object(k, "_redispatch_pending", return_value=[]))
			enter(patch.object(k, "get_sync_config", return_value=(frappe._dict(to_site="https://t", fingerprint="fp"), None)))
			enqueue = enter(patch.object(k, "_safe_enqueue", return_value=True))
			closed = k.reap_stale_runs()
		return closed, writes, enqueue

	def test_a_job_still_waiting_in_the_queue_is_left_alone(self):
		closed, writes, enqueue = self._supervise(self._row(), "queued")
		self.assertEqual((closed, writes), ([], []))
		enqueue.assert_not_called()

	def test_a_job_still_running_is_left_alone(self):
		closed, writes, _ = self._supervise(self._row(status="Running"), "started")
		self.assertEqual((closed, writes), ([], []))

	def test_a_queue_that_cannot_be_asked_concludes_nothing(self):
		closed, writes, _ = self._supervise(self._row(), None)
		self.assertEqual((closed, writes), ([], []))

	def test_a_lost_hand_off_is_resent_from_its_list_under_a_new_generation(self):
		manifest = {"items": ["I-1"], "boms": ["B-1"], "copy_boms": {}}
		closed, writes, enqueue = self._supervise(self._row(), "missing", manifest=manifest)
		self.assertEqual(closed, [])
		self.assertIn(("KGGK Sync Log", "LOG-1", "generation", 2), [w[:4] for w in writes])
		job = enqueue.call_args.args[0]
		self.assertEqual((job["items"], job["boms"], job["generation"]), (["I-1"], ["B-1"], 2))
		self.assertTrue(job["job_id"].endswith("::g2"))

	def test_a_worker_that_died_mid_run_is_fenced_and_closed(self):
		closed, writes, enqueue = self._supervise(self._row(status="Running"), "failed")
		self.assertEqual(closed, ["LOG-1"])
		self.assertEqual(writes[0][:4], ("KGGK Sync Log", "LOG-1", "generation", 2))
		self.assertEqual(writes[1][2]["status"], k.STATUS_FAILED)
		enqueue.assert_not_called()

	def test_resending_stops_after_its_limit(self):
		row = self._row(generation=k.MAX_REDISPATCH + 1)
		closed, _w, enqueue = self._supervise(row, "missing", manifest={"items": ["I-1"], "boms": []})
		self.assertEqual(closed, ["LOG-1"])
		enqueue.assert_not_called()

	def test_a_superseded_worker_writes_nothing(self):
		with patch.object(k, "get_sync_config", return_value=(_settings(fingerprint="f"), "")), patch.object(
			k, "_wrong_target", return_value=None
		), patch.object(k, "verify_target_company", return_value=(True, "")), patch.object(
			frappe.db, "get_value", return_value=3
		), patch.object(k, "push_item") as push:
			out = k.sync_records(items=["I-1"], log_name="LOG-1", generation=2)
		self.assertEqual(out, {"status": "Superseded"})
		push.assert_not_called()

	def test_a_flush_from_a_superseded_worker_is_dropped(self):
		log = _FakeLog()
		run = _run(config=frappe._dict(to_site="https://t"), log_name="LOG-1", log=k.LOG_ALWAYS, generation=1)
		run.row("Item", "I-1", "Synced")
		with _with_log(log):
			with patch.object(frappe.db, "get_value", side_effect=lambda dt, name, field, *a, **kw: 2 if field == "generation" else ""):
				run.flush(k.STATUS_COMPLETED)
		self.assertTrue(run.fenced)
		self.assertEqual(log.records, [])
		self.assertEqual(log.status, "")

	def test_a_lost_single_record_hand_off_is_resent_under_its_own_job_id(self):
		rows = [frappe._dict(record_doctype="Item", record_name="I-1"), frappe._dict(record_doctype="BOM", record_name="B-1")]
		with patch.object(k, "get_sync_config", return_value=(frappe._dict(to_site="https://t", fingerprint="fp"), None)), patch.object(
			k, "setting", return_value=1
		), patch.object(frappe, "get_all", return_value=rows), patch.object(
			k, "plan_linked", side_effect=lambda doctype, names: set(names)
		), patch.object(k, "_safe_enqueue", return_value=True) as enqueue:
			sent = k._redispatch_pending()
		self.assertEqual(sent, ["I-1", "B-1"])
		jobs = [c.args[0] for c in enqueue.call_args_list]
		self.assertEqual([j["job_id"] for j in jobs], ["kggk_item::I-1", "kggk_bom::B-1"])
		self.assertEqual(jobs[0]["items"], ["I-1"])
		self.assertEqual(jobs[1]["boms"], ["B-1"])

	def test_a_pending_row_no_plan_links_is_never_resent_nor_counts_against_the_limit(self):
		"""A save from before the plan rule could leave one. It must not be pushed - and as the
		oldest row it must not hold the one slot that the linked row behind it needs."""
		rows = [frappe._dict(record_doctype="Item", record_name="OLD"), frappe._dict(record_doctype="Item", record_name="I-1")]
		with patch.object(k, "get_sync_config", return_value=(frappe._dict(to_site="https://t", fingerprint="fp"), None)), patch.object(
			k, "setting", return_value=1
		), patch.object(frappe, "get_all", return_value=rows) as get_all, patch.object(
			k, "plan_linked", side_effect=lambda doctype, names: {"I-1"} & set(names)
		), patch.object(k, "_safe_enqueue", return_value=True):
			sent = k._redispatch_pending(limit=1)
		self.assertEqual(sent, ["I-1"])
		self.assertNotIn("limit", get_all.call_args.kwargs)


class TestPrefillStarter(unittest.TestCase):
	"""The regression test for the timeout: the request thread does almost nothing."""

	def setUp(self):
		self.cfg = frappe._dict(to_site="https://t", from_site="https://f", headers={})

	def test_it_refuses_when_not_configured(self):
		with patch.object(k, "get_sync_config", return_value=(None, "switch is off")), patch(
			"frappe.only_for"
		):
			with self.assertRaises(frappe.ValidationError):
				k.start_prefill(apply=0)

	def test_an_unreachable_target_is_a_sentence_not_a_gateway_timeout(self):
		with patch.object(k, "get_sync_config", return_value=(self.cfg, None)), patch.object(
			k, "check_connectivity", return_value=(False, "https://t could not be reached")
		), patch("frappe.only_for"), patch.object(frappe, "enqueue") as enqueue:
			with self.assertRaises(frappe.ValidationError):
				k.start_prefill(apply=0)
		enqueue.assert_not_called()

	def test_it_enqueues_and_returns_without_checking_a_single_record(self):
		log = frappe._dict(
			name="KGGK-SYNC-2026-00001", insert=lambda **kw: None, db_set=lambda *a, **kw: None
		)
		with patch.object(k, "get_sync_config", return_value=(self.cfg, None)), patch.object(
			k, "check_connectivity", return_value=(True, "Connected")
		), patch.object(k, "_prefill_in_flight", return_value=None), patch(
			"frappe.only_for"
		), patch.object(frappe, "get_doc", return_value=log), patch.object(
			k, "_dispatch"
		) as enqueue, patch.object(
			k, "api_exists_many"
		) as exists, patch.object(
			k, "_plan_records"
		) as plans:
			out = k.start_prefill(apply=0)

		self.assertEqual(out["log"], log.name)
		enqueue.assert_called_once()
		# None of the slow work happens in the request. This is the bug.
		exists.assert_not_called()
		plans.assert_not_called()

	def test_it_refuses_to_start_a_second_prefill_on_top_of_a_running_one(self):
		with patch.object(k, "get_sync_config", return_value=(self.cfg, None)), patch.object(
			k, "check_connectivity", return_value=(True, "Connected")
		), patch.object(k, "_prefill_in_flight", return_value="KGGK-SYNC-2026-00001"), patch(
			"frappe.only_for"
		):
			with self.assertRaises(frappe.ValidationError):
				k.start_prefill(apply=0)


class TestCheckIsReadOnly(unittest.TestCase):
	""""Check only" says it writes nothing. A gap it found used to be POSTed to the target's
	Error Log on the way out - the clean case wrote nothing, so a smoke test missed it."""

	def test_a_check_with_findings_sends_no_write_to_the_target(self):
		cfg = frappe._dict(to_site="https://t", from_site="https://f", headers={})
		methods = []

		def request(method, url, **kwargs):
			methods.append(method)
			raw = frappe._dict(status_code=200, text="{}", headers={})
			raw.json = lambda: {}
			return raw

		log = _FakeLog()
		with ExitStack() as stack:
			enter = stack.enter_context
			enter(patch.object(k, "get_sync_config", return_value=(cfg, None)))
			enter(patch.object(k, "_field_gaps", return_value=_gaps(standard=["Item.custom_gone (Data)"])))
			enter(patch.object(k, "_plan_records", return_value=(["MP-1"], ["I-1"], [])))
			enter(patch.object(k, "api_exists_many", return_value={"I-1": False}))
			enter(patch.object(k, "target_names", side_effect=lambda dt, names, t: {n: n for n in names}))
			enter(patch(f"{MOD}.requests.request", side_effect=request))
			enter(_with_log(log))
			out = k.run_prefill("LOG-1", action=k.ACTION_CHECK)

		self.assertEqual([m for m in methods if m != "GET"], [])
		# ...and the finding is still recorded here, where the operator looks.
		self.assertIn("VERSION-GAP", log.problems)
		self.assertEqual(out["standard_field_gaps"], ["Item.custom_gone (Data)"])


class TestPrefillWorker(unittest.TestCase):
	"""The job. First press must change nothing on the target."""

	def setUp(self):
		self.cfg = frappe._dict(to_site="https://t", from_site="https://f", headers={})

	def _worker(self, gaps, plans, presence, apply=0, create_result=(True, "created")):
		"""Run `run_prefill` against patched boundaries.

		Returns ``(result, create_mock, enqueue_mock)`` so each test can assert on what the
		worker did to the target as well as on what it reported. An apply acts on what a check
		approved, so it is handed the approval a check of ``plans`` would have stored.
		"""
		_plans, items, boms = plans
		approved = _approved(
			self.cfg,
			items=[n for n in items if presence.get("Item", {}).get(n) is False],
			boms=[n for n in boms if presence.get("BOM", {}).get(n) is False],
		)
		with ExitStack() as stack:
			enter = stack.enter_context
			_prefill_boundaries(enter, self.cfg, presence, plans=plans, approved=approved)
			enter(patch.object(k, "_field_gaps", return_value=gaps))
			enter(patch.object(k, "_close_prefill"))
			enter(patch.object(k.SyncRun, "_open_log", return_value="LOG-1"))
			enter(patch.object(k.SyncRun, "flush"))
			enter(patch.object(k.SyncRun, "report"))
			create = enter(patch.object(k, "_create_custom_field", return_value=create_result))
			enqueue = enter(patch.object(k, "enqueue_sync", return_value=True))

			result = k.run_prefill("LOG-1", apply=apply, check_log="CHK-1" if apply else None)
		return result, create, enqueue

	def test_dry_run_creates_nothing(self):
		out, create, enqueue = self._worker(
			gaps=_gaps(creatable=[{"dt": "Item", "fieldname": "custom_x"}]),
			plans=(["MP-1"], ["I-1"], ["B-1"]),
			presence={"Item": {"I-1": False}, "BOM": {"B-1": False}},
			apply=0,
		)
		create.assert_not_called()
		enqueue.assert_not_called()
		self.assertFalse(out["applied"])
		self.assertEqual(out["fields_to_create"], ["Item.custom_x"])
		self.assertEqual((out["items_missing"], out["boms_missing"]), (1, 1))

	def test_apply_creates_fields_and_queues_records(self):
		out, create, enqueue = self._worker(
			gaps=_gaps(creatable=[{"dt": "Item", "fieldname": "custom_x"}]),
			plans=(["MP-1"], ["I-1"], []),
			presence={"Item": {"I-1": False}},
			apply=1,
		)
		create.assert_called_once()
		enqueue.assert_called_once()
		self.assertEqual(out["fields_created"], ["Item.custom_x"])
		self.assertEqual(enqueue.call_args.kwargs["items"], ["I-1"])

	def test_standard_field_gaps_are_never_created(self):
		"""A missing standard field is a version mismatch, not something to paper over."""
		out, create, _ = self._worker(
			gaps=_gaps(standard=["Item.some_v16_field (Data)"]),
			plans=([], [], []),
			presence={},
			apply=1,
		)
		create.assert_not_called()
		self.assertEqual(out["standard_field_gaps"], ["Item.some_v16_field (Data)"])

	def test_unknown_existence_is_not_assumed_present(self):
		"""A name missing from the batch answer means 'we could not ask', not 'absent'."""
		out, _, enqueue = self._worker(
			gaps=_gaps(),
			plans=(["MP-1"], ["I-1"], []),
			presence={"Item": {}},
			apply=0,
		)
		self.assertEqual(out["items_missing"], 0)
		self.assertEqual(out["unchecked"], 1)

	def test_a_failed_field_leaves_the_run_partially_complete(self):
		out, create, _ = self._worker(
			gaps=_gaps(creatable=[{"dt": "Item", "fieldname": "custom_x"}]),
			plans=([], [], []),
			presence={},
			apply=1,
			create_result=(False, "target said no"),
		)
		create.assert_called_once()
		self.assertEqual(out["fields_failed"], ["Item.custom_x"])
		self.assertEqual(out["fields_created"], [])


class TestPrefillReporting(unittest.TestCase):
	"""The prefill's own account of what it did - the only thing an operator can read back."""

	def setUp(self):
		self.cfg = frappe._dict(to_site="https://t", from_site="https://f", headers={})

	def _worker(self, creatable, fields=None, create_result=(True, "created")):
		"""Run `run_prefill` and hand back the `_close_prefill` mock."""
		with ExitStack() as stack:
			enter = stack.enter_context
			_prefill_boundaries(enter, self.cfg, {}, plans=([], [], []), approved=_approved(self.cfg))
			enter(patch.object(k, "_field_gaps", return_value=_gaps(creatable=creatable)))
			enter(patch.object(k.SyncRun, "_open_log", return_value="LOG-1"))
			enter(patch.object(k.SyncRun, "flush"))
			enter(patch.object(k.SyncRun, "report"))
			enter(patch.object(k, "_create_custom_field", return_value=create_result))
			enter(patch.object(k, "enqueue_sync", return_value=True))
			close = enter(patch.object(k, "_close_prefill"))
			k.run_prefill("LOG-1", apply=1, fields=fields, check_log="CHK-1")
		return close.call_args.args[1]

	def test_a_run_that_created_everything_is_completed(self):
		status = self._worker([{"dt": "Item", "fieldname": "custom_x"}])
		self.assertEqual(status, k.STATUS_COMPLETED)

	def test_a_skipped_field_is_not_a_completed_run(self):
		"""A prefill where the field was left unticked created nothing, and saying "Completed"
		is how a missing field on the target comes to look like a sync bug."""
		status = self._worker(
			[{"dt": "Item", "fieldname": "custom_copy_bom"}], fields=["Item.something_else"]
		)
		self.assertEqual(status, k.STATUS_PARTIAL)

	def test_a_failed_field_is_not_a_completed_run(self):
		status = self._worker(
			[{"dt": "Item", "fieldname": "custom_x"}], create_result=(False, "HTTP 403")
		)
		self.assertEqual(status, k.STATUS_PARTIAL)

	def test_the_problems_are_written_here_before_they_are_sent_there(self):
		"""`report` posts to the *target's* Error Log; `flush` is the only thing that writes
		them to the log the operator is looking at."""

		class _Run:
			def __init__(self):
				self.calls = []
				self.rows = []

			def flush(self, status=None):
				self.calls.append("flush")

			def report(self, status=None):
				self.calls.append("report")

		run = _Run()
		with patch.object(frappe, "get_doc", side_effect=frappe.DoesNotExistError):
			k._close_prefill("LOG-1", k.STATUS_COMPLETED, "done", run=run)

		self.assertEqual(run.calls, ["flush", "report"])


class TestPrefillPresenceIsIdentity(unittest.TestCase):
	"""A record is on the target when the target holds *this* record - found by the mapping we
	recorded or by where it came from. A record that merely shares its name is not it."""

	def setUp(self):
		self.cfg = frappe._dict(to_site="https://t", headers={})
		self.run = _run(config=self.cfg)

	def _presence(self, names, identity_answers, same_named=None, recorded=None, ready=True, exists=None):
		def identity_many(_cfg, doctype, asked_names, run=None):
			asked = {n for n in asked_names if n in identity_answers}
			return {n: identity_answers[n] for n in asked if identity_answers[n]}, asked

		def exists_many(_cfg, doctype, asked_names, run=None):
			table = exists if (exists is not None and run is not None) else (same_named or {})
			return {n: table.get(n, False) for n in asked_names}

		with patch.object(k, "recorded_target_names", return_value=recorded or {}), patch.object(
			k, "api_identity_many", side_effect=identity_many
		) as identity, patch.object(k, "api_exists_many", side_effect=exists_many):
			out = k._presence(self.cfg, "BOM", names, self.run, ready)
		return out, identity

	def test_a_same_named_record_is_a_collision_not_a_presence(self):
		"""KGGK's own BOM-RING-001 used to answer for ours, and ours was never sent."""
		(present, unknown, collisions), _ = self._presence(
			["BOM-RING-001"], {"BOM-RING-001": None}, same_named={"BOM-RING-001": True}
		)
		self.assertEqual(present, {"BOM-RING-001": False})
		self.assertEqual(collisions, ["BOM-RING-001"])

	def test_a_record_found_by_identity_is_present_under_any_name(self):
		(present, unknown, collisions), _ = self._presence(["B-2"], {"B-2": "B-1"})
		self.assertEqual(present, {"B-2": True})
		self.assertEqual(collisions, [])

	def test_a_recorded_mapping_is_checked_by_the_targets_name(self):
		(present, _u, _c), identity = self._presence(
			["B-2"], {}, recorded={"B-2": "B-1"}, exists={"B-1": True}
		)
		self.assertEqual(present, {"B-2": True})
		identity.assert_not_called()

	def test_a_mapping_whose_record_vanished_falls_back_to_identity(self):
		(present, _u, _c), identity = self._presence(
			["B-2"], {"B-2": None}, recorded={"B-2": "B-1"}, exists={"B-1": False}
		)
		self.assertEqual(present, {"B-2": False})
		identity.assert_called_once()

	def test_an_identity_lookup_that_failed_is_unknown_never_present(self):
		(present, unknown, _c), _ = self._presence(["B-2"], {})
		self.assertEqual(present, {})
		self.assertEqual(unknown, ["B-2"])

	def test_a_target_without_identity_fields_holds_nothing_of_ours(self):
		(present, unknown, _c), identity = self._presence(["B-2"], {}, ready=False)
		self.assertEqual(present, {"B-2": False})
		identity.assert_not_called()

	def test_an_unreadable_schema_leaves_everything_unknown(self):
		(present, unknown, _c), _ = self._presence(["B-2"], {}, ready=None)
		self.assertEqual(unknown, ["B-2"])


class TestPushActsOnTheApprovedCheck(unittest.TestCase):
	"""Push Missing Records acts on what the operator read and approved - nothing more."""

	def setUp(self):
		self.cfg = frappe._dict(to_site="https://t", from_site="https://f", headers={}, fingerprint="fp-1")

	def _push(self, approved, presence, plans=(["MP-1", "MP-2"], ["I-1", "I-NEW"], []), local=True):
		with ExitStack() as stack:
			enter = stack.enter_context
			_prefill_boundaries(enter, self.cfg, presence, plans=plans, approved=approved)
			enter(patch.object(frappe.db, "exists", return_value=local))
			enter(patch.object(k, "_field_gaps", return_value=_gaps()))
			plan_records = enter(patch.object(k, "_plan_records", return_value=plans))
			close = enter(patch.object(k, "_close_prefill"))
			enter(patch.object(k.SyncRun, "_open_log", return_value="LOG-2"))
			enter(patch.object(k.SyncRun, "flush"))
			enter(patch.object(k.SyncRun, "report"))
			enqueue = enter(patch.object(k, "enqueue_sync", return_value=True))
			out = k.run_prefill("LOG-2", action=k.ACTION_RECORDS, check_log="CHK-1")
		return out, enqueue, close, plan_records

	def test_records_planned_after_the_check_wait_for_the_next_one(self):
		out, enqueue, _close, plan_records = self._push(
			_approved(self.cfg, items=["I-1"]), {"Item": {"I-1": False, "I-NEW": False}}
		)
		plan_records.assert_not_called()
		self.assertEqual(enqueue.call_args.kwargs["items"], ["I-1"])

	def test_an_approved_record_that_arrived_since_is_not_pushed_again(self):
		out, enqueue, _close, _p = self._push(
			_approved(self.cfg, items=["I-1", "I-2"]), {"Item": {"I-1": True, "I-2": False}}
		)
		self.assertEqual(enqueue.call_args.kwargs["items"], ["I-2"])

	def test_a_fresh_check_that_cannot_complete_stops_the_push(self):
		out, enqueue, close, _p = self._push(_approved(self.cfg, items=["I-1"]), {"Item": {}})
		enqueue.assert_not_called()
		self.assertEqual(close.call_args.args[1], k.STATUS_FAILED)
		self.assertEqual(out["unchecked"], 1)

	def test_settings_changed_since_the_check_refuses(self):
		approved = _approved(self.cfg, items=["I-1"], fingerprint="fp-OLD")
		out, enqueue, close, _p = self._push(approved, {"Item": {"I-1": False}})
		enqueue.assert_not_called()
		self.assertEqual(close.call_args.args[1], k.STATUS_FAILED)

	def test_a_check_without_its_approved_lists_cannot_be_pushed(self):
		approved = {"target": self.cfg.to_site, "items_missing": 3, "boms_missing": 0}
		out, enqueue, close, _p = self._push(approved, {"Item": {"I-1": False}})
		enqueue.assert_not_called()
		self.assertIn("older version", close.call_args.args[2])

	def test_an_approved_record_deleted_here_is_skipped(self):
		out, enqueue, _close, _p = self._push(
			_approved(self.cfg, items=["I-GONE"]), {"Item": {"I-GONE": False}}, local=False
		)
		self.assertEqual(out["items_missing"], 0)

	def test_the_check_stores_the_lists_it_approved(self):
		with ExitStack() as stack:
			enter = stack.enter_context
			_prefill_boundaries(enter, self.cfg, {"Item": {"I-1": False}}, plans=(["MP-1"], ["I-1"], []))
			enter(patch.object(k, "_field_gaps", return_value=_gaps()))
			close = enter(patch.object(k, "_close_prefill"))
			enter(patch.object(k.SyncRun, "_open_log", return_value="LOG-1"))
			enter(patch.object(k.SyncRun, "flush"))
			k.run_prefill("LOG-1", action=k.ACTION_CHECK)
		stored = close.call_args.kwargs["result"]
		self.assertEqual(stored["missing_items"], ["I-1"])
		self.assertEqual(stored["fingerprint"], "fp-1")


class TestCustomFieldPayload(unittest.TestCase):
	def test_the_selection_marker_is_not_sent_to_the_target(self):
		"""`is_identity` is a marker for the dialog, not a Custom Field property."""
		row = {"dt": "Item", "fieldname": "custom_kggk_source_name", "fieldtype": "Data", "is_identity": 1}
		with patch.object(k, "api_post", return_value=k.Response(status_code=200)) as post:
			ok, _message = k._create_custom_field(frappe._dict(to_site="https://t"), row)

		self.assertTrue(ok)
		self.assertNotIn("is_identity", post.call_args.kwargs["json"])
		self.assertEqual(post.call_args.kwargs["json"]["fieldname"], "custom_kggk_source_name")


class TestTargetNaming(unittest.TestCase):
	"""The target decides what it calls a record, and it often disagrees with us.

	ERPNext names a BOM `BOM-{item}-{index}` from the receiving site's own BOM count for that
	item. An item here carries Template, Quotation, Sales Order and Manufacturing Process
	BOMs while KGGK receives only the Template one, so the numbering almost never lines up.
	Addressing the record by our name after that 404s and pushes it again - one extra BOM per
	BOM per run.
	"""

	def setUp(self):
		self.cfg = frappe._dict(to_site="https://kggk.example.com", headers={})

	def test_the_created_name_is_read_back_from_the_target(self):
		created = k.Response(status_code=200, data={"data": {"name": "BOM-X-001"}})
		# The target can be searched by origin and answers "nothing came from that record", so
		# this is a first push and the create is the right move.
		with patch.object(k, "ensure_identity_fields", return_value=True), patch.object(
			k, "lookup_by_identity", return_value=None
		), patch.object(k, "api_post", return_value=created):
			response, action, assigned, blocked = k._send(self.cfg, "BOM", "BOM-X-002", {"item": "X"})
		self.assertEqual(action, "created")
		self.assertEqual(assigned, "BOM-X-001")

	def test_an_update_is_addressed_by_the_targets_name(self):
		with patch.object(k, "api_put", return_value=k.Response(status_code=200)) as put, patch.object(
			k, "ensure_identity_fields", return_value=True
		), patch.object(k, "api_post") as post:
			response, action, assigned, blocked = k._send(
				self.cfg, "BOM", "BOM-X-002", {"item": "X"}, lookup="BOM-X-001"
			)
		self.assertEqual(action, "updated")
		self.assertEqual(assigned, "BOM-X-001")
		self.assertIn("BOM-X-001", put.call_args.args[1])
		post.assert_not_called()

	def test_an_unknown_record_maps_to_its_own_name(self):
		"""The right guess for a first push, and it must not invent one."""
		with patch.object(frappe, "get_all", return_value=[]):
			self.assertEqual(
				k.target_names("BOM", ["BOM-X-002"], "kggk.example.com"), {"BOM-X-002": "BOM-X-002"}
			)

	def test_a_recorded_rename_is_used(self):
		rows = [frappe._dict(record_name="BOM-X-002", target_name="BOM-X-001")]
		with patch.object(frappe, "get_all", return_value=rows):
			self.assertEqual(
				k.target_name_for("BOM", "BOM-X-002", "kggk.example.com"), "BOM-X-001"
			)

	def test_variant_attributes_go_on_create_and_never_on_update(self):
		"""A stocked variant refuses rebuilt attribute rows, so an ordinary edit must not
		carry them - but the variant cannot be created without them."""
		data = {"item_name": "Ring", "attributes": [{"attribute": "Size", "attribute_value": "7"}]}
		with patch.object(k, "api_put", return_value=k.Response(status_code=200)) as put, patch.object(
			k, "ensure_identity_fields", return_value=True
		):
			k._send(self.cfg, "Item", "I-1", data, lookup="I-1")
		self.assertNotIn("attributes", put.call_args.kwargs["json"])
		self.assertEqual(put.call_args.kwargs["json"]["item_name"], "Ring")

		created = k.Response(status_code=200, data={"data": {"name": "I-1"}})
		with patch.object(k, "ensure_identity_fields", return_value=True), patch.object(
			k, "lookup_by_identity", return_value=None
		), patch.object(k, "api_post", return_value=created) as post:
			k._send(self.cfg, "Item", "I-1", data)
		self.assertEqual(post.call_args.kwargs["json"]["attributes"], data["attributes"])

	def test_only_item_and_bom_are_mapped(self):
		"""Nothing else is pushed by this engine, so nothing else can be known to differ."""
		with patch.object(frappe, "get_all") as get_all:
			k.target_names("Item Group", ["Rings"], "kggk.example.com")
		get_all.assert_not_called()

	def test_a_link_carries_the_targets_name_not_ours(self):
		"""Sending our name would point master_bom at nothing on the other site."""
		doc = frappe._dict(doctype="Item", name="I-1")
		data = {"master_bom": "BOM-X-002"}
		run = _run(config=self.cfg)
		with patch.object(k, "link_fields", return_value={"master_bom": ("BOM", False)}), patch.object(
			k, "target_name_if_known", return_value="BOM-X-001"
		), patch.object(k, "_link_exists", return_value=True) as exists:
			k._strip_missing_links(self.cfg, doc, data, run, {})
		self.assertEqual(data["master_bom"], "BOM-X-001")
		self.assertEqual(exists.call_args.args[2], "BOM-X-001")

	def test_the_relink_pass_resolves_the_name_at_the_end_not_when_it_was_dropped(self):
		"""The BOM had no name on the target when the link was dropped - it had not been
		pushed yet. Freezing the translation in at that point would resolve to nothing."""
		run = _run(config=self.cfg)
		run.deferred = [("Item", "I-1", "master_bom", "BOM-X-002", "BOM")]
		with patch.object(
			k, "target_names", side_effect=lambda dt, names, t: {n: "BOM-X-001" for n in names}
		), patch.object(k, "target_name_for", side_effect=lambda dt, n, t: n), patch.object(
			k, "target_name_if_known", side_effect=lambda dt, n, t: "BOM-X-001"
		), patch.object(k, "set_state_status"), patch.object(
			k, "api_exists_many", return_value={"BOM-X-001": True}
		), patch.object(
			k, "api_put", return_value=k.Response(status_code=200)
		) as put:
			k._apply_deferred_links(self.cfg, run)
		self.assertEqual(put.call_args.kwargs["json"], {"master_bom": "BOM-X-001"})

	def test_an_unmapped_bom_link_is_dropped_not_guessed(self):
		"""The bug this exists for. The target had a BOM of the same name - its own, a
		different record - so `api_exists` said yes and the item was linked to the wrong BOM."""
		doc = frappe._dict(doctype="Item", name="I-1")
		data = {"custom_copy_bom": "BOM-X-003"}
		run = _run(config=self.cfg)
		with patch.object(
			k, "link_fields", return_value={"custom_copy_bom": ("BOM", False)}
		), patch.object(k, "target_name_if_known", return_value=None), patch.object(
			k, "_link_exists", return_value=True
		) as exists, patch.object(k, "lookup_by_identity") as identity:
			k._strip_missing_links(self.cfg, doc, data, run, {})

		self.assertNotIn("custom_copy_bom", data)
		exists.assert_not_called()
		# And it did not cost a round trip: the BOM is very likely pushed later in this run,
		# so the question is left to the relink pass.
		identity.assert_not_called()
		self.assertEqual(run.deferred, [("Item", "I-1", "custom_copy_bom", "BOM-X-003", "BOM")])

	def test_an_item_link_still_maps_to_its_own_name(self):
		"""Item is named `field:item_code`, so the name does mean the same on both sites."""
		doc = frappe._dict(doctype="BOM", name="B-1")
		data = {"item": "RI00210-004"}
		run = _run(config=self.cfg)
		with patch.object(k, "link_fields", return_value={"item": ("Item", False)}), patch.object(
			k, "target_names", side_effect=lambda dt, names, t: {n: n for n in names}
		), patch.object(k, "_link_exists", return_value=True):
			k._strip_missing_links(self.cfg, doc, data, run, {})
		self.assertEqual(data["item"], "RI00210-004")

	def test_the_prefill_asks_about_the_targets_names(self):
		"""Otherwise every renamed record reads as missing and is pushed again, forever."""
		asked = {}

		def exists_many(cfg, doctype, names, run=None):
			asked[doctype] = names
			return {n: True for n in names}

		with ExitStack() as stack:
			enter = stack.enter_context
			_prefill_boundaries(
				enter,
				self.cfg,
				{},
				plans=(["MP-1"], [], ["BOM-X-002"]),
				recorded={"BOM": {"BOM-X-002": "BOM-X-001"}},
			)
			enter(patch.object(k, "api_exists_many", side_effect=exists_many))
			enter(patch.object(k, "_field_gaps", return_value=_gaps()))
			enter(patch.object(k, "_close_prefill"))
			enter(patch.object(k.SyncRun, "_open_log", return_value="LOG-1"))
			enter(patch.object(k.SyncRun, "flush"))
			enter(patch.object(k.SyncRun, "report"))
			enter(patch.object(k, "enqueue_sync"))
			out = k.run_prefill("LOG-1", apply=0)

		self.assertEqual(asked["BOM"], ["BOM-X-001"])
		self.assertEqual(out["boms_missing"], 0)


class TestAtomicUpsert(unittest.TestCase):
	"""F04. A lookup and then a POST are two requests, and two workers - or one 502 - could make
	two BOMs out of one. With the receiver on the target it is one locked step there."""

	def setUp(self):
		self.cfg = frappe._dict(to_site="https://t", headers={})

	def _receiver(self, answer=None, ok=True):
		response = k.Response(status_code=200 if ok else 503, data={"message": answer or {"name": "B-9", "action": "created", "blocked": []}})
		stack = ExitStack()
		stack.enter_context(patch.object(k, "receiver_available", return_value=True))
		stack.enter_context(patch.object(k, "ensure_identity_fields", return_value=True))
		post = stack.enter_context(patch.object(k, "api_post", return_value=response))
		return stack, post

	def test_the_target_receiver_is_used_when_it_is_there(self):
		stack, post = self._receiver()
		with stack, patch.object(k, "target_company", return_value=None), patch.object(k, "lookup_by_identity") as lookup:
			response, action, target, blocked = k._send(
				self.cfg, "Item", "I-1", {"item_name": "Ring", "attributes": [{"attribute": "Size"}]},
				clears={"brand": None}, version="2026-10-05 10:00:00",
			)
		lookup.assert_not_called()
		self.assertTrue(response.ok)
		self.assertEqual((action, target), ("created", "B-9"))
		path = post.call_args.args[1]
		body = post.call_args.kwargs["json"]
		self.assertTrue(path.endswith("kggk_receiver.upsert"))
		self.assertEqual(body["source_name"], "I-1")
		self.assertEqual(body["source_version"], "2026-10-05 10:00:00")
		self.assertIn("attributes", body["policy"]["omit"])
		self.assertIn("item_defaults", body["policy"]["omit"])
		self.assertEqual(body["policy"]["clear"], {"brand": None})
		# Idempotent over there, so the transport may retry a 502 - unlike a bare POST.
		self.assertNotIn("attempts", post.call_args.kwargs)

	def test_kggk_defaults_are_merged_not_replaced_through_the_receiver(self):
		stack, post = self._receiver()
		with stack, patch.object(k, "target_company", return_value="KG GK Jewellers Private Limited"):
			k._send(self.cfg, "Item", "I-1", {"item_defaults": [{"company": "KG GK Jewellers Private Limited"}]})
		self.assertEqual(post.call_args.kwargs["json"]["policy"]["merge_child"], {"item_defaults": "company"})

	def test_what_the_submitted_record_refused_comes_back(self):
		stack, _post = self._receiver({"name": "B-9", "action": "updated (submitted)", "blocked": ["quantity"]})
		with stack:
			response, action, target, blocked = k._send(self.cfg, "BOM", "B-1", {"quantity": 5})
		self.assertEqual(blocked, ["quantity"])

	def test_a_receiver_failure_is_a_failed_record(self):
		stack, _post = self._receiver(ok=False)
		with stack:
			response, action, target, blocked = k._send(self.cfg, "BOM", "B-1", {"quantity": 5})
		self.assertFalse(response.ok)

	def test_without_the_receiver_a_create_is_never_sent_twice(self):
		"""The proxy said 502; the target had committed. Asking beats sending it again."""
		with patch.object(k, "ensure_identity_fields", return_value=True), patch.object(
			k, "lookup_by_identity", side_effect=[None, "B-7"]
		), patch.object(k, "api_post", return_value=k.Response(status_code=502)) as post:
			response, action, target, blocked = k._send(self.cfg, "BOM", "B-1", {"item": "I-1"})
		self.assertEqual(post.call_count, 1)
		self.assertEqual(post.call_args.kwargs["attempts"], 1)
		self.assertTrue(response.ok)
		self.assertEqual(target, "B-7")

	def test_a_record_another_worker_is_pushing_waits_its_turn(self):
		@k.contextmanager
		def busy(*_args):
			yield False

		with patch.object(k, "ensure_identity_fields", return_value=True), patch.object(
			k, "_record_lock", side_effect=busy
		), patch.object(k, "api_post") as post, patch.object(k, "api_put") as put:
			response, action, target, blocked = k._send(self.cfg, "BOM", "B-1", {"item": "I-1"})
		self.assertFalse(response.ok)
		post.assert_not_called()
		put.assert_not_called()

	def test_the_record_lock_is_taken_and_given_back(self):
		with k._record_lock(self.cfg, "BOM", "B-LOCK-TEST") as locked:
			self.assertTrue(locked)
		key_free = frappe.db.sql("select is_free_lock(%s)", ("kggks:" + __import__("hashlib").sha1(b"t|BOM|B-LOCK-TEST").hexdigest(),))
		self.assertEqual(int(key_free[0][0]), 1)

	def test_the_receiver_question_is_asked_once(self):
		_NO_RECEIVER.stop()
		try:
			store = {}
			cache = frappe._dict(
				get_value=lambda key, expires=False: store.get(key),
				set_value=lambda key, value, expires_in_sec=None: store.__setitem__(key, value),
			)
			yes = k.Response(status_code=200, data={"message": {"version": 1}})
			with patch.object(frappe, "cache", return_value=cache), patch.object(k, "api_get", return_value=yes) as get:
				self.assertTrue(k.receiver_available(self.cfg))
				self.assertTrue(k.receiver_available(self.cfg))
			self.assertEqual(get.call_count, 1)
		finally:
			_NO_RECEIVER.start()


class TestTransportRetries(unittest.TestCase):
	"""What is worth trying again, and what is the target telling us the payload is wrong."""

	def setUp(self):
		self.cfg = frappe._dict(to_site="https://t", headers={})

	def _raw(self, status, headers=None):
		r = frappe._dict(status_code=status, text="", headers=headers or {})
		r.json = lambda: {}
		return r

	def test_429_is_retried_not_treated_as_a_bad_payload(self):
		"""frappe.cloud rate limits. Dropping the record loses it for a reason that would
		have cleared itself in seconds."""
		calls = []

		def request(*a, **kw):
			calls.append(1)
			return self._raw(429 if len(calls) < 3 else 200)

		with patch(f"{MOD}.requests.request", side_effect=request), patch(f"{MOD}.time.sleep"):
			response = k.api_request(self.cfg, "GET", "/x")
		self.assertEqual(len(calls), 3)
		self.assertTrue(response.ok)

	def test_a_400_is_not_retried(self):
		"""A 4xx that is not 429 means the payload is wrong; sending it again sends the
		same wrong payload."""
		calls = []

		def request(*a, **kw):
			calls.append(1)
			return self._raw(400)

		with patch(f"{MOD}.requests.request", side_effect=request), patch(f"{MOD}.time.sleep"):
			k.api_request(self.cfg, "PUT", "/x")
		self.assertEqual(len(calls), 1)

	def test_retry_after_is_obeyed_and_clamped(self):
		response = k.Response(status_code=429, headers={"Retry-After": "5"})
		self.assertEqual(k._retry_delay(response, 1), 5)

		absurd = k.Response(status_code=429, headers={"Retry-After": "99999"})
		self.assertEqual(k._retry_delay(absurd, 1), k.MAX_RETRY_AFTER)

		none = k.Response(status_code=503, headers={})
		self.assertEqual(k._retry_delay(none, 2), k.BACKOFF_SECONDS * 2)

	def test_a_junk_retry_after_falls_back_to_our_own_backoff(self):
		response = k.Response(status_code=429, headers={"Retry-After": "Wed, 21 Oct 2026"})
		self.assertEqual(k._retry_delay(response, 1), k.BACKOFF_SECONDS)


class TestSubmittedOnTarget(unittest.TestCase):
	"""KGGK submits the BOMs it receives. After that most of the record is frozen there."""

	def setUp(self):
		self.cfg = frappe._dict(to_site="https://t", headers={})

	def _refusal(self):
		return k.Response(
			status_code=417,
			data={"exc_type": "UpdateAfterSubmitError", "exception": "Cannot Update After Submit"},
		)

	def _theirs(self, blocked):
		"""`blocked` without the origin stamp.

		`_send` adds the three source-identity fields to every payload and they are
		`read_only`, so a target that has already submitted the record refuses them along with
		the real ones - on every update, for ever. They carry no information for the operator:
		they are constant for a record and were already correct over there. What this class is
		about is which of *their* fields could not move.
		"""
		identity = {f["fieldname"] for f in k.IDENTITY_FIELDS}
		return [f for f in blocked if f not in identity]

	def _current(self, **values):
		"""What the target holds now, for the comparison that decides what would change."""
		return k.Response(status_code=200, data={"data": dict(values)})

	def test_the_fields_that_can_still_change_are_sent_and_the_rest_reported(self):
		data = {"is_active": 1, "is_default": 1, "quantity": 5, "uom": "Nos"}
		with patch.object(k, "api_put", side_effect=[self._refusal(), k.Response(status_code=200)]) as put, patch.object(
			k, "get_target_submit_fields", return_value={"is_active", "is_default"}
		), patch.object(k, "ensure_identity_fields", return_value=True), patch.object(
			k, "api_get", return_value=self._current(is_active=0, is_default=0, quantity=1, uom="Kg")
		):
			response, action, target, blocked = k._send(
				self.cfg, "BOM", "B-1", data, lookup="B-1"
			)

		self.assertTrue(response.ok)
		self.assertEqual(put.call_args.kwargs["json"], {"is_active": 1, "is_default": 1})
		self.assertEqual(self._theirs(blocked), ["quantity", "uom"])
		self.assertIn("submitted on target", action)

	def test_nothing_sendable_reports_without_a_second_call(self):
		with patch.object(k, "api_put", return_value=self._refusal()) as put, patch.object(
			k, "get_target_submit_fields", return_value=set()
		), patch.object(k, "ensure_identity_fields", return_value=True), patch.object(
			k, "api_get", return_value=self._current(quantity=1)
		):
			response, action, target, blocked = k._send(
				self.cfg, "BOM", "B-1", {"quantity": 5}, lookup="B-1"
			)
		self.assertEqual(put.call_count, 1)
		self.assertEqual(self._theirs(blocked), ["quantity"])

	def test_a_submitted_target_never_becomes_a_second_bom(self):
		"""The refusal must not fall through to the 404 branch and POST a duplicate."""
		with patch.object(k, "api_put", side_effect=[self._refusal(), k.Response(status_code=200)]), patch.object(
			k, "get_target_submit_fields", return_value={"is_active"}
		), patch.object(k, "ensure_identity_fields", return_value=True), patch.object(
			k, "api_get", return_value=self._current(is_active=0, quantity=1)
		), patch.object(
			k, "api_post"
		) as post:
			k._send(self.cfg, "BOM", "B-1", {"is_active": 1, "quantity": 5}, lookup="B-1")
		post.assert_not_called()

	def test_an_unchanged_frozen_field_is_not_a_blocked_change(self):
		"""Every field was described as blocked whether or not it was being changed."""
		rows = [{"item_code": "I-1", "qty": 2}]
		current = self._current(
			is_active=0, quantity=5, items=[{"name": "row-x", "idx": 1, "item_code": "I-1", "qty": 2}]
		)
		with patch.object(k, "api_put", side_effect=[self._refusal(), k.Response(status_code=200)]) as put, patch.object(
			k, "get_target_submit_fields", return_value={"is_active"}
		), patch.object(k, "ensure_identity_fields", return_value=True), patch.object(
			k, "api_get", return_value=current
		):
			response, action, target, blocked = k._send(
				self.cfg, "BOM", "B-1", {"is_active": 1, "quantity": 5, "items": rows}, lookup="B-1"
			)
		self.assertEqual(self._theirs(blocked), [])
		self.assertEqual(put.call_args.kwargs["json"], {"is_active": 1})

	def test_nothing_changing_is_not_an_error(self):
		# The target's copy carries the identity stamp `_send` always sends.
		stamped = dict(k._identity_values("BOM", "B-1"), quantity=5)
		with patch.object(k, "api_put", return_value=self._refusal()) as put, patch.object(
			k, "get_target_submit_fields", return_value=set()
		), patch.object(k, "ensure_identity_fields", return_value=True), patch.object(
			k, "api_get", return_value=self._current(**stamped)
		):
			response, action, target, blocked = k._send(self.cfg, "BOM", "B-1", {"quantity": 5}, lookup="B-1")
		self.assertTrue(response.ok)
		self.assertEqual(blocked, [])
		self.assertEqual(put.call_count, 1)

	def test_unknown_after_submit_rules_change_nothing(self):
		"""Deciding on half an answer is how a permitted custom-field change was dropped."""
		with patch.object(k, "api_put", return_value=self._refusal()) as put, patch.object(
			k, "get_target_submit_fields", return_value=None
		), patch.object(k, "ensure_identity_fields", return_value=True), patch.object(k, "api_get") as get:
			response, action, target, blocked = k._send(self.cfg, "BOM", "B-1", {"quantity": 5}, lookup="B-1")
		self.assertFalse(response.ok)
		self.assertIn("could not be read", response.message())
		self.assertEqual(put.call_count, 1)
		get.assert_not_called()


class TestEffectiveSubmitRules(unittest.TestCase):
	"""What the target lets change after submit: its DocType, its Custom Fields, its Property
	Setters. The first was all that was read."""

	def setUp(self):
		self.cfg = frappe._dict(to_site="https://t-submit-rules", headers={})
		self.cache = {}
		cache = frappe._dict(
			get_value=lambda key, expires=False: self.cache.get(key),
			set_value=lambda key, value, expires_in_sec=None: self.cache.__setitem__(key, value),
		)
		patcher = patch.object(frappe, "cache", return_value=cache)
		patcher.start()
		self.addCleanup(patcher.stop)

	def _schema(self, setters):
		def get(_cfg, path, params=None, **_kw):
			if path.startswith("/api/resource/DocType/"):
				return k.Response(
					status_code=200,
					data={"data": {"fields": [
						{"fieldname": "is_active", "allow_on_submit": 1},
						{"fieldname": "quantity", "allow_on_submit": 0},
						{"fieldname": "remarks", "allow_on_submit": 0},
					]}},
				)
			if path == "/api/resource/Custom Field":
				return k.Response(status_code=200, data={"data": [
					{"fieldname": "custom_note", "allow_on_submit": 1},
					{"fieldname": "custom_frozen", "allow_on_submit": 0},
				]})
			if path == "/api/resource/Property Setter":
				return setters
			raise AssertionError(path)

		with patch.object(k, "api_get", side_effect=get):
			return k.get_target_submit_fields(self.cfg, "BOM")

	def test_custom_fields_and_property_setters_count(self):
		setters = k.Response(status_code=200, data={"data": [
			{"field_name": "remarks", "value": "1"},
			{"field_name": "is_active", "value": "0"},
		]})
		self.assertEqual(self._schema(setters), {"custom_note", "remarks"})

	def test_unreadable_property_setters_make_the_rules_unknown(self):
		self.assertIsNone(self._schema(k.Response(status_code=403)))


	def test_this_engine_never_submits_anything_itself(self):
		"""Submitting is irreversible on someone else's production site, and the REST route
		for it needs a full read-modify-write that would overwrite the record if it went
		wrong. Records land as drafts and KGGK submits them.

		`docstatus` being excluded from every payload is what makes that structural rather
		than a convention someone can forget."""
		source = io.open(k.__file__.replace(".pyc", ".py"), encoding="utf-8").read()
		self.assertNotIn("frappe.client.submit", source)
		self.assertNotIn("/api/method/frappe.client.cancel", source)
		self.assertIn("docstatus", k.ALWAYS_EXCLUDE)


class TestTargetOnlyFields(unittest.TestCase):
	"""Item.custom_copy_bom exists on KGGK and not here.

	Its value is on the Purchase Order a Manufacturing Plan raises at submit, so mirroring it
	onto `tabItem` on this site would be a column nothing here reads. The field is created on
	the target by Check / Prefill Target Site and filled at push time instead.
	"""

	def setUp(self):
		self.cfg = frappe._dict(to_site="https://t", headers={})
		self.run = _run(config=self.cfg)

	def test_the_field_is_not_on_this_site(self):
		"""The whole point: no column here, no patch here, nothing for anyone to maintain."""
		self.assertFalse(frappe.get_meta("Item").has_field("custom_copy_bom"))
		self.assertIn("custom_copy_bom", [f["fieldname"] for f in k.TARGET_ONLY_FIELDS["Item"]])

	def test_it_is_treated_as_a_link_so_the_target_name_is_substituted(self):
		"""Without this the item would point at our name for the BOM, which means something
		else over there."""
		self.assertEqual(k.link_fields("Item")["custom_copy_bom"], ("BOM", False))

	def test_it_is_dropped_and_deferred_when_the_bom_is_not_there_yet(self):
		"""Items are pushed before BOMs, so this is the normal case, not the exception."""
		doc = frappe._dict(doctype="Item", name="I-1")
		data = {"custom_copy_bom": "B-1"}
		with patch.object(k, "_link_exists", return_value=False), patch.object(
			k, "dynamic_link_fields", return_value={}
		):
			blocking = k._strip_missing_links(self.cfg, doc, data, self.run, {})

		self.assertEqual(blocking, [])
		self.assertNotIn("custom_copy_bom", data)
		self.assertEqual(self.run.deferred, [("Item", "I-1", "custom_copy_bom", "B-1", "BOM")])

	def test_the_prefill_offers_to_create_it_on_the_target(self):
		"""`_field_gaps` finds the rest by scanning this site's Custom Fields, and there is no
		Custom Field here to find."""
		with patch.object(k, "_prefill_doctypes", return_value=[("Item", None, None)]), patch.object(
			k, "get_target_fields", return_value={"item_code"}
		), patch.object(k, "_local_custom_fields", return_value={}):
			creatable, _standard, _info, _unreadable, _absent = k._field_gaps(self.cfg)

		copy_bom = [row for row in creatable if row["fieldname"] == "custom_copy_bom"]
		self.assertEqual(len(copy_bom), 1)
		self.assertEqual(copy_bom[0]["dt"], "Item")
		self.assertEqual(copy_bom[0]["insert_after"], "master_bom")
		# Not an identity field: the form may offer it as optional.
		self.assertNotIn("is_identity", copy_bom[0])

	def _push(self, allowed, copy_bom="B-1"):
		"""Run `push_item` against patched boundaries and return the payload `_send` got."""
		sent = {}

		def _capture(config, doctype, name, data, lookup=None, run=None, **_kwargs):
			sent.update(data)
			return k.Response(status_code=200), "created", name, []

		doc = frappe._dict(doctype="Item", name="I-1", item_code="I-1", modified="now")
		with patch.object(frappe.db, "exists", return_value=True), patch.object(
			frappe, "get_doc", return_value=doc
		), patch.object(k, "explicit_clears", return_value={}), patch.object(
			k, "get_target_fields", return_value=allowed
		), patch.object(
			k, "build_payload", return_value=({"item_code": "I-1"}, {})
		), patch.object(k, "_strip_missing_links", return_value=[]), patch.object(
			k, "_copy_bom_source_ready", return_value=True
		), patch.object(k, "copy_bom_for", return_value=copy_bom), patch.object(
			k, "target_name_if_known", return_value=None
		), patch.object(
			k, "_send", side_effect=_capture
		), patch.object(k, "mark_state"):
			self.assertTrue(k.push_item("I-1", self.cfg, self.run))
		return sent

	def test_the_value_reaches_the_payload(self):
		"""`build_payload` reads the doc, and the doc has no such field - so if this does not
		add it, nothing does."""
		self.assertEqual(self._push({"item_code", "custom_copy_bom"})["custom_copy_bom"], "B-1")

	def test_a_target_without_the_field_yet_is_reported_not_sent(self):
		"""Until Check / Prefill Target Site has run there is nowhere to put the value."""
		sent = self._push({"item_code"})
		self.assertNotIn("custom_copy_bom", sent)
		self.assertIn("Prefill", "\n".join(self.run.problems))

	def test_an_item_with_no_purchase_order_sends_nothing_extra(self):
		sent = self._push({"item_code", "custom_copy_bom"}, copy_bom=None)
		self.assertNotIn("custom_copy_bom", sent)
		self.assertEqual(self.run.problems, [])


class TestCopyBomSourceGuard(unittest.TestCase):
	"""Its own class: `TestCopyBomLookup` patches the very function under test here."""

	def test_a_missing_source_table_is_not_an_exception(self):
		"""`has_column` raises outright for a table that does not exist at all, and this is
		called inside a push."""
		with patch.object(frappe.db, "has_column", side_effect=Exception("no such table")):
			self.assertFalse(k._copy_bom_source_ready())


class TestCopyBomLookup(unittest.TestCase):
	"""Where the value comes from: the Manufacturing Plan row that ordered the item."""

	def setUp(self):
		# This bench has no Manufacturing Plan Table column to read; the query under test
		# assumes the site that runs it does.
		for target, attr in ((k, "_copy_bom_source_ready"), (frappe.db, "has_column")):
			patcher = patch.object(target, attr, return_value=True)
			patcher.start()
			self.addCleanup(patcher.stop)

	def _rows(self, *rows):
		return [frappe._dict(r) for r in rows]

	def test_it_reads_the_plan_row_and_the_newest_wins(self):
		"""Ordered oldest first, so the most recent plan is the one left standing."""
		rows = self._rows(
			{"item_code": "I-1", "copy_bom": "B-OLD"},
			{"item_code": "I-1", "copy_bom": "B-NEW"},
		)
		with patch.object(frappe, "get_all", return_value=rows) as get_all:
			found = k.copy_bom_map(["I-1"])

		self.assertEqual(found, {"I-1": "B-NEW"})
		self.assertEqual(get_all.call_count, 1)
		self.assertEqual(get_all.call_args.args[0], "Manufacturing Plan Table")
		self.assertEqual(get_all.call_args.kwargs["order_by"], "creation asc, parent asc, idx asc")

	def test_only_manufacturing_plan_rows_are_considered(self):
		"""`copy_bom` is a plan-table field, but a filter on parenttype is what keeps this
		query off any other doctype that ever reuses the child table."""
		with patch.object(frappe, "get_all", return_value=[]) as get_all:
			k.copy_bom_map(["I-1"])
		self.assertEqual(get_all.call_args.kwargs["filters"]["parenttype"], "Manufacturing Plan")

	def test_a_site_without_the_source_field_is_not_queried(self):
		"""Asking for a column that is not there is a SQL error, and this runs inside a push:
		the savepoint would turn it into "unexpected error" against every item in the chunk."""
		with patch.object(k, "_copy_bom_source_ready", return_value=False), patch.object(
			frappe, "get_all"
		) as get_all:
			self.assertEqual(k.copy_bom_map(["I-1"]), {"I-1": None})
		get_all.assert_not_called()

	def test_a_site_without_the_source_field_says_so_once(self):
		"""Silence would look exactly like every item simply having no plan row."""
		run = _run()
		with patch.object(k, "_copy_bom_source_ready", return_value=False):
			for name in ("I-1", "I-2", "I-3"):
				self.assertEqual(k.target_only_values(run, "Item", name), {})
		self.assertEqual(len(run.problems), 1)
		self.assertIn("SOURCE-FIELD-MISSING", run.problems[0])

	def test_an_item_with_no_plan_row_is_cached_as_a_miss(self):
		"""A key for every code asked about, so a miss is not re-queried per record."""
		with patch.object(frappe, "get_all", return_value=[]):
			self.assertEqual(k.copy_bom_map(["I-1", "I-2"]), {"I-1": None, "I-2": None})

	def test_nothing_is_queried_for_an_empty_chunk(self):
		with patch.object(frappe, "get_all") as get_all:
			self.assertEqual(k.copy_bom_map([]), {})
		get_all.assert_not_called()

	def test_the_run_cache_spares_a_second_query(self):
		run = _run()
		with patch.object(k, "copy_bom_map", return_value={"I-1": "B-1"}) as lookup:
			self.assertEqual(k.copy_bom_for(run, "I-1"), "B-1")
			self.assertEqual(k.copy_bom_for(run, "I-1"), "B-1")
		self.assertEqual(lookup.call_count, 1)

	def test_only_submitted_subcontracting_rows_can_decide_it(self):
		"""A newer draft, or an internal row, used to win simply by being newer."""
		with patch.object(frappe, "get_all", return_value=[]) as get_all:
			k.copy_bom_map(["I-1"])
		filters = get_all.call_args.kwargs["filters"]
		self.assertEqual(filters["docstatus"], 1)
		self.assertEqual(filters["subcontracting"], 1)

	def test_the_triggering_plans_choice_wins_over_a_later_plan(self):
		"""MP-A ordered I-1 from B-A. A later plan saying B-B must not rewrite MP-A's push."""
		run = _run(copy_boms={"I-1": "B-A"})
		with patch.object(k, "copy_bom_map", return_value={"I-1": "B-B"}) as lookup:
			self.assertEqual(k.copy_bom_for(run, "I-1"), "B-A")
		lookup.assert_not_called()

	def test_the_chosen_bom_joins_the_run(self):
		"""Choosing a Copy BOM and leaving it to arrive by chance is how an Item pointed at a
		BOM that was never sent."""
		run = _run()
		with patch.object(k, "copy_bom_for", return_value="B-COPY"):
			self.assertEqual(k.target_only_values(run, "Item", "I-1"), {"custom_copy_bom": "B-COPY"})
		self.assertIn("B-COPY", run.extra_boms)


class TestCopyBomJoinsTheRun(unittest.TestCase):
	"""The chosen Copy BOM is pushed in the same run as the item that points at it."""

	def _chunk(self, **kwargs):
		chunk = _Chunk(self, clock=iter([0] * 40), **kwargs)
		record = chunk._record

		def pick_copy_bom(name, run, counter):
			if name == "I-1":
				run.extra_boms["B-COPY"] = None
			return record(name, run, counter)

		chunk._record = pick_copy_bom
		return chunk

	def test_an_items_copy_bom_is_pushed_after_the_items(self):
		chunk = self._chunk(items=["I-1"], boms=["B-1"])
		with patch(f"{MOD}.is_on_target", return_value=False):
			chunk.run()
		self.assertEqual(chunk.pushed, ["I-1", "B-1", "B-COPY"])

	def test_a_copy_bom_already_on_the_target_is_not_sent_again(self):
		chunk = self._chunk(items=["I-1"], boms=["B-1"])
		with patch(f"{MOD}.is_on_target", return_value=True):
			chunk.run()
		self.assertEqual(chunk.pushed, ["I-1", "B-1"])

	def test_a_plans_choices_ride_to_the_next_chunk(self):
		clock = iter([0, 0, 10**6, 10**6, 10**6])
		chunk = _Chunk(self, items=["I-1", "I-2"], clock=clock, copy_boms={"I-2": "B-A"})
		chunk.run()
		self.assertEqual(chunk.enqueued["copy_boms"], {"I-2": "B-A"})


class TestAdoptOnDuplicate(unittest.TestCase):
	"""The hooks this engine replaced pushed by name and stamped no identity.

	So the target holds records `lookup_by_identity` cannot recognise. Each one answers "not
	there", is created, and the create dies on a duplicate primary key - for ever.
	"""

	def setUp(self):
		self.cfg = frappe._dict(to_site="https://t", headers={})
		self.run = _run(config=self.cfg)

	def _duplicate(self):
		return k.Response(
			status_code=409,
			data={
				"exc_type": "DuplicateEntryError",
				"exception": "frappe.exceptions.DuplicateEntryError: ('Item', 'I-1', ...)",
			},
		)

	def _theirs(self, identity=None):
		"""What the target says about the record it already has under our name."""
		return k.Response(status_code=200, data={"data": {"name": "I-1", **(identity or {})}})

	def _send(self, get, put=None):
		with patch.object(k, "ensure_identity_fields", return_value=True), patch.object(
			k, "lookup_by_identity", return_value=None
		), patch.object(k, "api_post", return_value=self._duplicate()), patch.object(
			k, "api_get", return_value=get
		), patch.object(
			k, "api_put", side_effect=put or [k.Response(status_code=200), k.Response(status_code=200)]
		) as api_put:
			result = k._send(self.cfg, "Item", "I-1", {"item_name": "ring"}, run=self.run)
		return result, api_put

	def test_an_unclaimed_record_is_stamped_and_then_updated(self):
		(response, action, target, blocked), api_put = self._send(self._theirs())

		self.assertTrue(response.ok)
		self.assertEqual(action, "updated")
		self.assertEqual(target, "I-1")

		# First the identity stamp, then the real payload.
		self.assertEqual(api_put.call_args_list[0].kwargs["json"], k._identity_values("Item", "I-1"))
		self.assertIn("item_name", api_put.call_args_list[1].kwargs["json"])

	def test_a_record_claimed_by_another_source_is_never_overwritten(self):
		theirs = self._theirs(
			{
				k.IDENTITY_SOURCE_SITE: "other.example.com",
				k.IDENTITY_SOURCE_DOCTYPE: "Item",
				k.IDENTITY_SOURCE_NAME: "SOMETHING-ELSE",
			}
		)
		(response, _action, _target, _blocked), api_put = self._send(theirs)

		api_put.assert_not_called()
		self.assertFalse(response.ok)
		self.assertIn("NAME-CONFLICT", "\n".join(self.run.problems))
		self.assertIn("other.example.com", "\n".join(self.run.problems))

	def test_a_duplicate_that_is_not_on_the_name_leaves_the_original_error(self):
		"""Some other unique index, then - there is nothing here to adopt."""
		(response, _action, _target, _blocked), api_put = self._send(k.Response(status_code=404))

		api_put.assert_not_called()
		self.assertFalse(response.ok)
		self.assertIn("DuplicateEntryError", response.message())

	def test_a_record_that_already_says_it_came_from_here_is_used_as_is(self):
		"""The identity lookup missed it - an index a moment behind the write."""
		(response, action, target, _blocked), api_put = self._send(
			self._theirs(k._identity_values("Item", "I-1"))
		)

		self.assertTrue(response.ok)
		self.assertEqual(action, "updated")
		self.assertEqual(target, "I-1")
		# No stamp: it is already stamped. Straight to the payload.
		self.assertEqual(api_put.call_count, 1)
		self.assertIn("item_name", api_put.call_args.kwargs["json"])

	def test_adoption_is_not_attempted_without_identity_fields_on_the_target(self):
		"""Without them there is nothing to stamp, and nothing to recognise it by next time."""
		with patch.object(k, "ensure_identity_fields", return_value=False), patch.object(
			k, "api_get"
		) as api_get:
			k._send(self.cfg, "Item", "I-1", {"item_name": "ring"}, run=self.run)
		api_get.assert_not_called()


class TestChildTableFields(unittest.TestCase):
	"""A BOM's metal, diamond and finding rows carry their own custom fields.

	One of those missing on the target rejects the entire BOM, with a message naming the
	child row rather than the field - so they have to be compared too.
	"""

	def test_a_child_field_the_target_lacks_is_dropped(self):
		df = frappe._dict(fieldname="metal_detail", options="BOM Metal Detail", fieldtype="Table")
		doc = frappe._dict(metal_detail=[frappe._dict(metal_type="Gold", custom_new="x", idx=1)])
		meta = frappe._dict(
			fields=[
				frappe._dict(fieldname="metal_type", fieldtype="Data"),
				frappe._dict(fieldname="custom_new", fieldtype="Data"),
			]
		)
		with patch.object(frappe, "get_meta", return_value=meta):
			rows = k._child_rows(doc, df, allowed={"metal_type", "idx"})
		self.assertEqual(rows, [{"metal_type": "Gold", "idx": 1}])

	def test_an_unknown_child_schema_sends_everything(self):
		"""Same fallback as the parent: better to let the target decide than to refuse."""
		df = frappe._dict(fieldname="metal_detail", options="BOM Metal Detail", fieldtype="Table")
		doc = frappe._dict(metal_detail=[frappe._dict(metal_type="Gold", custom_new="x", idx=1)])
		meta = frappe._dict(
			fields=[
				frappe._dict(fieldname="metal_type", fieldtype="Data"),
				frappe._dict(fieldname="custom_new", fieldtype="Data"),
			]
		)
		with patch.object(frappe, "get_meta", return_value=meta):
			rows = k._child_rows(doc, df, allowed=None)
		self.assertEqual(rows[0]["custom_new"], "x")

	def test_the_gap_is_only_reported_for_fields_that_carry_a_value(self):
		df = frappe._dict(fieldname="metal_detail", options="BOM Metal Detail", fieldtype="Table")
		doc = frappe._dict(
			metal_detail=[frappe._dict(metal_type="Gold", custom_used="x", custom_empty="")]
		)
		meta = frappe._dict(
			fields=[
				frappe._dict(fieldname="metal_type", fieldtype="Data"),
				frappe._dict(fieldname="custom_used", fieldtype="Data"),
				frappe._dict(fieldname="custom_empty", fieldtype="Data"),
			]
		)
		with patch.object(frappe, "get_meta", return_value=meta):
			gap = k._child_gap(doc, df, allowed={"metal_type"})
		self.assertEqual(gap, {"custom_used"})

	def test_the_prefill_reconciles_child_doctypes_too(self):
		meta = {
			"Item": frappe._dict(fields=[frappe._dict(fieldtype="Table", options="Item Variant Attribute")]),
			"BOM": frappe._dict(fields=[frappe._dict(fieldtype="Table", options="BOM Metal Detail")]),
			"Manufacturing Plan": frappe._dict(fields=[]),
		}
		with patch.object(frappe.db, "exists", return_value=True), patch.object(
			frappe, "get_meta", side_effect=lambda dt: meta[dt]
		):
			doctypes = k._prefill_doctype_names()
		self.assertIn("BOM Metal Detail", doctypes)
		self.assertIn("Item Variant Attribute", doctypes)


class TestSettingsValidation(unittest.TestCase):
	"""mandatory_depends_on only runs in the browser."""

	def _settings_doc(self, **kw):
		from gke_customization.gke_order_forms.doctype.data_migration_in_kggk import (
			data_migration_in_kggk as mod,
		)

		doc = mod.DataMigrationinKGGK(
			{"doctype": "Data Migration in KGGK", "name": "Data Migration in KGGK"}
		)
		doc.update({"enable_sync": 1, "to_site": "https://kggk.example.com",
		            "api_key": "k", "api_secret": "s", "from_site": ""})
		doc.update(kw)
		return doc

	def test_the_switch_cannot_be_turned_on_without_a_target(self):
		with patch.object(k, "current_site_hosts", return_value={"gk.example.com"}):
			with self.assertRaises(frappe.ValidationError):
				self._settings_doc(to_site="").validate_kggk_sync()

	def test_the_switch_cannot_be_turned_on_without_credentials(self):
		with patch.object(k, "current_site_hosts", return_value={"gk.example.com"}):
			with self.assertRaises(frappe.ValidationError):
				self._settings_doc(api_secret="").validate_kggk_sync()

	def test_pointing_it_at_this_site_is_refused_at_save_time(self):
		with patch.object(k, "current_site_hosts", return_value={"kggk.example.com"}):
			with self.assertRaises(frappe.ValidationError):
				self._settings_doc().validate_kggk_sync()

	def test_a_complete_configuration_saves(self):
		with patch.object(k, "current_site_hosts", return_value={"gk.example.com"}):
			self._settings_doc().validate_kggk_sync()

	def test_the_switch_being_off_validates_nothing(self):
		self._settings_doc(enable_sync=0, to_site="", api_key="", api_secret="").validate_kggk_sync()


class TestTargetCompany(unittest.TestCase):
	"""The two sites' Company records are named independently, and `company` is mandatory
	on a BOM - so a name the target does not have blocks the whole record."""

	SRC = "Gurukrupa Export Private Limited"
	TGT = "KGGK"

	def setUp(self):
		frappe.local.kggk_target_company = "unset"

	tearDown = setUp

	def _with(self, configured, fn):
		frappe.local.kggk_target_company = "unset"
		with patch.object(
			k, "setting", side_effect=lambda f, d=None: configured if f == "target_company" else d
		):
			try:
				return fn()
			finally:
				frappe.local.kggk_target_company = "unset"

	# -- translation -----------------------------------------------------------------

	def test_a_company_link_is_rewritten(self):
		self.assertEqual(
			self._with(self.TGT, lambda: k.translate_company("Link", "Company", self.SRC)),
			self.TGT,
		)

	def test_other_links_and_lookalike_fields_are_untouched(self):
		self.assertEqual(
			self._with(self.TGT, lambda: k.translate_company("Link", "Item Group", "Rings")),
			"Rings",
		)
		# A Data field whose options happen to say Company is not a link to one.
		self.assertEqual(
			self._with(self.TGT, lambda: k.translate_company("Data", "Company", self.SRC)),
			self.SRC,
		)

	# -- stamping --------------------------------------------------------------------

	def test_a_bom_gets_the_target_company(self):
		payload = {}
		self._with(self.TGT, lambda: k.stamp_company("BOM", payload))
		self.assertEqual(payload["company"], self.TGT)

	def test_an_item_with_no_defaults_row_gets_one(self):
		"""Item has no `company` field of its own; without this it arrives carrying none."""
		payload = {"item_code": "IT-1"}
		self._with(self.TGT, lambda: k.stamp_company("Item", payload))
		self.assertEqual(payload["item_defaults"], [{"company": self.TGT, "idx": 1}])

	def test_company_specific_defaults_are_never_carried_across(self):
		"""The regression this class exists for.

		Thirteen of Item Default's sixteen fields are links to Warehouse, Account or Cost
		Center, all scoped to the company of the row they sit in. Relabelling such a row with
		the target's company would point a KGGK Item at a Gurukrupa warehouse, or have it
		refused outright for an account that does not exist there.
		"""
		payload = {
			"item_defaults": [
				{
					"company": self.SRC,
					"default_warehouse": "Stores - GEPL",
					"expense_account": "Stock Expense - GEPL",
					"income_account": "Sales - GEPL",
					"buying_cost_center": "Main - GEPL",
					"idx": 1,
				}
			]
		}
		self._with(self.TGT, lambda: k.stamp_company("Item", payload))
		self.assertEqual(payload["item_defaults"], [{"company": self.TGT, "idx": 1}])

	def test_several_source_companies_collapse_to_one_row(self):
		"""One company on the target means one row; duplicates would fail the Item."""
		payload = {
			"item_defaults": [
				{"company": "Company A", "default_warehouse": "WH-A", "idx": 1},
				{"company": "Company B", "default_warehouse": "WH-B", "idx": 2},
			]
		}
		self._with(self.TGT, lambda: k.stamp_company("Item", payload))
		self.assertEqual(payload["item_defaults"], [{"company": self.TGT, "idx": 1}])

	def test_blank_target_company_changes_nothing(self):
		bom = {"company": self.SRC}
		self._with(None, lambda: k.stamp_company("BOM", bom))
		self.assertEqual(bom, {"company": self.SRC})

		item = {"item_code": "IT-1"}
		self._with(None, lambda: k.stamp_company("Item", item))
		self.assertEqual(item, {"item_code": "IT-1"}, "no row may be invented")

	def test_nothing_is_stamped_that_the_target_does_not_have(self):
		bom = {}
		self._with(self.TGT, lambda: k.stamp_company("BOM", bom, allowed_fields={"item"}))
		self.assertNotIn("company", bom)

		item = {}
		self._with(self.TGT, lambda: k.stamp_company("Item", item, allowed_fields={"item_code"}))
		self.assertNotIn("item_defaults", item)

	# -- preflight -------------------------------------------------------------------

	def _verify(self, configured, exists):
		cfg = frappe._dict(to_site="https://kggk.example.com", headers={})
		with patch.object(k, "api_exists", return_value=exists), patch.object(
			frappe.cache(), "get_value", return_value=None
		), patch.object(frappe.cache(), "set_value"):
			return self._with(configured, lambda: k.verify_target_company(cfg))

	def test_a_company_the_target_does_not_have_blocks_the_run(self):
		ok, message = self._verify(self.TGT, exists=False)
		self.assertFalse(ok)
		self.assertIn(self.TGT, message)

	def test_a_company_the_target_has_passes(self):
		self.assertTrue(self._verify(self.TGT, exists=True)[0])

	def test_no_configured_company_asks_nothing(self):
		cfg = frappe._dict(to_site="https://kggk.example.com", headers={})
		with patch.object(k, "api_exists") as asked:
			ok, _msg = self._with(None, lambda: k.verify_target_company(cfg))
		self.assertTrue(ok)
		asked.assert_not_called()

	def test_a_failed_check_does_not_block(self):
		"""Refusing to sync because a check timed out is worse than what it guards against."""
		self.assertTrue(self._verify(self.TGT, exists=None)[0])


class TestChildRowLinks(unittest.TestCase):
	"""A BOM row's `bom_no` is a sub-assembly, and it has a name of its own over there.

	Only the parent's links were translated, so a renumbered sub-assembly pointed at nothing -
	or, where KGGK had a BOM of that number, at a different recipe.
	"""

	def setUp(self):
		self.cfg = frappe._dict(to_site="https://t", headers={})
		self.run = _run(config=self.cfg)
		metas = {
			"BOM": frappe._dict(fields=[frappe._dict(fieldname="items", fieldtype="Table", options="BOM Item")]),
			"BOM Item": frappe._dict(
				fields=[
					frappe._dict(fieldname="item_code", fieldtype="Link", options="Item"),
					frappe._dict(fieldname="bom_no", fieldtype="Link", options="BOM"),
					frappe._dict(fieldname="uom", fieldtype="Link", options="UOM"),
				]
			),
		}
		patcher = patch.object(frappe, "get_meta", side_effect=lambda dt: metas[dt])
		patcher.start()
		self.addCleanup(patcher.stop)
		self.doc = frappe._dict(doctype="BOM", name="B-PARENT")

	def _data(self):
		return {"items": [{"idx": 1, "item_code": "I-1", "bom_no": "BOM-SUB-002", "uom": "Nos"}]}

	def test_a_sub_assembly_carries_the_targets_name(self):
		names = {"BOM-SUB-002": "BOM-SUB-001", "I-1": "I-1"}
		data = self._data()
		with patch.object(k, "remote_link_name", side_effect=lambda c, dt, v, *a, **kw: names[v]):
			blocking = k._translate_child_links(self.cfg, self.doc, data, self.run)
		self.assertEqual(blocking, [])
		self.assertEqual(data["items"][0]["bom_no"], "BOM-SUB-001")
		self.assertEqual(data["items"][0]["uom"], "Nos")

	def test_a_renamed_child_item_is_translated_too(self):
		names = {"BOM-SUB-002": "BOM-SUB-001", "I-1": "I-1-KG"}
		data = self._data()
		with patch.object(k, "remote_link_name", side_effect=lambda c, dt, v, *a, **kw: names[v]):
			k._translate_child_links(self.cfg, self.doc, data, self.run)
		self.assertEqual(data["items"][0]["item_code"], "I-1-KG")

	def test_an_unsent_sub_assembly_is_pushed_first(self):
		pushed = []
		state = {"BOM-SUB-002": None, "I-1": "I-1"}

		def push(doctype, name):
			pushed.append((doctype, name))
			state[name] = "BOM-SUB-001"
			return True

		data = self._data()
		with patch.object(k, "remote_link_name", side_effect=lambda c, dt, v, *a, **kw: state[v]):
			blocking = k._translate_child_links(self.cfg, self.doc, data, self.run, push_dependency=push)
		self.assertEqual(pushed, [("BOM", "BOM-SUB-002")])
		self.assertEqual(blocking, [])
		self.assertEqual(data["items"][0]["bom_no"], "BOM-SUB-001")

	def test_an_unresolvable_component_blocks_the_parent_and_is_not_dropped(self):
		data = self._data()
		with patch.object(
			k, "remote_link_name", side_effect=lambda c, dt, v, *a, **kw: None if dt == "BOM" else v
		):
			blocking = k._translate_child_links(
				self.cfg, self.doc, data, self.run, push_dependency=lambda dt, n: False
			)
		self.assertEqual(len(blocking), 1)
		self.assertIn("items row 1: bom_no BOM 'BOM-SUB-002'", blocking[0])
		self.assertEqual(data["items"][0]["bom_no"], "BOM-SUB-002")

	def test_a_bom_that_needs_itself_is_not_followed(self):
		self.run.bom_stack.add("B-PARENT")
		with patch.object(k, "push_bom") as push_bom, patch.object(frappe.db, "exists", return_value=True):
			self.assertFalse(k._dependency_pusher(self.cfg, self.run)("BOM", "B-PARENT"))
		push_bom.assert_not_called()


class TestOnlyACompleteTransferIsSynced(unittest.TestCase):
	"""The target accepted the record; that is not the same as the record having arrived.

	A failed attachment, a change a submitted record refused, a custom field the target did not
	have yet: each was logged, the record was stamped Synced at the new version, and the hourly
	check - which looks only for newer versions - never went back for it.
	"""

	def setUp(self):
		self.cfg = frappe._dict(to_site="https://t", headers={})
		self.run = _run(config=self.cfg)

	def _push_item(self, attachments=None, uploaded=None, follow_up_ok=True, blocked=()):
		doc = frappe._dict(doctype="Item", name="I-1", item_code="I-1", modified="2026-10-05 10:00:00")
		with ExitStack() as stack:
			enter = stack.enter_context
			enter(patch.object(frappe.db, "exists", return_value=True))
			enter(patch.object(frappe, "get_doc", return_value=doc))
			enter(patch.object(k, "get_target_fields", return_value=None))
			enter(patch.object(k, "build_payload", return_value=({"item_code": "I-1"}, dict(attachments or {}))))
			enter(patch.object(k, "target_only_values", return_value={}))
			enter(patch.object(k, "_translate_child_links", return_value=[]))
			enter(patch.object(k, "_strip_missing_links", return_value=[]))
			enter(patch.object(k, "explicit_clears", return_value={}))
			enter(patch.object(k, "target_name_if_known", return_value="I-1"))
			enter(patch.object(k, "_send", return_value=(k.Response(status_code=200), "updated", "I-1", list(blocked))))
			enter(patch.object(k, "upload_all", return_value=dict(uploaded or {})))
			enter(patch.object(k, "api_put", return_value=k.Response(status_code=200 if follow_up_ok else 500)))
			state = enter(patch.object(k, "mark_state"))
			self.assertTrue(k.push_item("I-1", self.cfg, self.run))
		return state.call_args

	def test_a_failed_attachment_keeps_the_item_partial(self):
		call = self._push_item(attachments={"image": "/files/ring.png"}, uploaded={})
		self.assertEqual(call.args[2], "Partial")
		self.assertIn("image", call.kwargs["error"])
		# The version that was attempted, so the retry knows what it owes.
		self.assertEqual(call.kwargs["local_modified"], "2026-10-05 10:00:00")

	def test_an_attachment_uploaded_but_not_linked_keeps_the_item_partial(self):
		call = self._push_item(
			attachments={"image": "/files/ring.png"}, uploaded={"image": "/files/x.png"}, follow_up_ok=False
		)
		self.assertEqual(call.args[2], "Partial")
		self.assertIn("not linked", call.kwargs["error"])

	def test_a_change_the_submitted_record_refused_keeps_it_partial(self):
		call = self._push_item(blocked=["description"])
		self.assertEqual(call.args[2], "Partial")
		self.assertIn("description", call.kwargs["error"])

	def test_everything_arriving_is_synced(self):
		call = self._push_item(attachments={"image": "/files/ring.png"}, uploaded={"image": "/files/x.png"})
		self.assertEqual(call.args[2], "Synced")

	def test_a_custom_field_the_target_lacks_is_owed_a_standard_one_is_not(self):
		meta = frappe._dict(
			fields=[
				frappe._dict(fieldname="custom_metal_note", fieldtype="Data"),
				frappe._dict(fieldname="new_v16_field", fieldtype="Data"),
			]
		)
		meta.get_field = lambda name: frappe._dict(is_custom_field=1 if name.startswith("custom_") else 0)
		doc = frappe._dict(doctype="Item", name="I-1", custom_metal_note="22K", new_v16_field="x")
		with patch.object(frappe, "get_meta", return_value=meta), patch.object(k, "stamp_company"):
			k.build_payload(doc, allowed_fields={"item_code"}, run=self.run)
		self.assertIn(("Item", "I-1"), self.run.incomplete)
		owed = self.run.unfinished_reasons[("Item", "I-1")]
		self.assertTrue(any("custom_metal_note" in r for r in owed))
		self.assertFalse(any("new_v16_field" in r for r in owed))

	def test_creating_the_missing_fields_gives_partial_records_their_retries_back(self):
		with patch.object(frappe.db, "set_value") as set_value:
			k._reset_partial_attempts("t")
		self.assertEqual(set_value.call_args.args[1], {"target_site": "t", "status": "Partial"})
		self.assertEqual(set_value.call_args.args[3], 0)

	def test_a_partial_state_row_keeps_the_version_it_attempted(self):
		"""Through a real Sync State save."""
		if not frappe.db.table_exists(k.STATE_DOCTYPE):
			self.skipTest("KGGK Sync State is not installed on this site")
		try:
			k.mark_state(
				"Item", "I-F03-TEST", "Partial", "t.example", error="image not transferred",
				local_modified="2026-10-05 10:00:00",
			)
			row = frappe.db.get_value(
				k.STATE_DOCTYPE,
				{"record_doctype": "Item", "record_name": "I-F03-TEST", "target_site": "t.example"},
				["status", "local_modified", "last_error", "attempts"],
				as_dict=True,
			)
			self.assertEqual(row.status, "Partial")
			self.assertEqual(str(row.local_modified), "2026-10-05 10:00:00")
			self.assertEqual(row.last_error, "image not transferred")
			self.assertEqual(row.attempts, 1)
		finally:
			frappe.db.rollback()


class TestTargetOwnedDefaults(unittest.TestCase):
	"""KGGK's Item Defaults are KGGK's. An update used to replace them with a bare company row."""

	TGT = "KG GK Jewellers Private Limited"

	def setUp(self):
		self.cfg = frappe._dict(to_site="https://t", headers={})
		self.data = {"description": "Ring", "item_defaults": [{"company": self.TGT, "idx": 1}]}

	def _update(self, target_rows=None, readable=True):
		target = k.Response(status_code=200, data={"data": {"name": "I-1", "item_defaults": target_rows or []}})
		with patch.object(k, "target_company", return_value=self.TGT), patch.object(
			k, "ensure_identity_fields", return_value=True
		), patch.object(
			k, "api_get", return_value=target if readable else k.Response(status_code=500)
		), patch.object(k, "api_put", return_value=k.Response(status_code=200)) as put:
			k._send(self.cfg, "Item", "I-1", self.data, lookup="I-1")
		return put.call_args.kwargs["json"]

	def test_an_update_leaves_kggks_configured_row_alone(self):
		sent = self._update([{"name": "r1", "company": self.TGT, "default_warehouse": "Stores - K"}])
		self.assertNotIn("item_defaults", sent)
		self.assertEqual(sent["description"], "Ring")

	def test_a_missing_company_row_is_added_without_dropping_the_others(self):
		other = {"name": "r1", "idx": 1, "company": "Other Co", "default_warehouse": "WH - O", "owner": "x"}
		sent = self._update([other])
		self.assertEqual(
			sent["item_defaults"],
			[{"name": "r1", "idx": 1, "company": "Other Co", "default_warehouse": "WH - O"}, {"company": self.TGT}],
		)

	def test_unreadable_target_defaults_are_left_unchanged(self):
		self.assertNotIn("item_defaults", self._update(readable=False))

	def test_a_new_item_is_still_seeded_with_the_company_row(self):
		created = k.Response(status_code=200, data={"data": {"name": "I-1"}})
		with patch.object(k, "ensure_identity_fields", return_value=True), patch.object(
			k, "lookup_by_identity", return_value=None
		), patch.object(k, "api_post", return_value=created) as post:
			k._send(self.cfg, "Item", "I-1", self.data)
		self.assertEqual(post.call_args.kwargs["json"]["item_defaults"], [{"company": self.TGT, "idx": 1}])


class TestExplicitClears(unittest.TestCase):
	"""A value removed here has to be removed there; the REST update only touches what it is
	sent, so an omitted field used to keep its old value on KGGK for ever."""

	def setUp(self):
		self.cfg = frappe._dict(to_site="https://t", headers={})

	def _clears(self, values, allowed=None):
		fields = [
			("description", "Text"),
			("brand", "Link"),
			("image", "Attach Image"),
			("finding_detail", "Table"),
			("item_defaults", "Table"),
			("variant_of", "Link"),
			("custom_kggk_source_name", "Data"),
			("qty", "Float"),
			("is_stock_item", "Check"),
			("modified", "Datetime"),
			("only_here", "Data"),
		]
		meta = frappe._dict(fields=[frappe._dict(fieldname=n, fieldtype=t) for n, t in fields])
		doc = frappe._dict(doctype="Item", name="I-1", **values)
		with patch.object(frappe, "get_meta", return_value=meta):
			return k.explicit_clears(doc, allowed)

	def test_empty_values_become_explicit_clears(self):
		clears = self._clears({"qty": 0, "is_stock_item": 0, "finding_detail": [], "image": ""})
		self.assertEqual(clears["description"], None)
		self.assertEqual(clears["brand"], None)
		self.assertEqual(clears["image"], "")
		self.assertEqual(clears["finding_detail"], [])

	def test_zero_and_false_are_values_not_clears(self):
		clears = self._clears({"qty": 0, "is_stock_item": 0})
		self.assertNotIn("qty", clears)
		self.assertNotIn("is_stock_item", clears)

	def test_target_owned_and_immutable_fields_are_never_cleared(self):
		clears = self._clears({})
		for field in ("item_defaults", "variant_of", "custom_kggk_source_name", "modified"):
			self.assertNotIn(field, clears)

	def test_fields_the_target_does_not_have_are_never_cleared(self):
		clears = self._clears({}, allowed={"description", "brand"})
		self.assertEqual(set(clears), {"description", "brand"})

	def test_clears_go_on_an_update_and_never_on_a_create(self):
		with patch.object(k, "ensure_identity_fields", return_value=True), patch.object(
			k, "api_put", return_value=k.Response(status_code=200)
		) as put:
			k._send(self.cfg, "BOM", "B-1", {"item": "I-1", "quantity": 1}, lookup="B-1", clears={"finding_detail": [], "remarks": None})
		self.assertEqual(put.call_args.kwargs["json"]["finding_detail"], [])
		self.assertIsNone(put.call_args.kwargs["json"]["remarks"])

		created = k.Response(status_code=200, data={"data": {"name": "B-1"}})
		with patch.object(k, "ensure_identity_fields", return_value=True), patch.object(
			k, "lookup_by_identity", return_value=None
		), patch.object(k, "api_post", return_value=created) as post:
			k._send(self.cfg, "BOM", "B-1", {"item": "I-1", "quantity": 1}, clears={"remarks": None})
		self.assertNotIn("remarks", post.call_args.kwargs["json"])

	def test_a_value_always_beats_a_clear(self):
		with patch.object(k, "ensure_identity_fields", return_value=True), patch.object(
			k, "api_put", return_value=k.Response(status_code=200)
		) as put:
			k._send(self.cfg, "BOM", "B-1", {"remarks": "kept"}, lookup="B-1", clears={"remarks": None})
		self.assertEqual(put.call_args.kwargs["json"]["remarks"], "kept")


class TestTemplateAttributesFollowTheSource(unittest.TestCase):
	"""A new variant is checked against its template's rows on the target, not against ours.

	MU06453's "Distance Between Kadi To Mugappu" row was made numeric here after the template
	had gone across. KGGK kept the old row, refused MU06453-002 - "Attribute Value 7.0 is not
	valid for the selected attribute" - and with it the BOM, and the Purchase Order behind both.
	"""

	META = {
		"owner": "someone@kggk",
		"creation": "2026-08-08 10:29:31",
		"modified": "2026-08-08 10:29:31",
		"modified_by": "someone@kggk",
		"docstatus": 0,
		"doctype": "Item Variant Attribute",
		"parent": "MU",
		"parentfield": "attributes",
		"parenttype": "Item",
	}

	def setUp(self):
		self.cfg = frappe._dict(to_site="https://t", headers={})
		self.run = _run(config=self.cfg)

	@staticmethod
	def _variant(**values):
		attributes = [frappe._dict(attribute=a, attribute_value=v) for a, v in values.items()]
		return frappe._dict(doctype="Item", name="MU-002", item_code="MU-002", variant_of="MU", attributes=attributes)

	@staticmethod
	def _flags(attribute, numeric=0, start=0.0, end=0.0, step=0.0):
		return {
			"attribute": attribute,
			"numeric_values": numeric,
			"from_range": start,
			"to_range": end,
			"increment": step,
		}

	def _theirs(self, name, idx, attribute, **flags):
		"""A row as the target's REST API returns it - Frappe's own columns included."""
		return {"name": name, "idx": idx, **self.META, **self._flags(attribute, **flags)}

	def _align(self, variant, ours, theirs, get_ok=True, put_ok=True):
		get = (
			k.Response(status_code=200, data={"data": {"name": "MU", "attributes": theirs}})
			if get_ok
			else k.Response(status_code=500, text="target down")
		)
		put = k.Response(status_code=200) if put_ok else k.Response(status_code=417, text="refused")
		with patch.object(frappe, "get_all", return_value=[frappe._dict(r) for r in ours]) as get_all, patch.object(
			k, "target_name_for", side_effect=lambda doctype, name, target: name
		), patch.object(k, "api_get", return_value=get) as api_get, patch.object(
			k, "api_put", return_value=put
		) as api_put:
			result = k.align_template_attributes(self.cfg, variant, self.run)
		return result, frappe._dict(get_all=get_all, api_get=api_get, api_put=api_put)

	def test_a_stale_numeric_row_is_corrected_in_place(self):
		result, calls = self._align(
			self._variant(**{"Metal Colour": "Yellow", "Distance": "7"}),
			ours=[self._flags("Metal Colour"), self._flags("Distance", 1, 0.0, 1000.0, 0.01)],
			theirs=[self._theirs("row-1", 1, "Metal Colour"), self._theirs("row-2", 2, "Distance")],
		)

		self.assertTrue(result)
		calls.api_put.assert_called_once()
		self.assertEqual(calls.api_put.call_args.args[1], "/api/resource/Item/MU")
		first, second = calls.api_put.call_args.kwargs["json"]["attributes"]
		# The same row, under the target's own name - corrected, not deleted and re-made.
		self.assertEqual(second["name"], "row-2")
		self.assertEqual(
			(second["numeric_values"], second["from_range"], second["to_range"], second["increment"]),
			(1, 0.0, 1000.0, 0.01),
		)
		# A PUT replaces the table, so the row that was fine goes back too, as it was.
		self.assertEqual(first, {"name": "row-1", "idx": 1, **self._flags("Metal Colour")})
		for row in (first, second):
			self.assertFalse(set(row) & set(self.META), row)

	def test_an_attribute_the_template_lacks_is_added(self):
		"""NE00491's variants: "Attribute Sizer Type is not valid for the selected template"."""
		result, calls = self._align(
			self._variant(**{"Metal Colour": "Yellow", "Sizer Type": "Screw"}),
			ours=[self._flags("Metal Colour"), self._flags("Sizer Type")],
			theirs=[self._theirs("row-1", 1, "Metal Colour")],
		)

		self.assertTrue(result)
		rows = calls.api_put.call_args.kwargs["json"]["attributes"]
		self.assertEqual([row["attribute"] for row in rows], ["Metal Colour", "Sizer Type"])
		self.assertEqual(rows[1], self._flags("Sizer Type"))

	def test_only_the_attributes_the_variant_carries_are_considered(self):
		"""They are what the target checks on create; the rest of the template is its own."""
		result, calls = self._align(
			self._variant(**{"Metal Colour": "Yellow", "Back Side Size": ""}),
			ours=[self._flags("Metal Colour")],
			theirs=[self._theirs("row-1", 1, "Metal Colour")],
		)

		self.assertTrue(result)
		self.assertEqual(calls.get_all.call_args.kwargs["filters"]["attribute"], ("in", ["Metal Colour"]))
		calls.api_put.assert_not_called()

	def test_a_template_already_in_step_is_not_written(self):
		result, calls = self._align(
			self._variant(Distance="7"),
			ours=[self._flags("Distance", 1, 0.0, 1000.0, 0.01)],
			theirs=[self._theirs("row-1", 1, "Distance", numeric=1, start=0.0, end=1000.0, step=0.01)],
		)

		self.assertTrue(result)
		calls.api_put.assert_not_called()

	def test_a_list_attribute_here_leaves_a_numeric_row_there_alone(self):
		"""A numeric row there never consults a list; turning it into one could only refuse more."""
		result, calls = self._align(
			self._variant(**{"Metal Colour": "Yellow"}),
			ours=[self._flags("Metal Colour")],
			theirs=[self._theirs("row-1", 1, "Metal Colour", numeric=1, start=0.0, end=10.0, step=1.0)],
		)

		self.assertTrue(result)
		calls.api_put.assert_not_called()

	def test_a_variant_with_no_values_asks_nothing(self):
		result, calls = self._align(self._variant(Distance=""), ours=[], theirs=[])

		self.assertTrue(result)
		calls.api_get.assert_not_called()

	def test_a_template_that_cannot_be_read_is_reported_and_not_written(self):
		result, calls = self._align(
			self._variant(Distance="7"),
			ours=[self._flags("Distance", 1, 0.0, 1000.0, 0.01)],
			theirs=[],
			get_ok=False,
		)

		self.assertFalse(result)
		calls.api_put.assert_not_called()
		self.assertEqual(self.run.mismatches, 1)
		self.assertIn("TEMPLATE-ATTRIBUTES", "\n".join(self.run.problems))

	def test_a_refused_correction_is_reported(self):
		result, _calls = self._align(
			self._variant(Distance="7"),
			ours=[self._flags("Distance", 1, 0.0, 1000.0, 0.01)],
			theirs=[self._theirs("row-1", 1, "Distance")],
			put_ok=False,
		)

		self.assertFalse(result)
		problems = "\n".join(self.run.problems)
		self.assertIn("TEMPLATE-ATTRIBUTES", problems)
		self.assertIn("MU-002", problems)

	# -- reads, writes and races -----------------------------------------------------

	STALE = "2026-08-08 10:29:31.110845"
	FRESH = "2026-10-22 18:00:00.000000"

	def _template(self, modified, **flags):
		return {"name": "MU", "modified": modified, "attributes": [self._theirs("row-1", 1, "Distance", **flags)]}

	def _boundaries(self, gets, puts):
		"""Patch the target with queued answers; return the mocks."""
		stack = ExitStack()
		self.addCleanup(stack.close)
		enter = stack.enter_context
		enter(patch.object(frappe, "get_all", return_value=[frappe._dict(self._flags("Distance", 1, 0.0, 1000.0, 0.01))]))
		enter(patch.object(k, "target_name_for", side_effect=lambda doctype, name, target: name))
		api_get = enter(patch.object(k, "api_get", side_effect=gets))
		api_put = enter(patch.object(k, "api_put", side_effect=puts))
		return api_get, api_put

	def test_the_write_carries_the_modified_it_was_read_at(self):
		"""So a template another worker corrected in between is refused, not overwritten."""
		_get, api_put = self._boundaries(
			gets=[k.Response(status_code=200, data={"data": self._template(self.STALE)})],
			puts=[k.Response(status_code=200)],
		)

		self.assertTrue(k.align_template_attributes(self.cfg, self._variant(Distance="7"), self.run))
		self.assertEqual(api_put.call_args.kwargs["json"]["modified"], self.STALE)

	def test_a_template_changed_in_between_is_read_again_and_retried_once(self):
		aligned = self._template(self.FRESH, numeric=1, start=0.0, end=1000.0, step=0.01)
		api_get, api_put = self._boundaries(
			gets=[
				k.Response(status_code=200, data={"data": self._template(self.STALE)}),
				k.Response(status_code=200, data={"data": aligned}),
			],
			puts=[k.Response(status_code=417, data={"exc_type": "TimestampMismatchError"})],
		)

		# The second read finds it already aligned by the other worker, so nothing is written.
		self.assertTrue(k.align_template_attributes(self.cfg, self._variant(Distance="7"), self.run))
		self.assertEqual(api_get.call_count, 2)
		self.assertEqual(api_put.call_count, 1)
		self.assertEqual(self.run.mismatches, 0)

	def test_a_second_timestamp_refusal_is_reported(self):
		_get, api_put = self._boundaries(
			gets=[k.Response(status_code=200, data={"data": self._template(self.STALE)})] * 2,
			puts=[k.Response(status_code=417, data={"exc_type": "TimestampMismatchError"})] * 2,
		)

		self.assertFalse(k.align_template_attributes(self.cfg, self._variant(Distance="7"), self.run))
		self.assertEqual(api_put.call_count, 2)
		self.assertIn("TEMPLATE-ATTRIBUTES", "\n".join(self.run.problems))

	def test_the_variants_of_one_template_read_it_once_per_run(self):
		"""The write's answer replaces the cached read, so the next variant finds it aligned."""
		aligned = self._template(self.FRESH, numeric=1, start=0.0, end=1000.0, step=0.01)
		api_get, api_put = self._boundaries(
			gets=[k.Response(status_code=200, data={"data": self._template(self.STALE)})],
			puts=[k.Response(status_code=200, data={"data": aligned})],
		)

		for name in ("MU-002", "MU-003"):
			variant = self._variant(Distance="7")
			variant.name = variant.item_code = name
			self.assertTrue(k.align_template_attributes(self.cfg, variant, self.run))

		self.assertEqual(api_get.call_count, 1)
		self.assertEqual(api_put.call_count, 1)

	def test_a_failed_write_does_not_leave_its_edit_in_the_cache(self):
		api_get, _put = self._boundaries(
			gets=[k.Response(status_code=200, data={"data": self._template(self.STALE)})] * 2,
			puts=[k.Response(status_code=417, text="refused"), k.Response(status_code=200)],
		)

		self.assertFalse(k.align_template_attributes(self.cfg, self._variant(Distance="7"), self.run))
		self.assertTrue(k.align_template_attributes(self.cfg, self._variant(Distance="7"), self.run))
		# Read again after the refusal, rather than trusting a copy that was never written.
		self.assertEqual(api_get.call_count, 2)

	# -- when `push_item` asks for it ------------------------------------------------

	def _push(self, template_exists, variant_known=None):
		"""Push the variant against patched boundaries; return the order things happened in."""
		order = []
		doc = self._variant(Distance="7")
		doc.modified = "2026-10-20 14:17:21"
		with ExitStack() as stack:
			enter = stack.enter_context
			enter(patch.object(frappe.db, "exists", return_value=True))
			enter(patch.object(frappe, "get_doc", return_value=doc))
			enter(patch.object(k, "target_name_for", side_effect=lambda doctype, name, target: name))
			enter(patch.object(k, "api_exists", return_value=template_exists))
			enter(patch.object(k, "target_name_if_known", return_value=variant_known))
			enter(patch.object(k, "get_target_fields", return_value=None))
			enter(patch.object(k, "build_payload", return_value=({"item_code": "MU-002"}, {})))
			enter(patch.object(k, "target_only_values", return_value={}))
			enter(patch.object(k, "_translate_child_links", return_value=[]))
			enter(patch.object(k, "_strip_missing_links", return_value=[]))
			enter(patch.object(k, "explicit_clears", return_value={}))
			enter(patch.object(k, "mark_state"))
			enter(
				patch.object(
					k,
					"align_template_attributes",
					side_effect=lambda config, variant, run: order.append(("align", variant.name)),
				)
			)
			enter(
				patch.object(
					k,
					"_send",
					side_effect=lambda config, doctype, name, data, **kwargs: (
						order.append(("send", name)) or (k.Response(status_code=200), "created", name, [])
					),
				)
			)
			push_item = k.push_item
			# The recursive call for the template resolves through the module, so it lands here.
			pushed_template = enter(patch.object(k, "push_item", return_value=True))
			self.assertTrue(push_item("MU-002", self.cfg, self.run))
		return order, pushed_template

	def test_a_new_variant_has_its_existing_template_aligned_before_it_is_sent(self):
		order, pushed_template = self._push(template_exists=True)

		self.assertEqual(order, [("align", "MU-002"), ("send", "MU-002")])
		pushed_template.assert_not_called()

	def test_a_variant_the_target_already_holds_is_not_aligned(self):
		"""An update never sends attributes, so the template's rows cannot refuse it."""
		order, _pushed_template = self._push(template_exists=True, variant_known="MU-002")

		self.assertEqual(order, [("send", "MU-002")])

	def test_a_template_created_in_this_run_is_not_aligned(self):
		"""It was just made from our rows."""
		order, pushed_template = self._push(template_exists=False)

		pushed_template.assert_called_once()
		self.assertEqual(pushed_template.call_args.args[0], "MU")
		self.assertEqual(order, [("send", "MU-002")])

	def test_an_unanswered_existence_check_changes_nothing(self):
		"""Neither pushed nor aligned on a guess - the variant goes as it always did."""
		order, pushed_template = self._push(template_exists=None)

		pushed_template.assert_not_called()
		self.assertEqual(order, [("send", "MU-002")])


class TestReviseFieldGoesAcross(unittest.TestCase):
	"""Revise Field writes a variant's attribute rows with `frappe.db.set_value`, so no Item save
	happens and no Item push could carry them. The revision itself is sent to KGGK."""

	def setUp(self):
		self.cfg = frappe._dict(to_site="https://kggk.example.com", headers={})
		self.lookup = MagicMock(return_value=None)

	@staticmethod
	def _revision(**values):
		doc = frappe._dict(doctype="Revise Field", name="UP-7", item="MU06453-002")
		doc.update(values)
		return doc

	# -- the save ----------------------------------------------------------------------

	def _save(self, revision, enabled=True, log_name="LOG-1"):
		with ExitStack() as stack:
			enter = stack.enter_context
			enter(patch.object(k, "in_reentrant_context", return_value=False))
			enter(patch.object(k, "is_sync_enabled", return_value=enabled))
			enter(patch.object(k, "setting", return_value=1))
			enter(patch.object(k, "get_sync_config", return_value=(self.cfg, None)))
			state = enter(patch.object(k, "mark_state"))
			open_log = enter(patch.object(k, "_open_revise_field_log", return_value=log_name))
			dispatch = enter(patch.object(k, "_dispatch"))
			k.queue_revise_field(revision)
		return state, open_log, dispatch

	def test_a_save_writes_a_pending_state_and_a_log_then_queues_the_push(self):
		state, open_log, dispatch = self._save(self._revision(sizer_type="Anna"))

		state.assert_called_once_with("Revise Field", "UP-7", "Pending", "kggk.example.com")
		open_log.assert_called_once_with("UP-7", self.cfg, "kggk_revise_field::UP-7")
		dispatch.assert_called_once()
		self.assertEqual(dispatch.call_args.kwargs["method"], k.REVISE_FIELD_METHOD)
		self.assertEqual(dispatch.call_args.kwargs["name"], "UP-7")
		self.assertEqual(dispatch.call_args.kwargs["log_name"], "LOG-1")

	def test_nothing_is_written_with_the_sync_off_or_nothing_to_send(self):
		for revision, enabled in ((self._revision(sizer_type="Anna"), False), (self._revision(), True)):
			state, open_log, dispatch = self._save(revision, enabled=enabled)
			state.assert_not_called()
			open_log.assert_not_called()
			dispatch.assert_not_called()

	def test_a_queueing_error_reaches_the_error_log_and_does_not_fail_the_save(self):
		with patch.object(k, "in_reentrant_context", return_value=False), patch.object(
			k, "is_sync_enabled", return_value=True
		), patch.object(k, "setting", return_value=1), patch.object(
			k, "get_sync_config", side_effect=RuntimeError("boom")
		), patch.object(k.frappe, "log_error") as log_error:
			k.queue_revise_field(self._revision(sizer_type="Anna"))

		log_error.assert_called_once()

	def test_the_queued_log_is_written_for_the_revise_field(self):
		with patch.object(k.frappe.db, "get_value", return_value=None), patch.object(
			k.frappe, "get_doc"
		) as get_doc:
			get_doc.return_value.name = "LOG-9"
			name = k._open_revise_field_log("UP-7", self.cfg, "kggk_revise_field::UP-7")

		values = get_doc.call_args.args[0]
		self.assertEqual(name, "LOG-9")
		self.assertEqual(
			(values["trigger"], values["reference"], values["status"], values["job_id"]),
			("Revise Field", "UP-7", k.STATUS_QUEUED, "kggk_revise_field::UP-7"),
		)
		get_doc.return_value.insert.assert_called_once()

	def test_a_second_save_reuses_the_log_still_waiting_in_the_queue(self):
		with patch.object(k.frappe.db, "get_value", return_value="LOG-3"), patch.object(
			k.frappe, "get_doc"
		) as get_doc:
			name = k._open_revise_field_log("UP-7", self.cfg, "kggk_revise_field::UP-7")

		self.assertEqual(name, "LOG-3")
		get_doc.assert_not_called()

	# -- the job -----------------------------------------------------------------------

	def _push(self, revision, target_item="MU06453-002-K", response=None, found=None):
		"""Run the push; `target_item` is Sync State's name, `found` what KGGK says when asked."""
		response = response or k.Response(status_code=200)
		self.lookup.return_value = found
		with ExitStack() as stack:
			enter = stack.enter_context
			enter(patch.object(k, "in_reentrant_context", return_value=False))
			enter(patch.object(k, "get_sync_config", return_value=(self.cfg, None)))
			enter(patch.object(frappe, "get_doc", return_value=revision))
			enter(patch.object(k, "target_name_if_known", return_value=target_item))
			enter(patch.object(k, "lookup_by_identity", self.lookup))
			enter(patch.object(k, "verify_target_company", return_value=(True, "")))
			enter(patch.object(k.SyncRun, "_open_log", return_value=None))
			post = enter(patch.object(k, "api_post", return_value=response))
			mismatch = enter(patch.object(k.SyncRun, "mismatch", autospec=True))
			finish = enter(patch.object(k.SyncRun, "finish", autospec=True))
			row = enter(patch.object(k.SyncRun, "row", autospec=True))
			self.state = enter(patch.object(k, "mark_state"))
			k.push_revise_field("UP-7")
		self.finish, self.row = finish, row
		return post, mismatch

	def _rows(self):
		return [c.args[1:4] for c in self.row.call_args_list]

	def test_the_revision_is_created_on_kggk_against_kggks_item_name(self):
		post, mismatch = self._push(self._revision(sizer_type="Anna", chain_length=0, lock_type=""))

		post.assert_called_once()
		self.assertEqual(post.call_args.args[1], "/api/resource/Revise Field")
		# 0 is a value, as in ReviseField.validate; an empty field is not.
		self.assertEqual(
			post.call_args.kwargs["json"], {"item": "MU06453-002-K", "sizer_type": "Anna", "chain_length": 0}
		)
		mismatch.assert_not_called()

	def test_a_success_completes_the_log_and_marks_the_revise_field_synced(self):
		self._push(self._revision(sizer_type="Anna"))

		self.assertEqual(self._rows(), [("Item", "MU06453-002", "Synced")])
		self.assertEqual(self.finish.call_args.args[1], k.STATUS_COMPLETED)
		self.state.assert_called_once_with(
			"Revise Field", "UP-7", "Synced", "kggk.example.com", target_name="MU06453-002-K", local_modified=None
		)

	def test_synced_is_stamped_with_the_version_the_job_sent_not_the_latest(self):
		self._push(self._revision(sizer_type="Anna", modified="2026-10-27 10:00:00"))

		self.assertEqual(self.state.call_args.kwargs["local_modified"], "2026-10-27 10:00:00")

	def test_sync_states_name_is_used_without_asking_kggk(self):
		self._push(self._revision(sizer_type="Anna"), target_item="KG-MU06453-002")

		self.lookup.assert_not_called()

	def test_kggks_name_is_found_by_source_identity_when_sync_state_lacks_it(self):
		post, _mismatch = self._push(
			self._revision(sizer_type="Anna"), target_item=None, found="KG-MU06453-002"
		)

		self.lookup.assert_called_once()
		self.assertEqual(self.lookup.call_args.args[1:3], ("Item", "MU06453-002"))
		self.assertEqual(post.call_args.kwargs["json"]["item"], "KG-MU06453-002")

	def test_a_failed_identity_lookup_fails_the_log_and_the_state_and_sends_nothing(self):
		post, mismatch = self._push(
			self._revision(sizer_type="Anna"), target_item=None, found=k._LOOKUP_FAILED
		)

		post.assert_not_called()
		mismatch.assert_called_once()
		self.assertEqual(mismatch.call_args.kwargs["kind"], "REVISE-FIELD")
		self.assertEqual(self._rows(), [("Item", "MU06453-002", "Failed")])
		self.assertEqual(self.finish.call_args.args[1], k.STATUS_FAILED)
		self.assertEqual(self.state.call_args.args[:3], ("Revise Field", "UP-7", "Failed"))

	def test_an_item_kggk_does_not_hold_is_skipped_and_closed_out(self):
		post, mismatch = self._push(self._revision(sizer_type="Anna"), target_item=None, found=None)

		self.lookup.assert_called_once()
		post.assert_not_called()
		mismatch.assert_not_called()
		self.assertEqual(self._rows(), [("Item", "MU06453-002", "Skipped")])
		self.assertEqual(self.finish.call_args.args[1], k.STATUS_COMPLETED)
		# Not left Pending: nothing is owed to KGGK, and the note says why nothing was sent.
		self.assertEqual(self.state.call_args.args[:3], ("Revise Field", "UP-7", "Synced"))
		self.assertIn("not on KGGK", self.state.call_args.kwargs["error"])

	def test_a_refusal_fails_the_log_and_the_revise_fields_own_state(self):
		_post, mismatch = self._push(
			self._revision(sizer_type="Anna"),
			response=k.Response(status_code=417, text="Attribute Value Anna not found"),
		)

		mismatch.assert_called_once()
		self.assertEqual(mismatch.call_args.kwargs["kind"], "REVISE-FIELD")
		self.assertIn("UP-7", mismatch.call_args.args[3])
		self.assertEqual(self._rows(), [("Item", "MU06453-002", "Failed")])
		self.assertEqual(self.finish.call_args.args[1], k.STATUS_FAILED)
		self.state.assert_called_once()
		self.assertEqual(self.state.call_args.args, ("Revise Field", "UP-7", "Failed", "kggk.example.com"))
		self.assertEqual(self.state.call_args.kwargs["target_name"], "MU06453-002-K")
		self.assertIn("UP-7", self.state.call_args.kwargs["error"])

	def test_the_items_own_state_is_never_touched(self):
		self._push(self._revision(sizer_type="Anna"))
		ok = list(self.state.call_args_list)
		self._push(
			self._revision(sizer_type="Anna"), response=k.Response(status_code=417, text="refused")
		)

		for call in ok + list(self.state.call_args_list):
			self.assertEqual(call.args[0], "Revise Field")

	def test_an_unexpected_error_reaches_the_error_log_and_closes_the_queued_log(self):
		with patch.object(k, "in_reentrant_context", return_value=False), patch.object(
			k, "get_sync_config", side_effect=RuntimeError("boom")
		), patch.object(k.frappe, "log_error") as log_error, patch.object(
			k, "_close_revise_field_log"
		) as close, patch.object(k, "_settle_revise_field_state") as settle:
			k.push_revise_field("UP-7", log_name="LOG-1")

		log_error.assert_called_once()
		self.assertIn("UP-7", log_error.call_args.args[1])
		close.assert_called_once()
		self.assertEqual(close.call_args.args[:2], ("LOG-1", k.STATUS_FAILED))
		# The Pending row written at the save does not stay Pending.
		self.assertEqual(settle.call_args.args[:2], ("UP-7", "Failed"))

	# -- a save made while the push is running --------------------------------------------

	def _passes(self, modified_after, queued_log="LOG-2"):
		"""Run the wrapper with `_push_revise_field_once` mocked: the first pass reads `modified` 'T1'
		and a later one 'T2' (what a save made meanwhile leaves), and the database says
		`modified_after` once a push is over."""
		with patch.object(k, "_push_revise_field_once", side_effect=["T1", "T2", "T2"]) as once, patch.object(
			k.frappe.db, "commit"
		), patch.object(
			k.frappe.db, "get_value", side_effect=lambda dt, *a, **kw: queued_log if dt == k.LOG_DOCTYPE else modified_after
		):
			k.push_revise_field("UP-7", log_name="LOG-1")
		return once

	def test_a_save_made_while_the_push_runs_is_sent_by_a_second_pass_on_its_own_log(self):
		once = self._passes(modified_after="T2")

		self.assertEqual(once.call_count, 2)
		self.assertEqual(once.call_args_list[0].args, ("UP-7", "LOG-1"))
		self.assertEqual(once.call_args_list[1].args, ("UP-7", "LOG-2"))

	def test_no_second_pass_when_the_revise_field_did_not_move(self):
		self.assertEqual(self._passes(modified_after="T1").call_count, 1)

	def test_nothing_sent_means_no_second_pass(self):
		with patch.object(k, "_push_revise_field_once", return_value=None) as once, patch.object(
			k.frappe.db, "get_value"
		) as get_value:
			k.push_revise_field("UP-7")

		once.assert_called_once()
		get_value.assert_not_called()

	def test_the_passes_are_bounded(self):
		with patch.object(k, "_push_revise_field_once", return_value="T1") as once, patch.object(
			k.frappe.db, "commit"
		), patch.object(k.frappe.db, "get_value", return_value="always-newer"):
			k.push_revise_field("UP-7")

		self.assertEqual(once.call_count, k.REVISE_FIELD_MAX_PASSES)

	# -- a push that stops before a run could end it ---------------------------------------

	def test_a_lost_hand_off_does_not_leave_the_state_pending(self):
		row = frappe._dict(
			name="LOG-1", status=k.STATUS_QUEUED, trigger="Revise Field", reference="UP-7",
			job_id="kggk_revise_field::UP-7", generation=1, heartbeat_on=None, modified=None,
		)
		with ExitStack() as stack:
			enter = stack.enter_context
			enter(patch.object(k.frappe, "get_all", return_value=[row]))
			enter(patch.object(k, "_job_state", return_value="finished"))
			enter(patch.object(k, "read_manifest", return_value=None))
			enter(patch.object(k.frappe.db, "set_value"))
			enter(patch.object(k.frappe.db, "commit"))
			enter(patch.object(k, "_redispatch_pending"))
			settle = enter(patch.object(k, "_settle_revise_field_state"))
			k.reap_stale_runs()

		settle.assert_called_once()
		self.assertEqual(settle.call_args.args[:2], ("UP-7", "Failed"))

	def test_settling_only_touches_rows_still_pending(self):
		with patch.object(k.frappe.db, "set_value") as set_value:
			k._settle_revise_field_state("UP-7", "Failed", "Stopped: lost")

		doctype, filters, values = set_value.call_args.args
		self.assertEqual(doctype, k.STATE_DOCTYPE)
		self.assertEqual(filters, {"record_doctype": "Revise Field", "record_name": "UP-7", "status": "Pending"})
		self.assertEqual(values, {"status": "Failed", "last_error": "Stopped: lost"})

	def test_the_log_queued_at_save_is_the_one_the_run_completes(self):
		with ExitStack() as stack:
			enter = stack.enter_context
			enter(patch.object(k, "in_reentrant_context", return_value=False))
			enter(patch.object(k, "get_sync_config", return_value=(self.cfg, None)))
			enter(patch.object(frappe, "get_doc", return_value=self._revision(sizer_type="Anna")))
			enter(patch.object(k, "target_name_if_known", return_value="MU06453-002-K"))
			enter(patch.object(k, "verify_target_company", return_value=(True, "")))
			enter(patch.object(k, "api_post", return_value=k.Response(status_code=200)))
			enter(patch.object(k, "mark_state"))
			enter(patch.object(k.SyncRun, "finish", autospec=True))
			open_log = enter(patch.object(k.SyncRun, "_open_log", return_value="OTHER"))
			init = enter(patch.object(k.SyncRun, "flush", autospec=True))
			k.push_revise_field("UP-7", log_name="LOG-1")

		# Given the log's name, the run does not open a second one.
		open_log.assert_not_called()
		self.assertEqual(init.call_args_list[0].args[0].log_name, "LOG-1")

	def test_revise_field_is_a_trigger_the_log_accepts(self):
		self.assertIn("Revise Field", k.TRIGGERS)
		with open(frappe.get_app_path("gke_customization", "gke_order_forms", "doctype", "kggk_sync_log", "kggk_sync_log.json")) as f:
			fields = json.load(f)["fields"]
		options = next(x for x in fields if x["fieldname"] == "trigger")["options"].split("\n")
		self.assertIn("Revise Field", options)

	def test_sync_state_can_hold_a_revise_field(self):
		path = frappe.get_app_path(
			"gke_customization", "gke_order_forms", "doctype", "kggk_sync_state", "kggk_sync_state.json"
		)
		with open(path) as f:
			fields = json.load(f)["fields"]
		options = next(x for x in fields if x["fieldname"] == "record_doctype")["options"].split("\n")
		self.assertIn("Revise Field", options)
		# The reconciler and the pending re-sender only look at these, so a Revise Field row is for looking at.
		self.assertNotIn("Revise Field", k.MAPPED_DOCTYPES)


class TestLegacyHooksStayUnwired(unittest.TestCase):
	def test_the_blocking_before_validate_push_is_not_registered(self):
		"""It aborted a local save when KGGK was down. A merge must not bring it back."""
		from gke_customization import hooks

		wired = frappe.as_json(hooks.doc_events)
		self.assertNotIn("create_item_kggk", wired)
		self.assertNotIn("create_bom_kggk", wired)
		self.assertIn("kggk_sync.item_on_update", wired)
		self.assertIn("kggk_sync.bom_on_update", wired)


class TestAnEditDuringAPushIsNotLost(unittest.TestCase):
	"""A save made while a push runs has its own enqueue refused; marking Synced must not erase it."""

	def _written_status(self, sent, current, doctype="Item"):
		doc = frappe._dict(flags=frappe._dict(), save=lambda **kw: None)
		with patch.object(frappe.db, "get_value", side_effect=lambda dt, *a, **kw: current if a[-1] == "modified" else None), patch.object(
			frappe, "get_doc", return_value=doc
		), patch.object(frappe.db, "savepoint"):
			k.mark_state(doctype, "I-1", "Synced", "kggk.example.com", local_modified=sent)
		return doc.status

	def test_a_record_saved_after_the_sent_version_stays_pending(self):
		self.assertEqual(self._written_status("2026-11-05 10:00:00", "2026-11-05 10:00:07"), "Pending")

	def test_an_unchanged_record_is_synced(self):
		self.assertEqual(self._written_status("2026-11-05 10:00:00", "2026-11-05 10:00:00"), "Synced")

	def test_only_items_and_boms_are_held_back(self):
		self.assertEqual(self._written_status("2026-11-05 10:00:00", "2026-11-05 10:00:07", "Revise Field"), "Synced")

	def test_the_notice_is_by_modified_not_by_clock(self):
		self.assertFalse(k._edited_since("Item", "I-1", None))


class TestTheEditorTravelsWithThePush(unittest.TestCase):
	"""KGGK credits the API user unless the request says who made the change here."""

	EDITOR = {"user": "ramesh@example.com", "owner": "suresh@example.com"}
	SENT = {k.EDITOR_USER_KEY: "ramesh@example.com", k.EDITOR_OWNER_KEY: "suresh@example.com"}

	def setUp(self):
		self.cfg = frappe._dict(to_site="https://t", headers={})

	def test_the_editor_comes_from_the_record_not_the_worker_session(self):
		"""The push runs in a worker as Administrator; the record knows who saved it."""
		doc = frappe._dict(modified_by="ramesh@example.com", owner="suresh@example.com")
		self.assertNotEqual(frappe.session.user, "ramesh@example.com")
		self.assertEqual(k._editor_of(doc), self.EDITOR)

	def test_nobody_to_name_sends_nothing_extra(self):
		self.assertEqual(k._editor_values(None), {})
		self.assertEqual(k._editor_values({"user": None, "owner": "x@example.com"}), {})
		self.assertEqual(k._editor_values({"user": "r@example.com", "owner": None}), {k.EDITOR_USER_KEY: "r@example.com"})

	def test_an_update_carries_the_editor(self):
		with patch.object(k, "api_put", return_value=k.Response(status_code=200)) as put, patch.object(
			k, "ensure_identity_fields", return_value=True
		):
			k._send(self.cfg, "Item", "I-1", {"item_name": "Ring"}, lookup="I-1", editor=self.EDITOR)
		sent = put.call_args.kwargs["json"]
		self.assertEqual(sent["item_name"], "Ring")
		self.assertEqual({key: sent[key] for key in self.SENT}, self.SENT)

	def test_a_create_carries_the_editor(self):
		with patch.object(k, "api_post", return_value=k.Response(status_code=200, data={"data": {"name": "I-1"}})) as post, patch.object(
			k, "ensure_identity_fields", return_value=True
		), patch.object(k, "lookup_by_identity", return_value=None):
			k._send(self.cfg, "Item", "I-1", {"item_code": "I-1"}, editor=self.EDITOR)
		sent = post.call_args.kwargs["json"]
		self.assertEqual({key: sent[key] for key in self.SENT}, self.SENT)

	def _submitted(self, data, current, allowed):
		refusal = k.Response(
			status_code=417, data={"exc_type": "UpdateAfterSubmitError", "exception": "Cannot Update After Submit"}
		)
		with patch.object(k, "api_put", side_effect=[refusal, k.Response(status_code=200)]) as put, patch.object(
			k, "get_target_submit_fields", return_value=allowed
		), patch.object(k, "ensure_identity_fields", return_value=True), patch.object(
			k, "api_get", return_value=k.Response(status_code=200, data={"data": dict(current, **k._identity_values("BOM", "B-1"))})
		):
			result = k._send(self.cfg, "BOM", "B-1", data, lookup="B-1", editor=self.EDITOR)
		return result, put

	def test_a_submitted_record_gets_the_editor_with_what_it_still_allows(self):
		(response, action, target, blocked), put = self._submitted(
			{"is_active": 1, "quantity": 5}, {"is_active": 0, "quantity": 1}, {"is_active"}
		)
		self.assertEqual(put.call_args.kwargs["json"], {"is_active": 1, **self.SENT})
		self.assertEqual(blocked, ["quantity"])

	def test_the_editor_is_never_a_change_or_a_refused_field(self):
		"""Not a field: it must not turn an unchanged submitted record into a blocked one."""
		(response, action, target, blocked), put = self._submitted({"quantity": 5}, {"quantity": 5}, set())
		self.assertEqual(put.call_count, 1)
		self.assertIn("unchanged", action)
		self.assertEqual(blocked, [])

	def test_push_item_and_push_bom_name_the_editor(self):
		source = inspect.getsource(k.push_item) + inspect.getsource(k._push_bom)
		self.assertEqual(source.count("editor=_editor_of(doc)"), 2)

	def test_the_follow_up_saves_name_the_editor_too(self):
		"""Each is a save of its own on KGGK. Without the editor the API user would be the last to
		touch the record - in Modified By and in the history - whenever it has an image."""
		attachments = inspect.getsource(k.push_item) + inspect.getsource(k._push_bom)
		self.assertEqual(attachments.count("**_editor_values(_editor_of(doc))"), 2)
		self.assertIn("**_editor_values(_editor_of_record(doctype, name))", inspect.getsource(k._apply_deferred_links))

	def test_a_record_known_by_name_is_read_for_its_editor(self):
		row = frappe._dict(user="ramesh@example.com", owner="suresh@example.com")
		with patch.object(frappe.db, "get_value", return_value=row) as get_value:
			self.assertEqual(k._editor_values(k._editor_of_record("Item", "I-1")), self.SENT)
		self.assertEqual(get_value.call_args.args[:2], ("Item", "I-1"))

	def test_a_record_gone_from_here_names_nobody(self):
		with patch.object(frappe.db, "get_value", return_value=None):
			self.assertEqual(k._editor_values(k._editor_of_record("Item", "GONE")), {})

