// Copyright (c) 2025, Gurukrupa Export and contributors
// For license information, please see license.txt
const INLINE_FILTER_COLS = [
    "mwo_id", "mwo_posting_date", "mwo_is_finding", "mwo_customer", "old_cust_code",
    "customer_po", "pmo_name", "mwo_mp_id", "mwo_design_id", "mwo_mfg_bom",
    "mwo_item_category", "mwo_item_subcategory", "mwo_setting_type", "mwo_manufacturer",
    "mwo_diam_grade", "mwo_metal_type", "mwo_metal_touch", "mwo_metal_color",
    "mwo_metal_purity", "mwo_order_type", "mwo_delivery_date", "mwo_updated_delivery_date",
    "mop_id", "mop_status", "mop_operation", "mop_department", "mop_employee",
    "mop_emp_name", "mo_subcontractor", "pmo_diam_quality", "pmo_is_cust_gold",
    "pmo_is_cust_diam", "pmo_is_cust_gem", "pmo_is_cust_material", "pmo_due_days",
    "pmo_est_delivery_date", "pmo_est_delivery_days", "manufacturing_end_date",
    "pmo_order_form_id", "pmo_order_form_date", "pmo_quotation_id", "pmo_sales_order_id",
    "pmo_customer_po", "pmo_jewelex_order_no", "pmo_jewelex_batch_no",
    "pmo_parent_quotation_id", "pmo_parent_sales_order_id", "pmo_parent_plan_id",
    "pmo_ref_customer_id", "pmo_ref_customer_name", "q_creation_date", "q_branch",
    "so_creation_date", "so_delivery_date", "sn_creator_id", "sn_serial_no",
    "serial_creation", "sn_fg_bom",
];

