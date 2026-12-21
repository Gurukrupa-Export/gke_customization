// Copyright (c) 2026, Gurukrupa Export and contributors
// For license information, please see license.txt

frappe.query_reports["Department Workorder IR"] = {
    //these 3 lines are required to make the report a "tree" report, with collapsible rows
    tree: true,
    name_field: "department_ir",
    initial_depth: 1,

    onload: function(report) {
        init_user_dept_permissions(report);
        show_missing_filters_by_name(report);
    },
    
    formatter: function (value, row, column, data, default_formatter) {
        const count_fields = ["manufacturing_work_order", "parent_manufacturing_order"];
        const num_fields = ["metal_wt", "finding_wt", "dia_wt", "gemstone_wt", "other_wt", "gross_wt", "pcs"];
        const is_total = data && data.jangad_total;

        if (is_total && count_fields.includes(column.fieldname)) {
            value = value ? frappe.utils.escape_html(value) : "";
        } else if (is_total && num_fields.includes(column.fieldname)) {
            // parent rows keep their subtotal in <field>_sub
            value = default_formatter(data[column.fieldname + "_sub"], row, column, data);
        } else {
            value = default_formatter(value, row, column, data);
        }

        if (is_total) {
            value = `<div style="
                font-weight: 700;
                background-color: rgba(206, 205, 200, 0.3);
                border-top: 1px solid rgba(116, 116, 114, 0.8);
                border-bottom: 1px solid rgba(21, 21, 21, 0.8);
                margin: -6px -10px;
                padding: 6px 10px;
                min-height: 100%;
            ">${value || "&nbsp;"}</div>`;
        }
        return value;
    }, 

    get_datatable_options(options) {
        const unique_count_fields = ["manufacturing_work_order", "parent_manufacturing_order"];

        options.showTotalRow = true;   // Frappe disables this for tree reports

        options.hooks = options.hooks || {};
        options.hooks.columnTotal = function (values, column, type) {
            const fieldname = column.column.fieldname;

            // use all detail rows, whether the tree is collapsed or not
            const detail_rows = (frappe.query_report.data || []).filter(
                (r) => !r.jangad_total
            );
            const all_values = detail_rows.map((r) => r[fieldname]);

            if (unique_count_fields.includes(fieldname)) {
                const unique_values = new Set(
                    all_values.filter((v) => v !== null && v !== undefined && v !== "")
                );
                return unique_values.size ? String(unique_values.size) : "";
            }
            return frappe.utils.report_column_total(all_values, column, type);
        };

        return options;
    },

    filters: [
        {
            fieldname: "department_ir",
            label: __("Department IR"),
            fieldtype: "Link",
            options: "Department IR",
            reqd: 0
        },
        {
            fieldname: "company",
            label: __("Company"),
            fieldtype: "Link",
            options: "Company",
            reqd: 0,
            default: frappe.defaults.get_user_default("Company")
        },
        // {
        //     fieldname: "branch",
        //     label: __("Branch"),
        //     fieldtype: "Link",
        //     options: "Branch",
        //     reqd: 0,
        //     hidden: 1, // Department IR has no "branch" field in this app; kept for other apps where it exists
        //     get_query: function() {
        //         return {
        //             filters: {
        //                 company: frappe.query_report.get_filter_value("company")
        //             }
        //         };
        //     }
        // },
        {
            fieldname: "status",
            label: __("Status"),
            fieldtype: "Select",
            options: "\nIssue\nReceive",
            reqd: 1,
            on_change: function() {
                apply_status_department_restriction(frappe.query_report);
            }
        },
        {
            fieldname: "from_dept",
            label: __("From Dept."),
            fieldtype: "Link",
            options: "Department",
            reqd: 0,
            get_query: function() {
                let company = frappe.query_report.get_filter_value("company");
                let filters = {};
                if (company) {
                    filters.company = company;
                }
                return { filters: filters };
            }
        },
        // {
        //     fieldname: "from_manager",
        //     label: __("From Manager"),
        //     fieldtype: "Link",
        //     options: "Employee",
        //     reqd: 0
        // },
        {
            fieldname: "to_dept",
            label: __("To Dept."),
            fieldtype: "Link",
            options: "Department",
            reqd: 0,
            get_query: function() {
                let company = frappe.query_report.get_filter_value("company");
                let filters = {};
                if (company) {
                    filters.company = company;
                }
                return { filters: filters };
            }
        },
        // {
        //     fieldname: "to_manager",
        //     label: __("To Manager"),
        //     fieldtype: "Link",
        //     options: "Employee",
        //     reqd: 0
        // },
        {
            fieldname: "item_code",
            label: __("Item Code"),
            fieldtype: "Link",
            options: "Item",
            reqd: 0
        },
        // {
        //     fieldname: "sample_no",
        //     label: __("Sample No"),
        //     fieldtype: "Link",
        //     options: "Item",
        //     reqd: 0,
        //     get_query: function() {
        //         return {
        //             filters: {
        //                 has_variants: 1
        //             }
        //         };
        //     }
        // },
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
            fieldname: "from_date",
            label: __("From"),
            fieldtype: "Date",
            reqd: 1,
            default: frappe.datetime.month_start()
        },
        {
            fieldname: "to_date",
            label: __("To"),
            fieldtype: "Date",
            reqd: 1,
            default: frappe.datetime.month_end()
        }
    ],
};

