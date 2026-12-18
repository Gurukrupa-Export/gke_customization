// Copyright (c) 2023, Nirali and contributors
// For license information, please see license.txt

frappe.ui.form.on("Order", {
	after_workflow_action(frm) {
		if (frm.doc.workflow_state == "Designing - On-Hold") {
			frappe.prompt(
				[
					{
						label: "Reason For Hold",
						fieldname: "update_reason",
						fieldtype: "Select",
						options: ["", "Shift is Over", "Issue Other Urgent Work", "Order Clarity Pending"],
					},
				],
				(values) => {
					frm.refresh_field("update_reason");
					frm.set_value("update_reason", values.update_reason);
					frm.save();
				}
			);
		}
		if (frm.doc.workflow_state == "Sent to QC - On-Hold") {
			frappe.prompt(
				[
					{
						label: "Reason For Hold",
						fieldname: "update_reason",
						fieldtype: "Select",
						options: ["", "Shift is Over", "Issue Other Urgent Work", "Order Clarity Pending"],
					},
				],
				(values) => {
					frm.refresh_field("update_reason");
					frm.set_value("update_reason", values.update_reason);
					frm.save();
				}
			);
		}
		if (frm.doc.workflow_state == "Creating BOM - On-Hold") {
			frappe.prompt(
				[
					{
						label: "Reason For Hold",
						fieldname: "update_reason",
						fieldtype: "Select",
						options: ["", "Shift is Over", "Issue Other Urgent Work", "Order Clarity Pending"],
					},
				],
				(values) => {
					frm.refresh_field("update_reason");
					frm.set_value("update_reason", values.update_reason);
					frm.save();
				}
			);
		}
		if (frm.doc.workflow_state == "Updating BOM - On-Hold") {
			frappe.prompt(
				[
					{
						label: "Reason For Hold",
						fieldname: "update_reason",
						fieldtype: "Select",
						options: ["", "Shift is Over", "Issue Other Urgent Work", "Order Clarity Pending"],
					},
				],
				(values) => {
					frm.refresh_field("update_reason");
					frm.set_value("update_reason", values.update_reason);
					frm.save();
				}
			);
		}
		if (frm.doc.workflow_state == "BOM QC - On-Hold") {
			frappe.prompt(
				[
					{
						label: "Reason For Hold",
						fieldname: "update_reason",
						fieldtype: "Select",
						options: ["", "Shift is Over", "Issue Other Urgent Work", "Order Clarity Pending"],
					},
				],
				(values) => {
					frm.refresh_field("update_reason");
					frm.set_value("update_reason", values.update_reason);
					frm.save();
				}
			);
		}
	},
	refresh(frm) {
		frm.refresh_field("update_reason");
	},
	onload(frm) {
		show_attribute_fields_for_subcategory(frm);
		frm.get_field("designer_assignment").grid.cannot_add_rows = true;
	},
	subcategory(frm) {
		show_attribute_fields_for_subcategory(frm);
	},
	est_delivery_date(frm) {
		validate_dates(frm, frm.doc, "est_delivery_date");
		frm.set_value(
			"est_due_days",
			frappe.datetime.get_day_diff(frm.doc.est_delivery_date, frm.doc.order_date)
		);
	},
	// designer(frm){
	// 	// show_designer_dialog(frm);
	// },
	view_item(frm) {
		if (frm.doc.__islocal) {
			frappe.throw("Please save document to edit the View Item.");
		}

		let order_form_data = [];
		const order_form_fields = [
			{ fieldtype: "Data", fieldname: "docname", read_only: 1, hidden: 1 },
			{
				fieldtype: "Link",
				fieldname: "attribute",
				label: __("Attribute"),
				// reqd: 1,
				read_only: 1,
				columns: 4,
				in_list_view: 1,
				options: "Item Attribute",
			},
			{
				fieldtype: "Data",
				fieldname: "attribute_value",
				label: __("Attribute Value"),
				// reqd: 1,
				read_only: 1,
				columns: 3,
				in_list_view: 1,
			},
			{
				fieldtype: "Data",
				fieldname: "new_attribute",
				label: __("New Attribute Value"),
				// reqd: 1,
				read_only: 1,
				columns: 3,
				in_list_view: 1,
			},
		];

		const dialog = new frappe.ui.Dialog({
			title: __("Order View"),
			fields: [
				{
					label: "Order Form ID",
					fieldname: "cad_order_form",
					fieldtype: "Link",
					options: "Order Form",
					read_only: 1,
					default: frm.doc.cad_order_form,
				},
				{
					label: "Item Category",
					fieldname: "item_category",
					fieldtype: "Data",
					in_list_view: 1,
					read_only: 1,
					default: frm.doc.category,
				},
				{
					fieldtype: "Column Break",
				},
				{
					label: "Item Code",
					fieldname: "item",
					// fieldtype: "Data",
					fieldtype: "Link",
					options: "Item",
					default: frm.doc.design_id,
					read_only: 1,
				},
				{
					label: "Item Subcategory",
					fieldname: "item_subcategory",
					fieldtype: "Data",
					in_list_view: 1,
					read_only: 1,
					default: frm.doc.subcategory,
				},
				{
					fieldtype: "Column Break",
				},
				{
					label: "BOM",
					fieldname: "new_bom",
					fieldtype: "Link",
					options: "BOM",
					read_only: 1,
					default: frm.doc.bom,
				},
				{
					label: "No. of Pcs",
					fieldname: "qty",
					fieldtype: "Data",
					read_only: 1,
					in_list_view: 1,
					default: frm.doc.qty,
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "diamond_target" })[0].depends_on
				},
				{
					fieldtype: "Section Break",
					// label: "Variants",
				},
				{
					label: "Order Form Detail",
					fieldtype: "Table",
					fieldname: "order_form_detail",
					cannot_add_rows: true,
					cannot_delete_rows: true,
					// in_place_edit: true,
					data: order_form_data,
					get_data: () => {
						return order_form_data;
					},
					fields: order_form_fields,
				},
				{
					fieldtype: "Section Break",
				},

				{
					label: "Setting Type",
					fieldname: "setting_type",
					fieldtype: "Data",
					read_only: 1,
					in_list_view: 1,
					default: frm.doc.setting_type,
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "gemstone_type1" })[0].depends_on
				},
				{
					label: "Sub Setting Type1",
					fieldname: "sub_setting_type1",
					fieldtype: "Data",
					read_only: 1,
					in_list_view: 1,
					default: frm.doc.sub_setting_type1,
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "rhodium" })[0].depends_on
				},
				{
					label: "Sub Setting Type2",
					fieldname: "sub_setting_type2",
					fieldtype: "Data",
					read_only: 1,
					in_list_view: 1,
					default: frm.doc.sub_setting_type2,
					depends_on: ' eval:doc.setting_type == "Open" ',
				},
				{
					label: "Feature",
					fieldname: "feature",
					fieldtype: "Data",
					read_only: 1,
					default: frm.doc.feature,
					in_list_view: 1,
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "feature" })[0].depends_on
				},
				{
					label: "Metal Target",
					fieldname: "metal_target",
					fieldtype: "Data",
					// read_only: 1,
					in_list_view: 1,
					default: frm.doc.metal_target,
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "metal_target" })[0].depends_on
				},
				{
					label: "Diamond Target",
					fieldname: "diamond_target",
					fieldtype: "Data",
					// read_only: 1,
					// in_list_view: 1,
					default: frm.doc.diamond_target,
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "diamond_target" })[0].depends_on
				},
				{
					fieldtype: "Column Break",
				},
				{
					label: "Metal Type",
					fieldname: "metal_type",
					fieldtype: "Data",
					read_only: 1,
					in_list_view: 1,
					default: frm.doc.metal_type,
				},
				{
					label: "Metal Touch",
					fieldname: "metal_touch",
					read_only: 1,
					fieldtype: "Data",
					in_list_view: 1,
					default: frm.doc.metal_touch,
				},
				{
					label: "Metal Colour",
					fieldname: "metal_colour",
					fieldtype: "Data",
					// in_list_view: 1,
					default: frm.doc.metal_colour,
					// read_only: 1,
				},
				{
					label: "Gemstone Type",
					fieldname: "gemstone_type",
					fieldtype: "Data",
					read_only: 1,
					in_list_view: 1,
					default: frm.doc.gemstone_type,
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "gemstone_type1" })[0].depends_on
				},
				{
					label: "Gemstone Quality",
					fieldname: "gemstone_quality",
					fieldtype: "Data",
					read_only: 1,
					in_list_view: 1,
					default: frm.doc.gemstone_quality,
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "rhodium" })[0].depends_on
				},
				{
					fieldtype: "Column Break",
				},
				{
					label: "Product Size",
					fieldname: "product_size",
					read_only: 1,
					fieldtype: "Data",
					default: frm.doc.product_size,
					in_list_view: 1,
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "product_size" })[0].depends_on
				},
				{
					label: "Rhodium",
					fieldname: "rhodium",
					fieldtype: "Data",
					read_only: 1,
					default: frm.doc.rhodium_,
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "rhodium" })[0].depends_on
				},
				{
					label: "Detachable",
					fieldname: "detachable",
					fieldtype: "Data",
					read_only: 1,
					default: frm.doc.detachable,
					depends_on:
						' eval:in_list(["Belt Armlet", "Belt Oddiyanam", "Chain Oddiyanam", "Cuban Chain","Nakshi Oddiyanam", "Fancy Oddiyanam", "God Oddiyanam", "Kids Oddiyanam","Cocktail Pendant", "Casual Pendant", "Fancy Pendant", "God Pendant","Kid Pendant", "Locket Pendant", "Nakshi Pendant", "Slider Pendant","Addigai Necklace", "Cocktail Chain", "Cocktail Chain Haram", "Charm Necklace","Chik Chokar", "Choker Necklace", "Collar Necklace", "Fancy Necklace","Haram Necklace", "Kantha/Hasli Necklace", "Kids Necklace", "Lariat Necklace","Layered Necklace", "Magdi Necklace", "Mala Necklace", "Nakshi Chain","Nakshi Choker", "Nakshi Haram", "Nakshi Necklace", "Padhakam Necklace","Short Necklace", "Station Necklace", "Tennis Necklace", "Cocktail Mugappu","Casual Mugappu", "Fancy Mugappu", "God Mugappu", "Nakshi Mugappu","Fancy Mangalsutra", "God Mangalsutra", "Mangalsutra Chains","Mangalsutra Pendant", "Thali/Tanmaniya", "Nakshi Thali/Tanmaniya","Hair pin", "Jada", "Jada Billa", "Kids Hair Pin", "Maang Tikka","Matal-Sahara", "Matha Patti", "Nakshi Jada", "Passa", "Nakshi Maang Tikka","Nakshi Jada Billa", "Chandbali", "Chandeliers", "Cocktail Studs","Casual Earrings", "Dangler Earrings", "Drop Earrings", "Earcuff Earrings","Fancy Earrings", "Front Back Earrings", "God Earrings","Hoops & Huggies Earrings", "Jumkhi", "Jumpring Earrings", "Mismatch Earrings","Nakshi Jumkhi", "Threaders", "Nakshi Chandbalis", "Nakshi Earrings","Fancy Bracelet", "Nakshi Bracelet", "Chain Armlet", "Fancy Armlet","God Vanki/Armlet", "Kids Vanki/Armlet", "Nakshi Vanki", "Tube Armlet","Vanki", "Nakshi Armlet", "Charms", "Sculpture", "Fancy Accessory", "Fancy Box"], doc.subcategory) ',
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "detachable" })[0].depends_on
				},
				{
					label: "Chain Type",
					fieldname: "chain_type",
					fieldtype: "Data",
					read_only: 1,
					default: frm.doc.chain_type,
					depends_on:
						' eval: in_list(["Belt Armlet", "Belt Oddiyanam", "Chain Oddiyanam", "Cuban Chain","Nakshi Oddiyanam", "Fancy Oddiyanam", "God Oddiyanam","Kids Oddiyanam", "Cocktail Ring", "Casual Ring", "Fancy Ring","Mangalsutra Ring", "Adjustable/Bolo Ring", "Cocktail Pendant","Casual Pendant", "Fancy Pendant", "God Pendant", "Kid Pendant","Locket Pendant", "Nakshi Pendant", "Slider Pendant","Addigai Necklace", "Cocktail Chain", "Cocktail Chain Haram","Charm Necklace", "Chik Chokar", "Choker Necklace","Collar Necklace", "Fancy Necklace", "Haram Necklace","Kantha/Hasli Necklace", "Kids Necklace", "Lariat Necklace","Layered Necklace", "Magdi Necklace", "Mala Necklace","Nakshi Chain", "Nakshi Choker", "Nakshi Haram","Nakshi Necklace", "Padhakam Necklace", "Short Necklace","Station Necklace", "Tennis Necklace", "Cocktail Mugappu","Casual Mugappu", "Fancy Mugappu", "God Mugappu","Nakshi Mugappu", "Fancy Mangalsutra", "God Mangalsutra","Mangalsutra Chains", "Mangalsutra Pendant", "Thali/Tanmaniya","Nakshi Thali/Tanmaniya", "Hair pin", "Jada", "Jada Billa","Kids Hair Pin", "Maang Tikka", "Matal-Sahara", "Matha Patti","Nakshi Jada", "Passa", "Nakshi Maang Tikka","Nakshi Jada Billa", "Chandbali", "Dangler Earrings","Earcuff Earrings", "Front Back Earrings", "God Earrings","Hoops & Huggies Earrings", "Jumkhi", "Jumpring Earrings","Mismatch Earrings", "Threaders", "Band Bracelet","Chain Bracelet", "Charm Bracelet", "Cuban Bracelet","Fancy Bracelet", "Flexible Bracelet", "God Bracelet","Kids Bracelet", "Mangalsutra Bracelet", "Casual Bracelet","Tennis Bracelet", "Nakshi Bracelet", "Fancy Bangles","God Bangles", "Kada Bangles", "Pacheli Bangles","Chain Armlet", "Fancy Armlet", "God Vanki/Armlet","Kids Vanki/Armlet", "Nakshi Vanki", "Tube Armlet", "Vanki","Nakshi Armlet", "Anklet", "Belt", "Brooch", "Buttons","Charms", "Crown", "Cufflinks", "Goggles", "Money Accessory","Pen", "Sculpture", "Tie Clip", "Watches", "Fancy Accessory","Fancy Box"], doc.subcategory) ',
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "chain_type" })[0].depends_on
				},
				{
					label: "Distance Between Kadi To Mugappu",
					fieldname: "distance_between_kadi_to_mugappu",
					read_only: 1,
					fieldtype: "Data",
					default: frm.doc.distance_between_kadi_to_mugappu,
					depends_on:
						' eval:in_list(["Cocktail Mugappu", "Casual Mugappu", "Fancy Mugappu", "God Mugappu", "Nakshi Mugappu"], doc.subcategory) ',
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "distance_between_kadi_to_mugappu" })[0].depends_on
				},
				{
					label: "Number of Ant",
					fieldname: "number_of_ant",
					read_only: 1,
					fieldtype: "Data",
					default: frm.doc.number_of_ant,
					depends_on:
						'  eval: in_list(["Cocktail Mugappu", "Casual Mugappu", "Fancy Mugappu", "God Mugappu", "Nakshi Mugappu"], doc.subcategory)',
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "number_of_ant" })[0].depends_on
				},
				{
					fieldtype: "Section Break",
				},
				{
					label: "Back Belt",
					fieldname: "back_belt",
					read_only: 1,
					fieldtype: "Data",
					default: frm.doc.back_belt,
					// 	depends_on: 'eval:in_list(["Fancy Oddiyanam","God Oddiyanam","Kids Oddiyanam","Nakshi Oddiyanam","Oddiyanam"], doc.subcategory)'
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "back_belt" })[0].depends_on
				},
				{
					label: "Back Chain",
					fieldname: "back_chain",
					fieldtype: "Data",
					read_only: 1,
					default: frm.doc.back_chain,
					depends_on:
						'eval: in_list(["Addigai Necklace", "Chain Armlet", "Chain Pendant", "Charm Necklace", "Chik Chokar", "Choker Necklace", "Cocktail Chain", "Cocktail Chain Haram", "Cocktail Pendant", "Collar Necklace", "Casual Pendant", "Fancy Armlet", "Fancy Necklace", "Fancy Pendant", "God Pendant", "God Vanki", "God Vanki/Armlet", "Haram Necklace", "Kantha/Hasli Necklace", "Kid Pendant", "Kids Necklace", "Kids Vanki", "Kids Vanki/Armlet", "Lariat Necklace", "Layered Necklace", "Locket Pendant", "Magdi Necklace", "Mala Necklace", "Nakshi Armlet", "Nakshi Chain", "Nakshi Choker", "Nakshi Haram", "Nakshi Necklace", "Nakshi Pendant", "Padhakam Necklace", "Short Necklace", "Slider Pendant", "Station Necklace", "Tennis Necklace", "Tube Armlet", "V/U Vanki", "Vanki"], doc.subcategory) ',
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "back_chain" })[0].depends_on
				},
				{
					label: "two_in_one",
					fieldname: "two_in_one",
					read_only: 1,
					fieldtype: "Data",
					default: frm.doc.two_in_one,
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "cap_ganthan" })[0].depends_on
				},
				{
					label: "Enamal",
					fieldname: "enamal",
					fieldtype: "Data",
					read_only: 1,
					default: frm.doc.enamal,
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "enamal" })[0].depends_on
				},
				{
					label: "Cap/Ganthan",
					fieldname: "capganthan",
					read_only: 1,
					fieldtype: "Data",
					default: frm.doc.capganthan,
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "cap_ganthan" })[0].depends_on
				},
				{
					label: "Lock Type",
					fieldname: "lock_type",
					fieldtype: "Data",
					read_only: 1,
					default: frm.doc.lock_type,
					depends_on:
						' eval: in_list(["Belt Armlet", "Belt Oddiyanam", "Chain Oddiyanam", "Cuban Chain", "Nakshi Oddiyanam","Fancy Oddiyanam", "God Oddiyanam", "Kids Oddiyanam", "Cocktail Pendant", "Casual Pendant","Fancy Pendant", "God Pendant", "Kid Pendant", "Locket Pendant", "Nakshi Pendant","Slider Pendant", "Addigai Necklace", "Cocktail Chain", "Cocktail Chain Haram","Charm Necklace", "Chik Chokar", "Choker Necklace", "Collar Necklace", "Fancy Necklace","Haram Necklace", "Kantha/Hasli Necklace", "Kids Necklace", "Lariat Necklace","Layered Necklace", "Magdi Necklace", "Mala Necklace", "Nakshi Chain", "Nakshi Choker","Nakshi Haram", "Nakshi Necklace", "Padhakam Necklace", "Short Necklace", "Station Necklace","Tennis Necklace", "Fancy Mangalsutra", "God Mangalsutra", "Mangalsutra Chains","Mangalsutra Pendant", "Thali/Tanmaniya", "Nakshi Thali/Tanmaniya", "Hair pin", "Jada","Jada Billa", "Kids Hair Pin", "Maang Tikka", "Matal-Sahara", "Matha Patti", "Nakshi Jada","Passa", "Nakshi Maang Tikka", "Nakshi Jada Billa", "Nakshi Jumkhi", "Threaders","Band Bracelet", "Chain Bracelet", "Charm Bracelet", "Cuban Bracelet", "Fancy Bracelet","Flexible Bracelet", "God Bracelet", "Kids Bracelet", "Mangalsutra Bracelet", "Casual Bracelet","Tennis Bracelet", "Nakshi Bracelet", "Fancy Bangles", "God Bangles", "Golusu Bangles","Kada Bangles", "Kids Bangles", "Nakshi Bangles", "Pacheli Bangles", "Chain Armlet","Fancy Armlet", "God Vanki/Armlet", "Kids Vanki/Armlet", "Nakshi Vanki", "Tube Armlet", "Vanki","Nakshi Armlet", "Anklet", "Belt", "Brooch", "Buttons", "Charms", "Crown", "Cufflinks","Goggles", "Money Accessory", "Pen", "Sculpture", "Tie Clip", "Watches", "Fancy Accessory","Fancy Box"], doc.subcategory) ',
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "lock_type" })[0].depends_on
				},
				{
					fieldtype: "Column Break",
				},
				{
					label: "Sizer Type",
					fieldname: "sizer_type",
					fieldtype: "Data",
					read_only: 1,
					default: frm.doc.sizer_type,
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "sizer_type" })[0].depends_on
				},
				{
					label: "Chain Length",
					fieldname: "chain_length",
					fieldtype: "Data",
					read_only: 1,
					default: frm.doc.chain_length,
					depends_on:
						' eval:in_list(["Belt Armlet", "Belt Oddiyanam", "Chain Oddiyanam", "Cuban Chain","Nakshi Oddiyanam", "Fancy Oddiyanam", "God Oddiyanam","Kids Oddiyanam", "Cocktail Ring", "Casual Ring", "Fancy Ring","Mangalsutra Ring", "Adjustable/Bolo Ring", "Cocktail Pendant","Casual Pendant", "Fancy Pendant", "God Pendant", "Kid Pendant", "Locket Pendant", "Nakshi Pendant", "Slider Pendant","Addigai Necklace", "Cocktail Chain", "Cocktail Chain Haram", "Charm Necklace", "Chik Chokar", "Choker Necklace","Collar Necklace", "Fancy Necklace", "Haram Necklace", "Kantha/Hasli Necklace", "Kids Necklace", "Lariat Necklace","Layered Necklace", "Magdi Necklace", "Mala Necklace","Nakshi Chain", "Nakshi Choker", "Nakshi Haram","Nakshi Necklace", "Padhakam Necklace", "Short Necklace", "Station Necklace", "Tennis Necklace", "Cocktail Mugappu","Casual Mugappu", "Fancy Mugappu", "God Mugappu", "Nakshi Mugappu", "Hair pin", "Jada", "Jada Billa","Kids Hair Pin", "Maang Tikka", "Matal-Sahara", "Matha Patti", "Nakshi Jada", "Passa", "Nakshi Maang Tikka","Nakshi Jada Billa", "Chandbali", "Dangler Earrings", "Earcuff Earrings", "Front Back Earrings", "God Earrings","Hoops & Huggies Earrings", "Jumkhi", "Jumpring Earrings", "Mismatch Earrings", "Threaders", "Band Bracelet","Chain Bracelet", "Charm Bracelet", "Cuban Bracelet", "Fancy Bracelet", "Flexible Bracelet", "God Bracelet","Kids Bracelet", "Mangalsutra Bracelet", "Casual Bracelet", "Tennis Bracelet", "Nakshi Bracelet", "Fancy Bangles","God Bangles", "Kada Bangles", "Pacheli Bangles", "Chain Armlet", "Fancy Armlet", "God Vanki/Armlet","Kids Vanki/Armlet", "Nakshi Vanki", "Tube Armlet", "Vanki", "Nakshi Armlet", "Anklet", "Belt", "Brooch", "Buttons","Charms", "Crown", "Cufflinks", "Goggles", "Money Accessory", "Pen", "Sculpture", "Tie Clip", "Watches", "Fancy Accessory","Fancy Box"], doc.subcategory) ',
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "chain_length" })[0].depends_on
				},
				{
					label: "Space between Mugappu",
					fieldname: "space_between_mugappu",
					read_only: 1,
					fieldtype: "Data",
					default: frm.doc.space_between_mugappu,
					depends_on:
						'  eval: in_list(["Cocktail Mugappu", "Casual Mugappu", "Fancy Mugappu", "God Mugappu", "Nakshi Mugappu",], doc.subcategory) ',
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "space_between_mugappu" })[0].depends_on
				},
				{
					label: "Back Belt Length",
					fieldname: "back_belt_length",
					read_only: 1,
					fieldtype: "Data",
					default: frm.doc.back_belt_length,
					depends_on: " eval:doc.back_belt == 'Yes' ",
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "back_belt_length" })[0].depends_on
				},
				{
					label: "Black Bead",
					fieldname: "black_bead",
					read_only: 1,
					fieldtype: "Data",
					default: frm.doc.black_beed,
					depends_on:
						' eval: in_list(["Mangalsutra Bracelet", "Mangalsutra Ring", "Fancy Mangalsutra", "God Mangalsutra", "Mangalsutra Chains", "Mangalsutra Pendant", "Nakshi Thali/Tanmaniya", "Thali/Tanmaniya"], doc.subcategory) ',
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "black_bead" })[0].depends_on
				},
				{
					label: "Chain Thickness",
					fieldname: "chain_thickness",
					read_only: 1,
					fieldtype: "Data",
					default: frm.doc.chain_thickness,
					depends_on:
						' eval:in_list(["Kodi Chain", "Snake Chain", "Runway", "Box Chain (Big)", "Box Chain (Small)", "Anchor Chain", "Black Bead Chain", "Shiva Chain", "Sadak Chain", "Highway Chain", "Mesh Chain", "Milan Chain", "Flat Ghop Chain", "Round Ghop Chain", "Nakshi Chain", "Fancy Chain"], doc.chain_type) ',
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "chain_thickness" })[0].depends_on
				},
				{
					fieldtype: "Column Break",
				},

				{
					label: "Stone Changeable",
					fieldname: "stone_changeable",
					fieldtype: "Data",
					read_only: 1,
					default: frm.doc.stone_changeable,
					depends_on:
						' eval: in_list(["Belt Armlet", "Belt Oddiyanam", "Chain Oddiyanam", "Cuban Chain", "Nakshi Oddiyanam","Fancy Oddiyanam", "God Oddiyanam", "Kids Oddiyanam", "Cocktail Ring", "Fancy Ring","Cocktail Pendant", "Casual Pendant", "Fancy Pendant", "God Pendant", "Kid Pendant","Locket Pendant", "Nakshi Pendant", "Slider Pendant", "Addigai Necklace", "Cocktail Chain","Cocktail Chain Haram", "Charm Necklace", "Chik Chokar", "Choker Necklace", "Collar Necklace","Fancy Necklace", "Haram Necklace", "Kantha/Hasli Necklace", "Kids Necklace", "Lariat Necklace","Layered Necklace", "Magdi Necklace", "Mala Necklace", "Nakshi Chain", "Nakshi Choker","Nakshi Haram", "Nakshi Necklace", "Padhakam Necklace", "Short Necklace", "Station Necklace","Tennis Necklace", "Cocktail Mugappu", "Casual Mugappu", "Fancy Mugappu", "God Mugappu","Nakshi Mugappu", "Fancy Mangalsutra", "God Mangalsutra", "Mangalsutra Chains","Mangalsutra Pendant", "Thali/Tanmaniya", "Nakshi Thali/Tanmaniya", "Hair pin", "Jada","Jada Billa", "Kids Hair Pin", "Maang Tikka", "Matal-Sahara", "Matha Patti", "Nakshi Jada","Passa", "Nakshi Maang Tikka", "Nakshi Jada Billa", "Chandbali", "Chandeliers", "Cocktail Studs","Casual Earrings", "Dangler Earrings", "Drop Earrings", "Earcuff Earrings", "Fancy Earrings","Front Back Earrings", "God Earrings", "Hoops & Huggies Earrings", "Jumkhi", "Jumpring Earrings","Kids Earrings", "Mismatch Earrings", "Nakshi Jumkhi", "Threaders", "Nakshi Chandbalis","Nakshi Earrings", "Band Bracelet", "Chain Bracelet", "Charm Bracelet", "Cuban Bracelet","Fancy Bracelet", "Flexible Bracelet", "God Bracelet", "Kids Bracelet", "Mangalsutra Bracelet","Casual Bracelet", "Nakshi Bracelet", "Fancy Bangles", "God Bangles", "Golusu Bangles","Kada Bangles", "Kids Bangles", "Nakshi Bangles", "Pacheli Bangles", "Chain Armlet","Fancy Armlet", "God Vanki/Armlet", "Kids Vanki/Armlet", "Nakshi Vanki", "Tube Armlet", "Vanki","Nakshi Armlet", "Anklet", "Brooch", "Crown", "Cufflinks", "Goggles", "Sculpture","Fancy Accessory", "Fancy Box"], doc.subcategory) ',
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "stone_changeable" })[0].depends_on
				},
				{
					label: "Chain",
					fieldname: "chain",
					fieldtype: "Data",
					read_only: 1,
					default: frm.doc.chain,
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "chain" })[0].depends_on
				},
				{
					label: "Count of Spiral Turns",
					fieldname: "count_of_spiral_turns",
					read_only: 1,
					fieldtype: "Data",
					default: frm.doc.count_of_spiral_turns,
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "count_of_spiral_turns" })[0].depends_on
				},
				{
					label: "Back Side Size",
					fieldname: "back_side_size",
					read_only: 1,
					fieldtype: "Data",
					default: frm.doc.back_side_size,
					depends_on:
						'eval: in_list(["Belt Oddiyanam", "Fancy Mugappu", "Nakshi Mugappu", "Cocktail Mugappu", "Casual Mugappu", "Fancy Mugappu", "Fancy Oddiyanam", "God Mugappu", "God Oddiyanam", "Kids Oddiyanam", "Nakshi Mugappu", "Nakshi Oddiyanam","Chain Oddiyanam"], doc.subcategory)',
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "back_side_size" })[0].depends_on
				},
				{
					label: "Black Beed",
					fieldname: "black_beed",
					read_only: 1,
					fieldtype: "Data",
					default: frm.doc.black_beed_line,
					depends_on:
						' eval: in_list(["Mangalsutra Ring","Mangalsutra Bracelet"],doc.subcategory) ',
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "black_beed_line" })[0].depends_on
				},
				{
					label: "Black Beed Line",
					fieldname: "black_beed_line",
					read_only: 1,
					fieldtype: "Data",
					default: frm.doc.black_beed_line,
					depends_on: " eval:doc.black_beed == 'Yes' ",
					// depends_on: frappe.utils.filter_dict(cur_frm.fields_dict["order_details"].grid.grid_rows_by_docname[cdn].docfields, { "fieldname": "black_beed_line" })[0].depends_on
				},
			],
			// primary_action: function () {
			// 	refresh_field("order_details");
			// },
			primary_action_label: "",
		});

		// if(dialog.get_value("item")) {
		// 	// set item_code variants value in the given dialog box
		// 	edit_item_documents(
		// 		frm,
		// 		dialog,
		// 		dialog.get_value("item"),
		// 		order_form_data
		// 	);
		// };

		dialog.show();

		dialog.$wrapper.find(".modal-dialog").css("max-width", "90%");
		dialog.$wrapper.find(".modal-footer .btn-primary").hide();
		if (frm.doc.design_id) {
			edit_item_documents(frm, dialog, frm.doc.design_id, order_form_data);
		}
		// hide update button
		if (cur_frm.doc.docstatus == 1) {
			dialog.$wrapper.find(".btn-modal-primary").remove();
		}
	},
	navratna(frm) {
		if (cur_frm.doc.navratna == 1) {
			frm.get_field("gemstone_detail").grid.cannot_delete_rows = true;

			// Hiding the grid remove icons
			$('*[data-fieldname="gemstone_detail"] .grid-remove-rows').hide();
			$('*[data-fieldname="gemstone_detail"] .grid-remove-all-rows').hide();
			$('*[data-fieldname="gemstone_detail"] .grid-delete-row').hide();

			const arr = [
				"Ruby",
				"Pearl",
				"Coral",
				"Emerald",
				"Yellow Shappire",
				"Blue Shappire",
				"Hessonite",
				"Cat's Eye",
			];
			var arrayLength = arr.length;
			for (var i = 0; i < arrayLength; i++) {
				let row = frm.add_child("gemstone_detail", {
					gemstone_type: arr[i],
					navratna: "navratna",
				});
			}
			frm.refresh_field("gemstone_detail");
		}
		if (cur_frm.doc.navratna == 0) {
			const arr = [
				"Ruby",
				"Pearl",
				"Coral",
				"Emerald",
				"Yellow Shappire",
				"Blue Shappire",
				"Hessonite",
				"Cat's Eye",
			];
			var tbl = cur_frm.doc.gemstone_detail || [];
			var i = tbl.length;
			while (i--) {
				if (tbl[i].navratna == "navratna") {
					cur_frm.get_field("gemstone_detail").grid.grid_rows[i].remove();
				}
			}
			cur_frm.refresh();
		}
	},
});

