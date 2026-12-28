import frappe
from frappe import _
from frappe.model.document import Document
from frappe.model.naming import make_autoname
from frappe.utils import get_link_to_form, getdate


class EmployeeAnnexure(Document):
    def autoname(self):
        company_abbr = frappe.db.get_value("Company", self.company, "abbr")
        if company_abbr:
            if self.branch:
                branch_short = self.branch.split("-")[-2]
                series = f"{company_abbr}-{branch_short}-EAX-.#####"
            else:
                series = f"{company_abbr}-EAX-.#####"

            self.name = make_autoname(series)

    def validate(self):
        if self.get("__islocal") or not self.name:
            if self.employee:
                existing = frappe.db.exists(
                    "Employee Annexure",
                    {"employee": self.employee, "name": ["!=", self.name]},
                )
            else:
                existing = frappe.db.exists(
                    "Employee Annexure",
                    {
                        "employee_job_offer": self.employee_job_offer,
                        "name": ["!=", self.name],
                    },
                )
            if existing:
                link = get_link_to_form("Employee Annexure", existing)
                frappe.throw(
                    _("Employee Annexure already exists for this employee, {0}").format(
                        link
                    )
                )

        if not self.salary_structure:
            frappe.throw(_("Select a Salary Structure before saving."))

        self.earnings = []
        self.deductions = []

        base = self.ctc
        gross_pay = base

        custom_state = frappe.db.get_value("Branch", self.branch, "state")
        custom_month = getdate().month
        component_values = {
            "base": base,
            "gross_pay": gross_pay,
            "custom_state": custom_state,
            "custom_month": custom_month,
        }

        salary_structure = frappe.get_doc("Salary Structure", self.salary_structure)
        statistical_components = self.get_statistical_component_map(
            salary_structure.earnings
        )

        for row in salary_structure.earnings:
            abbr = row.abbr
            amount = round(self.evaluate_formula(row.formula, component_values))
            component_values[abbr] = amount

            if amount and not statistical_components.get(row.salary_component):
                self.append(
                    "earnings",
                    {
                        "component": row.salary_component,
                        "amount": amount,
                        "abbr": abbr,
                        "formula": row.formula,
                    },
                )

        for row in salary_structure.deductions:
            abbr = row.abbr
            amount = round(self.evaluate_formula(row.formula, component_values))
            if not self.is_esic_applicable and abbr == "ESIC":
                amount = 0
            if abbr == "LWF":
                amount = 0
            if not self.is_pf_applicable and abbr == "PF":
                amount = 0
            component_values[abbr] = amount

            if amount:
                self.append(
                    "deductions",
                    {
                        "component": row.salary_component,
                        "amount": amount,
                        "abbr": abbr,
                        "formula": row.formula,
                    },
                )

    def get_statistical_component_map(self, earnings):
        component_names = list(
            {row.salary_component for row in earnings if row.salary_component}
        )
        if not component_names:
            return {}

        components = frappe.get_all(
            "Salary Component",
            filters={"name": ["in", component_names]},
            fields=["name", "statistical_component"],
        )
        return {
            component.name: component.statistical_component for component in components
        }

    def evaluate_formula(self, formula, context):
        if not formula:
            return 0
        try:
            for key in list(context.keys()):
                val = context[key]
                if isinstance(val, str):
                    try:
                        context[key] = float(val)
                    except ValueError:
                        pass
            return frappe.safe_eval(formula, context)
        except Exception:
            return 0