frappe.query_reports["Order Detail Report"] = {
    filters: [
        // {
        //     fieldname: "company",
        //     label: __("Company"),
        //     fieldtype: "MultiSelectList",
        //     reqd: 0,
        //     get_data: function(txt) {
        //         return frappe.db.get_link_options("Company", txt);
        //     }
        // },
        // {
        //     fieldname: "branch",
        //     label: __("Branch"),
        //     fieldtype: "MultiSelectList",
        //     options: "Branch",
        //     reqd: 0,
        //     get_data: function (txt) {
        //         return frappe.db.get_link_options("Branch", txt);
        //     },
        // },
        {
            label: __("Manufacturing Work Order"),
            fieldname: "mp",
            fieldtype: "MultiSelectList",
            options: "Manufacturing Work Order",
            reqd: 0,
            get_data: function(txt) {
                return frappe.db.get_link_options("Manufacturing Work Order", txt);
            },
        },
        {
            label: __("Quotation"),
            fieldname: "qt",
            fieldtype: "MultiSelectList",
            options: "Quotation",
            reqd: 0,
            get_data: function(txt) {
                return frappe.db.get_link_options("Quotation", txt);
            },
        },
        {
            label: __("Sales Order"),
            fieldname: "so",
            fieldtype: "MultiSelectList",
            options: "Sales Order",
            reqd: 0,
            get_data: function(txt) {
                return frappe.db.get_link_options("Sales Order", txt);
            },
        },
        {
            fieldname: "customer_po",
            label: __("Customer PO No."),
            fieldtype: "MultiSelectList",
            options: [],
        },
        {
            fieldname: "customer",
            label: __("Customer Code"),
            fieldtype: "MultiSelectList",
            options: [],
        },
        {
            fieldname: "category",
            label: __("Item Category"),
            fieldtype: "MultiSelectList",
            options: [],
            reqd: 0,
        },
        {
            fieldname: "department",
            label: __("Department"),
            fieldtype: "MultiSelectList",
            options: [],
            reqd: 0,
        },
        {
            fieldname: "delivery_date",
            label: __("Delivery Date"),
            fieldtype: "Date",
            reqd: 0,
        },
        {
            fieldname: "posting_date",
            label: __("Posting Date"),
            fieldtype: "DateRange",
            default: [
                frappe.datetime.add_days(frappe.datetime.now_date(), -90),
                frappe.datetime.now_date(),
            ],
            reqd: 0,
        },
        {
            fieldname: "hide_finished",
            label: __("Hide Finished Operations"),
            fieldtype: "Check",
            default: 1,
            reqd: 0,
        },
    ],

    onload: function (report) {
        //Report Loader Function
        setup_prepared_report_loader(report);
        setup_design_image_panel(report);
        setup_layout_route_hook();
        enable_bulk_paste(report, "mp", "Manufacturing Work Order");
        enable_bulk_paste(report, "qt", "Quotation");
        enable_bulk_paste(report, "so", "Sales Order");

    // ✅ Clear Filter button
    report.page.add_inner_button(__("Clear Filter"), function () {
        report.filters.forEach(function (filter) {
            let field = report.get_filter(filter.fieldname);
            if (field.df.fieldtype === "MultiSelectList") {
                field.set_value([]);
            } else if (field.df.default) {
                field.set_value(field.df.default);
            } else {
                field.set_value("");
            }
        });
        report.run();
    });
    

    // ✅ Fetch logged-in user's employee Company + Department
    frappe.call({
        method: "frappe.client.get_value",
        args: {
            doctype: "Employee",
            filters: { user_id: frappe.session.user },
            fieldname: ["company", "department"]
        },
        callback: function (r) {
            if (r.message) {
                // Set default Company
                if (r.message.company) {
                    let company_filter = report.get_filter("company");
                    if (company_filter) {
                        company_filter.set_value(r.message.company);
                        // Make read-only if needed
                        company_filter.df.read_only = 1;
                        company_filter.refresh();
                    }
                }

                // Set default Department
                if (r.message.department) {
                    let department_filter = report.get_filter("department");
                    if (department_filter && !department_filter.get_value()) {
                        department_filter.set_value(r.message.department);
                    }
                }

                // ✅ Auto load report after setting defaults
                report.refresh();
            }
        }
    });

    // ✅ Fetch dynamic options (fixed: use group_by instead of inline "distinct" in fields,
    // for compatibility across v15/v16 and future versions)
    function fetchOptions(doctype, field, filterField) {
        frappe.call({
            method: "frappe.client.get_list",
            args: {
                doctype: doctype,

                // IMPORTANT FIX
                // Do not use:
                // fields: [`distinct ${field}`]
                fields: [field],
                group_by: field,   // ✅ achieves same unique-values result, compatible with v15 & v16

                order_by: `${field} asc`,
                limit_page_length: 20000,
            },
            callback: function (r) {
                if (r.message) {
                    const options = r.message
                        .map(row => row[field])
                        .filter(value => value !== null && value !== "");

                    if (["category", "status", "diamond_quality", "customer_po", "customer", "department"].includes(filterField)) {
                        options.unshift("");
                    }

                    const filter = report.get_filter(filterField);
                    if (filter) {
                        filter.df.options = options;
                        filter.refresh();
                    }
                }
            },
        });
    }

    // Fetch dropdown options
    fetchOptions("Parent Manufacturing Order", "po_no", "customer_po");
    fetchOptions("Parent Manufacturing Order", "customer", "customer");
    fetchOptions("Manufacturing Operation", "department", "department");
    fetchOptions("Parent Manufacturing Order", "item_category", "category");
    enable_bulk_paste_list(report, "customer_po");
    enable_bulk_paste_list(report, "customer");
    enable_bulk_paste_list(report, "category");
    enable_bulk_paste_list(report, "department");
},

    after_datatable_render: function (datatable) {
        setTimeout(() => {
            try {
                const state = (frappe.query_report._inline_dd = {
                    all_rows: (frappe.query_report.data || []).slice(),
                    cols: INLINE_FILTER_COLS,
                    selected: {},       // fieldname -> Set of ticked values
                    text: {},           // fieldname -> typed text
                    reopen: null,
                });
                state.cols.forEach((f) => attach_dropdown_filter(datatable, state, f));
            } catch (e) {
                console.error("Inline dropdown filter failed:", e);
            }
        }, 0);
    },

    // ✅ Columns that should show a unique count (instead of a sum) in the
    // fixed total row at the bottom of the report.
    get_datatable_options(options) {
        const unique_count_fields = [
            "mwo_id",
            "mwo_mp_id",
            "mwo_customer",
            "mwo_design_id",
            "parent_mfg_order",
            "pmo_name",
            "pmo_sales_order_id",
            "pmo_order_form_id",
            "pmo_quotation_id",
        ];

        options.hooks = options.hooks || {};
        options.hooks.columnTotal = function (values, column, type) {
            if (unique_count_fields.includes(column.column.fieldname)) {
                const unique_values = new Set(
                    values.filter((v) => v !== null && v !== undefined && v !== "")
                );
                return unique_values.size ? String(unique_values.size) : "";
            }
            return frappe.utils.report_column_total(values, column, type);
        };

        return options;
    },
};