frappe.ui.form.on("Order BOM Metal Detail", {
	cad_weight(frm, cdt, cdn) {
		var row = locals[cdt][cdn];
		if (!row.cad_weight) return;
		frappe.call({
			method: "gke_customization.gke_order_forms.doctype.order.order.calculate_item_wt_details",
			args: {
				doc: row,
				bom: frm.doc.master_bom,
				item: frm.doc.name,
			},
			callback: function (r) {
				console.log(r.message);
				frappe.model.sync(r.message);
				frm.refresh();
			},
		});
	},
});

// bom table calculation
frappe.ui.form.on("Order BOM Metal Detail", {
	cad_weight: function (frm, cdt, cdn) {
		let d = locals[cdt][cdn];
		if (d.cad_weight && d.cad_to_finish_ratio) {
			frappe.model.set_value(
				d.doctype,
				d.name,
				"quantity",
				flt((d.cad_weight * d.cad_to_finish_ratio) / 100)
			);
		}

		if (!d.cad_weight) return;
		frappe.call({
			method: "gke_customization.gke_order_forms.doctype.order.order.calculate_item_wt_details",
			args: {
				doc: d,
				bom: frm.doc.master_bom,
				item: frm.doc.name,
			},
			callback: function (r) {
				frappe.model.sync(r.message);
				frm.refresh();
			},
		});
	},
	cad_to_finish_ratio: function (frm, cdt, cdn) {
		let d = locals[cdt][cdn];
		if (d.cad_weight && d.cad_to_finish_ratio) {
			frappe.model.set_value(
				d.doctype,
				d.name,
				"quantity",
				flt((d.cad_weight * d.cad_to_finish_ratio) / 100)
			);
		}
	},

	quantity: function (frm) {
		calculate_total(frm);
	},
	finish_product_weight: function (frm, cdt, cdn) {
		let d = locals[cdt][cdn];
		d.finish_loss_grams = d.casting_weight - d.finish_product_weight;
		d.finish_loss_percentage = ((d.finish_product_weight - d.casting_weight) / d.casting_weight) * 100;
		frm.refresh_field("metal_detail");
	},
});

