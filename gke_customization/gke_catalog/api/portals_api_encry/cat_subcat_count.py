import frappe
from frappe import _
from gke_customization.gke_catalog.api.notifications import notify_user
from gke_customization.gke_catalog.api.wishlist_download import get_method

from gke_customization.gke_catalog.api.encryption_response import SecureJSON

#mansi 05-12-2026 start
def hide_child_cond(ti="ti", tci=None):
   
    mci_join = f"""
            INNER JOIN `tabCataloge Item Details` mci
                ON mci.item_code = sx.parent
                AND mci.parent = {tci}.parent""" if tci else ""
    mci2_join = f"""
            INNER JOIN `tabCataloge Item Details` mci2
                ON mci2.item_code = sx2.parent
                AND mci2.parent = {tci}.parent""" if tci else ""

    return f"""
        AND NOT EXISTS (
            SELECT 1
            FROM `tabSimilar Item Table` sx
            INNER JOIN `tabItem` pi ON pi.name = sx.parent
                AND pi.disabled = 0
                AND IFNULL(pi.item_group, '') != 'Design DNU'
            INNER JOIN `tabItem Default` pidf ON pidf.parent = pi.item_name
                AND pidf.company = 'Gurukrupa Export Private Limited'
            INNER JOIN `tabBOM` pb ON pb.item = pi.item_code
                AND pb.bom_type = 'Finish Goods'
                AND pb.is_active = 1
            {mci_join}
            WHERE sx.parenttype = 'Item'
              AND sx.item_code = {ti}.name
              AND sx.parent != sx.item_code
        )
        AND NOT EXISTS (
            SELECT 1
            FROM `tabSet Item Table` sx2
            INNER JOIN `tabItem` pi2 ON pi2.name = sx2.parent
                AND pi2.disabled = 0
                AND IFNULL(pi2.item_group, '') != 'Design DNU'
            INNER JOIN `tabItem Default` pidf2 ON pidf2.parent = pi2.item_name
                AND pidf2.company = 'Gurukrupa Export Private Limited'
            INNER JOIN `tabBOM` sp ON sp.item = pi2.item_code
                AND sp.bom_type = 'Finish Goods'
                AND sp.is_active = 1
            {mci2_join}
            WHERE sx2.parenttype = 'Item'
              AND sx2.item_code = {ti}.name
              AND sx2.parent != sx2.item_code
        )
    """
#mansi 05-12-2026 end

