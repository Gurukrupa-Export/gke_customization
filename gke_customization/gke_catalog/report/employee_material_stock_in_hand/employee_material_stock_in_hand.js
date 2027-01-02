// Copyright (c) 2026, Gurukrupa Export and contributors
// For license information, please see license.txt

frappe.query_reports["Employee Material Stock In Hand"] = {

    filters: [
        {
            fieldname: "to_date",
            label: __("As On Date"),
            fieldtype: "Date",
            default: frappe.datetime.get_today(),
            reqd: 1,
        },
        {
            fieldname: "employee",
            label: __("Employee"),
            fieldtype: "Link",
            options: "Employee",
        },
        {
            fieldname: "department",
            label: __("Department"),
            fieldtype: "Link",
            options: "Department",
        },
        {
            fieldname: "material",
            label: __("Material"),
            fieldtype: "Select",
            options: "\nGold\nSilver\nOther Metal\nDiamond\nGemstone\nFinding\nOther",
        },
        {
            fieldname: "only_pending",
            label: __("Only rows with Pending"),
            fieldtype: "Check",
            default: 0,
        },
    ],

    // Total row at the bottom of the table. It is calculated in the browser from the rows that
    // are currently visible, so it changes when column filters are used. Keep "Add Total Row" OFF
    // on the Report (otherwise Frappe adds a second, fixed Total row from the server).
    // (Frappe itself writes the word "Total" in the first column.)
    get_datatable_options: function (options) {
        options.showTotalRow = true;
        return options;
    },

    onload: function (report) {
        // Remove any previously attached handler to avoid duplicates on refresh
        $(document).off("click.ir_detail_btn");

        setup_prepared_report_loader(report);
        // Use document-level delegation — survives DataTable re-renders
        $(document).on("click.ir_detail_btn", ".ir-detail-btn", function () {
            const f = report.get_values ? report.get_values() : {};
            frappe_show_ir_detail_dialog(
                $(this).data("employee"),
                $(this).data("empname"),
                $(this).data("material"),
                f.to_date
            );
        });
    },
};


function _link(route, name) {
    if (!name) return "";
    const e = frappe.utils.escape_html(name);
    return `<a href="/app/${route}/${encodeURIComponent(name)}" target="_blank">${e}</a>`;
}

function _n(v) { return flt(v, 3).toFixed(3); }