const MANAGEMENT_ROLES = [
    "Director",
    "CEO",
    "System Manager",
    "Branch Manager",
    "Department Manager"
];

function is_management_user() {
    const roles = frappe.user_roles || [];
    return roles.some(role => MANAGEMENT_ROLES.includes(role));
}

function show_missing_filters_by_name(report) {
    const original_get_filter_values = report.get_filter_values.bind(report);

    report.get_filter_values = function(raise) {
        if (raise) {
            const mandatory = report.filters.filter(f => f.df.reqd || f.df.mandatory);
            const missing_mandatory = mandatory.filter(f => !f.get_value());

            if (missing_mandatory.length > 0) {
                const labels = missing_mandatory.map(f => __(f.df.label)).join(", ");
                const message = __("Please set the following mandatory filter(s): {0}", [labels]);

                report.hide_loading_screen();
                report.toggle_message(raise, message);
                throw "Filter missing";
            }
        }

        return original_get_filter_values(raise);
    };
}

function init_user_dept_permissions(report) {

    const is_management = is_management_user();
    report._is_management = is_management;

    if (!is_management) {
        const status_filter = report.get_filter("status");
        if (status_filter) {
            status_filter.df.options = "Issue\nReceive";
            status_filter.refresh();
        }
    }

    frappe.call({
        method: "frappe.client.get_value",
        args: {
            doctype: "Employee",
            filters: {
                user_id: frappe.session.user
            },
            fieldname: ["company", "department"]
        },
        callback(r) {
            if (!r.message) return;

            report._user_department = r.message.department;

            if (r.message.company && report.get_filter("company")) {
                report.set_filter_value("company", r.message.company);
            }

            apply_status_department_restriction(report);

            report.refresh();
        }
    });
}

function apply_status_department_restriction(report) {
    if (!report) return;

    const user_department = report._user_department;
    if (!user_department) return;

    const is_management = report._is_management;
    const status = report.get_filter_value("status");
    const from_dept_filter = report.get_filter("from_dept");
    const to_dept_filter = report.get_filter("to_dept");

    if (!from_dept_filter || !to_dept_filter) return;

    if (!is_management) {
        from_dept_filter.df.read_only = 0;
        to_dept_filter.df.read_only = 0;
    }

    if (status === "Issue") {
        report.set_filter_value("from_dept", user_department);
        if (!is_management) {
            from_dept_filter.df.read_only = 1;
        }
    } else if (status === "Receive") {
        report.set_filter_value("to_dept", user_department);
        if (!is_management) {
            to_dept_filter.df.read_only = 1;
        }
    }

    from_dept_filter.refresh();
    to_dept_filter.refresh();
}