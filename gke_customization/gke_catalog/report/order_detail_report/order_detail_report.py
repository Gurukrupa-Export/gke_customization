import frappe
from frappe import _
from frappe.utils import get_url
from html import escape
from datetime import datetime, timedelta


def execute(filters=None):
    filters = frappe._dict(filters or {})

    for key in ("category", "department"):
        value = filters.get(key)
    if isinstance(value, str):
        filters[key] = [value] if value else []
    columns = get_columns(filters)
    data = get_data(filters)

    return columns, data


def get_columns(filters=None):
    columns = [
        {
            "label": "Manufacturing Work Order ID",
            "fieldname": "mwo_id",
            "fieldtype": "Link",
            "options": "Manufacturing Work Order",
            "sticky": True,
        },
        {"label": "Posting Date", "fieldname": "mwo_posting_date", "fieldtype": "Data"},
        {"label": "Is Finding MWO", "fieldname": "mwo_is_finding", "fieldtype": "Data"},
        {
            "label": "Customer Code",
            "fieldname": "mwo_customer",
            "fieldtype": "Link",
            "options": "Customer",
        },
        {"label": "Old Cust_Code", "fieldname": "old_cust_code", "fieldtype": "Data"},
        {"label": "Customer PO No.", "fieldname": "customer_po", "fieldtype": "Data"},
        {"label": "PMO", "fieldname": "pmo_name", "fieldtype": "Data"},
        {
            "label": "Manufacturing Plan ID",
            "fieldname": "mwo_mp_id",
            "fieldtype": "Link",
            "options": "Manufacturing Plan",
        },
        {"label": "Design ID", "fieldname": "mwo_design_id", "fieldtype": "Data"},
        {
            "label": "MFG BOM",
            "fieldname": "mwo_mfg_bom",
            "fieldtype": "Link",
            "options": "BOM",
        },
        {
            "label": "Item Category",
            "fieldname": "mwo_item_category",
            "fieldtype": "Data",
        },
        {
            "label": "Item Sub Category",
            "fieldname": "mwo_item_subcategory",
            "fieldtype": "Data",
        },
        {"label": "MWO Qty", "fieldname": "mwo_qty", "fieldtype": "Int"},
        {"label": "Setting Type", "fieldname": "mwo_setting_type", "fieldtype": "Data"},
        {"label": "Manufacturer", "fieldname": "mwo_manufacturer", "fieldtype": "Data"},
        {"label": "Diamond Grade", "fieldname": "mwo_diam_grade", "fieldtype": "Data"},
        {"label": "Metal Type", "fieldname": "mwo_metal_type", "fieldtype": "Data"},
        {"label": "Metal Touch", "fieldname": "mwo_metal_touch", "fieldtype": "Data"},
        {"label": "Metal Color", "fieldname": "mwo_metal_color", "fieldtype": "Data"},
        {"label": "Metal Purity", "fieldname": "mwo_metal_purity", "fieldtype": "Data"},
        {
            "label": "Gross Wt",
            "fieldname": "mwo_gross_wt",
            "fieldtype": "Float",
            "precision": 3,
        },
        {
            "label": "Net Wt",
            "fieldname": "mwo_net_wt",
            "fieldtype": "Float",
            "precision": 3,
        },
        # {"label": "Metal Wt", "fieldname": "mwo_metal_wt", "fieldtype": "Data"},
        {
            "label": "Finding Wt",
            "fieldname": "mwo_finding_wt",
            "fieldtype": "Float",
            "precision": 3,
        },
        {
            "label": "Diamond Wt (cts)",
            "fieldname": "mwo_diam_wt",
            "fieldtype": "Float",
            "precision": 3,
        },
        {
            "label": "Gemstone Wt (cts)",
            "fieldname": "mwo_gem_wt",
            "fieldtype": "Float",
            "precision": 3,
        },
        {
            "label": "Other Wt",
            "fieldname": "mwo_other_wt",
            "fieldtype": "Float",
            "precision": 3,
        },
        {
            "label": "Diamond Wt (Gram)",
            "fieldname": "mwo_diam_wt_gm",
            "fieldtype": "Float",
            "precision": 3,
        },
        {"label": "Diamond Pcs", "fieldname": "mwo_diam_pcs", "fieldtype": "Int"},
        {"label": "Gemstone Pcs", "fieldname": "mwo_gem_pcs", "fieldtype": "Int"},
        # {"label": "Parent Manufacturing Order ID", "fieldname": "parent_mfg_order", "fieldtype": "Link", "options": "Parent Manufacturing Order"},
        {"label": "Order Type", "fieldname": "mwo_order_type", "fieldtype": "Data"},
        {
            "label": "Delivery Date",
            "fieldname": "mwo_delivery_date",
            "fieldtype": "Date",
        },
        {
            "label": "Updated Delivery Date",
            "fieldname": "mwo_updated_delivery_date",
            "fieldtype": "Date",
        },
        {
            "label": "Manufacturing Operation ID",
            "fieldname": "mop_id",
            "fieldtype": "Link",
            "options": "Manufacturing Operation",
        },
        {"label": "MOP Status", "fieldname": "mop_status", "fieldtype": "Data"},
        {"label": "Operation", "fieldname": "mop_operation", "fieldtype": "Data"},
        # {"label": "Status", "fieldname": "mop_status", "fieldtype": "Data"},
        {"label": "Department", "fieldname": "mop_department", "fieldtype": "Data"},
        {
            "label": "Employee ID",
            "fieldname": "mop_employee",
            "fieldtype": "Link",
            "options": "Employee",
        },
        {"label": "Employee Name", "fieldname": "mop_emp_name", "fieldtype": "Data"},
        {
            "label": "Subcontractor",
            "fieldname": "mo_subcontractor",
            "fieldtype": "Data",
        },
        # {"label": "Main Slip No", "fieldname": "mop_main_slip", "fieldtype": "Data"},
        {
            "label": "Diamond Quality",
            "fieldname": "pmo_diam_quality",
            "fieldtype": "Data",
        },
        {
            "label": "Customer Gold",
            "fieldname": "pmo_is_cust_gold",
            "fieldtype": "Data",
        },
        {
            "label": "Customer Diamond",
            "fieldname": "pmo_is_cust_diam",
            "fieldtype": "Data",
        },
        {
            "label": "Customer Gemstone",
            "fieldname": "pmo_is_cust_gem",
            "fieldtype": "Data",
        },
        {
            "label": "Customer Chain",
            "fieldname": "pmo_is_cust_material",
            "fieldtype": "Data",
        },
        # {"label": "Company Name", "fieldname": "pmo_company", "fieldtype": "Data"},
        {"label": "Due Days", "fieldname": "pmo_due_days", "fieldtype": "Data"},
        {
            "label": "Est. Delivery Date",
            "fieldname": "pmo_est_delivery_date",
            "fieldtype": "Date",
        },
        {
            "label": "Est. Delivery Days",
            "fieldname": "pmo_est_delivery_days",
            "fieldtype": "Data",
        },
        {
            "label": "Manufacturing End Date",
            "fieldname": "manufacturing_end_date",
            "fieldtype": "Data",
        },
        {
            "label": "Order Form ID",
            "fieldname": "pmo_order_form_id",
            "fieldtype": "Link",
            "options": "Order Form",
        },
        {
            "label": "Order Form Date",
            "fieldname": "pmo_order_form_date",
            "fieldtype": "Date",
        },
        {
            "label": "Quotation ID",
            "fieldname": "pmo_quotation_id",
            "fieldtype": "Link",
            "options": "Quotation",
        },
        {
            "label": "Sales Order ID",
            "fieldname": "pmo_sales_order_id",
            "fieldtype": "Link",
            "options": "Sales Order",
        },
        {"label": "Customer PO", "fieldname": "pmo_customer_po", "fieldtype": "Data"},
        {
            "label": "Jewelex Order No",
            "fieldname": "pmo_jewelex_order_no",
            "fieldtype": "Data",
        },
        {
            "label": "Jewelex Batch No",
            "fieldname": "pmo_jewelex_batch_no",
            "fieldtype": "Data",
        },
        {
            "label": "Parent Quotation ID",
            "fieldname": "pmo_parent_quotation_id",
            "fieldtype": "Link",
            "options": "Quotation",
        },
        {
            "label": "Parent Sales Order ID",
            "fieldname": "pmo_parent_sales_order_id",
            "fieldtype": "Link",
            "options": "Sales Order",
        },
        {
            "label": "Parent Plan ID",
            "fieldname": "pmo_parent_plan_id",
            "fieldtype": "Link",
            "options": "Manufacturing Plan",
        },
        {
            "label": "Ref Customer ID",
            "fieldname": "pmo_ref_customer_id",
            "fieldtype": "Link",
            "options": "Customer",
        },
        {
            "label": "Ref Customer Name",
            "fieldname": "pmo_ref_customer_name",
            "fieldtype": "Data",
        },
        {
            "label": "Quotation Creation Date",
            "fieldname": "q_creation_date",
            "fieldtype": "Date",
        },
        {"label": "Quotation Quantity", "fieldname": "q_total_qty", "fieldtype": "Int"},
        {"label": "Quotation Branch", "fieldname": "q_branch", "fieldtype": "Data"},
        {
            "label": "Sales Order Creation Date",
            "fieldname": "so_creation_date",
            "fieldtype": "Date",
        },
        {
            "label": "Sales Order Delivery Date",
            "fieldname": "so_delivery_date",
            "fieldtype": "Date",
        },
        {
            "label": "Sales Order Quantity",
            "fieldname": "so_total_qty",
            "fieldtype": "Int",
        },
        {
            "label": "Serial No Creator",
            "fieldname": "sn_creator_id",
            "fieldtype": "Link",
            "options": "Serial Number Creator",
        },
        {"label": "Serial No", "fieldname": "sn_serial_no", "fieldtype": "Data"},
        {
            "label": "Serial No Date",
            "fieldname": "serial_creation",
            "fieldtype": "Date",
        },
        {
            "label": "FG BOM",
            "fieldname": "sn_fg_bom",
            "fieldtype": "Link",
            "options": "BOM",
        },
    ]
    return columns