frappe.ui.form.on("Order BOM Diamond Detail", {
	pcs: function (frm, cdt, cdn) {
		let d = locals[cdt][cdn];
		d.quantity = d.pcs * d.weight_per_pcs;
		frm.refresh_field("diamond_detail");
	},
	size_in_mm: function (frm, cdt, cdn) {
		let d = locals[cdt][cdn];
		if (d.stone_shape == "Round") {
			let size = d.size_in_mm.replace(" MM", "");
			frappe.db
				.get_value("Attribute Value", { diameter: size }, [
					"name",
					"sieve_size_range",
					"weight_in_cts",
				])
				.then((r) => {
					frappe.model.set_value(d.doctype, d.name, "diamond_sieve_size", r.message.name);
					frappe.model.set_value(d.doctype, d.name, "sieve_size_range", r.message.sieve_size_range);
					frappe.model.set_value(d.doctype, d.name, "weight_per_pcs", r.message.weight_in_cts);
				});
		}
	},
});

frappe.ui.form.on("Order BOM Gemstone Detail", {
	quantity: function (frm) {
		calculate_total(frm);
	},
	pcs: function (frm) {
		calculate_total(frm);
	},
});

frappe.ui.form.on("Order BOM Finding Detail", {
	quantity: function (frm) {
		calculate_total(frm);
	},
});