@frappe.whitelist()
def category_count(user_type, customer=None):
    
    try:
        if user_type == "Customer":
        
            sql_query = f""" #mansi 05-12-2026
                SELECT 
                    ti.item_category,
                    
                    COUNT(
                        DISTINCT IFNULL(
                            ti.variant_of,
                            ti.name
                        )
                    ) AS item_count
                
                FROM `tabCataloge Item Details` AS tci
                
                INNER JOIN `tabCataloge Master` AS tcm
                    ON tcm.name = tci.parent
                    AND tcm.customer = %(customer)s
                    
                INNER JOIN `tabItem` AS ti
                    ON ti.name = tci.item_code
            #mansi 05-12-2026 start
                    AND ti.disabled = 0
                    AND IFNULL(ti.item_group, '') != 'Design DNU'
                    
                INNER JOIN `tabItem Default` AS idf
                    ON idf.parent = ti.name
                    AND idf.company = 'Gurukrupa Export Private Limited'
            #mansi 05-12-2026 end
                                
                INNER JOIN `tabAttribute Value` AS tav
                    ON ti.item_category = tav.name
                    AND tav.is_category = 1
                    
    
                INNER JOIN `tabBOM` AS bom
                    ON ti.name = bom.item
                    AND bom.is_active = 1
                    AND bom.bom_type = 'Finish Goods'
                    AND IFNULL(bom.metal_type, '') != ''  #mansi 05-12-2026
                    
                WHERE 
                    ti.item_category IS NOT NULL
                    AND EXISTS(
                        SELECT 1 FROM `tabSerial No` AS sn0
                    #mansi 09-12-2026 start
                        INNER JOIN `tabBOM` AS b2
                            ON b2.name = sn0.custom_bom_no
                            AND b2.item = sn0.item_code
                            AND b2.bom_type = 'Finish Goods'
                            AND b2.is_active = 1
                            # AND IFNULL(b2.metal_type, '') != '' #mansi 09-12-2026
                            AND b2.metal_type = 'Gold'
                    #mansi 09-12-2026 end
                        WHERE sn0.item_code = ti.item_code
                    )
                   {hide_child_cond("ti", "tci")} #mansi 05-12-2026
                
                GROUP BY
                    ti.item_category
                ORDER BY 
                    ti.item_category
            """
            
            values = {
                "customer":customer
            }
        else:
            sql_query = f""" #mansi 05-12-2026
                SELECT 
                    item.item_category,
                    COUNT(DISTINCT IFNULL(item.variant_of, item.item_code)) AS item_count
                FROM `tabItem` AS item
                INNER JOIN `tabAttribute Value` AS tav
                    ON item.item_category = tav.name
                    AND tav.is_category = 1
                INNER JOIN `tabItem Default` AS idf
                    ON item.item_code = idf.parent
                    AND idf.company = 'Gurukrupa Export Private Limited'
                WHERE
                    item.item_category IS NOT NULL
                    AND item.item_group != 'Design DNU'
                    AND item.disabled = 0
                    
                    AND EXISTS (
                        SELECT 1 FROM `tabBOM` AS bom
                        WHERE bom.item = item.name
                        AND bom.is_active = 1
                        AND bom.bom_type = 'Finish Goods' #mansi 05-12-2026
                        AND IFNULL(bom.metal_type, '') != '' #mansi 05-12-2026
                    )
                    AND EXISTS(
                        SELECT 1 FROM `tabSerial No` AS sn0
                    #mansi 09-12-2026 start
                        INNER JOIN `tabBOM` AS b2
                            ON b2.name = sn0.custom_bom_no
                            AND b2.item = sn0.item_code
                            AND b2.bom_type = 'Finish Goods'
                            AND b2.is_active = 1
                            # AND IFNULL(b2.metal_type, '') != '' #mansi 09-12-2026
                            AND b2.metal_type = 'Gold'
                    #mansi 09-12-2026 end
                        WHERE sn0.item_code = item.item_code
                    )
                    {hide_child_cond("item")} #mansi 05-12-2026
                GROUP BY item.item_category
                ORDER BY item.item_category
            """
            values = {}
            
        result = frappe.db.sql(
            sql_query,
            values = values,
            as_dict = True
        )
        #mansi 30-11-2026
        secure = SecureJSON()
        enc_data = secure.encrypt(
            result
        )
        return enc_data
        # return result
    
    except Exception as e:
        frappe.log_error(
            frappe.get_traceback(),
            "Category_count Error"
        )
        return {
            "error": str(e)
        }