def get_data(filters):
    conditions = get_conditions(filters)

    query = f"""
    SELECT 
    mwo.name AS mwo_id,
    mwo.posting_date AS mwo_posting_date,
    (CASE WHEN mwo.is_finding_mwo=1 THEN 'Yes' ELSE 'No' END) AS mwo_is_finding,
    mwo.customer AS mwo_customer,
    pmo.po_no AS customer_po,
    mwo.manufacturing_plan AS mwo_mp_id,
    mwo.item_code AS mwo_design_id,
    item.image AS mwo_design_image,
    mwo.master_bom AS mwo_mfg_bom,
    mwo.item_category AS mwo_item_category,
    mwo.item_sub_category AS mwo_item_subcategory,
    SUM(mwo.qty) AS mwo_qty,
    mwo.setting_type AS mwo_setting_type,
    mwo.manufacturer AS mwo_manufacturer,
    mwo.diamond_grade AS mwo_diam_grade,
    mwo.metal_type AS mwo_metal_type,
    mwo.metal_touch AS mwo_metal_touch,
    mwo.metal_colour AS mwo_metal_color,
    mwo.metal_purity AS mwo_metal_purity,
    SUM(mo.gross_wt) AS mwo_gross_wt,
    SUM(mwo.metal_weight) AS mwo_metal_wt,
    SUM(mo.net_wt) AS mwo_net_wt,
    SUM(mo.finding_wt) AS mwo_finding_wt,
    SUM(mo.diamond_wt) AS mwo_diam_wt,
    SUM(mo.gemstone_wt) AS mwo_gem_wt,
    SUM(mo.other_wt) AS mwo_other_wt,
    SUM(mo.diamond_wt_in_gram) AS mwo_diam_wt_gm,
    SUM(mo.diamond_pcs) AS mwo_diam_pcs,
    SUM(mo.gemstone_pcs) AS mwo_gem_pcs,
    mwo.manufacturing_order AS parent_mfg_order,
    mwo.order_type AS mwo_order_type,
    mwo.delivery_date AS mwo_delivery_date,
    mwo.custom_updated_delivery_date AS mwo_updated_delivery_date,

    mo.name AS mop_id,
    mo.status AS mop_status,
    mo.operation AS mop_operation,
    mo.department AS mop_department,
    (CASE WHEN mo.for_subcontracting = 1 THEN mo.subcontractor END) AS mo_subcontractor,
    mo.employee AS mop_employee,
    emp.employee_name AS mop_emp_name,
    mo.main_slip_no AS mop_main_slip,

    pmo.diamond_quality AS pmo_diam_quality,
    (CASE WHEN pmo.is_customer_gold=1 THEN 'Yes' ELSE 'No' END) AS pmo_is_cust_gold,
    (CASE WHEN pmo.is_customer_diamond =1 THEN 'Yes' ELSE 'No' END) AS pmo_is_cust_diam,
    (CASE WHEN pmo.is_customer_gemstone =1 THEN 'Yes' ELSE 'No' END) AS pmo_is_cust_gem,
    (CASE WHEN pmo.is_customer_material =1 THEN 'Yes' ELSE 'No' END) AS pmo_is_cust_material,
    pmo.company AS pmo_company,
    pmo.due_days AS pmo_due_days,
    pmo.estimated_delivery_date AS pmo_est_delivery_date,
    pmo.est_delivery_days AS pmo_est_delivery_days,
    pmo.order_form_id AS pmo_order_form_id,
    pmo.order_form_date AS pmo_order_form_date,
    pmo.quotation AS pmo_quotation_id,
    pmo.sales_order AS pmo_sales_order_id,
    pmo.po_no AS pmo_customer_po,
    pmo.jewelex_order_no AS pmo_jewelex_order_no,
    pmo.jewelex_batch_no AS pmo_jewelex_batch_no,
    pmo.parent_quotation AS pmo_parent_quotation_id,
    pmo.parent_sales_order AS pmo_parent_sales_order_id,
    pmo.parent_mp AS pmo_parent_plan_id,
    pmo.ref_customer AS pmo_ref_customer_id,
    pmo.manufacturing_end_date AS manufacturing_end_date,
    pmo.name AS pmo_name,
    cust.customer_name AS pmo_ref_customer_name,
    cust.old_customer_code AS old_cust_code,

    DATE(q.creation) AS q_creation_date,
    q.total_qty AS q_total_qty,
    q.branch AS q_branch,

    DATE(so.creation) AS so_creation_date,
    so.delivery_date AS so_delivery_date,
    so.total_qty AS so_total_qty,

    sn.name AS sn_creator_id,
    DATE(sn.creation) as serial_creation,
    sn.fg_serial_no AS sn_serial_no,
    sn.fg_bom AS sn_fg_bom

    FROM `tabManufacturing Work Order` mwo
    LEFT JOIN `tabItem` item ON mwo.item_code = item.name
    LEFT JOIN `tabCustomer` c ON mwo.customer = c.name
    LEFT JOIN `tabManufacturing Operation` mo ON mwo.manufacturing_operation = mo.name
    LEFT JOIN `tabEmployee` emp ON mo.employee = emp.name
    LEFT JOIN `tabParent Manufacturing Order` pmo ON mwo.manufacturing_order = pmo.name
    LEFT JOIN `tabCustomer` cust ON pmo.ref_customer = cust.name
    LEFT JOIN `tabQuotation` q ON pmo.quotation = q.name
    LEFT JOIN `tabSales Order` so ON pmo.sales_order = so.name
    LEFT JOIN `tabSerial Number Creator` sn ON mo.name = sn.manufacturing_operation
    WHERE mwo.for_fg != 1 
    {conditions}
    GROUP BY 
        mwo.manufacturing_order,mwo.delivery_date,
        mwo.name,mwo.item_code ,mo.name,mwo.manufacturing_plan,
        pmo.quotation,
        pmo.sales_order,DATE(q.creation),DATE(so.creation),
        sn.name
    ORDER BY mwo.posting_date desc  
    """

    data = frappe.db.sql(query, as_dict=1)

    for row in data:
        row["mwo_design_id"] = build_design_id_with_image(
            row.get("mwo_design_id"), row.get("mwo_design_image")
        )

    return data


