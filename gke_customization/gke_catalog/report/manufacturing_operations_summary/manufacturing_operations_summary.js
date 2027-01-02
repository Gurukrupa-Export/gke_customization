// Copyright (c) 2026, Gurukrupa Export and contributors
// For license information, please see license.txt

// change this path only if this JS belongs to a different report
const MOS_BASE =
    "gke_customization.gke_catalog.report.manufacturing_operations_summary.manufacturing_operations_summary";
const MOS_METHOD = MOS_BASE + ".get_details";

// Fields users can move around. Keep this list the same as FIELDS in the .py file.
const PIVOT_FIELDS = {
    item_category: "Item Category",
    setting_type: "Setting Type",
    sub_setting_type: "Sub Setting Type",
    customer: "Customer",
    department: "Department",
    manufacturer: "Manufacturer",
    branch: "Branch",
    company: "Company",
};

// starting layout
const DEFAULT_ROWS = ["item_category", "setting_type", "sub_setting_type"];
const DEFAULT_COLS = ["department"];
const DEFAULT_SUBTOTAL = "first";
const LOADER_REPORT_NAME = "Manufacturing Operations Summary";

frappe.query_reports["Manufacturing Operations Summary"] = {
    filters: [
        {
            fieldname: "department",
            label: __("Department"),
            fieldtype: "Link",
            options: "Department",
        },
        {
            fieldname: "item_category",
            label: __("Item Category"),
            fieldtype: "Link",
            options: "Attribute Value",
        },
        {
            fieldname: "setting_type",
            label: __("Setting Type"),
            fieldtype: "Select",
            options: "\nOpen\nClose\nNova Glow",
        },
        {
            fieldname: "sub_setting_type",
            label: __("Sub Setting Type"),
            fieldtype: "Link",
            options: "Attribute Value",
            get_query: function () {
                return {
                    filters: {
                        is_sub_setting_type: 1
                    }
                };
            },
        },
        {
            fieldname: "customer",
            label: __("Customer"),
            fieldtype: "Link",
            options: "Customer",
        },
        // written by the drag-and-drop panel (hidden)
        { fieldname: "row_fields", fieldtype: "Data", hidden: 1, default: DEFAULT_ROWS.join(",") },
        { fieldname: "column_fields", fieldtype: "Data", hidden: 1, default: DEFAULT_COLS.join(",") },
        { fieldname: "subtotal_by", fieldtype: "Data", hidden: 1, default: DEFAULT_SUBTOTAL },
    ],

    // onload: function (report) {
    //     const load_options = () => {
    //         const options = new Set([""]);

    //         (report.data || []).forEach((row) => {
    //             if (row.sub_setting_type && row.sub_setting_type !== "Grand Total") {
    //                 options.add(row.sub_setting_type);
    //             }
    //         });

    //         const f = report.get_filter("setting_type");
    //         if (f) {
    //             f.df.options = Array.from(options).join("\n");
    //             f.refresh();
    //         }
    //     };

    //     load_options();

    //     report.page.wrapper.on("click", ".btn-primary", function () {
    //         setTimeout(load_options, 800);
    //     });
    // },
    onload: function(report) {
        try {
            setup_prepared_report_loader(report);
        } catch (e) {
            console.error("Prepared report loader failed:", e);
        }
        // only if this report actually has a company filter
        if (report.get_filter("company") && !report.get_filter_value("company")) {
            report.set_filter_value("company", "KG GK Jewellers Private Limited");
        }
        try {
            setup_pivot_panel(report);
        } catch (e) {
            console.error("Pivot panel failed:", e);
        }
    },
        // runs after every grid render: re-attach the panel if needed, then draw the grouped view
    after_datatable_render: function () {
        const report = frappe.query_report;
        if (!report || report.report_name !== LOADER_REPORT_NAME) return;
        if (!$(".pv-panel").length) {
            try {
                setup_pivot_panel(report);
            } catch (e) {
                console.error("Pivot panel failed:", e);
            }
        }
        try {
            render_grouped_view(report);
        } catch (e) {
            console.error("Grouped view failed:", e);
            set_grid_hidden(report, false);
        }
    },


    formatter: function (value, row, column, data, default_formatter) {
        value = default_formatter(value, row, column, data);

        if (!data) return value;

        const is_dark = document.documentElement.getAttribute("data-theme") === "dark";

        if (data.is_grand_total) {
            const bg = is_dark ? "#14532d" : "#bbf7d0";
            const color = is_dark ? "#dcfce7" : "#14532d";
            value = `<span style="font-weight:700; background-color:${bg}; color:${color}; display:block; padding:2px 6px;">${value}</span>`;
        } else if (data.is_total || data.bold) {
            const bg = is_dark ? "#78350f" : "#fef3c7";
            const color = is_dark ? "#fef3c7" : "#78350f";
            value = `<span style="font-weight:600; background-color:${bg}; color:${color}; display:block; padding:2px 6px;">${value}</span>`;
        }

        return value;
    },
};

    window.mos_show_details = function (payload) {
    const { col_raw, raws } = JSON.parse(decodeURIComponent(payload));
    const filters = frappe.query_report.get_filter_values();

    frappe.call({
        method: MOS_METHOD,
        args: {
            filters: filters,
            col_raw: JSON.stringify(col_raw || {}),
            row_raw: JSON.stringify(raws || {}),
        },
        freeze: true,
        callback: function (r) {
            const rows = r.message || [];
            const fmt = (d) => (d ? frappe.datetime.str_to_user(d) : "");
            const esc = frappe.utils.escape_html;

            let html = `<div style="max-height:450px; overflow:auto;">
                <table class="table table-bordered table-sm">
                <thead><tr>
                    <th>#</th>
                    <th>${__("Due Date")}</th>
                    <th>${__("StyleBio / Item Code")}</th>
                    <th>${__("Order No")}</th>
                    <th>${__("Order Date")}</th>
                </tr></thead><tbody>`;

            rows.forEach((d, i) => {
                html += `<tr>
                    <td>${i + 1}</td>
                    <td>${fmt(d.due_date)}</td>
                    <td>${esc(d.item_code || "")}</td>
                    <td>${d.order_no ? `<a href="/app/order/${encodeURIComponent(d.order_no)}" target="_blank">${esc(d.order_no)}</a>` : ""}</td>
                    <td>${fmt(d.order_date)}</td>
                </tr>`;
            });

            if (!rows.length) {
                html += `<tr><td colspan="5" class="text-center text-muted">${__("No records found")}</td></tr>`;
            }
            html += "</tbody></table></div>";

            const title_parts = [...Object.values(raws || {}), ...Object.values(col_raw || {})].filter(Boolean);
            const d = new frappe.ui.Dialog({
                title: `${title_parts.join(" / ") || __("All")} (${rows.length})`,
                size: "large",
                fields: [{ fieldtype: "HTML", fieldname: "list" }],
            });
            d.fields_dict.list.$wrapper.html(html);
            d.show();
        },
    });
};

