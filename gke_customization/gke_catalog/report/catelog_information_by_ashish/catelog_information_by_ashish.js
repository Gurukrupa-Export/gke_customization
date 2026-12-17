// Copyright (c) 2026, Gurukrupa Export and contributors
// For license information, please see license.txt

frappe.query_reports["Catelog Information By Ashish"] = {

	// =====================================================================
	// FILTERS (same as before, no change)
	// =====================================================================
	filters: [
		{
			fieldname: "category",
			label: __("Category"),
			fieldtype: "Link",
			options: "Attribute Value",
			reqd: 0,
			get_query: function () {
				return { filters: { is_category: 1 } };
			},
		},
		{
			fieldname: "sub_category",
			label: __("Sub Category"),
			fieldtype: "Link",
			options: "Attribute Value",
			reqd: 0,
			get_query: function () {
				// If a category is selected, show only its sub categories.
				// Otherwise show all sub categories.
				let category = frappe.query_report.get_filter_value("category");
				if (category) {
					return { filters: { parent_attribute_value: category } };
				}
				return { filters: { is_subcategory: 1 } };
			},
		},
		{
			fieldname: "setting_type",
			label: __("Setting Type"),
			fieldtype: "Link",
			options: "Attribute Value",
			reqd: 0,
			get_query: function () {
				return { filters: { is_setting_type: 1 } };
			},
		},
		{
			fieldname: "style_bio",
			label: __("Jwelex Style Bio"),
			fieldtype: "Data",
		},
		{
			fieldname: "jwelex_tag_no",
			label: __("Jwelex Tag No."),
			fieldtype: "Data",
		},
		{
			fieldname: "style",
			label: __("Style"),
			fieldtype: "Data",
		},
		{
			fieldname: "design_style",
			label: __("Design Style"),
			fieldtype: "Data",
		},
		{
			fieldname: "status",
			label: __("Status"),
			fieldtype: "Select",
			options: ["Active", "InActive"],
			default: "Active",
		},
	],

	// =====================================================================
	// ONLOAD: build the layout, hover, click, Clear button and CSS
	// =====================================================================
	onload(report) {
		// Stop here if the panel already exists (avoids duplicate panels)
		if ($("#cat-left").length) return;

		const $main = $(report.page.main);

		// ---------------------------------------------------------------
		// 1) LEFT PANEL: filters on top, Image Preview box below
		// ---------------------------------------------------------------
		const $left = $(`
			<div id="cat-left">
				<div id="cat-filters"></div>
				<div id="cat-img-box">
					<div class="cat-img-title">Image Preview</div>
					<div id="cat-img-holder">
						<span class="text-muted">Row pe hover karo</span>
					</div>
				</div>
			</div>
		`);

		// Put the panel at the start (left side) of the report area
		$left.prependTo($main);
		// Move the Frappe filter form inside our left panel
		$(report.page.page_form).appendTo($left.find("#cat-filters"));
		// Add the grid layout class (CSS is at the bottom)
		$main.addClass("cat-layout");

		// ---------------------------------------------------------------
		// 2) URL helper
		//    - If only a file name is given, add the "/files/" prefix
		//    - Encode special characters like "^" (example: RI14570-001^.jpg)
		//    - If the URL already has "%", do not encode it again
		// ---------------------------------------------------------------
		const fix_url = (u) => {
			u = (u || "").trim();
			if (!u) return "";
			if (!/^(https?:)?\/\//i.test(u) && !u.startsWith("/")) {
				u = "/files/" + u;
			}
			return u.includes("%") ? u : encodeURI(u);
		};

		// ---------------------------------------------------------------
		// 3) HOVER: when the mouse is on a row, show its image in the preview box
		// ---------------------------------------------------------------
		$main.off("mouseover.cat").on("mouseover.cat", ".dt-row", function () {
			// The image URL is hidden inside the image column cell (see formatter below)
			const raw = $(this).find(".cat-img-url").attr("data-url");
			if (!raw) return; // header row or row without image

			const url = fix_url(raw);
			const $holder = $("#cat-img-holder");

			// If this image is already showing, do nothing (stops flicker)
			if ($holder.data("url") === url) return;

			const $img = $("<img>")
				.on("error", () =>
					// If the image fails to load, show a message with the URL (helps in debugging)
					$holder.html(
						`<span class="text-muted" style="word-break:break-all;padding:8px">Image Not Available:<br>${frappe.utils.escape_html(url)}</span>`
					)
				)
				.attr("src", url);

			// Save the URL in data. The click handler below reads it from here.
			$holder.data("url", url).empty().append($img);
		});

		// ---------------------------------------------------------------
		// 4) CLICK: click on the preview box to open the big image in a dialog
		// ---------------------------------------------------------------
		$("#cat-img-holder").off("click.cat").on("click.cat", function () {
			const url = $(this).data("url");

			// Do nothing if there is no URL or the image did not load (no img tag)
			if (!url || !$(this).find("img").length) return;

			const d = new frappe.ui.Dialog({
				title: __("Image Preview"),
				size: "extra-large",
			});
			d.$body.html(`
				<div style="text-align:center">
					<img src="${frappe.utils.escape_html(url)}"
						style="max-width:100%; max-height:75vh; object-fit:contain">
				</div>
			`);
			d.show();
		});

		// ---------------------------------------------------------------
		// 5) CLEAR BUTTON: reset all filters to default and refresh the report
		// ---------------------------------------------------------------
		report.page.add_inner_button(__("Clear"), () => {
			report.filters.forEach((f) => {
				if (f.df.fieldname) f.set_input(f.df.default || "");
			});
			report.refresh();
		});

		// ---------------------------------------------------------------
		// 6) CSS
		// ---------------------------------------------------------------
		$("<style>")
			.text(`
				/* Main layout: 300px left panel, everything else (table, messages) on the right */
				.cat-layout { display:grid; grid-template-columns:300px minmax(0,1fr); column-gap:12px; align-items:start; }
				.cat-layout > :not(#cat-left) { grid-column:2; min-width:0; }

				/* Left panel: stays in place when page scrolls (sticky).
				   padding 0 16px gives the same space on left and right,
				   so the fields and the image box end at the same right edge. */
				.cat-layout > #cat-left {
					grid-column:1; grid-row:1 / span 20;
					position:sticky; top:80px;
					padding:0 16px; box-sizing:border-box;
				}

				/* Make the Frappe filter fields vertical (full width) */
				#cat-filters .page-form { display:block; border:0; padding:0; }
				#cat-filters .page-form .form-group,
				#cat-filters .page-form [class*="col-"] {
					width:100% !important; max-width:100% !important;
					flex:0 0 100% !important;
					margin:0 0 8px 0 !important;
					padding-left:0 !important; padding-right:0 !important;
				}

				/* Image Preview box (border lines up with the fields) */
				#cat-img-box {
					margin:12px 0 0 0; width:100%; box-sizing:border-box;
					border:1px solid var(--border-color); border-radius:8px; padding:8px;
				}
				.cat-img-title { font-weight:600; margin-bottom:6px; }

				/* Image holder. cursor zoom-in shows that click will enlarge the image */
				#cat-img-holder {
					height:280px; display:flex; align-items:center; justify-content:center;
					background:var(--control-bg); border-radius:6px; overflow:hidden;
					cursor:zoom-in;
				}
				#cat-img-holder img { max-width:100%; max-height:100%; object-fit:contain; }
			`)
			.appendTo("head");
	},

	// =====================================================================
	// FORMATTER: hide the image URL inside the "image" column cell.
	// The cell only shows a small icon. Hover code reads the URL from it.
	// (In Python, this column needs fieldname "image" and fieldtype "Data")
	// =====================================================================
	formatter(value, row, column, data, default_formatter) {
		if (column.fieldname === "image") {
			if (!value) return "";
			return `<span class="cat-img-url" data-url="${frappe.utils.escape_html(value)}">🖼</span>`;
		}
		return default_formatter(value, row, column, data);
	},
};