// Report Loader Function
const Report_Name = "Order Detail Report"; // change the Report Name as per the Report you want to update
 
function setup_prepared_report_loader(report) {
    // the query report view object is shared across reports, so wrap only once
    if (report._orderDetail_loader_ready) return;
    report._orderDetail_loader_ready = true;
 
    const original_generate = report.generate_background_report;
    const original_refresh = report.refresh;
 
    report.generate_background_report = function() {
        const result = original_generate.apply(this, arguments);
        if (this.report_name !== Report_Name || !result || !result.then) {
            return result;
        }
        return result.then((r) => {
            if (this.prepared_report_doc_name) {
                start_prepared_report_loader(this, this.prepared_report_doc_name);
            }
            return r;
        });
    };
 
    report.refresh = function() {
        if (this.report_name === Report_Name && this._orderDetail_loading) {
            frappe.show_alert({
                message: __("Report is still generating, please wait..."),
                indicator: "orange"
            }, 5);
            this.page.btn_secondary && this.page.btn_secondary.prop("disabled", true);
            return Promise.resolve();
        }
        return original_refresh.apply(this, arguments);
    };
 
    frappe.realtime.on("report_generated", (data) => {
        if (report._orderDetail_loading && data && data.name === report._orderDetail_loading) {
            stop_prepared_report_loader(report, "Completed");
        }
    });
}
 
function start_prepared_report_loader(report, prepared_report_name) {
    report._orderDetail_loading = prepared_report_name;
    show_prepared_report_overlay(report);
 
    clearInterval(report._orderDetail_poll);
    report._orderDetail_poll = setInterval(() => {
        // user navigated to another report: stop watching
        if (report.report_name !== Report_Name) {
            stop_prepared_report_loader(report);
            return;
        }
        frappe.db.get_value("Prepared Report", prepared_report_name, ["status", "error_message"])
            .then((r) => {
                const doc = r.message || {};
                if (doc.status === "Completed" || doc.status === "Error") {
                    stop_prepared_report_loader(report, doc.status, doc.error_message);
                }
            })
            .catch(() => stop_prepared_report_loader(report));
    }, 4000);
}
 
function stop_prepared_report_loader(report, status, error_message) {
    if (!report._orderDetail_loading) return;
    clearInterval(report._orderDetail_poll);
    report._orderDetail_loading = null;
    hide_prepared_report_overlay(report);
 
    if (report.report_name !== Report_Name) return;
 
    if (status === "Completed") {
        frappe.show_alert({ message: __("Report generated"), indicator: "green" }, 5);
        report.refresh();
    } else if (status === "Error") {
        frappe.msgprint({
            title: __("Report Generation Failed"),
            message: error_message || __("Please check the Prepared Report for details."),
            indicator: "red"
        });
    }
}
 
