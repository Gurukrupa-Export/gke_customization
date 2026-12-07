"""Credit the GK editor on KGGK for the Items and BOMs the Gurukrupa sync pushes here.

The sync (`kggk_sync.py` on the GK site) saves those records over the REST API as one API user,
so Frappe records that user as the editor: in Modified By, Created By and the Version row the
timeline shows ("API User changed Gold Weight"). Each request also says who really made the change
on GK - `kggk_source_user`, and `kggk_source_owner` for who created the record. They are not
fields; Frappe leaves them on the request. This puts that person in place of the API user.

When that person has no enabled user here, the API user stays and a timeline comment names them,
so who made the change is still on the record.
"""

import frappe
from frappe import _
from frappe.utils import escape_html

# Sent by the GK site with every Item / BOM push. Keep in step with `kggk_sync.py` there.
EDITOR_USER_KEY = "kggk_source_user"
EDITOR_OWNER_KEY = "kggk_source_owner"

# The origin stamp the sync puts on every record it pushes.
SOURCE_SITE = "custom_kggk_source_site"
SOURCE_DOCTYPE = "custom_kggk_source_doctype"
SOURCE_NAME = "custom_kggk_source_name"

# Users every site has, who are not one person: crediting KGGK's would name the wrong somebody.
SHARED_USERS = {"Administrator", "Guest"}


def credit_gk_editor(doc, method=None):
	"""Item / BOM ``on_change``: after the save, and after Frappe wrote its Version row.

	Does nothing unless this save is the sync's: an API-token request that names a GK editor and
	is addressed to this very record. A save made here, or a record some other hook saves during
	the sync's request, is left alone. Never fails the save - the record is already right, and who
	it is credited to is not worth losing it over.
	"""
	pushed = _pushed_by_gk(doc)
	if not pushed:
		return
	try:
		_credit(doc, **pushed)
	except Exception:
		frappe.log_error(
			title=f"KGGK sync: could not credit the GK editor for {doc.doctype} {doc.name}"[:140],
			message=frappe.get_traceback(),
		)


def _pushed_by_gk(doc):
	"""The GK editor this save should be credited to, or ``None`` if it is not the sync's save."""
	request = getattr(frappe.local, "request", None)
	form = getattr(frappe.local, "form_dict", None) or {}
	user = form.get(EDITOR_USER_KEY)
	if not request or not user:
		return None
	if not (request.headers.get("Authorization") or "").lower().startswith("token "):
		return None

	addressed = _addressed(request)
	if not addressed or addressed[0] != doc.doctype:
		return None
	doctype, name = addressed

	if name is not None:
		# PUT /api/resource/<doctype>/<name>: an update of exactly this record.
		if request.method != "PUT" or name != doc.name:
			return None
		created = False
	else:
		# POST /api/resource/<doctype>: the record it creates is the one carrying its origin stamp.
		if request.method != "POST" or not form.get(SOURCE_NAME):
			return None
		if any(doc.get(field) != form.get(field) for field in (SOURCE_SITE, SOURCE_DOCTYPE, SOURCE_NAME)):
			return None
		created = True

	return {
		"user": user,
		"owner": form.get(EDITOR_OWNER_KEY),
		"source_site": form.get(SOURCE_SITE) or _("the GK site"),
		"created": created,
	}


def _addressed(request):
	"""``(doctype, name)`` of a ``/api/resource`` request; ``name`` is ``None`` for a create."""
	parts = [part for part in (request.path or "").split("/") if part]
	if parts[:1] != ["api"]:
		return None
	parts = parts[1:]
	if parts[:1] == ["v1"]:
		parts = parts[1:]
	if parts[:1] != ["resource"] or len(parts) < 2:
		return None
	return parts[1], "/".join(parts[2:]) or None


def _credit(doc, user, owner, source_site, created):
	local = _local_user(user)
	if not local:
		_note_editor(doc, user, source_site, created)
		return

	values = {"modified_by": local}
	if created:
		values["owner"] = _local_user(owner) or local
	frappe.db.set_value(doc.doctype, doc.name, values, update_modified=False)
	# The request answers with this document: let it say the same as the database.
	doc.update(values)

	# Only the Version row this save wrote: by the API user, on this record, from this save on.
	version = frappe.qb.DocType("Version")
	(
		frappe.qb.update(version)
		.set(version.owner, local)
		.set(version.modified_by, local)
		.where(version.ref_doctype == doc.doctype)
		.where(version.docname == doc.name)
		.where(version.owner == frappe.session.user)
		.where(version.creation >= doc.modified)
	).run()


def _local_user(email):
	"""The enabled user here with this id, if there is one and it is one person."""
	if not email or email in SHARED_USERS:
		return None
	return frappe.db.get_value("User", {"name": email, "enabled": 1}, "name")


def _note_editor(doc, user, source_site, created):
	"""Name the GK editor on the timeline, once per record per request."""
	noted = frappe.local.flags.setdefault("kggk_editor_noted", set())
	key = (doc.doctype, doc.name)
	if key in noted:
		return
	noted.add(key)
	verb = _("Created") if created else _("Edited")
	frappe.get_doc(
		{
			"doctype": "Comment",
			"comment_type": "Info",
			"reference_doctype": doc.doctype,
			"reference_name": doc.name,
			"content": _("{0} by {1} on {2}").format(verb, escape_html(user), escape_html(source_site)),
		}
	).insert(ignore_permissions=True)
