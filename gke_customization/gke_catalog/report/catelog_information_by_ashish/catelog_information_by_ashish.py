# Copyright (c) 2026, Gurukrupa Export and contributors
# For license information, please see license.txt

import frappe
from frappe import _


def execute(filters=None):
    filters = frappe._dict(filters or {})

    columns = get_columns()
    data = get_data(filters)

    return columns, data


def get_columns():

    return [
        {
            "label": _("Design Created From"),
            "fieldname": "design_created_from",
            "fieldtype": "Data",
        },
        {
            "label": _("Item Id"),
            "fieldname": "item_id",
            "fieldtype": "Data",
        },
        {
            "label": _("Design ID"),
            "fieldname": "design_id",
            "fieldtype": "Data",
        },
        {
            "label": _("Jwelex Tag No"),
            "fieldname": "jwelex_tag_no",
            "fieldtype": "Data",
        },
        {
            "label": _("Category"),
            "fieldname": "category",
            "fieldtype": "Data",
        },
        {
            "label": _("Sub Category"),
            "fieldname": "sub_category",
            "fieldtype": "Data",
        },
        {
            "label": _("Jwelex Stylebio"),
            "fieldname": "style_bio",
            "fieldtype": "Data",
        },
        {
            "label": _("CAD Order From ID"),
            "fieldname": "cad_order_form_id",
            "fieldtype": "Data",
        },
        {
            "label": _("CAD Order ID"),
            "fieldname": "cad_order_id",
            "fieldtype": "Data",
        },
         {
            "label": _("Sketch Order From ID"),
            "fieldname": "sketch_order_form_id",
            "fieldtype": "Data",
         },
         {
            "label": _("Sketch Order ID"),
            "fieldname": "sketch_order_id",
            "fieldtype": "Data",
        },
        {
            "label": _("Item Group"),
            "fieldname": "item_group",
            "fieldtype": "Data",
        },
        {
            "label": _("Master BOM"),
            "fieldname": "master_bom",
            "fieldtype": "Data",
        },
        {
            "label": _("Setting Type"),
            "fieldname": "setting_type",
            "fieldtype": "Data",
        },
        {
            "label": _("Sub Setting Type"),
            "fieldname": "sub_setting_type",
            "fieldtype": "Data",
        },
        {
            "label": _("Item Remark"),
            "fieldname": "remark",
            "fieldtype": "Data",
        },
        {
            "label": _("Edited By"),
            "fieldname": "edited_by",
            "fieldtype": "Data",
        },
        {
            "label": _("Edit_Date"),
            "fieldname": "edit_date",
            "fieldtype": "Data",
        },
        {
            "label": _("Entry Date"),
            "fieldname": "entry_date",
            "fieldtype": "Data",
        },
        {
            "label": _("Status"),
            "fieldname": "status",
            "fieldtype": "Data",
        },
        {
            "label": _("Gold Weight"),
            "fieldname": "gold_wt",
            "fieldtype": "Data",
        },
        {
            "label": _("Diamond Weight"),
            "fieldname": "diamond_wt",
            "fieldtype": "Data",
        },
        {
            "label": _("Net Weight"),
            "fieldname": "net_wt",
            "fieldtype": "Data",
        },
        {
            "label": _("Diamond Pcs."),
            "fieldname": "diamond_pcs",
            "fieldtype": "Data",
        },
        {
            "label": _("Gemstone Weight"),
            "fieldname": "gemstone_wt",
            "fieldtype": "Data",
        },
        {
            "label": _("Gemstone Pcs"),
            "fieldname": "gemstone_pcs",
            "fieldtype": "Data",
        },
        {
            "label": _("Design By"),
            "fieldname": "design_by",
            "fieldtype": "Data",
        },
        {
            "label": _("Design Type"),
            "fieldname": "design_type",
            "fieldtype": "Data",
        },
        {
            "label": _("Design Style"),
            "fieldname": "design_style",
            "fieldtype": "Data",
        },
        {
            "label": _("Style"),
            "fieldname": "style",
            "fieldtype": "Data",
        },
        {
            "label": _("Customer Name"),
            "fieldname": "customer_name",
            "fieldtype": "Data",
        },
        {
            "label": _("Order Created By"),
            "fieldname": "bom_or_cad",
            "fieldtype": "Data",
        },
        {
            "label": _("Order Type"),
            "fieldname": "order_type",
            "fieldtype": "Data",
        },
        {
            "label": _("Image"),
            "fieldname": "image",
            "fieldtype": "Data",
        },
    ]


