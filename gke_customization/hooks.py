app_name = "gke_customization"
app_title = "Gke Customization"
app_publisher = "Gurukrupa Export"
app_description = "App made for gurukrupa's internal development team"
app_email = "vishal@gurukrupaexport.in"
app_license = "MIT"

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/gke_customization/css/gke_customization.css"
# app_include_js = "/assets/gke_customization/js/gke_customization.js"

# include js, css files in header of web template
# web_include_css = "/assets/gke_customization/css/gke_customization.css"
# web_include_js = "/assets/gke_customization/js/gke_customization.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "gke_customization/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
doctype_js = {
    "Quotation": "public/js/doctype_js/quotation.js",
    "Employee Onboarding": "public/js/doctype_js/employee_onboarding.js",
    "Payment Entry": "public/js/doctype_js/payment_entry.js",
    "Stock Entry": "public/js/doctype_js/stock_entry.js",
    "Payroll Entry": "public/js/doctype_js/payroll_entry.js",
}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# "Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# "methods": "gke_customization.utils.jinja_methods",
# "filters": "gke_customization.utils.jinja_filters"
# }
jinja = {
    "methods": ["gke_customization.gke_hrms.utils.get_account_total_summary_for_print"]
}
# Installation
# ------------

# before_install = "gke_customization.install.before_install"
# after_install = "gke_customization.install.after_install"

# Uninstallation
# ------------

# before_uninstall = "gke_customization.uninstall.before_uninstall"
# after_uninstall = "gke_customization.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "gke_customization.utils.before_app_install"
# after_app_install = "gke_customization.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "gke_customization.utils.before_app_uninstall"
# after_app_uninstall = "gke_customization.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "gke_customization.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

permission_query_conditions = {
    "Attendance Request": "gke_customization.gke_hrms.doc_events.attendance_request.get_permission_query_conditions",
    "Leave Application": "gke_customization.gke_hrms.doc_events.leave_application.get_permission_query_conditions",
}

# permission_query_conditions = {
# "Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
has_permission = {
    "Task": "gke_customization.gke_order_forms.doc_events.task.has_permission",
}

# DocType Class
# ---------------
# Override standard doctype classes

override_doctype_class = {
    "Employee Incentive": "gke_customization.overrides.employee_incentive.CustomEmployeeIncentive",
    "Employee Checkin": "gke_customization.overrides.employee_checkin.CustomEmployeeCheckin",
    "Job Requisition": "gke_customization.overrides.job_requisition.CustomJobRequisition",
    "Payroll Entry": "gke_customization.overrides.payroll_entry.CustomPayrollEntry",
    "Timesheet": "gke_customization.overrides.timesheet.CustomTimesheet",
    "Salary Structure Assignment": "gke_customization.overrides.salary_structure_assignment.CustomSalaryStructureAssignment",
    "Shift Type": "gke_customization.overrides.shift_type.CustomShiftType",
    #   "Parent Manufacturing Order": "gke_customization.overrides.parent_manufacturing_order.CustomParentManufacturingOrder"
}

# Document Events
# ---------------
# Hook on document methods and events

# doc_events = {
# 	"Batch": {
# 		"validate": "gke_customization.gke_catalog.doc_events.qr_code.validate",
# 	}
# }

# Scheduled Tasks
# ---------------

# scheduler_events = {

# 	"all": [
# 		"gke_customization.gke_customization.gke_hrms.doc_events.user.test_uesr"
# 	],
# }