let edit_item_documents = (frm, dialog, design_id, order_form_data) => {
	var doc = frappe.get_doc("Item", design_id);
	console.log("DESIGN ID =", design_id);
	if (!doc) {
		frappe.call({
			method: "frappe.client.get",
			freeze: true,
			args: {
				doctype: "Item",
				name: design_id,
			},
			callback(r) {
				if (r.message) {
					// console.log(r.message);
					set_edit_order_form_detail(frm, r.message, dialog, order_form_data);
				}
			},
		});
	} else {
		set_edit_order_form_detail(frm, doc, dialog, order_form_data);
	}
};

let set_edit_order_form_detail = (frm, item_doc, dialog, order_form_data) => {
	// Clear existing rows while keeping the same array reference
	order_form_data.length = 0;

	const item_attributes = item_doc.attributes || [];

	item_attributes.forEach((attr) => {
		const fieldname = attr.attribute.toLowerCase().replace(/\s+/g, "_");

		const order_value = frm.doc[fieldname] || "";

		order_form_data.push({
			attribute: attr.attribute || "",
			attribute_value: attr.attribute_value || "",
			new_attribute: order_value,
		});
	});

	dialog.fields_dict.order_form_detail.grid.refresh();
};

function show_designer_dialog(frm) {
	frappe.prompt(
		[
			{
				label: "Designer",
				fieldname: "designer",
				fieldtype: "Link",
				options: "Employee",
				get_query() {
					return {
						filters: [
							["Employee", "designation", "=", "Computer Aided Designing - GEPL"],
							["Employee", "designation", "=", "Executive"],
						],
					};
				},
			},
		],
		(values) => {
			let designer_exists = frm.doc.designer_assignment.some((row) => row.designer === values.designer);

			if (designer_exists) {
				frappe.msgprint(__("Designer already assigned."));
			} else {
				let v = { designer: values.designer };
				let new_row = frm.add_child("designer_assignment");
				$.extend(new_row, v);
				frm.refresh_field("designer_assignment");
				frm.set_df_property("designer_assignment", "read_only", 1);

				if (frm.doc.designer_assignment.length > 1) {
					frm.set_value("workflow_state", "Assigned");
					frm.save();
				}
			}
		}
	);
}