/* ------------------------------------------------------------------
   Grouped column headers view (one header row per column field).
   This is the only view: the normal grid stays hidden as the data source.
------------------------------------------------------------------ */

// show or hide Frappe's normal grid (the grouped table replaces it)
function set_grid_hidden(report, hidden) {
    if (!document.getElementById("mos-hide-style")) {
        $("head").append(`
            <style id="mos-hide-style">
                .mos-pivot-page .report-wrapper,
                .mos-pivot-page .datatable { display: none !important; }
            </style>
        `);
    }
    const $page = report.page && report.page.wrapper ? $(report.page.wrapper) : $(".page-container:visible");
    $page.toggleClass("mos-pivot-page", !!hidden);
}

// value (and raw row/column values for the drill-down) of one displayed column in one data row
function mos_cell_value(d, row) {
    let value = 0;
    let raws = {};
    if (d.type === "leaf") {
        value = flt(row[d.col.fieldname]);
        raws = d.col.col_raw || {};
    } else if (d.type === "total") {
        value = d.cols.reduce((sum, c) => sum + flt(row[c.fieldname]), 0);
        raws = d.raws;
    } else {
        value = flt(row.row_total);
    }
    return { value: Math.round(value * 1000) / 1000, raws: raws };
}

function render_grouped_view(report) {
    $(".mos-grouped").remove();
    if (!report.$report || !report.$report.length) return;

    const all_cols = report.columns || [];
    const value_cols = all_cols.filter((c) => c.col_levels && c.col_levels.length);
    const data_rows = Array.isArray(report.data) ? report.data : null;

    if (!value_cols.length || !data_rows) {
        set_grid_hidden(report, false);     // nothing to group: show the normal grid
        return;
    }

    const esc = frappe.utils.escape_html;
    const n = value_cols[0].col_levels.length;
    const fields = value_cols[0].col_fields || [];
    const level_labels = value_cols[0].col_level_labels || [];
    // whole numbers for counts, 3 decimals only when a weight is chosen in a "show" filter
    const show = report.get_filter_value("show");
    const precision = !show || show === "Count" ? 0 : 3;
    const row_cols = all_cols.filter(
        (c) => !(c.col_levels && c.col_levels.length) && c.fieldname !== "row_total"
    );

    const header = Array.from({ length: n }, () => []);   // header[level] = list of cells
    const display = [];                                    // columns in on-screen order

    const pick = (obj, keys) => {
        const out = {};
        keys.forEach((k) => (out[k] = (obj || {})[k]));
        return out;
    };
    // group neighbouring columns that share the same value at this level (by raw value)
    const group = (cols, level) => {
        const out = [];
        cols.forEach((c) => {
            const key = String((c.col_raw || {})[fields[level]] ?? "");
            const last = out[out.length - 1];
            if (last && last.key === key) last.cols.push(c);
            else out.push({ key: key, label: c.col_levels[level], cols: [c] });
        });
        return out;
    };

    const emit = (cols, level) => {
        group(cols, level).forEach((g) => {
            if (level === n - 1) {
                g.cols.forEach((c) => {
                    header[level].push({ text: g.label, colspan: 1 });
                    display.push({ type: "leaf", col: c });
                });
                return;
            }
            const cell = { text: g.label, colspan: 1 };
            header[level].push(cell);
            const before = display.length;
            emit(g.cols, level + 1);
            cell.colspan = display.length - before;

            const members = display
                .slice(before)
                .filter((d) => d.type === "leaf")
                .map((d) => d.col);
            header[level].push({ text: `${g.label} ${__("Total")}`, rowspan: n - level, total: true });
            display.push({
                type: "total",
                cols: members,
                raws: pick(g.cols[0].col_raw, fields.slice(0, level + 1)),
            });
        });
    };
    emit(value_cols, 0);
    display.push({ type: "rowtotal" });

    // header HTML
    let thead = "";
    for (let level = 0; level < n; level++) {
        thead += "<tr>";
        if (level === 0) {
            row_cols.forEach((c) => {
                thead += `<th rowspan="${n}" style="text-align:left">${esc(c.label || "")}</th>`;
            });
        }
        header[level].forEach((h) => {
            thead += `<th${h.colspan > 1 ? ` colspan="${h.colspan}"` : ""}${h.rowspan > 1 ? ` rowspan="${h.rowspan}"` : ""}>${esc(h.text)}</th>`;
        });
        if (level === 0) thead += `<th rowspan="${n}">${__("Row Total")}</th>`;
        thead += "</tr>";
    }

    // body HTML
    const is_dark = document.documentElement.getAttribute("data-theme") === "dark";
    const st_bg = is_dark ? "#78350f" : "#fef3c7";
    const st_color = is_dark ? "#fef3c7" : "#78350f";
    const gt_bg = is_dark ? "#14532d" : "#bbf7d0";
    const gt_color = is_dark ? "#dcfce7" : "#14532d";

    let tbody = "";
    data_rows.forEach((row) => {
        const cls = row.is_grand_total ? "gt" : row.is_total || row.bold ? "st" : "";
        const is_total_row = row.is_total || row.is_grand_total;

        tbody += `<tr class="${cls}">`;
        row_cols.forEach((c) => {
            tbody += `<td>${esc(String(row[c.fieldname] ?? ""))}</td>`;
        });

        display.forEach((d) => {
            const { value, raws } = mos_cell_value(d, row);

            let text = format_number(value, null, precision);
            if (!is_total_row && value !== 0) {
                const payload = encodeURIComponent(
                    JSON.stringify({ col_raw: raws, raws: row._raw || {} })
                ).replace(/'/g, "%27");
                text = `<a href="#" style="text-decoration:underline;" onclick="mos_show_details('${payload}'); return false;">${text}</a>`;
            }
            const classes = ["num"];
            if (d.type !== "leaf") classes.push("ct");
            if (value === 0) classes.push("zero");
            tbody += `<td class="${classes.join(" ")}">${text}</td>`;
        });
        tbody += "</tr>";
    });

    const $block = $(`
        <div class="mos-grouped">
            <style>
                .mos-grouped { margin-top:8px; }
                .mos-grouped .mg-caption { color:var(--text-muted); font-size:12px; margin-bottom:4px; }
                .mos-grouped .mg-scroll { overflow:auto; max-height:70vh;
                    border:1px solid var(--border-color); border-radius:6px; }
                .mos-grouped table { border-collapse:collapse; width:max-content; min-width:100%; }
                .mos-grouped th, .mos-grouped td { border:2px solid var(--border-color);
                    padding:4px 10px; white-space:nowrap; }
                .mos-grouped th { background:var(--control-bg); text-align:center; font-weight:600; }
                .mos-grouped td.num { text-align:right; font-variant-numeric:tabular-nums; }
                .mos-grouped td.ct { font-weight:600; background:var(--control-bg); }
                .mos-grouped td.zero a, .mos-grouped td.zero { color:var(--text-muted); }
                .mos-grouped tr.st td { background:${st_bg}; color:${st_color}; font-weight:600; }
                .mos-grouped tr.gt td { background:${gt_bg}; color:${gt_color}; font-weight:700; }
            </style>
            <div class="mg-caption">${__("Column levels")}: ${level_labels.map(esc).join(" › ")}</div>
            <div class="mg-scroll"><table><thead>${thead}</thead><tbody>${tbody}</tbody></table></div>
        </div>
    `);

    // place the block outside the grid wrapper, so hiding the grid cannot hide it
    const $wrapper = report.$report.closest(".report-wrapper");
    const $anchor = $wrapper.length ? $wrapper : report.$report;
    $anchor.after($block);

    set_grid_hidden(report, true);
}

/* ------------------------------------------------------------------
   Drag-and-drop pivot panel: Fields / Rows / Columns
   Any chip can move between zones and be reordered inside a zone.
------------------------------------------------------------------ */

function mount_pivot_panel($panel, report) {
    if (report.$report && report.$report.length) {
        $panel.insertBefore(report.$report);
    } else if (report.page && report.page.main && report.page.main.length) {
        report.page.main.prepend($panel);
    } else {
        $(".layout-main-section").first().prepend($panel);
    }
}

function setup_pivot_panel(report) {
    // the report view object is shared across reports, so rebuild cleanly each time
    $(".pv-panel").remove();

    const keys = Object.keys(PIVOT_FIELDS);
    const csv = (name) =>
        (report.get_filter_value(name) || "").split(",").filter((k) => PIVOT_FIELDS[k]);

    let cols = csv("column_fields");
    if (!cols.length) cols = DEFAULT_COLS.slice();
    let rows = csv("row_fields").filter((k) => !cols.includes(k));
    if (!rows.length) rows = DEFAULT_ROWS.filter((k) => !cols.includes(k));
    const avail = keys.filter((k) => !rows.includes(k) && !cols.includes(k));

    const chips = (list) =>
        list
            .map((k) => `<div class="pv-chip" draggable="true" data-field="${k}">${__(PIVOT_FIELDS[k])}</div>`)
            .join("");

    const $panel = $(`
        <div class="pv-panel" style="padding:10px 15px;">
            <style>
                .pv-zone { display:flex; flex-wrap:wrap; gap:6px; min-height:36px; padding:6px;
                           border:1px dashed var(--border-color); border-radius:6px; flex:1; }
                .pv-chip { padding:4px 10px; background:var(--control-bg);
                           border:1px solid var(--border-color); border-radius:4px;
                           cursor:grab; user-select:none; }
                .pv-row { display:flex; gap:12px; margin-bottom:8px; align-items:flex-start; }
                .pv-title { width:90px; font-weight:600; padding-top:8px; flex:none; }
                .pv-sub { max-width:240px; }
            </style>
            <div class="pv-row"><div class="pv-title">${__("Fields")}</div>
                <div class="pv-zone" data-zone="available">${chips(avail)}</div></div>
            <div class="pv-row"><div class="pv-title">${__("Rows")}</div>
                <div class="pv-zone" data-zone="rows">${chips(rows)}</div></div>
            <div class="pv-row"><div class="pv-title">${__("Columns")}</div>
                <div class="pv-zone" data-zone="columns">${chips(cols)}</div></div>
        </div>
    `);
    mount_pivot_panel($panel, report);

    const $sub = $panel.find(".pv-sub");

    const read = (zone) =>
        $panel
            .find(`[data-zone="${zone}"] .pv-chip`)
            .map((_, el) => $(el).attr("data-field"))
            .get();

    // the subtotal dropdown always lists the fields currently in Rows
    // subtotals always follow the first field in Rows
    const sync_subtotal_options = (row_list) => {
        const current = $sub.val() || report.get_filter_value("subtotal_by");
        const first = (row_list || [])[0];
        $sub.empty()
            .append(`<option value="first">${first ? __("By") + " " + __(PIVOT_FIELDS[first]) : __("First Rows field")}</option>`)
            .append(`<option value="none">${__("No subtotals")}</option>`);
        $sub.val(current === "none" ? "none" : "first");
    };
    sync_subtotal_options(rows);

    let last = JSON.stringify([rows, cols, $sub.val()]);
    const apply = () => {
        const r = read("rows");
        const c = read("columns");
        if (!r.length || !c.length) {
            frappe.show_alert(
                {
                    message: __("Keep at least one field in Rows and one in Columns"),
                    indicator: "orange",
                },
                5
            );
            setup_pivot_panel(report);      // put the chips back as they were
            return;
        }
        sync_subtotal_options(r);
        const now = JSON.stringify([r, c, $sub.val()]);
        if (now === last) return;           // e.g. only reordered inside Fields
        last = now;
        report.set_filter_value({
            row_fields: r.join(","),
            column_fields: c.join(","),
            subtotal_by: $sub.val(),
        });
        report.refresh();
    };

        $sub.on("change", apply);

    // native HTML5 drag and drop (no library needed)
    let dragged = null;

    $panel.on("dragstart", ".pv-chip", function (e) {
        dragged = this;
        e.originalEvent.dataTransfer.effectAllowed = "move";
        e.originalEvent.dataTransfer.setData("text/plain", $(this).attr("data-field"));
        $(this).css("opacity", 0.4);
    });

    $panel.on("dragend", ".pv-chip", function () {
        $(this).css("opacity", 1);
        dragged = null;
        $panel.find(".pv-zone").css("border-color", "");
    });

    $panel.on("dragover", ".pv-zone", function (e) {
        e.preventDefault();
        $(this).css("border-color", "var(--primary)");
    });

    $panel.on("dragleave", ".pv-zone", function () {
        $(this).css("border-color", "");
    });

    $panel.on("drop", ".pv-zone", function (e) {
        e.preventDefault();
        $(this).css("border-color", "");
        if (!dragged) return;

        const $zone = $(this);
        const x = e.originalEvent.clientX;

        // drop position decides the order inside every zone (Fields, Rows, Columns)
        let $before = null;
        $zone
            .children(".pv-chip")
            .not(dragged)
            .each(function () {
                const rect = this.getBoundingClientRect();
                if (x < rect.left + rect.width / 2) {
                    $before = $(this);
                    return false;
                }
            });

        if ($before) {
            $(dragged).insertBefore($before);
        } else {
            $zone.append(dragged);
        }
        apply();
    });

    // remove the panel and grouped view when the user opens a different report
    if (!window._mos_pv_route_hook) {
        window._mos_pv_route_hook = true;
        frappe.router.on("change", () => {
            const route = frappe.get_route();
            if (!(route[0] === "query-report" && route[1] === LOADER_REPORT_NAME)) {
                $(".pv-panel").remove();
                $(".mos-grouped").remove();
                $(".mos-pivot-page").removeClass("mos-pivot-page");
            }
        });
    }
}

/* ------------------------------------------------------------------
   Prepared report loader function
------------------------------------------------------------------ */

function setup_prepared_report_loader(report) {
    // the query report view object is shared across reports, so wrap only once
    if (report._production_loader_ready) return;
    report._production_loader_ready = true;
 
    const original_generate = report.generate_background_report;
    const original_refresh = report.refresh;
 
    report.generate_background_report = function() {
        const result = original_generate.apply(this, arguments);
        if (this.report_name !== LOADER_REPORT_NAME || !result || !result.then) {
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
        if (this.report_name === LOADER_REPORT_NAME && this._production_loading) {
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
        if (report._production_loading && data && data.name === report._production_loading) {
            stop_prepared_report_loader(report, "Completed");
        }
    });
}
 
function start_prepared_report_loader(report, prepared_report_name) {
    report._production_loading = prepared_report_name;
    show_prepared_report_overlay(report);
 
    clearInterval(report._production_poll);
    report._production_poll = setInterval(() => {
        // user navigated to another report: stop watching
        if (report.report_name !== LOADER_REPORT_NAME) {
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
    if (!report._production_loading) return;
    clearInterval(report._production_poll);
    report._production_loading = null;
    hide_prepared_report_overlay(report);
 
    if (report.report_name !== LOADER_REPORT_NAME) return;
 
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
    $main.find(".production-report-loader").remove();
    $main.css("position", "relative");
    $main.append(`
        <div class="production-report-loader"
             style="position:absolute; inset:0; z-index:10; min-height:300px;
                    display:flex; flex-direction:column; align-items:center; justify-content:center;
                    background:var(--bg-color); opacity:0.95;">
            <style>
                @keyframes production-report-spin { to { transform: rotate(360deg); } }
            </style>
            <div style="width:48px; height:48px; border-radius:50%;
                        border:4px solid var(--gray-300); border-top-color:var(--primary);
                        animation:production-report-spin 0.8s linear infinite;"></div>
            <div style="margin-top:15px; font-size:14px; color:var(--text-muted);">
                ${__("Generating report, please wait...")}
            </div>
        </div>
    `);
    report.page.btn_primary && report.page.btn_primary.prop("disabled", true);
    report.page.btn_secondary && report.page.btn_secondary.prop("disabled", true);
}
 
function hide_prepared_report_overlay(report) {
    report.page.main.find(".production-report-loader").remove();
    report.page.btn_primary && report.page.btn_primary.prop("disabled", false);
    report.page.btn_secondary && report.page.btn_secondary.prop("disabled", false);
}