@frappe.whitelist()
def subcategory_count(categoryName, user_type, customer=None):
    try:
        is_customer = user_type == "Customer"

        cache_key = (
            f"subcat_count_v4_{categoryName}_{customer}"
            if is_customer else
            f"subcat_count_v4_{categoryName}"
        )
        cached = frappe.cache().get_value(cache_key)
        if cached:
            return SecureJSON().encrypt(cached)

        # ── FROM + WHERE: exact like category_count  ────────────────────
        if is_customer:
            base_sql = f""" #mansi 05-12-2026
                FROM `tabCataloge Item Details` AS tci
                INNER JOIN `tabCataloge Master` AS tcm
                    ON tcm.name = tci.parent
                    AND tcm.customer = %(customer)s
                INNER JOIN `tabItem` AS ti
                    ON ti.name = tci.item_code
            #mansi 05-12-2026 start
                    AND ti.disabled = 0
                    AND IFNULL(ti.item_group, '') != 'Design DNU'
                INNER JOIN `tabItem Default` AS idf
                    ON idf.parent = ti.name
                    AND idf.company = 'Gurukrupa Export Private Limited'
            #mansi 05-12-2026
                INNER JOIN `tabAttribute Value` AS tavc
                    ON tavc.name = ti.item_category
                    AND tavc.is_category = 1
                INNER JOIN `tabBOM` AS bom
                    ON bom.item = ti.name
                    AND bom.is_active = 1
                    AND bom.bom_type = 'Finish Goods'
                    AND IFNULL(bom.metal_type, '') != ''  #mansi 05-12-2026
                LEFT JOIN `tabAttribute Value` AS tav
                    ON tav.name = ti.item_subcategory
                    AND tav.is_subcategory = 1
                WHERE
                    ti.item_category = %(cat)s
                    AND EXISTS (
                        SELECT 1 FROM `tabSerial No` AS sn0
                    #mansi 09-12-2026 start
                        INNER JOIN `tabBOM` AS b2
                            ON b2.name = sn0.custom_bom_no
                            AND b2.item = sn0.item_code
                            AND b2.bom_type = 'Finish Goods'
                            AND b2.is_active = 1
                            # AND IFNULL(b2.metal_type, '') != '' #mansi 09-12-2026
                            AND b2.metal_type = 'Gold'
                    #mansi 09-12-2026 end
                        WHERE sn0.item_code = ti.name
                    )
                     {hide_child_cond("ti", "tci")} #mansi 05-12-2026
            """
        else:
            base_sql = f""" #mansi 05-12-2026
                FROM `tabItem` AS ti
                INNER JOIN `tabAttribute Value` AS tavc
                    ON tavc.name = ti.item_category
                    AND tavc.is_category = 1
                INNER JOIN `tabItem Default` AS idf
                #mansi 05-12-2026 start
                    ON idf.parent = ti.name
                    AND idf.company = 'Gurukrupa Export Private Limited'
                #mansi 05-12-2026
                LEFT JOIN `tabAttribute Value` AS tav
                    ON tav.name = ti.item_subcategory
                    AND tav.is_subcategory = 1
                WHERE
                    ti.item_category = %(cat)s
                    AND ti.item_group != 'Design DNU'
                    AND ti.disabled = 0
                   
                    AND EXISTS (
                        SELECT 1 FROM `tabSerial No` AS sn0
                    #mansi 09-12-2026 start
                        INNER JOIN `tabBOM` AS b2
                            ON b2.name = sn0.custom_bom_no
                            AND b2.item = sn0.item_code
                            AND b2.bom_type = 'Finish Goods'
                            AND b2.is_active = 1
                            # AND IFNULL(b2.metal_type, '') != '' #mansi 09-12-2026
                            AND b2.metal_type = 'Gold'
                    #mansi 09-12-2026 end
                        WHERE sn0.item_code = ti.name
                    )
                     
            """

        values = {"customer": customer, "cat": categoryName}

        # ── STEP 1: Count ────────────────────────────────────────────────
        result = frappe.db.sql(f"""
            SELECT
                ti.item_category,
                IFNULL(tav.name, 'Other') AS item_subcategory,
                COUNT(DISTINCT IFNULL(ti.variant_of, ti.name)) AS item_count,
                COUNT(DISTINCT CASE WHEN se.status = 'Active' THEN se.name END) AS serial_count
            {base_sql.replace("WHERE", '''
                LEFT JOIN `tabSerial No` AS se
                    ON se.item_code = ti.name
                WHERE''', 1)}
            GROUP BY ti.item_category, IFNULL(tav.name, 'Other')
        """, values, as_dict=True)

        # "Other" sabse last me, baaki A-Z
        result.sort(key=lambda r: (r.item_subcategory == "Other", r.item_subcategory))

        # ── STEP 2: Har subcategory ki latest image (same filters) ───────
        if result:
            image_rows = frappe.db.sql(f"""
                SELECT
                    IFNULL(tav.name, 'Other') AS item_subcategory,
                    ti.image AS first_image,
                    ti.custom_catalogue_image,
                    ti.custom_silver_image
                {base_sql}
                    AND ti.image IS NOT NULL
                    AND ti.front_view IS NOT NULL
                    AND ti.image != ti.front_view
                ORDER BY ti.creation DESC
            """, values, as_dict=True)

            image_map = {}
            for row in image_rows:
                image_map.setdefault(row.item_subcategory, row)

            for row in result:
                img = image_map.get(row.item_subcategory) or {}
                row["first_image"] = img.get("first_image")
                row["custom_catalogue_image"] = img.get("custom_catalogue_image")
                row["custom_silver_image"] = img.get("custom_silver_image")

        frappe.cache().set_value(cache_key, result, expires_in_sec=300)
        # return result
        secure = SecureJSON()
        enc_data = secure.encrypt(result)
        return enc_data

    except Exception as e:
        frappe.log_error(frappe.get_traceback(), "subcategory_count Error")
        return {"error": str(e)}