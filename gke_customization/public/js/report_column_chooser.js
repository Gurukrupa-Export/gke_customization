frappe.provide("frappe.ui");

frappe.ui.ReportColumnChooser = class ReportColumnChooser {
    constructor() {
        this.state_by_report = {};
        this.drag_start_y = null;
        this.dragged_header = null;

        document.addEventListener("mousedown", this.onMouseDown.bind(this), true);
        window.addEventListener("mouseup", this.onMouseUp.bind(this), true);
        document.addEventListener("contextmenu", this.onContextMenu.bind(this), true);
    }

    getReport() {
        return frappe.query_report;
    }

    getDataTable() {
        let rep = this.getReport();
        return rep && (rep.datatable || rep.table);
    }

    getHeaderElement(target) {
        let el = target && target.nodeType === 3 ? target.parentElement : target;
        if (!el || !el.closest) return null;
        return el.closest(".dt-cell--header, .dt-header, .frappe-datatable thead th, .report-wrapper thead th");
    }

    getColKey(col, idx) {
        return String(col.fieldname || col.id || col.label || col.name || idx);
    }

    getReportState() {
        let rep = this.getReport();
        let dt = this.getDataTable();
        if (!rep || !rep.report_name) return null;

        let name = rep.report_name;
        let live_cols = [];

        if (Array.isArray(rep.columns) && rep.columns.length) {
            live_cols = rep.columns.filter(c => c && (c.fieldname || c.id || c.label));
        } else if (dt && dt.datamanager && Array.isArray(dt.datamanager.columns)) {
            live_cols = dt.datamanager.columns.filter(c => c && c.id !== "_rowIndex" && (c.fieldname || c.id || c.name || c.label));
        }

        if (live_cols.length) {
            let prev = this.state_by_report[name];
            if (!prev || live_cols.length > prev.all_columns.length) {
                let normalized = live_cols.map((c, idx) => ({
                    ...c,
                    _chooser_key: this.getColKey(c, idx)
                }));
                this.state_by_report[name] = {
                    all_columns: normalized,
                    visible_keys: normalized.map(c => c._chooser_key)
                };
            }
        }

        return this.state_by_report[name] || null;
    }

    onMouseDown(e) {
        if (e.button !== 0) return;
        let el = e.target && e.target.nodeType === 3 ? e.target.parentElement : e.target;
        let header_cell = el && el.closest && el.closest(".dt-cell--header, thead th");
        if (!header_cell) return;
        this.drag_start_y = e.clientY;
        this.dragged_header = header_cell;
    }

    onMouseUp(e) {
        if (this.drag_start_y === null || !this.dragged_header) return;
        let delta_y = this.drag_start_y - e.clientY;
        let header_el = this.dragged_header;
        this.drag_start_y = null;
        this.dragged_header = null;

        if (delta_y <= 30) return;

        let dt = this.getDataTable();
        let state = this.getReportState();
        if (!dt || !state) return;

        let col_idx = parseInt(header_el.getAttribute("data-col-index"), 10);
        let dt_col = !isNaN(col_idx) && dt.datamanager ? dt.datamanager.getColumn(col_idx) : null;
        let header_text = (header_el.innerText || header_el.textContent || "").trim().toLowerCase();

        let matched = state.all_columns.find(c => {
            let lbl = __(c.label || c.name || c.fieldname || "").trim().toLowerCase();
            let raw = (c.label || c.name || "").trim().toLowerCase();
            if (dt_col) {
                if (c.fieldname && c.fieldname === dt_col.fieldname) return true;
                if (c.id && c.id === dt_col.id) return true;
            }
            return header_text && (lbl === header_text || raw === header_text);
        });

        if (!matched) return;

        if (state.visible_keys.length <= 1) {
            frappe.show_alert({
                message: __("At least one column must remain visible."),
                indicator: "orange"
            });
            return;
        }

        state.visible_keys = state.visible_keys.filter(k => k !== matched._chooser_key);
        this.applyColumns(state);

        frappe.show_alert({
            message: __("Column '{0}' hidden. Right-click header to restore.", [__(matched.label || matched.name || matched._chooser_key)]),
            indicator: "blue"
        });
    }

    onContextMenu(e) {
        let rep = this.getReport();
        if (!rep || !rep.report_name) return;

        let header = this.getHeaderElement(e.target);
        if (!header) return;

        e.preventDefault();
        e.stopPropagation();

        let state = this.getReportState();
        if (!state || !state.all_columns.length) {
            frappe.show_alert({ message: __("No columns available for this report."), indicator: "orange" });
            return;
        }

        let d = new frappe.ui.Dialog({
            title: __("Column Chooser"),
            fields: [
                {
                    fieldtype: "HTML",
                    fieldname: "chooser_html"
                }
            ],
            primary_action_label: __("Apply"),
            primary_action: () => {
                let selected = [];
                d.$wrapper.find(".col-chooser-cb:checked").each(function () {
                    selected.push($(this).attr("data-col-key"));
                });

                if (!selected.length) {
                    frappe.msgprint(__("Please select at least one column."));
                    return;
                }

                state.visible_keys = selected;
                this.applyColumns(state);
                d.hide();
            }
        });

        let checkboxes_html = state.all_columns.map(col => {
            let key = col._chooser_key;
            let label = frappe.utils.escape_html(__(col.label || col.name || key));
            let checked_attr = state.visible_keys.includes(key) ? "checked" : "";
            return `
                <div class="checkbox col-chooser-item" data-label="${label.toLowerCase()}" data-key="${frappe.utils.escape_html(key.toLowerCase())}" style="margin: 8px 0;">
                    <label style="display: flex; align-items: center; gap: 8px; cursor: pointer; font-weight: normal;">
                        <input type="checkbox" class="col-chooser-cb" data-col-key="${frappe.utils.escape_html(key)}" ${checked_attr} style="margin: 0;" />
                        <span>${label}</span>
                    </label>
                </div>
            `;
        }).join("");

        let container_html = `
            <div style="margin-bottom: 12px; padding-bottom: 10px; border-bottom: 1px solid var(--border-color, #d1d8dd);">
                <input type="text" class="form-control col-chooser-search" placeholder="${__("Search column...")}" autocomplete="off" />
            </div>
            <div style="max-height: 360px; overflow-y: auto; padding-right: 4px;">
                ${checkboxes_html}
            </div>
        `;

        d.fields_dict.chooser_html.$wrapper.html(container_html);

        let $search = d.fields_dict.chooser_html.$wrapper.find(".col-chooser-search");
        $search.on("input", function () {
            let q = ($(this).val() || "").toLowerCase().trim();
            d.fields_dict.chooser_html.$wrapper.find(".col-chooser-item").each(function () {
                let lbl = $(this).attr("data-label") || "";
                let key = $(this).attr("data-key") || "";
                $(this).toggle(!q || lbl.includes(q) || key.includes(q));
            });
        });

        d.show();
        setTimeout(() => $search.focus(), 100);
    }

    applyColumns(state) {
        let rep = this.getReport();
        let dt = this.getDataTable();
        if (!dt) return;

        let filtered = state.all_columns.filter(col =>
            state.visible_keys.includes(col._chooser_key)
        );
        let data = (rep && rep.data) || (dt.datamanager && dt.datamanager.data) || [];
        dt.refresh(data, filtered);
    }
};

frappe.ui.report_column_chooser = frappe.ui.ReportColumnChooser;

if (!window._global_report_col_chooser) {
    window._global_report_col_chooser = new frappe.ui.ReportColumnChooser();
}