function show_prepared_report_overlay(report) {
    const $main = report.page.main;
    $main.find(".orderDetail-report-loader").remove();
    $main.css("position", "relative");
    $main.append(`
        <div class="orderDetail-report-loader"
             style="position:absolute; inset:0; z-index:10; min-height:300px;
                    display:flex; flex-direction:column; align-items:center; justify-content:center;
                    background:var(--bg-color); opacity:0.95;">
            <style>
                @keyframes orderDetail-report-spin { to { transform: rotate(360deg); } }
            </style>
            <div style="width:48px; height:48px; border-radius:50%;
                        border:4px solid var(--gray-300); border-top-color:var(--primary);
                        animation:orderDetail-report-spin 0.8s linear infinite;"></div>
            <div style="margin-top:15px; font-size:14px; color:var(--text-muted);">
                ${__("Generating report, please wait...")}
            </div>
        </div>
    `);
    report.page.btn_primary && report.page.btn_primary.prop("disabled", true);
    report.page.btn_secondary && report.page.btn_secondary.prop("disabled", true);
}
 
function hide_prepared_report_overlay(report) {
    report.page.main.find(".orderDetail-report-loader").remove();
    report.page.btn_primary && report.page.btn_primary.prop("disabled", false);
    report.page.btn_secondary && report.page.btn_secondary.prop("disabled", false);
}


// ---------------------------------------------------------------------------
// Design image preview panel
// Filters are laid out in a left block (5 per row, so one filter moves from
// row 1 to row 2) and the selected row's design image shows on the right.
// Selecting a cell (click / arrow keys) switches the image to that row's design.
// Clicking the image opens it in a popup.
// ---------------------------------------------------------------------------
function setup_design_image_panel(report) {
    report.page.main.addClass("od-main"); 

    const $form = report.page.main.find(".page-form").first();
    if (!$form.length || $form.find(".od-layout").length) return;

    if (!$("#od-image-panel-style").length) {
        $("head").append(`
            <style id="od-image-panel-style">
                /* page: filters on the left, report output on the right */
                .od-main:has(.od-layout) > .page-form {
                    float: left; width: 300px; margin: 0 !important; padding: 12px;
                    background: var(--card-bg); border: 1px solid var(--border-color);
                    border-radius: var(--border-radius-md);
                }
                .od-main:has(.od-layout) > :not(.page-form) { margin-left: 316px; }
                .od-main:has(.od-layout)::after { content: ""; display: block; clear: both; }
                    
                /* inside the left panel: filters stacked, image at the bottom */
                .od-layout { display: flex; flex-direction: column; width: 100%; }
                .od-layout .od-filters { display: block; }
                .od-layout .od-filters > .frappe-control { width: 100%; max-width: 100%; }
                .od-layout .od-filters > .clearfix { display: none; }
                .od-layout .od-image-panel { flex: none; width: 100%; margin: 12px 0 0; height: 220px;
                    border: 1px solid var(--border-color); border-radius: var(--border-radius-md);
                    background: var(--card-bg); display: flex; flex-direction: column;
                    align-items: center; justify-content: center; overflow: hidden; }
                .od-image-panel img { max-width: 100%; max-height: 170px; object-fit: contain; cursor: zoom-in; }
                .od-image-panel .od-image-label { font-size: 12px; color: var(--text-muted); padding: 4px 8px;
                    white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 100%; }
                .od-image-panel .od-image-empty { font-size: 12px; color: var(--text-muted); padding: 8px; text-align: center; }
                    
                /* small screens: back to the normal stacked page */
                @media (max-width: 992px) {
                    .od-main:has(.od-layout) > .page-form { float: none; width: auto; }
                    .od-main:has(.od-layout) > :not(.page-form) { margin-left: 0; }
                }
            </style>
        `);
    }

    const $layout = $('<div class="od-layout"></div>');
    const $filters = $('<div class="od-filters"></div>');
    const $panel = $(`
        <div class="od-image-panel">
            <div class="od-image-empty">${__("Select a row to view design image")}</div>
        </div>
    `);
    $form.children().appendTo($filters);
    $layout.append($filters, $panel).appendTo($form);

    const set_panel = function (design_id, image) {
        $panel.empty();
        if (!design_id) {
            $panel.append(`<div class="od-image-empty">${__("Select a row to view design image")}</div>`);
            return;
        }
        if (image) {
            const $img = $("<img>").attr({ src: image, title: __("Click to enlarge") });
            $img.on("click", function () {
                const d = new frappe.ui.Dialog({ title: design_id, size: "large" });
                $(d.body).html(
                    `<div style="text-align:center;"><img src="${frappe.utils.escape_html(image)}"
                      style="max-width:100%; max-height:75vh; object-fit:contain;"></div>`
                );
                d.show();
            });
            $panel.append($img);
        } else {
            $panel.append(`<div class="od-image-empty">${__("No Image")}</div>`);
        }
        $panel.append($("<div class='od-image-label'></div>").text(design_id));
    };

    const update_from_selection = function () {
        const $cell = report.page.main.find(".dt-cell--focus").first();
        if (!$cell.length) return;
        const row_index = $cell.attr("data-row-index");
        const $design = report.page.main
            .find(`.dt-cell[data-row-index="${row_index}"] .od-design-id`)
            .first();
        if (!$design.length) return;
        set_panel($design.attr("data-design-id"), $design.attr("data-image"));
    };

    // Cell selection happens on click and on arrow-key navigation
    report.page.main.on("click.odImage keyup.odImage", ".report-wrapper .datatable", function (e) {
        if (e.type === "keyup" && !["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Tab", "Enter"].includes(e.key)) return;
        setTimeout(update_from_selection, 0);
    });
}

