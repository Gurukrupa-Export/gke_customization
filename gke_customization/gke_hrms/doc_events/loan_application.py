import frappe
from dateutil.relativedelta import relativedelta
from frappe import _
from frappe.utils import getdate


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
    applicant = frappe.db.get_value(
        "Employee", self.applicant, ["ctc", "date_of_joining", "grade"], as_dict=True
    )
    if self.loan_amount > 2 * applicant.ctc:
        frappe.throw(
            _("You can't apply for this loan amount.Maximum allowed is {0}").format(
                2 * applicant.ctc
            )
        )
    joining_date_applicant = getdate(applicant.date_of_joining)
    current_posting_date = getdate(self.posting_date)

    if last_app:
        allowed_date = getdate(last_app[0].posting_date) + relativedelta(months=+18)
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

    applicant_level = int(applicant.grade.split("-")[-1])

    guarantor_ids = [row.employee for row in self.custom_loan_guarantor if row.employee]
    if not guarantor_ids:
        return

    guarantor_details = {
        emp.name: emp
        for emp in frappe.get_all(
            "Employee",
            filters={"name": ["in", guarantor_ids]},
            fields=["name", "grade", "date_of_joining"],
        )
    }

    for guarantor_id in guarantor_ids:
        guarantor = guarantor_details.get(guarantor_id)
        if not guarantor or not guarantor.grade:
            continue

        guarantor_level = int(guarantor.grade.split("-")[-1])
        if guarantor_level > applicant_level:
            frappe.throw(
                _("Guarantor {0} has a lower grade ({1}) than applicant ({2}).").format(
                    guarantor_id, guarantor.grade, applicant.grade
                )
            )

        allowed_date_for_guarantor = getdate(guarantor.date_of_joining) + relativedelta(
            months=+18
        )
        if current_posting_date < allowed_date_for_guarantor:
            frappe.throw(
                _(
                    "Guarantor cannot apply for a loan before 1.5 years from your Joining"
                )
            )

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
