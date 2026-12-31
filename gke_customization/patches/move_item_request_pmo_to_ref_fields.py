"""Move the PMO on Item Requests into Ref Doctype Name / Ref Doctype Record.

Item Request carried the PMO a request was raised from in its own ``pmo`` Link field. Request
Source now holds Ref Doctype Name, Ref Doctype Record, BOM Table and BOM Rows for every source
(a PMO, or the Raw Material Request web form), and the ``pmo`` field is gone from the DocType.
Frappe keeps a removed field's column, so its values are copied from there: Ref Doctype Name
"Parent Manufacturing Order", Ref Doctype Record the PMO.

Only requests with a PMO and no Ref Doctype Name are touched, so running it again changes
nothing. A site that never had the ``pmo`` column has nothing to move.
"""

import frappe

from gke_customization.gke_order_forms.doctype.item_request.item_request import (
	PMO_REF_NAME,
)

DOCTYPE = "Item Request"


def execute():
	if not frappe.db.has_column(DOCTYPE, "pmo"):
		return
	frappe.db.sql(
		"""
		update `tabItem Request`
		set ref_doctype_name = %(ref_name)s, ref_doctype_record = pmo
		where ifnull(pmo, '') != '' and ifnull(ref_doctype_name, '') = ''
		""",
		{"ref_name": PMO_REF_NAME},
	)
