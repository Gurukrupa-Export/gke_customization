// Employee Work Order Issue Receive - JavaScript File
// File: employee_work_order_issue_receive.js

frappe.query_reports["Employee Work Order Issue Receive"] = {
    "filters": [
        // {
        //     "fieldname": "branch",
        //     "label": __("Branch"),
        //     "fieldtype": "Link",
        //     "options": "Branch",
        //     "get_query": function() {
        //         return {
        //             "filters": {
        //                 "company": frappe.query_report.get_filter_value("company")
        //             }
        //         }
        //     }
        // },
        {
            "fieldname": "manufacturer",
            "label": __("Manufacturer"),
            "fieldtype": "Link",
            "options": "Manufacturer"
        },
        {
            "fieldname": "department",
            "label": __("Department"),
            "fieldtype": "Link",
            "options": "Department",
            "read_only": !(frappe.user.has_role("System Manager") || frappe.session.user === "Administrator"),
            "on_change": function() {
                // Clear operation and employee when department changes
                frappe.query_report.set_filter_value("operation", "");
                frappe.query_report.set_filter_value("employee_id", "");
            }
        },
        {
            "fieldname": "operation",
            "label": __("Operation"),
            "fieldtype": "Link",
            "options": "Department Operation",
            "get_query": function() {
                var department = frappe.query_report.get_filter_value("department");

                var filters = {
                    "docstatus": ["!=", 2]
                };

                if (department) {
                    filters["department"] = department;
                }

                return {
                    "filters": filters
                }
            },
            "on_change": function() {
                // Clear employee when operation changes
                frappe.query_report.set_filter_value("employee_id", "");
            }
        },
        {
            "fieldname": "employee_id",
            "label": __("Employee"),
            "fieldtype": "Link",
            "options": "Employee",
            "get_query": function() {
                var department = frappe.query_report.get_filter_value("department");
                var operation = frappe.query_report.get_filter_value("operation");

                // If operation is selected, use custom query
                if (operation && operation !== "") {
                    return {
                        "query": "gke_customization.gke_catalog.report.employee_work_order_issue_receive.employee_work_order_issue_receive.get_employees_by_operation",
                        "filters": {
                            "department": department,
                            "operation": operation
                        }
                    }
                }

                // Otherwise, use standard filters
                var filters = {
                    "status": "Active"
                };

                if (department) {
                    filters["department"] = department;
                }

                return {
                    "filters": filters
                }
            }
        }

    ],

    "get_datatable_options": function(options) {
        // Frappe also calls this with {} while formatting total cells - leave that untouched
        if (!options.hooks) {
            return options;
        }

        // Total row: show unique PMO count instead of the standard sum
        options.hooks.columnTotal = function(values, column, type) {
            if (column.column.fieldname === "pmo") {
                return new Set(values.filter(Boolean)).size;
            }
            return frappe.utils.report_column_total(values, column, type);
        };
        return options;
    },

    "formatter": function(value, row, column, data, default_formatter) {
        // Total row has no data - render the PMO count as plain text, not a link
        if (column.fieldname === "pmo" && !data) {
            return `<b>${value ?? ""}</b>`;
        }
        return default_formatter(value, row, column, data);
    },

    "onload": function(report) {
        // Pre-select the Department from the user's Employee record
        frappe.call({
            method: "gke_customization.gke_catalog.report.employee_work_order_issue_receive.employee_work_order_issue_receive.get_default_department",
            callback: function(r) {
                if (r.message) {
                    frappe.query_report.set_filter_value("department", r.message);
                }
            }
        });
    }
};