function update_fields_in_child_table(designer) {
	$.each(frm.doc.designer_assignment || [], function (i, d) {
		d["designer"] = designer;
	});
	refresh_field("designer_assignment");
}

function show_attribute_fields_for_subcategory(frm) {
	if (frm.doc.subcategory) {
		frappe.model.with_doc("Attribute Value", frm.doc.subcategory, function (r) {
			var subcategory_attribute_value = frappe.model.get_doc("Attribute Value", frm.doc.subcategory);
			if (subcategory_attribute_value.is_subcategory == 1) {
				if (subcategory_attribute_value.item_attributes) {
					let fields = subcategory_attribute_value.item_attributes.map((r) => {
						if (r.in_cad == 1) return r.item_attribute.toLowerCase().replace(/\s+/g, "_");
					});
					frm.toggle_display(fields, 1);
					frm.refresh_fields();
				}
			}
		});
	}
}

function hide_all_subcategory_attribute_fields(frm) {
	var fields = [
		"length",
		"height",
		"stone_type",
		"gemstone_type",
		"gemstone_quality",
		"stone_changeable",
		"changeable",
		"hinges",
		"back_belt",
		"vanki_type",
		"black_beed",
		"black_beed_line",
		"screw_type",
		"hook_type",
		"lock_type",
		"2_in_1",
		"kadi_type",
		"chain",
		"chain_type",
		"customer_chain",
		"chain_length",
		"total_length",
		"chain_weight",
		"detachable",
		"back_chain",
		"back_chain_size",
		"back_side_size",
		"chain_thickness",
		"total_mugappu",
		"kadi_to_mugappu",
		"space_between_mugappu",
		"nakshi",
		"nakshi_from",
		"customer_sample",
		"certificate_place",
		"breadth",
		"width",
		"back_belt",
		"back_belt_length",
	];
	frm.toggle_display(fields, 0);
	frm.refresh_fields();
}

function validate_dates(frm, doc, dateField) {
	let order_date = frm.doc.order_date;
	if (doc[dateField] < order_date) {
		frappe.model.set_value(doc.doctype, doc.name, dateField, frappe.datetime.add_days(order_date, 1));
	}
}