window.frappe_show_ir_detail_dialog = function (employee, empname, material, to_date) {
    if (!employee || !material) {
        frappe.msgprint(__("Employee / Material not found on button."));
        return;
    }

    frappe.call({
        method: "gke_customization.gke_catalog.report.employee_material_stock_in_hand.employee_material_stock_in_hand.get_employee_details",
        args: { employee, material, to_date: to_date || null },
        freeze: true,
        freeze_message: __("Loading details…"),
        callback: function (r) {
            if (r.exc || !r.message) {
                frappe.msgprint(__("Error fetching details. Check console for more info."));
                return;
            }
            const { rows, totals } = r.message;
            const esc = frappe.utils.escape_html;
            const th = (l, right) => `<th ${right ? 'style="text-align:right"' : ""}>${l}</th>`;
            const head = "position:sticky; top:0; background:var(--subtle-fg); color:var(--text-color); z-index:1;";
            const tbl = "margin:0; font-size:12px; color:var(--text-color); background:transparent;";
            const num = (v, color) => `<td style="text-align:right;white-space:nowrap${color ? ";color:" + color : ""}">${flt(v) ? _n(v) : "-"}</td>`;

            const ids = (list) => (list || []).map(x =>
                `${_link(String(x.id).startsWith("EMP-IR") ? "employee-ir" : "stock-entry", x.id)} <small>(${_n(x.qty)})</small>`).join("<br>");
            const body = rows.map(t => `
                <tr>
                    <td>${t.pmo ? _link("parent-manufacturing-order", t.pmo) : "-"}${t.pmo_item ? "<br><small>" + esc(t.pmo_item) + "</small>" : ""}</td>
                    <td>${esc(t.mwo || "-")}${t.mop ? "<br><small>" + esc(t.mop) + "</small>" : ""}</td>
                    <td>${t.issue_id ? _link(t.is_ir ? "employee-ir" : "stock-entry", t.issue_id) + "<br><small>" + esc(t.date || "") + "</small>" : "<small>" + __("No matching issue") + "</small>"}</td>
                    ${num(t.issued, "#2da44e")}
                    <td>${ids(t.recv_ids)}</td>
                    ${num(t.received, "#4493f8")}
                    <td>${ids(t.loss_ids)}</td>
                    ${num(t.loss, "#f85149")}
                    <td style="text-align:right;font-weight:bold;white-space:nowrap">${_n(t.pending)} ${esc(t.uom || "")}</td>
                </tr>`).join("");

            const html = `
                <div style="margin-bottom:10px;font-size:13px;color:var(--text-color)">
                    ${__("Issued")} <b>${_n(totals.issued)}</b> &minus;
                    ${__("Received")} <b>${_n(totals.received)}</b> &minus;
                    ${__("Loss")} <b>${_n(totals.loss)}</b> =
                    ${__("Pending")} <b>${_n(totals.pending)}</b>
                </div>
                <div style="overflow:auto; max-height:65vh;">
                    <table class="table table-bordered table-condensed" style="${tbl}">
                        <thead style="${head}"><tr>
                            ${th(__("PMO / Item"))}${th(__("MWO / MOP"))}${th(__("Issue ID"))}${th(__("Issued"), 1)}
                            ${th(__("Receive ID"))}${th(__("Received"), 1)}
                            ${th(__("Loss ID"))}${th(__("Loss"), 1)}${th(__("Pending"), 1)}
                        </tr></thead>
                        <tbody>${body}</tbody>
                    </table>
                </div>`;

            const d = new frappe.ui.Dialog({
                title: __("{0} — {1} ({2})", [material, empname || "", employee]),
                fields: [{ fieldtype: "HTML", fieldname: "detail_html" }],
                size: "extra-large",
            });
            d.fields_dict.detail_html.$wrapper.html(html);
            d.show();
        },
    });
};

// Report Loader Function
const Report_Name = "Employee Material Stock In Hand"; // change the Report Name as per the Report you want to update

function setup_prepared_report_loader(report) {
    // the query report view object is shared across reports, so wrap only once
    if (report._stock_loader_ready) return;
    report._stock_loader_ready = true;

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
        if (this.report_name === Report_Name && this._stock_loading) {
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
        if (report._stock_loading && data && data.name === report._stock_loading) {
            stop_prepared_report_loader(report, "Completed");
        }
    });
}

function start_prepared_report_loader(report, prepared_report_name) {
    report._stock_loading = prepared_report_name;
    show_prepared_report_overlay(report);

    clearInterval(report._stock_poll);
    report._stock_poll = setInterval(() => {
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
    if (!report._stock_loading) return;
    clearInterval(report._stock_poll);
    report._stock_loading = null;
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
    $main.find(".stock-report-loader").remove();
    $main.css("position", "relative");
    $main.append(`
        <div class="stock-report-loader"
             style="position:absolute; inset:0; z-index:10; min-height:300px;
                    display:flex; flex-direction:column; align-items:center; justify-content:center;
                    background:var(--bg-color); opacity:0.95;">
            <style>
                @keyframes stock-report-spin { to { transform: rotate(360deg); } }
            </style>
            <div style="width:48px; height:48px; border-radius:50%;
                        border:4px solid var(--gray-300); border-top-color:var(--primary);
                        animation:stock-report-spin 0.8s linear infinite;"></div>
            <div style="margin-top:15px; font-size:14px; color:var(--text-muted);">
                ${__("Generating report, please wait...")}
            </div>
        </div>
    `);
    report.page.btn_primary && report.page.btn_primary.prop("disabled", true);
    report.page.btn_secondary && report.page.btn_secondary.prop("disabled", true);
}

function hide_prepared_report_overlay(report) {
    report.page.main.find(".stock-report-loader").remove();
    report.page.btn_primary && report.page.btn_primary.prop("disabled", false);
    report.page.btn_secondary && report.page.btn_secondary.prop("disabled", false);
}
