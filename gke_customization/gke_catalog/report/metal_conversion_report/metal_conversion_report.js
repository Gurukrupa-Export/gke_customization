const LOADER_REPORT_NAME = "Metal Conversion Report";

frappe.query_reports["Metal Conversion Report"] = {
    onload: function (report) {
        setup_prepared_report_loader(report);

        // refresh the label each time a header dropdown is opened
        $(document).off("click.mcrlabel").on("click.mcrlabel", ".dt-dropdown__toggle", function () {
            setTimeout(() => mcr_update_group_label(frappe.query_report), 0);
        });
    },

    // One toggle item in Frappe's own header dropdown
    get_datatable_options: function (options) {
        options.headerDropdown = (options.headerDropdown || []).concat([
            {
                label: __("Group By"),
                action: function (column) { mcr_toggle_group(column); }
            }
        ]);
        return options;
    },

    after_datatable_render: function (datatable) {
        const report = frappe.query_report;
        if (!report || report.report_name !== LOADER_REPORT_NAME) return;
        if (report._mcr_group && !report._mcr_rendering) {
            mcr_render_grouped(report);
        }
        mcr_update_group_label(report);
    },

    "filters": [
        {
            "fieldname": "manufacturer",
            "label": __("Manufacturer"),
            "fieldtype": "Link",
            "options": "Manufacturer"
        },
        {
            "fieldname": "from_date",
            "label": __("From Date"),
            "fieldtype": "Date",
            "default": frappe.datetime.add_months(frappe.datetime.get_today(), -1),
            "reqd": 1
        },
        {
            "fieldname": "to_date",
            "label": __("To Date"),
            "fieldtype": "Date",
            "default": frappe.datetime.get_today(),
            "reqd": 1
        },
        {
            "fieldname": "department",
            "label": __("Department"),
            "fieldtype": "Link",
            "options": "Department"
        },
        {
            "fieldname": "is_customer_metal",
            "label": __("Is Customer Metal"),
            "fieldtype": "Select",
            "options": "\nYes\nNo"
        },
        {
            "fieldname": "conversion_type",
            "label": __("Conversion Type"),
            "fieldtype": "Select",
            "options": "\nTouch to Pure\nPure to Touch\nOther Conversions"
        }
    ],

    "formatter": function (value, row, column, data, default_formatter) {
        value = default_formatter(value, row, column, data);

        // Format quantities with proper decimal places
        if (column.fieldname == "source_qty" ||
            column.fieldname == "source_alloy_qty" ||
            column.fieldname == "target_qty") {
            if (value && !isNaN(value)) {
                value = parseFloat(value).toFixed(3);
            }
        }

        return value;
    }
};

/* ---------------- Prepared report loader ---------------- */

function setup_prepared_report_loader(report) {
    // the query report view object is shared across reports, so wrap only once
    if (report._production_loader_ready) return;
    report._production_loader_ready = true;

    const original_generate = report.generate_background_report;
    const original_refresh = report.refresh;

    report.generate_background_report = function () {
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

    report.refresh = function () {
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

/* ---------------- Group By (left-click header dropdown) ---------------- */

const MCR_NUMERIC_TYPES = ["Float", "Int", "Currency", "Percent"];

function mcr_group_by_column(column) {
    const report = frappe.query_report;
    if (!report || report.report_name !== LOADER_REPORT_NAME) return;

    const cols = report.columns || [];
    let fieldname = column && (column.fieldname || column.id);

    // fall back to the column index if the id doesn't match a report column
    if (!cols.some(c => c.fieldname === fieldname) && report.datatable && column) {
        const dt_col = report.datatable.datamanager.getColumn(column.colIndex);
        fieldname = dt_col && (dt_col.fieldname || dt_col.id);
    }

    if (!fieldname || !cols.some(c => c.fieldname === fieldname)) {
        frappe.show_alert({ message: __("This column can't be grouped."), indicator: "orange" });
        return;
    }

    report._mcr_group = fieldname;
    mcr_render_grouped(report);
}

// One button: groups when nothing is grouped, ungroups when it is
function mcr_toggle_group(column) {
    const report = frappe.query_report;
    if (!report || report.report_name !== LOADER_REPORT_NAME) return;

    if (report._mcr_group) {
        report._mcr_group = null;
        mcr_set_group_style([]);
        mcr_refresh_table(report, report.data, report.columns);
        mcr_update_group_label(report);
    } else {
        mcr_group_by_column(column);
    }
}

// Changes the dropdown text between "Group By" and "Ungroup"
function mcr_update_group_label(report) {
    if (!report) return;
    const label = report._mcr_group ? __("Ungroup") : __("Group By");
    const names = [__("Group By"), __("Ungroup")];

    $(".dt-dropdown__list-item").each(function () {
        const $el = $(this);
        if (names.includes($el.text().trim())) $el.text(label);
    });
}

function mcr_render_grouped(report) {
    const group = report._mcr_group;
    const cols = report.columns || [];
    if (!report.datatable || !group || !cols.some(c => c.fieldname === group)) return;

    let rows = [...(report.data || [])];

    // keep the total row (if any) out of the groups
    let total_row = null;
    if (report.raw_data && report.raw_data.add_total_row && rows.length) {
        total_row = rows.pop();
    }

    // sort by the grouped column so equal values sit together
    rows.sort((a, b) => {
        const x = a[group], y = b[group];
        if (x == null || x === "") return 1;
        if (y == null || y === "") return -1;
        if (typeof x === "number" && typeof y === "number") return x - y;
        return String(x).localeCompare(String(y), undefined, { numeric: true });
    });

    const groups = new Map();
    rows.forEach(r => {
        const v = r[group];
        const key = (v == null || v === "") ? __("(blank)") : v;
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push(r);
    });

    const out = [];
    const group_rows = [];

    groups.forEach((items, key) => {
        const head = {};
        cols.forEach(c => {
            if (MCR_NUMERIC_TYPES.includes(c.fieldtype)) {
                head[c.fieldname] = items.reduce((s, r) => s + (parseFloat(r[c.fieldname]) || 0), 0);
            }
        });
        head[group] = `${key} - ${__("Total")} (${items.length})`;
        out.push(...items);
        group_rows.push(out.length);
        out.push(head);
    });

    //if (total_row) out.push(total_row);

    mcr_set_group_style(group_rows);
    mcr_refresh_table(report, out, cols);
    mcr_update_group_label(report);
}

// refresh the grid without re-triggering our own after_datatable_render hook
function mcr_refresh_table(report, data, cols) {
    if (!report.datatable) return;
    report._mcr_rendering = true;
    try {
        $(report.datatable.wrapper).addClass("mcr-dt");
        report.datatable.refresh(data, cols);
    } finally {
        report._mcr_rendering = false;
    }
}

// make group header rows bold with a light background
function mcr_set_group_style(group_rows) {
    let el = document.getElementById("mcr-group-style");
    if (!el) {
        el = document.createElement("style");
        el.id = "mcr-group-style";
        document.head.appendChild(el);
    }
    el.textContent = group_rows
        .map(i => `.mcr-dt .dt-row-${i} .dt-cell{font-weight:600;background:var(--control-bg,#f3f3f3)}`)
        .join("\n");
}