// ---------------------------------------------------------------------------
// Remove the image panel when leaving the report page
// ---------------------------------------------------------------------------
function setup_layout_route_hook() {
    if (window._od_route_hook) return;
    window._od_route_hook = true;

    frappe.router.on("change", () => {
        const route = frappe.get_route();
        const here =
            route[0] === "query-report" &&
            decodeURIComponent(route[1] || "") === Report_Name;
        if (here) return;

        // leaving the report: put the filters back, then remove our layout
        $(".od-layout").each(function () {
            const $form = $(this).parent();
            $(this).find(".od-filters").children().appendTo($form);   // restore filters first
            $(this).remove();                                         // removes the image panel too
        });
        $(".od-main").removeClass("od-main").off(".odImage");
        $("#design-tooltip-box").remove();
    });
}

// ---------------------------------------------------------------------------
// Inline dropdown filter for datatable columns
// ---------------------------------------------------------------------------

function inline_row_matches(state, r) {
    return state.cols.every((f) => {
        const val = plain(r[f] ?? "");
        const sel = state.selected[f];
        if (sel && sel.size) return sel.has(val);
        const terms = (state.text[f] || "")
            .split(/[,;\n]+/).map((t) => t.trim().toLowerCase()).filter(Boolean);
        return !terms.length || terms.some((t) => val.toLowerCase().includes(t));
    });
}


