// Copyright (c) 2026, Gurukrupa Export and contributors
// For license information, please see license.txt

frappe.query_reports["Catelog Information By Ashish"] = {
	filters: [
		{
            fieldname: "category",
            label: __("Category"),
            fieldtype: "Link",
            options: "Attribute Value",
            reqd: 0,
            get_query: function() {
                return {
                    filters: {
                        is_category: 1
                    }
                };
            }
        },
		{
            fieldname: "sub_category",
            label: __("Sub Category"),
            fieldtype: "Link",
            options: "Attribute Value",
            reqd: 0,
            get_query: function() {
			let category = frappe.query_report.get_filter_value("category");	
            if(category){    
			return {
                    filters: {
                        parent_attribute_value: category
                    }
                };
			}
			else
				{
					return {
                    filters: {
                        is_subcategory: 1
                    }
                };
				}	
            }
        },
		{
            fieldname: "setting_type",
            label: __("Setting Type"),
            fieldtype: "Link",
            options: "Attribute Value",
            reqd: 0,
            get_query: function() {
                return {
                    filters: {
                        is_setting_type: 1
                    }
                };
            }
        },
		{
			"fieldname" : "style_bio",
			"label"     : ("Jwelex Style Bio"),
			"fieldtype" : "Data"
			
		},
		{
			"fieldname" : "jwelex_tag_no",
			"label"     : ("Jwelex Tag No."),
			"fieldtype" : "Data",
			"options"   : "Attribute Value"
		},
		{
			"fieldname" : "style",
			"label"     : ("Style"),
			"fieldtype" : "Data",
			"options"   : "Attribute Value"
		},
		{
			"fieldname" : "design_style",
			"label"     : ("Design Style"),
			"fieldtype" : "Data",
			"options"   : "Item Attribute"
		},
		{
			"fieldname" : "dshape",
			"label"     : ("Dia Shape"),
			"fieldtype" : "Link",
			"options"   : "Attribute Value"
		},
		{
			"fieldname" : "dsize",
			"label"     : ("Dia Size"),
			"fieldtype" : "Link",
			"options"   : "Attribute Value"
		},
		{
             "fieldname": "status",
             "label": ("Status"),
             "fieldtype": "Select",
             "options": ["Active","InActive"],
			 "default":"Active"
        },
	],
};
