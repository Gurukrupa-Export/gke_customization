"""Turn a blank ``''`` default on Date / Datetime / Time fields into no default.

Frappe reads ``''`` as a default that differs from the column's ``NULL`` default, but writes
no default when it alters the column. The two never match, so every schema sync of the
doctype re-issues ``ALTER TABLE ... MODIFY`` for those columns. Fixture import saves each
Custom Field on every migrate, and each save syncs its doctype's schema, so Quotation Item
was altered once per Custom Field on it, every migrate.

A blank default sets nothing, so clearing it changes no behaviour. A blank Property Setter is
removed only when the field it overrides has no default of its own either; one that blanks a
real default is doing work and stays.
"""

import frappe

DATE_TYPES = ("Date", "Datetime", "Time")


def execute():
	doctypes = set()

	for row in frappe.get_all(
		"Custom Field",
		filters={"fieldtype": ("in", DATE_TYPES), "default": ""},
		fields=["name", "dt"],
	):
		frappe.db.set_value("Custom Field", row.name, "default", None, update_modified=False)
		doctypes.add(row.dt)

	for row in frappe.db.sql(
		"""
		select ps.name, ps.doc_type
		from `tabProperty Setter` ps
		where ps.property = 'default'
		and ifnull(ps.value, '') = ''
		and ps.field_name is not null
		and (
			exists (select 1 from `tabDocField` df where df.parent = ps.doc_type
				and df.fieldname = ps.field_name and df.fieldtype in %(types)s
				and ifnull(df.`default`, '') = '')
			or exists (select 1 from `tabCustom Field` cf where cf.dt = ps.doc_type
				and cf.fieldname = ps.field_name and cf.fieldtype in %(types)s
				and ifnull(cf.`default`, '') = '')
		)
		""",
		{"types": DATE_TYPES},
		as_dict=True,
	):
		frappe.db.delete("Property Setter", {"name": row.name})
		doctypes.add(row.doc_type)

	for doctype in doctypes:
		frappe.clear_cache(doctype=doctype)