scheduler_events = {
    "daily": [
        "gke_customization.gke_hrms.utils.check_sadwitch_rule",
        "gke_customization.gke_hrms.doc_events.leave_allocation.get_earned_leave_allocation",
        "gke_customization.gke_hrms.doc_events.leave_allocation.infirmary_leave_allocation",
        "gke_customization.gke_hrms.doc_events.leave_allocation.compOff_leave_allocation",
    ],
    "cron": {
        # Offset from :00 so these do not start together with the hourly HRMS jobs.
        "10 * * * *": [
            "gke_customization.gke_hrms.sync_checkin.sync_biometric_checkins"  # new script for Sync biometric checkins
        ],
        # Catches what the save hooks could not: an edit made while KGGK was down, a job lost
        # to a worker restart, a record changed by a patch or a bulk import. Reads and
        # enqueues only, and does nothing at all unless "Hourly Change Check" is ticked.
        # A Cron frequency runs on the default queue, so this entry only enqueues the job on
        # the long queue.
        "40 * * * *": [
            "gke_customization.gke_order_forms.doc_events.kggk_sync.enqueue_reconcile_changes"
        ],
        # Sweeping stranded sync runs is deliberately NOT on `hourly_long`. A run is usually
        # stranded because the long queue is wedged or a worker died, and a reaper queued
        # behind that jam cannot clear it. Frappe puts a Cron frequency on the `default`
        # queue, so this one still runs when `long` is stuck.
        "*/10 * * * *": [
            "gke_customization.gke_order_forms.doc_events.kggk_sync.reap_stale_runs"
        ],
        "0 3 * * *": [
            "gke_customization.gke_hrms.punch_pairing.run_nightly_punch_reconciliation",
        ],
        "0 4 * * *": [
            "gke_customization.overrides.shift_type.process_full_absent_reconciliation",
        ],
        "5 8 * * *": [
            "gke_customization.gke_hrms.attendance_flags.flag_recent_attendances"
        ],
        "0 6 * * *": [
            "gurukrupa_biometric.gurukrupa_biometric.doc_events.employee_checkin.set_skip_attendance_check"
        ],
        "10 9 * * *": [
            "gke_customization.gke_price_list.doctype.gold_rates.gold_rates.run_gold_rate_scheduler"
        ],
        # "0 15 * * *": [
        #     "gke_customization.gke_price_list.doctype.gold_rates.gold_rates.run_gold_rate_scheduler"
        # ],
        # "0 23 * * *": [
        #     "gke_customization.gke_price_list.doctype.gold_rates.gold_rates.run_gold_rate_scheduler"
        # ],
        "30 10 * * *": [
            "gke_customization.gke_hrms.report.department_wise_daily_present_report.department_wise_daily_present_report.send_morning_present_report"
        ],
        "30 8 * * *": [
            "gke_customization.gke_hrms.report.department_wise_daily_attendance.department_wise_daily_attendance.send_daily_attendance_report"
        ],
    },
}

# Testing
# -------

# payroll/withholding tests need the hrms test fixtures (_Test Company), on dev sites too
# before_tests = "gke_customization.install.before_tests"
# Overriding Methods
# ------------------------------
#
override_whitelisted_methods = {
    "hrms.hr.doctype.job_offer.job_offer.make_employee": "gke_customization.gke_hrms.doc_events.job_offer.make_employee",
    "erpnext.selling.doctype.sales_order.sales_order.make_delivery_note": "gke_customization.gke_customization.doc_events.sales_order.make_delivery_note",
    "erpnext.selling.doctype.delivery_note.delivery_note.make_sales_invoice": "gke_customization.gke_customization.doc_events.delivery_note.make_sales_invoice",
    "hrms.hr.doctype.employee_attendance_tool.employee_attendance_tool.mark_employee_attendance": "gke_customization.gke_hrms.api.attendance_tool.mark_employee_attendance",
    "employee_checkin": "gke_customization.gke_hrms.api.employee_checkin.get_employee_checkin_summary",
}
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
override_doctype_dashboards = {
    "Project": "gke_customization.overrides.project_dashboard.get_data"
}

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["gke_customization.utils.before_request"]
# after_request = ["gke_customization.utils.after_request"]

# Job Events
# ----------
# before_job = ["gke_customization.utils.before_job"]
# after_job = ["gke_customization.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# {
# "doctype": "{doctype_1}",
# "filter_by": "{filter_by}",
# "redact_fields": ["{field_1}", "{field_2}"],
# "partial": 1,
# },
# {
# "doctype": "{doctype_2}",
# "filter_by": "{filter_by}",
# "partial": 1,
# },
# {
# "doctype": "{doctype_3}",
# "strict": False,
# },
# {
# "doctype": "{doctype_4}"
# }
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# "gke_customization.auth.validate"
# ]

