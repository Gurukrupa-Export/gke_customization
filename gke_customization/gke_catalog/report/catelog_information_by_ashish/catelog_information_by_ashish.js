// Copyright (c) 2026, Gurukrupa Export and contributors
// For license information, please see license.txt

frappe.query_reports["Catelog Information By Ashish"] = {

	// =====================================================================
	// FILTERS (no change)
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
		{ fieldname: "style_bio", label: __("Jwelex Style Bio"), fieldtype: "Data" },
		{ fieldname: "jwelex_tag_no", label: __("Jwelex Tag No."), fieldtype: "Data" },
		{ fieldname: "style", label: __("Style"), fieldtype: "Data" },
		{ fieldname: "design_style", label: __("Design Style"), fieldtype: "Data" },
		{
			fieldname: "status",
			label: __("Status"),
			fieldtype: "Select",
			options: ["Active", "InActive"],
			default: "Active",
		},
	],

	// =====================================================================
	// ONLOAD: build layout + register cleanup
	// =====================================================================
	onload(report) {
		// If a previous instance is still active, clean it up first
		if (window.__catCleanup) window.__catCleanup();

		const $main = $(report.page.main);
		const $form = $(report.page.page_form);
		const STYLE_ID = "cat-layout-style";

		// Remember where the Frappe filter form originally lives,
		// so we can put it back when leaving this report
		const $placeholder = $('<div id="cat-form-ph" style="display:none"></div>').insertBefore($form);

		// Report's "identity": path + hash (query string ignore, Becasue from filter it is changed too)
		const startPath = location.pathname + location.hash;

		// ---------------------------------------------------------------
		// 1) LEFT PANEL
		// ---------------------------------------------------------------
		const $left = $(`
			<div id="cat-left">
				<div id="cat-filters"></div>
				<div id="cat-img-box">
					<div class="cat-img-title">Image Preview</div>
					<div id="cat-img-holder">
						<span class="text-muted">Click on a row to see the image</span>
					</div>
				</div>
			</div>
		`);

		$left.prependTo($main);
		$form.appendTo($left.find("#cat-filters"));
		$main.addClass("cat-layout");

		// ---------------------------------------------------------------
		// 3) CLICK ON ROW: get signed URL from server and show image.
		//    Image stays in the holder until another row is clicked.
		// ---------------------------------------------------------------
		const SIGN_METHOD = "gke_customization.gke_catalog.report.catelog_information_by_ashish.catelog_information_by_ashish.get_signed_image_url";
		const CACHE_MS = 4 * 60 * 1000;
		const cache = {};

		$main.off("click.cat").on("click.cat", ".dt-cell", function () {
			// header aur filter row pe click ignore karo
			if ($(this).closest(".dt-row-header, .dt-row-filter").length) return;

			const raw = $(this).find(".cat-img-url").attr("data-url");
			const $holder = $("#cat-img-holder");

			// selected row highlight
			$main.find(".dt-row").css("background", "");
			$(this).closest(".dt-row").css("background", "var(--control-bg)");

			// is row mein image hi nahi hai
			if (!raw) {
				$holder
					.removeClass("has-img")
					.data("raw", "")
					.removeData("url")
					.html('<span class="text-muted">Image Not Available</span>');
				return;
			}

			// same row clicked again and image already shown: do nothing
			if ($holder.data("raw") === raw && $holder.find("img").length) return;

			const fail = () => {
				if ($holder.data("raw") === raw)
					$holder
						.removeClass("has-img")
						.html('<span class="text-muted">Image Not Available</span>');
			};

			const show = (signed) => {
				if ($holder.data("raw") !== raw) return;
				const $img = $("<img>").on("error", fail).attr("src", signed);
				$holder.addClass("has-img").data("url", signed).empty().append($img);
			};

			$holder
				.removeClass("has-img")
				.data("raw", raw)
				.removeData("url")
				.html('<span class="text-muted">Loading...</span>');

			const hit = cache[raw];
			if (hit && Date.now() - hit.t < CACHE_MS) return show(hit.url);

			frappe.call({
				method: SIGN_METHOD,
				args: { url: raw },
				callback: (r) => {
					if (r.message) {
						cache[raw] = { url: r.message, t: Date.now() };
						show(r.message);
					} else {
						fail();
					}
				},
				error: fail,
			});
		});


		// ---------------------------------------------------------------
		// 4) CLICK: open big image in dialog
		// ---------------------------------------------------------------
		$("#cat-img-holder").off("click.cat").on("click.cat", function () {
			const url = $(this).data("url");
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
		// 5) CLEAR BUTTON
		// ---------------------------------------------------------------
		const CLEAR_LABEL = __("Clear");
		report.page.add_inner_button(CLEAR_LABEL, () => {
			report.filters.forEach((f) => {
				if (f.df.fieldname) f.set_input(f.df.default || "");
			});
			report.refresh();
		});

		// ---------------------------------------------------------------
		// 6) CSS (only one time, with ID, it will be removed with clean up )
		// ---------------------------------------------------------------
		if (!document.getElementById(STYLE_ID)) {
			$("<style>")
				.attr("id", STYLE_ID)
				.text(`
					.cat-layout { display:grid; grid-template-columns:300px minmax(0,1fr); column-gap:12px; align-items:start; }
					.cat-layout > :not(#cat-left) { grid-column:2; min-width:0; }

					.cat-layout > #cat-left {
						grid-column:1; grid-row:1 / span 20;
						position:sticky; top:80px;
						padding:0 16px; box-sizing:border-box;
					}

					#cat-filters .page-form { display:block; border:0; padding:0; }
					#cat-filters .page-form .form-group,
					#cat-filters .page-form [class*="col-"] {
						width:100% !important; max-width:100% !important;
						flex:0 0 100% !important;
						margin:0 0 8px 0 !important;
						padding-left:0 !important; padding-right:0 !important;
					}

					#cat-img-box {
						margin:12px 0 0 0; width:100%; box-sizing:border-box;
						border:1px solid var(--border-color); border-radius:8px; padding:8px;
					}
					.cat-img-title { font-weight:600; margin-bottom:6px; }

					#cat-img-holder {
					min-height:200px; display:flex; align-items:center; justify-content:center;
					background:var(--control-bg); border-radius:6px; overflow:hidden;
					cursor:zoom-in; }
					
					#cat-img-holder.has-img { background:#fff; }
					#cat-img-holder img { width:100%; height:auto; max-height:420px; object-fit:contain; }
				`)
				.appendTo("head");
		}

		// ---------------------------------------------------------------
		// 7) CLEANUP: Rollback
		// ---------------------------------------------------------------
		let timer = null;

		const cleanup = () => {
			// watcher band
			if (timer) clearInterval(timer);
			window.removeEventListener("popstate", check);
			window.removeEventListener("hashchange", check);

			// Frappe filter form send to the original form place
			if ($placeholder.parent().length) {
				$placeholder.replaceWith($form);
			} else {
				$form.detach();
			}

			// panel, class, events, style, button hatao
			$left.remove();
			$main.removeClass("cat-layout").off(".cat");
			$("#" + STYLE_ID).remove();
			try {
				report.page.remove_inner_button(CLEAR_LABEL);
			} catch (e) {}

			window.__catCleanup = null;
		};

		const check = () => {
			if (location.pathname + location.hash !== startPath) cleanup();
		};

		timer = setInterval(check, 150);
		window.addEventListener("popstate", check);
		window.addEventListener("hashchange", check);

		window.__catCleanup = cleanup;
	},

	// =====================================================================
	// FORMATTER (no change)
	// =====================================================================
	formatter(value, row, column, data, default_formatter) {
		const imgUrl = data && data.image ? frappe.utils.escape_html(data.image) : "";

		if (column.fieldname === "image") {
			if (!value) return "";
			return `<span class="cat-img-url" data-url="${frappe.utils.escape_html(value)}">🖼</span>`;
		}

		// baaki har cell mein chhupa hua URL, taaki kisi bhi cell pe click chale
		const html = default_formatter(value, row, column, data);
		return imgUrl
			? html + `<span class="cat-img-url" data-url="${imgUrl}" style="display:none"></span>`
			: html;
	},
};