# Copyright (c) 2026, Gurukrupa Export and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class AttendanceAdjustmentTool(Document):
    def validate(self):
        if self.workflow_state in (None, "", "Draft"):
            self.warn_overlapping_adjustments()

    def warn_overlapping_adjustments(self):
        employees = list(
            {row.employee for row in self.adjustment_details if row.employee}
        )
        if not employees or not self.from_date or not self.to_date:
            return

        overlapping_tools = frappe.get_all(
            "Attendance Adjustment Tool",
            filters=[
                ["name", "!=", self.name],
                ["docstatus", "!=", 2],
                ["from_date", "<=", self.to_date],
                ["to_date", ">=", self.from_date],
            ],
            fields=["name", "from_date", "to_date", "workflow_state"],
        )
        if not overlapping_tools:
            return

        tool_map = {tool.name: tool for tool in overlapping_tools}
        overlapping_rows = frappe.get_all(
            "Adjustment Details",
            filters={
                "parenttype": "Attendance Adjustment Tool",
                "parent": ["in", list(tool_map)],
                "employee": ["in", employees],
            },
            fields=["parent", "employee", "employee_name", "monthly_salary"],
            order_by="employee",
        )
        if not overlapping_rows:
            return

        rows_html = "".join(
            "<li>{0} {1}: {2} ({3} to {4}, {5}, Monthly Salary {6})</li>".format(
                frappe.bold(row.employee),
                row.employee_name or "",
                frappe.utils.get_link_to_form("Attendance Adjustment Tool", row.parent),
                frappe.utils.formatdate(tool_map[row.parent].from_date),
                frappe.utils.formatdate(tool_map[row.parent].to_date),
                tool_map[row.parent].workflow_state or _("Draft"),
                row.monthly_salary or 0,
            )
            for row in overlapping_rows
        )
        frappe.msgprint(
            _(
                "These employees are already present in another Attendance Adjustment Tool for an overlapping period:"
            )
            + "<ul>{0}</ul>".format(rows_html)
            + _(
                "When this document completes Modify CheckIn, its values replace the earlier ones and any Product Incentive created earlier for the period is cancelled."
            ),
            title=_("Overlapping Attendance Adjustment"),
            indicator="orange",
        )