function calculate_total(frm) {
	let total_metal_weight = 0;
	let diamond_weight = 0;
	let total_gemstone_weight = 0;
	let finding_weight = 0;
	let total_diamond_pcs = 0;
	let total_gemstone_pcs = 0;

	if (frm.doc.metal_detail) {
		frm.doc.metal_detail.forEach(function (d) {
			total_metal_weight += d.quantity;
		});
	}
	if (frm.doc.diamond_detail) {
		frm.doc.diamond_detail.forEach(function (d) {
			diamond_weight += d.quantity;
			total_diamond_pcs += d.pcs;
		});
	}
	if (frm.doc.gemstone_detail) {
		frm.doc.gemstone_detail.forEach(function (d) {
			total_gemstone_weight += d.quantity;
			total_gemstone_pcs += d.pcs;
		});
	}
	if (frm.doc.finding_detail) {
		frm.doc.finding_detail.forEach(function (d) {
			if (d.finding_category != "Chains") {
				finding_weight += d.quantity;
			}
		});
	}
	frm.set_value("total_metal_weight", total_metal_weight);

	frm.set_value("total_diamond_pcs", total_diamond_pcs);
	frm.set_value("diamond_weight", diamond_weight);
	frm.set_value("total_diamond_weight", diamond_weight);

	frm.set_value("total_gemstone_pcs", total_gemstone_pcs);
	frm.set_value("gemstone_weight", total_gemstone_weight);
	frm.set_value("total_gemstone_weight", total_gemstone_weight);

	frm.set_value("finding_weight", finding_weight);
	frm.set_value("metal_and_finding_weight", frm.doc.total_metal_weight + frm.doc.finding_weight);
	if (frm.doc.metal_and_finding_weight) {
		frm.set_value("gold_to_diamond_ratio", frm.doc.metal_and_finding_weight / frm.doc.diamond_weight);
	}
	if (frm.doc.total_diamond_pcs) {
		frm.set_value("diamond_ratio", frm.doc.diamond_weight / frm.doc.total_diamond_pcs);
	}
}

// ---------------------------------------------------------------------------
// Request New Value: when a value is missing from a dropdown in a BOM table,
// raise an Attribute Value Request instead of contacting IT.
// ---------------------------------------------------------------------------

const AVR_TABLES = ["metal_detail", "finding_detail", "diamond_detail", "gemstone_detail"];
const AVR_METHOD = "gke_customization.gke_order_forms.attribute_value_requests";

const AVR_OPTION_VALUE = "avr_request__link_option";

// Fields a request can be raised for, per table (loaded once from the server).
let avr_field_map = null;
// Last text typed in a request field, per row name: { fieldname, text }.
const avr_typed = {};

frappe.ui.form.on("Order", {
	refresh(frm) {
		avr_load_field_map();
		AVR_TABLES.forEach((table) => {
			const grid = frm.fields_dict[table] && frm.fields_dict[table].grid;
			if (!grid) return;

			if (frm.doc.docstatus !== 0) {
				grid.custom_buttons[__("Request New Value")]?.addClass("hidden");
				return;
			}
			grid.add_custom_button(__("Request New Value"), () => avr_open_dialog(frm, table));
		});
	},
});

function avr_load_field_map() {
	if (avr_field_map) return Promise.resolve(avr_field_map);
	return frappe.xcall(`${AVR_METHOD}.get_request_field_map`).then((map) => (avr_field_map = map));
}

function avr_get_field(table, fieldname) {
	return ((avr_field_map && avr_field_map[table]) || []).find((f) => f.fieldname === fieldname);
}

// Add "Request "<typed>" as a new value" to the dropdown of the request fields, through
// Frappe's link_options hook. The hook takes one function for the whole desk, so any
// function already set is kept and called first.
(function avr_install_link_option() {
	const Link = frappe.ui.form.ControlLink;
	if (Link.__avr_installed) return;
	Link.__avr_installed = true;

	const previous = Link.link_options;
	Link.link_options = function (control) {
		let options = (previous && previous(control)) || [];
		try {
			const option = avr_link_option(control);
			if (option) options = options.concat([option]);
		} catch (e) {
			console.error(e);
		}
		return options.length ? options : null;
	};
})();

function avr_link_option(control) {
	const frm = control.frm;
	const row = control.doc;
	if (!frm || frm.doctype !== "Order" || frm.doc.docstatus !== 0 || !row) return null;

	const table = row.parentfield;
	if (!AVR_TABLES.includes(table) || !avr_get_field(table, control.df.fieldname)) return null;

	const typed = String(
		(control.get_input_value ? control.get_input_value() : control.$input && control.$input.val()) || ""
	).trim();
	if (!typed) return null;

	const fieldname = control.df.fieldname;
	avr_typed[row.name] = { fieldname, text: typed };

	// Finding sizes are kept per metal, but the dropdown lists every size of the sub-category
	// whatever the metal. A listed size may have no row (and weight) for this row's metal, so
	// keep the request there too; the server says so if size and metal are already set up.
	const field = avr_get_field(table, fieldname);
	const metal_fields = (field && field.metal_fields) || [];
	const metal = metal_fields.map((f) => row[f]).filter(Boolean);
	if (!metal_fields.length) avr_hide_option_if_matches(control);

	const text =
		metal_fields.length && metal.length === metal_fields.length
			? __('Request "{0}" for {1}', [
					frappe.utils.escape_html(typed),
					frappe.utils.escape_html(metal.join(" ")),
			  ])
			: __('Request "{0}" as a new value', [frappe.utils.escape_html(typed)]);

	return {
		html:
			"<span class='link-option avr-link-option'>" +
			frappe.utils.icon("plus", "sm", "", "margin-right: 5px;") +
			" " +
			text +
			"</span>",
		label: __("Request new value"),
		value: AVR_OPTION_VALUE,
		action: () => avr_open_confirm(frm, table, row, fieldname, typed),
	};
}

// Offer the request only when nothing in the dropdown matches (not for finding sizes, see
// avr_link_option). The hook runs before the list is drawn and cannot see the results, so
// check just after.
function avr_hide_option_if_matches(control) {
	setTimeout(() => {
		const awesomplete = control.awesomplete;
		const list = awesomplete && awesomplete._list;
		if (!Array.isArray(list)) return;

		const has_match = list.some((item) => !String(item.value || "").includes("__link_option"));
		const index = list.findIndex((item) => item.value === AVR_OPTION_VALUE);
		if (has_match && index !== -1) {
			list.splice(index, 1);
			awesomplete.list = list;
		}
	}, 0);
}

// The filled-in popup: say what the request will do, let the user confirm.
function avr_open_confirm(frm, table, row, fieldname, typed, remarks) {
	avr_load_field_map().then(() => {
		const field = avr_get_field(table, fieldname);
		if (!field) return;

		frappe.call({
			method: `${AVR_METHOD}.preview_request`,
			args: {
				order_table: table,
				fieldname,
				typed_value: typed,
				// Size fields: the shape or sub-category; Finding Sub-Category: the row's category.
				parent_attribute_value: field.parent_field ? row[field.parent_field] || null : null,
				order: frm.is_new() ? null : frm.doc.name,
				...avr_row_metal(field.metal_fields, row),
			},
			freeze: true,
			callback(r) {
				const preview = r.message;
				if (!preview) return;
				if (preview.blocked) {
					frappe.msgprint({
						title: __("Cannot request {0}", [typed]),
						message: preview.message,
						indicator: "orange",
					});
					return;
				}
				avr_show_confirm(frm, table, row, field, preview, remarks);
			},
		});
	});
}

