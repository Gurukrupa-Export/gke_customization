// Copyright (c) 2024, Gurukrupa Export and contributors
// For license information, please see license.txt
const OT_MANAGER_ROLES = ["GK MFG Department HOD", "Manufacturer HOD"];
const OT_HR_ROLES = ["GK HR Hod", "HR Manager", "GK HR"];
const OT_SEARCH_STATES = ["Approved", "Verify OT", "Update OT"];
const OT_HR_EDIT_STATES = ["Approved", "Update OT"];

function has_any_ot_role(roles) {
    return frappe.user.has_role("System Manager") || roles.some(role => frappe.user.has_role(role));
}

frappe.ui.form.on("OT Request", {
    refresh(frm) {
        frm.add_custom_button(__("Get Employees"), function () {
            frappe.call({
                method: "gke_customization.gke_hrms.doctype.ot_request.ot_request.fill_employee_details",
                args: {
                    gender: frm.doc.gender || null,
                    department_head: frm.doc.department_head,
                    branch: frm.doc.branch,
                },
                callback: function (r) {
                    if (!r.exc) {
                        frm.clear_table("order_request");
                        (r.message || []).forEach(emp => {
                            frm.add_child("order_request", {
                                employee_id: emp.name,
                                employee_name: emp.employee_name,
                                ot_hours: frm.doc.ot_hours || "",
                                reason_for_ot: frm.doc.reason_for_ot || "",
                            });
                        });
                        frm.refresh_field("order_request");
                    }
                },
            });
        }).toggleClass("btn-second", !(frm.doc.employees || []).length);

        add_ot_search_button(frm);
        lock_ot_grids(frm);
    },

    ot_hours: function (frm) {
        update_fields_in_child_table(frm, "ot_hours");
    },

    reason_for_ot(frm) {
        update_fields_in_child_table(frm, "reason_for_ot");
        if (frm.doc.order_request && frm.doc.order_request.length > 0) {
            let remark_to_set = null;
            frm.doc.order_request.forEach(row => {
                if (row.reason_for_ot) {
                    remark_to_set = row.reason_for_ot;
                }
            });
            if (remark_to_set) {
                frm.doc.order_request.forEach(row => {
                    row.reason_for_ot = remark_to_set;
                });
                frm.refresh_field("order_request");
            }
        }
    },

    allow(frm) {
        set_allow_in_ot_details(frm);
    },
});

function update_fields_in_child_table(frm, fieldname) {
    (frm.doc.order_request || []).forEach(d => {
        d[fieldname] = frm.doc[fieldname];
    });
    frm.refresh_field("order_request");
}

function set_allow_in_ot_details(frm) {
    (frm.doc.ot_details || []).forEach(d => {
        d.allow = frm.doc.allow;
    });
    frm.refresh_field("ot_details");
}

function add_ot_search_button(frm) {
    if (frm.doc.docstatus !== 1 || !OT_SEARCH_STATES.includes(frm.doc.workflow_state)) return;
    if (!has_any_ot_role(OT_MANAGER_ROLES.concat(OT_HR_ROLES))) return;

    frm.add_custom_button(__("Search"), () => {
        if (frm.is_dirty()) {
            frappe.msgprint(__("Please save the document before continuing."));
            return;
        }
        frm.call({ method: "get_ot_details", doc: frm.doc, freeze: true }).then(() => frm.reload_doc());
    });
}

function lock_ot_grids(frm) {
    const lock_rows = frm.doc.docstatus === 1
        && (!has_any_ot_role(OT_HR_ROLES) || !OT_HR_EDIT_STATES.includes(frm.doc.workflow_state));
    ["order_request", "ot_details"].forEach(fieldname => {
        const grid = frm.fields_dict[fieldname] && frm.fields_dict[fieldname].grid;
        if (!grid) return;
        grid.cannot_add_rows = lock_rows;
        grid.cannot_delete_rows = lock_rows;
        frm.set_df_property(fieldname, "cannot_add_rows", lock_rows ? 1 : 0);
        frm.set_df_property(fieldname, "cannot_delete_rows", lock_rows ? 1 : 0);
        grid.refresh();
    });
}

frappe.ui.form.on("Overtime Request Details", {
    enable_ot_duration(frm, cdt, cdn) {
        const row = locals[cdt][cdn];

        if (!row.enable_ot_duration) {
            frappe.model.set_value(cdt, cdn, "work_start_date", null);
            frappe.model.set_value(cdt, cdn, "work_end_date", null);
            frappe.model.set_value(cdt, cdn, "ot_hours", frm.doc.ot_hours);
            return;
        }

        calculate_ot_hours(cdt, cdn);
    },

    work_start_date(frm, cdt, cdn) {
        calculate_ot_hours(cdt, cdn);
    },

    work_end_date(frm, cdt, cdn) {
        calculate_ot_hours(cdt, cdn);
    },
});

function calculate_ot_hours(cdt, cdn) {
    const row = locals[cdt][cdn];
    frappe.model.set_value(cdt, cdn, "ot_hours", null);

    if (!row.enable_ot_duration) return;
    if (!row.work_start_date || !row.work_end_date) return;

    const start = moment(row.work_start_date);
    const end = moment(row.work_end_date);
    if (!end.isAfter(start)) return;

    frappe.model.set_value(cdt, cdn, "ot_hours", seconds_to_time(end.diff(start, "seconds")));
}

function time_to_seconds(time_value) {
    if (!time_value) return 0;
    const [hours, minutes, seconds] = time_value.split(":").map(Number);
    return hours * 3600 + (minutes || 0) * 60 + (seconds || 0);
}

function seconds_to_time(total_seconds) {
    const pad = (value) => String(value).padStart(2, "0");
    return `${pad(Math.floor(total_seconds / 3600))}:${pad(Math.floor((total_seconds % 3600) / 60))}:${pad(total_seconds % 60)}`;
}

frappe.ui.form.on("OT Details", {
    allow(frm, cdt, cdn) {
        if (frm.doctype !== "OT Request") return;
        const row = locals[cdt][cdn];
        if (!row.allow && row.attn_ot_hrs) {
            frappe.model.set_value(cdt, cdn, "allowed_ot", row.attn_ot_hrs);
        }
    },

    allowed_ot(frm, cdt, cdn) {
        if (frm.doctype !== "OT Request") return;
        const row = locals[cdt][cdn];
        if (is_remote_ot_row(row) || row.allow_excess_ot || !row.attn_ot_hrs) return;

        if (time_to_seconds(row.allowed_ot) > time_to_seconds(row.attn_ot_hrs) || !row.allow || !row.allowed_ot) {
            frappe.model.set_value(cdt, cdn, "allowed_ot", row.attn_ot_hrs);
        }
    },

    from_time(frm, cdt, cdn) {
        set_allowed_ot_from_time_range(frm, cdt, cdn);
    },

    to_time(frm, cdt, cdn) {
        set_allowed_ot_from_time_range(frm, cdt, cdn);
    },
});

function is_remote_ot_row(row) {
    return ["WFH", "OD"].includes(row.work_location);
}

function set_allowed_ot_from_time_range(frm, cdt, cdn) {
    if (frm.doctype !== "OT Request") return;
    const row = locals[cdt][cdn];
    if (!is_remote_ot_row(row) || !row.from_time || !row.to_time) return;

    const duration_seconds = moment(row.to_time).diff(moment(row.from_time), "seconds");
    if (duration_seconds <= 0) {
        frappe.msgprint(__("Row {0}: To Time must be after From Time.", [row.idx]));
        return;
    }
    frappe.model.set_value(cdt, cdn, "allowed_ot", seconds_to_time(duration_seconds));
}