app_include_js = "gke_customization.gke_catalog.api.item_list.get_item_list"
app_include_js = "gke_customization.gke_catalog.api.item_list.get_bom_list"

app_include_js = "gke_customization.gke_catalog.api.attendance.attendance"

app_include_js = "gke_customization.gke_catalog.api.item_catalog.merge_data"

app_include_js = "gke_customization.gke_catalog.api.item_catalog.get_attribute_values()"
app_include_js = "gke_customization.gke_catalog.api.item_catalog.update_xyz"

app_include_js = "gke_customization.gke_catalog.api.reposne.get_submited_data"

app_include_js = "gke_customization.gke_catalog.api.price_list.diamond_price_list"

doc_events = {
    "SolitaireCalculator": {
        "validate": "gke_customization.gke_custom_export.doctype.solitaire_calculator.solitaire_calculator.calculate_rate"
    },
    "Employee Advance": {
        "validate": "gke_customization.gke_hrms.doc_events.employee_advance.calculate_working_days"
    },
    "Attendance": {
        "on_update": "gke_customization.gke_hrms.doc_events.attendance.clear_shift_for_leave_attendance",
        "before_submit": "gke_customization.gke_hrms.doc_events.attendance.create_checkins_from_attendance_tool",
        "on_submit": [
            "gke_customization.gke_hrms.attendance_flags.flag_attendance_punch_errors",
            "gke_customization.gke_hrms.ot_log_auto.create_ot_log_on_submit",
            "gke_customization.gke_hrms.doc_events.attendance.create_monthly_in_out_log",
        ],
        "on_cancel": [
            "gke_customization.gke_hrms.attendance_flags.close_todos_on_attendance_cancel",
            "gke_customization.gke_hrms.ot_log_auto.cancel_auto_ot_logs",
            "gke_customization.gke_hrms.doc_events.attendance.cancel_monthly_in_out_log",
        ],
        "on_trash": "gke_customization.gke_hrms.attendance_flags.close_todos_on_attendance_cancel",
    },
    "Attendance Request": {
        "before_validate": "gke_customization.gke_hrms.doc_events.attendance_request.validate_approval_window",
        "before_save": "gke_customization.gke_hrms.doc_events.attendance_request.validate_assigned_manager",
        "on_update": [
            "gke_customization.gke_hrms.doc_events.attendance_request.assign_attendance_request_to_manager",
            "gke_customization.gke_hrms.doc_events.attendance_request.send_attendance_request_mail",
        ],
        "validate": "gke_customization.gke_hrms.doc_events.attendance_request.validate",
        "on_submit": "gke_customization.gke_hrms.doc_events.attendance_request.on_submit",
        "on_cancel": "gke_customization.gke_hrms.doc_events.attendance_request.delete_draft_checkins",
    },
    "Employee Checkin": {
        "before_save": "gke_customization.gke_hrms.doc_events.employee_checkin.update_leave_on_early_return",
    },
    "Leave Application": {
        "before_validate": "gke_customization.gke_hrms.doc_events.leave_application.validate_past_leave_dates",
        "before_save": [
            "gke_customization.gke_hrms.doc_events.leave_application.validate_leave_type_for_user",
            "gke_customization.gke_hrms.doc_events.leave_application.validate_manager_decision_and_resignation",
        ],
        "validate": "gke_customization.gke_hrms.doc_events.leave_application.validate",
        "on_update": [
            "gke_customization.gke_hrms.doc_events.leave_application.send_leave_application_mail",
            "gke_customization.gke_hrms.doc_events.leave_application.assign_approved_leave_to_hr",
        ],
        "on_submit": "gke_customization.gke_hrms.doc_events.leave_application.on_submit",
        "on_cancel": "gke_customization.gke_hrms.doc_events.leave_application.cancel_monthly_in_out_logs_of_leave",
    },
    "Loan Application": {
        "validate": "gke_customization.gke_hrms.doc_events.loan_application.validate"
    },
    "Share Transfer": {
        "validate": "gke_customization.gke_customization.doc_events.share_transfer.validate",
        "on_trash": "gke_customization.gke_customization.doc_events.share_transfer.on_trash",
        "on_cancel": "gke_customization.gke_customization.doc_events.share_transfer.on_cancel",
    },
    # "Shareholder": {
    #     "validate": "gke_customization.gke_order_forms.doc_events.shareholder.validate"
    # },
    "Payment Entry": {
        # "on_update_after_submit": "gke_customization.gke_order_forms.doc_events.payment_entry.on_update_after_submit"
        "on_submit": "gke_customization.gke_order_forms.doc_events.payment_entry.on_submit"
    },
    "Journal Entry": {
        "on_submit": [
            "gke_customization.gke_order_forms.doc_events.journal_entry.on_submit",
            "gke_customization.gke_hrms.doc_events.journal_entry.update_withholding_release_status",
        ],
        "on_cancel": "gke_customization.gke_hrms.doc_events.journal_entry.update_withholding_release_status",
        "on_trash": "gke_customization.gke_hrms.doc_events.journal_entry.cancel_withholding_releases_on_trash",
    },
    # The KGGK push. `on_update`, not `before_validate`: the old hooks called
    # `item.create_item_kggk` / `item.create_bom_kggk`, which did blocking HTTP inside the save
    # and `frappe.throw` on any API error - so an unreachable KGGK site aborted a local Item or
    # BOM save. Those functions are still in item.py, unreferenced, if this ever has to go back.
    #
    # BOM needs both events: Frappe runs `on_update` for a save and a submit, but a *different*
    # event for an edit after submit, and BOMs here are submitted.
    "Item": {
        # "before_validate": "gke_customization.gke_order_forms.doc_events.item.before_validate",
        "before_validate": "gke_customization.gke_order_forms.doc_events.item.set_numeric_attribute_values",
        "on_update": "gke_customization.gke_order_forms.doc_events.kggk_sync.item_on_update",
    },
    "BOM": {
        # "before_validate": "gke_customization.gke_order_forms.doc_events.item.create_bom_kggk",
        "on_update": "gke_customization.gke_order_forms.doc_events.kggk_sync.bom_on_update",
        "on_update_after_submit": "gke_customization.gke_order_forms.doc_events.kggk_sync.bom_on_update",
    },
    # "Department IR": {
    #     "autoname": "gke_customization.gke_order_forms.doc_events.department_ir.autoname"
    # },
    # "Employee IR": {
    #     "autoname": "gke_customization.gke_order_forms.doc_events.employee_ir.autoname"
    # },
    "Manufacturing Operation": {
        "autoname": "gke_customization.gke_order_forms.doc_events.manufacturing_operation.autoname"
    },
    "Sales Order": {
        "validate": "gke_customization.gke_customization.doc_events.sales_order.validate",
    },
    # "Sales Invoice":{
    #     "validate":"gke_customization.gke_customization.doc_events.sales_invoice.validate",
    # },
    "Delivery Note": {
        "validate": "gke_customization.gke_customization.doc_events.delivery_note.validate",
    },
    "Batch": {
        "autoname": "jewellery_erpnext.jewellery_erpnext.customization.batch.batch.autoname",
    },
    "Timesheet": {
        "validate": "gke_customization.gke_order_forms.doc_events.timesheet.validate",
        "on_update": "gke_customization.gke_order_forms.doc_events.timesheet.on_update",
    },
    "Salary Slip": {
        "before_validate": "gke_customization.overrides.salary_slip.seed_slip_only_formula_fields",
    },
    # "Stock Entry": {
    #     "before_validate": "gke_customization.gke_order_forms.doc_events.stock_entry.before_validate",
    # }
}
# app_include_js = [
#     '/assets/gke_customization/js/solitaire_calculator.js'
# ]

fixtures = [
    {
        "dt": "Custom Field",
        "filters": [["module", "in", ["GKE Order Forms", "GKE Catalog"]]],
    },
    {
        "dt": "DocType",
        "filters": [
            ["module", "in", ["GKE Order Forms", "GKE Catalog"]],
            ["custom", "=", 1],
        ],
    },
]