function avr_show_confirm(frm, table, row, field, preview, remarks) {
	const is_new_sieve = preview.case === "new_sieve";
	const is_new_size = preview.case === "new_size" || is_new_sieve;
	const is_new_value = preview.case === "new_value";
	const needs_batch = is_new_size || (is_new_value && !!preview.needs_batch);
	const has_metal = !!(field.metal_fields && field.metal_fields.length);
	// A new Stone Shape or Finding Sub-Category may be asked for with its first size.
	const first = is_new_value && field.first_size ? field.first_size : null;
	const first_metal = !!(first && first.metal_fields.length);
	const dialog = new frappe.ui.Dialog({
		title: __("Request New Value"),
		fields: [
			{
				fieldname: "summary",
				fieldtype: "HTML",
				options: `<div class="avr-summary" style="font-size: var(--text-md); margin-bottom: var(--margin-md);">
					<p style="margin-bottom: 6px;">${preview.summary}</p>
					<p class="text-muted" style="margin: 0;">${__("{0}, row {1}, {2}", [
						__(frappe.meta.get_label(frm.doctype, table)),
						row.idx,
						frappe.utils.escape_html(field.label),
					])}</p>
				</div>`,
			},
			{
				fieldname: "new_value",
				fieldtype: "Data",
				label: __("New Value"),
				default: preview.new_size || "",
				reqd: is_new_value ? 1 : 0,
				hidden: is_new_value ? 0 : 1,
				description: __("Check the spelling: the value is created with this name."),
			},
			{
				fieldname: "batch_abbreviation",
				fieldtype: "Data",
				label: __("Batch Abbreviation"),
				default: preview.batch_abbreviation || "",
				reqd: needs_batch ? 1 : 0,
				hidden: needs_batch ? 0 : 1,
				description: is_new_value
					? __("Used in batch names of items with this {0}.", [preview.item_attribute])
					: is_new_sieve
					? __(
							"Suggested from the sieve size, e.g. K05L00 for +11.5-12. Check it: batch names are built from it."
					  )
					: __("Suggested from the size. Check it: batch names are built from it."),
			},
			...avr_sieve_fields(is_new_sieve),
			...avr_first_size_fields(first, table, field, () => dialog),
			...avr_metal_fields(
				has_metal || first_metal,
				has_metal ? preview : row,
				row[AVR_ROW_WEIGHT_FIELD]
			),
			{
				fieldname: "item_attribute_abbreviation",
				fieldtype: "Data",
				label: __("Item Attribute Abbreviation"),
				reqd: preview.needs_abbreviation ? 1 : 0,
				hidden: preview.needs_abbreviation ? 0 : 1,
				description: is_new_value
					? __(
							"Short code for the new value in the {0} list, e.g. OVL for Oval. Must not be used by another value.",
							[preview.item_attribute]
					  )
					: __("{0} has no abbreviation in the {1} list yet, e.g. OVL for Oval.", [
							preview.attribute_value,
							preview.item_attribute,
					  ]),
			},
			{
				fieldname: "remarks",
				fieldtype: "Small Text",
				label: __("Remarks"),
				default: remarks || "",
			},
		],
		primary_action_label: __("Confirm"),
		primary_action(values) {
			frappe.call({
				method: `${AVR_METHOD}.create_request`,
				args: {
					order_table: table,
					fieldname: field.fieldname,
					order: frm.is_new() ? null : frm.doc.name,
					row_no: row.idx,
					attribute_value: preview.attribute_value || null,
					new_size: is_new_value ? values.new_value : preview.new_size || null,
					parent_attribute_value: preview.parent_attribute_value || null,
					batch_abbreviation: needs_batch ? values.batch_abbreviation : null,
					size: first ? values.first_size || null : null,
					size_batch_abbreviation: first ? values.size_batch_abbreviation || null : null,
					item_attribute_abbreviation: preview.needs_abbreviation
						? values.item_attribute_abbreviation
						: preview.item_attribute_abbreviation || null,
					remarks: values.remarks,
					diameter: is_new_sieve ? values.diameter : null,
					sieve_size_range: is_new_sieve ? values.sieve_size_range : null,
					...avr_row_metal(field.metal_fields, preview),
					...(first_metal && values.first_size ? avr_row_metal(first.metal_fields, row) : {}),
					weight: has_metal || (first_metal && values.first_size) ? values.weight : null,
				},
				freeze: true,
				freeze_message: __("Raising request..."),
				callback(r) {
					if (!r.message) return;
					dialog.hide();
					delete avr_typed[row.name];
					avr_request_raised(r.message);
				},
			});
		},
	});
	dialog.show();
}

// Sieve Size Range: a dropdown of the Diamond Sieve Size Range list, like the Order's own field.
function avr_sieve_range_field() {
	return {
		fieldtype: "Link",
		options: "Attribute Value",
		label: __("Sieve Size Range"),
		get_query: () => ({
			query: "jewellery_erpnext.query.item_attribute_query",
			filters: { item_attribute: "Diamond Sieve Size Range" },
		}),
	};
}

// Diameter and Sieve Size Range, asked for a new sieve size: the Order fills them for Round
// diamonds from the sieve size record. The weight per piece is filled by the approver.
function avr_sieve_fields(show) {
	return [
		{
			fieldname: "diameter",
			fieldtype: "Float",
			label: __("Diameter (mm)"),
			precision: 3,
			reqd: show ? 1 : 0,
			hidden: show ? 0 : 1,
			description: __(
				"e.g. 2.80 for +11.5-12. A Round size of this many mm will fill this sieve size."
			),
		},
		{
			fieldname: "sieve_size_range",
			...avr_sieve_range_field(),
			reqd: show ? 1 : 0,
			hidden: show ? 0 : 1,
		},
	];
}

// Finding sizes: the weight is kept per metal in the Finding Sub-Category's size table, and the
// Order looks it up by Metal Type, Touch and Colour. The metal comes from the row; the requester
// enters the weight.
// The row's "Weight (in gms)": the Order fills it with the Finding Sub-Category's weight for the
// size and metal, so a weight the user already typed there is the one to request.
const AVR_ROW_WEIGHT_FIELD = "quantity";

const AVR_WEIGHT_FROM_ROW = __(
	"From the row's Weight (in gms). It is saved with the size, so the Order fills it."
);
const AVR_WEIGHT_OPTIONAL = __(
	"Optional. If left empty, the approver enters it. It is saved with the size, so the Order fills it."
);

const AVR_METAL_LABELS = {
	metal_type: __("Metal Type"),
	metal_touch: __("Metal Touch"),
	metal_colour: __("Metal Colour"),
};

function avr_row_metal(metal_fields, source) {
	const metal = {};
	(metal_fields || []).forEach((fieldname) => (metal[fieldname] = (source && source[fieldname]) || null));
	return metal;
}

// First size of a new Stone Shape or Finding Sub-Category, optional. Typing it fills in the
// standard spelling and, for a size that does not exist yet, a Batch Abbreviation suggestion.
function avr_first_size_fields(first, table, field, get_dialog) {
	return [
		{
			fieldname: "first_size_section",
			fieldtype: "Section Break",
			label: first ? __("First {0} (optional)", [first.label]) : "",
			hidden: first ? 0 : 1,
			description: first
				? __("Approving creates the new value and adds this size to it.") +
				  (first.metal_fields.length
						? " " + __("Kept for the metal on the row, with the weight below.")
						: "")
				: "",
		},
		{
			fieldname: "first_size",
			fieldtype: "Data",
			label: first ? first.label : "",
			hidden: first ? 0 : 1,
			description: __("e.g. 6.30*4.30 MM, 1.65 MM or 18.00 INCH"),
			onchange() {
				const dialog = get_dialog();
				const typed = dialog.get_value("first_size");
				if (!first || !typed) return;
				frappe
					.xcall(`${AVR_METHOD}.preview_first_size`, {
						order_table: table,
						fieldname: field.fieldname,
						size: typed,
					})
					.then((r) => {
						if (!r.valid) {
							frappe.show_alert({ message: r.message, indicator: "orange" }, 7);
							return;
						}
						if (r.size !== typed) dialog.set_value("first_size", r.size);
						dialog.set_df_property("size_batch_abbreviation", "hidden", !r.is_new);
						if (r.is_new && !dialog.get_value("size_batch_abbreviation")) {
							dialog.set_value("size_batch_abbreviation", r.batch_abbreviation);
						}
					});
			},
		},
		{
			fieldname: "size_batch_abbreviation",
			fieldtype: "Data",
			label: __("Size Batch Abbreviation"),
			hidden: 1,
			description: __("Needed for a size that does not exist yet. Suggested from the size; check it."),
		},
		// Close the first-size section: fields after a hidden section break are hidden with it,
		// which would hide the metal, weight and remarks of every other request.
		{
			fieldname: "first_size_section_end",
			fieldtype: "Section Break",
		},
	];
}

// The weight is optional when raising: taken from the row when it has one, otherwise the
// requester may enter it or leave it for the approver.
function avr_metal_fields(show, source, weight) {
	return Object.keys(AVR_METAL_LABELS)
		.map((fieldname) => ({
			fieldname,
			fieldtype: "Data",
			label: AVR_METAL_LABELS[fieldname],
			read_only: 1,
			default: (source && source[fieldname]) || "",
			hidden: show ? 0 : 1,
		}))
		.concat([
			{
				fieldname: "weight",
				fieldtype: "Float",
				label: __("Weight"),
				precision: 3,
				default: show && weight ? weight : null,
				read_only: show && weight ? 1 : 0,
				hidden: show ? 0 : 1,
				description: show && weight ? AVR_WEIGHT_FROM_ROW : AVR_WEIGHT_OPTIONAL,
			},
		]);
}

function avr_request_raised(name) {
	frappe.show_alert(
		{
			message: __("Request {0} raised. You will be notified once it is approved.", [
				frappe.utils.get_form_link("Attribute Value Request", name, true),
			]),
			indicator: "green",
		},
		10
	);
}