function attach_dropdown_filter(datatable, state, fieldname) {
    const col = datatable.datamanager.columns.find((c) => c.id === fieldname);
    if (!col) return;
    const input = datatable.wrapper.querySelector(
        `.dt-row-filter .dt-cell--col-${col.colIndex} .dt-filter`
    );
    if (!input || input._dd_ready) return;
    input._dd_ready = true;

    const selected = (state.selected[fieldname] = state.selected[fieldname] || new Set());
    state.text[fieldname] = state.text[fieldname] || "";

    const all_values = [
        ...new Set(state.all_rows.map((r) => r[fieldname])
            .filter((v) => v !== null && v !== undefined && v !== "")),
    ].map(plain).sort();

    const show_closed = () => {
        input.value = selected.size ? [...selected].join(", ") : state.text[fieldname];
        input.title = input.value;
        input.placeholder = __("Type or select...");
    };
    show_closed();

    // stop the datatable's own single-value filter
    ["keydown", "keyup", "input", "change"].forEach((evt) =>
        input.addEventListener(evt, (e) => e.stopPropagation())
    );

    let panel = null;
    let snapshot = "";

    const on_outside = (e) => {
        if (panel && !panel.contains(e.target) && e.target !== input) close();
    };
    const destroy = () => {
        if (panel) panel.remove();
        panel = null;
        document.removeEventListener("mousedown", on_outside, true);
    };
    const apply = (reopen) => {
        destroy();
        state.reopen = reopen ? fieldname : null;
        datatable.refresh(state.all_rows.filter((r) => inline_row_matches(state, r)));
        // refresh() rebuilds the filter row, so attach to the new inputs
        setTimeout(() => state.cols.forEach((f) => attach_dropdown_filter(datatable, state, f)), 0);
    };
    const close = () => {
        if (!panel) return;
        destroy();
        if (selected.size) state.text[fieldname] = "";
        else state.text[fieldname] = input.value;
        show_closed();
        if (snapshot !== [...selected].sort().join("|")) apply(false);
    };

    const render_list = () => {
        const list = panel.querySelector(".dd-list");
        list.innerHTML = "";
        const t = input.value.trim().toLowerCase();
        const terms = t.split(/[,;\n]+/).map((x) => x.trim()).filter(Boolean);
        const shown = all_values.filter(
            (v) => !terms.length || terms.some((x) => v.toLowerCase().includes(x))
        );
        panel._shown = shown;
        shown.slice(0, 500).forEach((v) => {
            const label = document.createElement("label");
            label.style.cssText = "display:flex;gap:6px;align-items:center;padding:3px 8px;margin:0;cursor:pointer;font-weight:normal;white-space:nowrap;";
            const cb = document.createElement("input");
            cb.type = "checkbox";
            cb.checked = selected.has(v);
            cb.onchange = () => (cb.checked ? selected.add(v) : selected.delete(v));
            label.append(cb, document.createTextNode(v));
            list.appendChild(label);
        });
        if (!shown.length) list.innerHTML = `<div style="padding:8px;color:#888;">${__("No values")}</div>`;
        else if (shown.length > 500) {
            list.insertAdjacentHTML("beforeend",
                `<div style="padding:6px 8px;color:#888;">${__("Type more to narrow down ({0} matches)", [shown.length])}</div>`);
        }
    };

    const open = () => {
        if (panel) return;
        snapshot = [...selected].sort().join("|");
        const r = input.getBoundingClientRect();
        panel = document.createElement("div");
        panel.style.cssText =
            `position:fixed;z-index:99999;left:${r.left}px;top:${r.bottom + 2}px;` +
            `min-width:${Math.max(r.width, 280)}px;background:var(--card-bg,#fff);` +
            "border:1px solid var(--border-color,#d1d8dd);border-radius:6px;" +
            "box-shadow:0 4px 12px rgba(0,0,0,.2);font-size:12px;";
        panel.innerHTML = `
            <div style="padding:6px 8px;border-bottom:1px solid var(--border-color,#eee);display:flex;gap:10px;">
                <a class="dd-all" href="#">${__("Select all")}</a>
                <a class="dd-clear" href="#">${__("Clear")}</a>
                <a class="dd-apply" href="#" style="margin-left:auto;font-weight:600;">${__("Apply")}</a>
            </div>
            <div class="dd-list" style="max-height:260px;overflow:auto;"></div>`;
        document.body.appendChild(panel);

        input.value = state.text[fieldname];   // show typed text, so the user can keep typing
        render_list();

        panel.querySelector(".dd-all").onclick = (e) => {
            e.preventDefault();
            panel._shown.forEach((v) => selected.add(v));
            render_list();
        };
        panel.querySelector(".dd-clear").onclick = (e) => {
            e.preventDefault();
            selected.clear();
            state.text[fieldname] = "";
            input.value = "";
            render_list();
            snapshot = "x"; // force apply on close
        };
        panel.querySelector(".dd-apply").onclick = (e) => {
            e.preventDefault();
            close();
        };
        document.addEventListener("mousedown", on_outside, true);
    };

    input.addEventListener("focus", open);
    input.addEventListener("click", open);

    let timer;
    input.addEventListener("keyup", (e) => {
        if (e.key === "Escape" || e.key === "Enter") return close();
        if (["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Tab", "Shift", "Control"].includes(e.key)) return;
        if (panel) render_list();
        clearTimeout(timer);
        timer = setTimeout(() => {
            if (input.value === state.text[fieldname]) return;
            state.text[fieldname] = input.value;
            apply(true);   // grid filters live while typing
        }, 350);
    });

    // pasted list (comma / newline separated) filters on all pasted values
    input.addEventListener("paste", (e) => {
        const text = (e.clipboardData || window.clipboardData).getData("text");
        if (!text) return;
        e.preventDefault();
        state.text[fieldname] = text.split(/[\r\n,;]+/).map((t) => t.trim()).filter(Boolean).join(", ");
        apply(true);
    });

    // after a live-typing refresh: restore focus and reopen the list
    if (state.reopen === fieldname) {
        state.reopen = null;
        input.focus();
        open();
        input.setSelectionRange(input.value.length, input.value.length);
    }
}