def build_design_id_with_image(design_id, image):
    if not design_id:
        return design_id

    image_url = ""
    if image:
        image_url = image if image.startswith("http") else get_url(image)

    # The report JS reads these data attributes to show the image of the
    # selected row's design in the filter area.
    return (
        f'<span class="od-design-id" data-design-id="{escape(str(design_id))}" '
        f'data-image="{escape(image_url)}">{escape(str(design_id))}</span>'
    )


def get_conditions(filters):
    conditions = []

    if filters.get("company"):
        companies = ", ".join([f'"{company}"' for company in filters["company"]])
        conditions.append(f"mwo.company IN ({companies})")

    if filters.get("branch"):
        branches = ", ".join([f'"{branch}"' for branch in filters["branch"]])
        conditions.append(f"mwo.branch IN ({branches})")

    if filters.get("mp"):
        mps = ", ".join([f'"{mp}"' for mp in filters.get("mp")])
        conditions.append(f"""mwo.name IN ({mps})""")

    # if filters.get("mop"):
    #     mops = ', '.join([f'"{mop}"' for mop in filters.get("mop")])
    #     conditions.append(f"""mwo.manufacturing_operation IN ({mops})""")

    if filters.get("qt"):
        qts = ", ".join([f'"{qt}"' for qt in filters.get("qt")])
        conditions.append(f"""pmo.quotation IN ({qts})""")

    if filters.get("so"):
        sos = ", ".join([f'"{so}"' for so in filters.get("so")])
        conditions.append(f"""pmo.sales_order IN ({sos})""")

    if filters.get("customer_po"):
        customers_po = ", ".join([f"'{po}'" for po in filters.get("customer_po")])
        conditions.append(f"pmo.po_no IN ({customers_po})")

    if filters.get("customer"):
        customers_code = ", ".join([f"'{co}'" for co in filters.get("customer")])
        conditions.append(f"pmo.customer IN ({customers_code})")

    if filters.get("category"):
        values = ", ".join(frappe.db.escape(v) for v in filters["category"])
        conditions.append(f" mwo.item_category IN ({values}) ")

    if filters.get("department"):
        values = ", ".join(frappe.db.escape(v) for v in filters["department"])
        conditions.append(f" mo.department IN ({values}) ")

    if filters.get("delivery_date"):
        conditions.append(f"mwo.delivery_date = '{filters['delivery_date']}'")

    if filters.get("posting_date"):
        posting_date = filters["posting_date"]
        if isinstance(posting_date, (list, tuple)) and len(posting_date) == 2:
            conditions.append(
                f"mwo.posting_date BETWEEN '{posting_date[0]}' AND '{posting_date[1]}'"
            )
        else:
            conditions.append(f"mwo.posting_date = '{posting_date}'")

    if filters.get("hide_finished"):
        conditions.append("(mo.status IS NULL OR mo.status != 'Finished')")

    # if filters.get("pmo"):
    #     pmos = ', '.join([f'"{pmo}"' for pmo in filters.get("pmo")])
    #     conditions.append(f"""mwo.manufacturing_order IN ({pmos})""")
    #
    return " AND " + "AND ".join(conditions) if conditions else ""