// Table button: the fallback when the dropdown item is not used. Opens the filled-in popup
// from what was last typed in the ticked row; with nothing typed, asks for the details.
function avr_open_dialog(frm, table) {
	const grid = frm.fields_dict[table].grid;
	const selected = grid.get_selected_children();
	if (selected.length !== 1) {
		frappe.msgprint(__("Tick the one row the value is missing from, then click Request New Value."));
		return;
	}
	const row = selected[0];

	const typed = avr_typed[row.name];
	if (typed && typed.text) {
		avr_open_confirm(frm, table, row, typed.fieldname, typed.text);
		return;
	}

	frappe.call({
		method: `${AVR_METHOD}.get_request_fields`,
		args: { order_table: table },
		callback(r) {
			if (r.message) avr_show_dialog(frm, table, row, r.message);
		},
	});
}

function avr_show_dialog(frm, table, row, fields) {
	const by_name = {};
	fields.forEach((f) => (by_name[f.fieldname] = f));

	const current = () => by_name[dialog.get_value("fieldname")] || {};
	const is_size = () => !!current().is_size;
	const is_sieve = () => !!current().is_sieve;
	const allows_new = () => !!(current().is_size || current().is_sieve || current().allows_new);
	const is_new = () => allows_new() && dialog.get_value("size_choice") === "New";
	const is_new_size = () => (is_size() || is_sieve()) && is_new();
	const has_metal = () => !!(current().metal_fields || []).length;
	const toggle = () =>
		avr_toggle(dialog, { is_size, is_sieve, allows_new, is_new, is_new_size, has_metal });

	const dialog = new frappe.ui.Dialog({
		title: __("Request New Value (Row {0})", [row.idx]),
		fields: [
			{
				fieldname: "fieldname",
				fieldtype: "Select",
				label: __("Which field is the value missing from?"),
				options: [{ value: "", label: "" }].concat(
					fields.map((f) => ({ value: f.fieldname, label: f.label }))
				),
				reqd: 1,
				onchange() {
					const f = current();
					dialog.set_value("parent_attribute_value", f.is_size ? row[f.parent_field] || "" : "");
					dialog.set_df_property(
						"parent_attribute_value",
						"label",
						f.parent_label || __("Stone Shape / Finding Sub-Category")
					);
					dialog.set_df_property("size_choice", "label", f.allows_new ? __("Value") : __("Size"));
					dialog.set_df_property(
						"new_size",
						"label",
						f.allows_new ? __("New Value") : __("New Size")
					);
					dialog.set_df_property(
						"new_size",
						"description",
						f.allows_new
							? __("The name of the new {0}. Check the spelling.", [f.item_attribute])
							: __("e.g. 6.30*4.30 MM, 1.65 MM or 18.00 INCH; a sieve size like +11-11.5")
					);
					// Gemstone Type and Finding Sub-Category: only a new value can be requested.
					dialog.set_value("size_choice", f.only_new ? "New" : "Existing");
					dialog.set_value("attribute_value", "");
					Object.keys(AVR_METAL_LABELS).forEach((fieldname) =>
						dialog.set_value(fieldname, has_metal() ? row[fieldname] || "" : "")
					);
					const row_weight = has_metal() ? row[AVR_ROW_WEIGHT_FIELD] || null : null;
					dialog.set_value("weight", row_weight);
					dialog.set_df_property("weight", "read_only", row_weight ? 1 : 0);
					dialog.set_df_property(
						"weight",
						"description",
						row_weight ? AVR_WEIGHT_FROM_ROW : AVR_WEIGHT_OPTIONAL
					);
					toggle();
				},
			},
			{
				fieldname: "parent_attribute_value",
				fieldtype: "Data",
				label: __("Stone Shape / Finding Sub-Category"),
				read_only: 1,
				description: __("Taken from the row. The size is added to this one's size list."),
			},
			{
				fieldname: "size_choice",
				fieldtype: "Select",
				label: __("Size"),
				options: ["Existing", "New"],
				default: "Existing",
				onchange() {
					toggle();
				},
			},
			{
				fieldname: "attribute_value",
				fieldtype: "Link",
				options: "Attribute Value",
				label: __("Value"),
				description: __("Pick the value you need. It already exists in the system."),
			},
			{
				fieldname: "item_attribute_abbreviation",
				fieldtype: "Data",
				label: __("Item Attribute Abbreviation"),
				description: __("Needed only if the value has no abbreviation yet, e.g. OVL for Oval."),
			},
			{
				fieldname: "new_size",
				fieldtype: "Data",
				label: __("New Size"),
				description: __("e.g. 6.30*4.30 MM, 1.65 MM or 18.00 INCH; a sieve size like +11-11.5"),
			},
			...avr_sieve_fields(false),
			...avr_metal_fields(false),
			{
				fieldname: "batch_abbreviation",
				fieldtype: "Data",
				label: __("Batch Abbreviation"),
				description: __("Used in batch names, e.g. FC0DC0 for 6.30*4.30 MM."),
			},
			{
				fieldname: "remarks",
				fieldtype: "Small Text",
				label: __("Remarks"),
			},
		],
		primary_action_label: __("Raise Request"),
		primary_action(values) {
			const f = current();
			if (f.allows_new && is_new()) {
				// A new list value: the popup asks for its abbreviations and first size.
				dialog.hide();
				avr_open_confirm(frm, table, row, f.fieldname, values.new_size, values.remarks);
				return;
			}
			if (f.is_size && !values.parent_attribute_value) {
				frappe.msgprint(__("Select the {0} on the row first.", [f.parent_label]));
				return;
			}
			frappe.call({
				method: `${AVR_METHOD}.create_request`,
				args: {
					order_table: table,
					fieldname: values.fieldname,
					order: frm.is_new() ? null : frm.doc.name,
					row_no: row.idx,
					attribute_value: is_new() ? null : values.attribute_value,
					new_size: is_new() ? values.new_size : null,
					parent_attribute_value: f.is_size
						? values.parent_attribute_value
						: f.parent_field
						? row[f.parent_field] || null
						: null,
					batch_abbreviation: is_new_size() ? values.batch_abbreviation : null,
					item_attribute_abbreviation:
						f.is_size || f.is_sieve ? null : values.item_attribute_abbreviation,
					remarks: values.remarks,
					diameter: is_new_size() && f.is_sieve ? values.diameter : null,
					sieve_size_range: is_new_size() && f.is_sieve ? values.sieve_size_range : null,
					...avr_row_metal(f.metal_fields, values),
					weight: has_metal() ? values.weight : null,
				},
				freeze: true,
				freeze_message: __("Raising request..."),
				callback(r) {
					if (!r.message) return;
					dialog.hide();
					frappe.show_alert(
						{
							message: __("Request {0} raised. You will be notified once it is approved.", [
								frappe.utils.get_form_link("Attribute Value Request", r.message, true),
							]),
							indicator: "green",
						},
						10
					);
				},
			});
		},
	});

	toggle();
	dialog.show();
}

function avr_toggle(dialog, state) {
	const chosen = !!dialog.get_value("fieldname");
	const size = state.is_size();
	const sieve = state.is_sieve();
	const is_new = state.is_new();
	const new_size = state.is_new_size();
	const list = chosen && !size && !sieve;

	dialog.set_df_property("parent_attribute_value", "hidden", !(chosen && size));
	dialog.set_df_property("size_choice", "hidden", !(chosen && state.allows_new()));
	dialog.set_df_property("attribute_value", "hidden", !chosen || is_new);
	dialog.set_df_property("attribute_value", "reqd", chosen && !is_new);
	// A new list value continues in the confirm popup, which asks for the abbreviation.
	dialog.set_df_property("item_attribute_abbreviation", "hidden", !list || is_new);
	dialog.set_df_property("new_size", "hidden", !is_new);
	dialog.set_df_property("new_size", "reqd", is_new);
	dialog.set_df_property("batch_abbreviation", "hidden", !new_size);
	dialog.set_df_property("batch_abbreviation", "reqd", new_size);
	["diameter", "sieve_size_range"].forEach((fieldname) => {
		dialog.set_df_property(fieldname, "hidden", !(new_size && sieve));
		dialog.set_df_property(fieldname, "reqd", new_size && sieve);
	});
	const metal = chosen && state.has_metal();
	Object.keys(AVR_METAL_LABELS).forEach((fieldname) => dialog.set_df_property(fieldname, "hidden", !metal));
	dialog.set_df_property("weight", "hidden", !metal);
}