// ---------------------------------------------------------------------------
//Bulk paste support for MultiSelectList filters
//---------------------------------------------------------------------------
function enable_bulk_paste(report, fieldname, doctype) {
    const field = report.get_filter(fieldname);
    if (!field || !field.$wrapper) return;
    const el = field.$wrapper[0];

    // remove the old listener so it never attaches twice
    if (el._bulk_paste_handler) {
        el.removeEventListener("paste", el._bulk_paste_handler, true);
    }

    el._bulk_paste_handler = function (e) {
        const text = (e.clipboardData || window.clipboardData).getData("text") || "";

        // IDs can contain spaces, so split only on newline, tab, comma, semicolon
        const pasted = [...new Set(
            text.split(/[\r\n\t,;]+/).map((t) => t.trim()).filter(Boolean)
        )];

        // a plain single value without a line break: normal paste
        if (!pasted.length || (pasted.length === 1 && !/[\r\n]/.test(text))) return;

        e.preventDefault();
        e.stopPropagation();

        frappe.db
            .get_list(doctype, {
                filters: { name: ["in", pasted] },
                fields: ["name"],
                limit: pasted.length,
            })
            .then((rows) => {
                const found = rows.map((r) => r.name);
                const missing = pasted.filter((p) => !found.includes(p));

                field.set_value([...new Set([...(field.get_value() || []), ...found])]);

                if (missing.length) {
                    frappe.msgprint({
                        title: __("Not found"),
                        message: missing.join("<br>"),
                        indicator: "orange",
                    });
                } else {
                    frappe.show_alert({
                        message: __("{0} added", [found.length]),
                        indicator: "green",
                    });
                }
            });
    };

    // capture phase, so it runs before the control's own paste handling
    el.addEventListener("paste", el._bulk_paste_handler, true);
}

// Visible text of a cell value: strips HTML such as the Design ID <span>. Added this as Design ID was showing whole HTML in the inline dropdown filter, making it unusable.
function plain(v) {
    if (v === null || v === undefined) return "";
    const s = String(v);
    if (!s.includes("<")) return s.trim();
    const doc = new DOMParser().parseFromString(s, "text/html");
    return (doc.body.textContent || "").trim();
}