def get_data(filters):
    filters = frappe._dict(filters or {})
    condition = get_conditions(filters)

    query = f"""
        SELECT
            A.order_form_type          AS `design_created_from`,
            A.name                     AS `item_id`,
            A.variant_of               AS `design_id`,
            A.custom_catalogue_image   AS `image`,
            A.old_tag_no               AS `jwelex_tag_no`,
            A.item_category            AS `category`,
            A.item_subcategory         AS `sub_category`,
            A.stylebio                 AS `style_bio`,
            A.custom_cad_order_form_id AS `cad_order_form_id`,
            A.custom_cad_order_id      AS `cad_order_id`,
            A.custom_sketch_order_form_id AS `sketch_order_form_id`,
            A.custom_sketch_order_id      AS `sketch_order_id`,
            A.item_group               AS `item_group`,
            A.master_bom               AS `master_bom`,
            A.setting_type             AS `setting_type`,
            A.sub_setting_type         AS `sub_setting_type`,
            item_remark                AS `remark`,
            A.modified_by              AS `edited_by`,
            DATE(A.modified)           AS `edit_date`,
            DATE(A.creation)           AS `entry_date`,
            IF(IFNULL(A.disabled, 0) = 0, 'Active', 'InActive') AS `status`,
            IF(A.master_bom IS NULL, A.approx_gold,    B.metal_weight)   AS `gold_wt`,
            IF(A.master_bom IS NULL, A.approx_diamond, B.diamond_weight) AS `diamond_wt`,
            B.metal_and_finding_weight AS `net_wt`,
            B.gross_weight             AS `gross_wt`,
            B.total_diamond_pcs        AS `diamond_pcs`,
            B.total_gemstone_weight    AS `gemstone_wt`,
            B.total_gemstone_pcs       AS `gemstone_pcs`,

            (SELECT GROUP_CONCAT(m1.design_attribute ORDER BY m1.idx SEPARATOR ', ')
               FROM `tabDesign Attribute - Multiselect` m1
              WHERE m1.parent = A.name
                AND m1.parenttype = 'Item'
                AND m1.parentfield = 'custom_design_style') AS `design_style`,

            (SELECT GROUP_CONCAT(m2.design_attribute ORDER BY m2.idx SEPARATOR ', ')
               FROM `tabDesign Attribute - Multiselect` m2
              WHERE m2.parent = A.name
                AND m2.parenttype = 'Item'
                AND m2.parentfield = 'custom_collection') AS `style`,

            e.employee_name            AS `design_by`,
            o.design_type              AS `design_type`,
            orf.customer_name          AS `customer_name`,
            o.bom_or_cad               AS `bom_or_cad`,
            o.order_type               AS `order_type`
        FROM `tabItem` A
        LEFT JOIN `tabOrder Form` orf ON orf.name = A.custom_cad_order_form_id
        LEFT JOIN `tabOrder` o        ON o.name   = A.custom_cad_order_id
        LEFT JOIN `tabBOM` B          ON B.name   = A.master_bom
        LEFT JOIN `tabEmployee` e     ON e.name   = A.designer
        WHERE A.is_design_code = 1 AND A.master_bom IS NOT NULL
        {condition}
        ORDER BY A.creation DESC
        
    """
    return frappe.db.sql(query, filters, as_dict=True)


def get_conditions(filters):
    condition = ""

    if filters.get("category"):
        condition += " AND A.item_category = %(category)s"

    if filters.get("sub_category"):
        condition += " AND A.item_subcategory = %(sub_category)s"

    if filters.get("setting_type"):
        condition += " AND A.setting_type = %(setting_type)s"

    if filters.get("style_bio"):
        condition += " AND A.stylebio = %(style_bio)s"

    if filters.get("jwelex_tag_no"):
        condition += " AND A.old_tag_no = %(jwelex_tag_no)s"

    if filters.get("design_style"):
        condition += """
            AND EXISTS (
                SELECT 1 FROM `tabDesign Attribute - Multiselect` f1
                WHERE f1.parent = A.name
                  AND f1.parenttype = 'Item'
                  AND f1.parentfield = 'custom_design_style'
                  AND f1.design_attribute = %(design_style)s
            )"""

    if filters.get("style"):
        condition += """
            AND EXISTS (
                SELECT 1 FROM `tabDesign Attribute - Multiselect` f2
                WHERE f2.parent = A.name
                  AND f2.parenttype = 'Item'
                  AND f2.parentfield = 'custom_collection'
                  AND f2.design_attribute = %(style)s
            )"""

    if filters.get("status"):
        condition += " AND IFNULL(A.disabled, 0) = %(status_val)s"
        filters["status_val"] = 0 if filters.get("status") == "Active" else 1

    return condition
