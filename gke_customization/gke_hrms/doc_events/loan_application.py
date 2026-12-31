from datetime import datetime

import frappe
from dateutil.relativedelta import relativedelta
from frappe import _


def validate(self, method=None):
    loan_eligibility_months = 12

    last_app = frappe.get_all(
        "Loan Application",
        filters={
            "applicant": self.applicant,
            "name": ["!=", self.name],
            "docstatus": 1,
        },
        fields=["posting_date"],
        order_by="posting_date desc",
        limit=1,
    )
    applicant = frappe.get_doc("Employee", self.applicant)
    if self.loan_amount > 2 * applicant.ctc:
        frappe.throw(
            _("You can't apply for this loan amount.Maximum allowed is {0}").format(
                2 * applicant.ctc
            )
        )

    joining_date_applicant = applicant.date_of_joining
    current_posting_date = self.posting_date
    if isinstance(joining_date_applicant, str):
        joining_date_applicant = datetime.strptime(
            joining_date_applicant, "%Y-%m-%d"
        ).date()
    if isinstance(current_posting_date, str):
        current_posting_date = datetime.strptime(
            current_posting_date, "%Y-%m-%d"
        ).date()

    if last_app:
        last_posting_date = last_app[0].posting_date
        if isinstance(last_posting_date, str):
            last_posting_date = datetime.strptime(last_posting_date, "%Y-%m-%d").date()

        allowed_date = last_posting_date + relativedelta(months=+18)
        if current_posting_date < allowed_date:
            frappe.throw(
                _(
                    "You cannot apply for a loan before 1.5 years from your last loan application."
                )
            )

    allowed_date_applicant = joining_date_applicant + relativedelta(
        months=+loan_eligibility_months
    )
    if current_posting_date < allowed_date_applicant:
        frappe.throw(
            _("You cannot apply for a loan before 1 years from your Joining Date")
        )

    if not self.applicant or not self.custom_loan_guarantor:
        return

    guarantor_ids = [g.employee for g in self.custom_loan_guarantor if g.employee]
    if not guarantor_ids:
        return

    validate_guarantor_eligibility(self, applicant, guarantor_ids, current_posting_date)
    validate_guarantor_not_in_active_loan(self, guarantor_ids)


def validate_guarantor_eligibility(
    self, applicant, guarantor_ids, current_posting_date
):
    applicant_level = int(applicant.grade.split("-")[-1])
    guarantor_details = {
        emp.name: emp
        for emp in frappe.get_all(
            "Employee",
            filters={"name": ["in", guarantor_ids]},
            fields=["name", "grade", "date_of_joining"],
        )
    }

    for g in self.custom_loan_guarantor:
        if not g.employee:
            continue

        guarantor = guarantor_details.get(g.employee)
        if not guarantor:
            frappe.throw(
                _("Employee {0} not found").format(g.employee), frappe.DoesNotExistError
            )
        if not guarantor.grade:
            continue

        g_level = int(guarantor.grade.split("-")[-1])
        if g_level > applicant_level:
            frappe.throw(
                _("Guarantor {0} has a lower grade ({1}) than applicant ({2}).").format(
                    g.employee, guarantor.grade, applicant.grade
                )
            )

        joining_date = guarantor.date_of_joining
        if isinstance(joining_date, str):
            joining_date = datetime.strptime(joining_date, "%Y-%m-%d").date()

        allowed_date_for_guarantor = joining_date + relativedelta(months=+18)
        if current_posting_date < allowed_date_for_guarantor:
            frappe.throw(
                _(
                    "Guarantor cannot apply for a loan before 1.5 years from your Joining"
                )
            )


def validate_guarantor_not_in_active_loan(self, guarantor_ids):
    existing = frappe.db.sql(
        """
        SELECT
            lg.employee,
            la.name,
            la.workflow_state
        FROM `tabLoan Guarantor` lg
        INNER JOIN `tabLoan Application` la
            ON la.name = lg.parent
        WHERE lg.employee IN %(employees)s
            AND lg.parent != %(current_parent)s
            AND la.docstatus != 2
            AND la.workflow_state NOT IN ('Rejected', 'Cancelled')
            AND NOT EXISTS (
                SELECT 1
                FROM `tabLoan` l
                WHERE l.loan_application = la.name
                    AND l.status = 'Closed'
            )
        """,
        {"employees": tuple(guarantor_ids), "current_parent": self.name},
        as_dict=True,
    )

    if existing:
        used = [
            _("{0} (Loan Application: {1}, Status: {2})").format(
                row.employee, row.name, row.workflow_state
            )
            for row in existing
        ]
        frappe.throw(
            _(
                "You cannot select this employee as guarantor because they are already "
                "assigned in another active loan application:"
            )
            + "<br><br>"
            + "<br>".join(used)
        )
