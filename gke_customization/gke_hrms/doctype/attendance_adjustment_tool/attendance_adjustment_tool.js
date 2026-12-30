// Copyright (c) 2026, Gurukrupa Export and contributors
// For license information, please see license.txt

const ADJUSTMENT_API = "gke_customization.gke_hrms.api.generate_attendence_adjusment";

frappe.ui.form.on("Attendance Adjustment Tool", {
	from_date(frm) {
		set_shift_details(frm);
	},

	to_date(frm) {
		set_shift_details(frm);
	},

	onload(frm) {
		if (frm.is_new()) return;

		frappe.call({
			method: `${ADJUSTMENT_API}.process_salary_adjustment`,
			args: {
				docname: frm.doc.name,
			},
			callback(r) {
				if (!r.message) return;

				let employees = [...(r.message.rows || []), ...(r.message.flagged || [])]
					.map((row) => row.employee)
					.filter(Boolean);

				frappe.call({
					method: `${ADJUSTMENT_API}.check_employee_active_validation_based_on_doj`,
					args: {
						employees: [...new Set(employees)],
						from_date: frm.doc.from_date,
					},
					callback(warning_response) {
						let warnings = warning_response.message || [];
						if (warnings.length) {
							frappe.msgprint({
								title: __("Warning"),
								indicator: "orange",
								message: warnings.join("<br>"),
							});
						}
						render_preview(frm, r.message);
					},
				});
			},
		});
	},

	generate_btn(frm) {
		frappe.call({
			method: `${ADJUSTMENT_API}.process_salary_adjustment`,
			args: {
				docname: frm.doc.name,
			},
			callback(r) {
				if (!r.message) return;

				frm.clear_table("adjustment_details");

				(r.message.rows || []).forEach((row) => {
					let child = frm.add_child("adjustment_details");
					child.employee = row.employee;
					child.employee_name = row.employee_name;
					child.full_days = row.full_days;
					child.calendar_days = row.calendar_days;
					child.difference_days = row.remove_days;
					child.shift_hours = row.shift_hours;
					child.payable_days = row.full_days;
					child.monthly_salary = row.monthly_salary;
					child.actual_salary = row.actual_salary;
					child.fractional_hours = row.fractional_hours;
					child.action = row.action;
				});

				frm.refresh_field("adjustment_details");
				render_preview(frm, r.message);
			},
		});
	},

	refresh(frm) {
		if (
			frm.doc.workflow_state === "Modify CheckIn In Queue" ||
			frm.doc.workflow_state === "Update Attendance In Queue"
		) {
			setTimeout(() => {
				frm.reload_doc();
			}, 1000);
		}

		let has_error = Boolean(frm.doc.error_details);
		frm.toggle_display("error_details", has_error);
		frm.set_df_property("error_details", "hidden", has_error ? 0 : 1);
	},

	preview_btn(frm) {
		frappe.call({
			method: `${ADJUSTMENT_API}.process_salary_adjustment`,
			args: {
				docname: frm.doc.name,
			},
			callback(r) {
				if (r.message) {
					render_preview(frm, r.message);
				}
			},
		});
	},

	processed(frm) {
		let value = frm.doc.processed ? 1 : 0;

		(frm.doc.adjustment_details || []).forEach((row) => {
			row.processed = value;
		});

		frm.refresh_field("adjustment_details");
	},

	after_workflow_action(frm) {
		if (frm.doc.workflow_state === "Modify CheckIn In Queue") {
			frappe.call({
				method: `${ADJUSTMENT_API}.enqueue_modify_checkin`,
				args: {
					docname: frm.doc.name,
				},
				callback() {
					frappe.msgprint(__("Modify CheckIn Process In Working"));
				},
			});
		}

		if (frm.doc.workflow_state === "Update Attendance In Queue") {
			frappe.call({
				method: `${ADJUSTMENT_API}.enqueue_modify_attendance`,
				args: {
					docname: frm.doc.name,
				},
				callback() {
					frappe.msgprint(__("Modify Attendance Process In Working"));
				},
			});
		}
	},
});

function get_blocked_employees_html(flagged) {
	if (!flagged.length) return "";

	let rows = flagged
		.map(
			(row) => `
				<tr>
					<td>${frappe.utils.escape_html(row.employee || "")}</td>
					<td>${frappe.utils.escape_html(row.employee_name || "")}</td>
					<td>${frappe.utils.escape_html(row.reason || "")}</td>
				</tr>
			`
		)
		.join("");

	return `
		<div style="margin-bottom: 15px;">
			<div style="font-size: 16px; font-weight: 600; color: var(--red-600); margin-bottom: 10px;">
				${__("Blocked Employees")}
			</div>
			<div class="table-responsive">
				<table class="table table-bordered">
					<thead>
						<tr>
							<th>${__("Employee")}</th>
							<th>${__("Name")}</th>
							<th>${__("Reason")}</th>
						</tr>
					</thead>
					<tbody>${rows}</tbody>
				</table>
			</div>
		</div>
	`;
}

function render_preview(frm, data) {
	let rows = (data && data.rows) || [];
	let flagged = (data && data.flagged) || [];

	let html = get_blocked_employees_html(flagged);

	html += `
		<details class="adjustment-preview-box" open>
			<summary style="cursor: pointer; font-size: 16px; font-weight: 600; margin-bottom: 15px;">
				${__("Adjustment Preview")}
			</summary>

			<div class="table-responsive">
				<table class="table table-bordered table-striped">
					<thead>
						<tr>
							<th>${__("No")}</th>
							<th>${__("Employee")}</th>
							<th>${__("Name")}</th>
							<th>${__("Actual Salary")}</th>
							<th>${__("Monthly Salary")}</th>
							<th>${__("Calendar Days")}</th>
							<th>${__("Payable Days")}</th>
							<th>${__("Holidays")}</th>
							<th>${__("Present Days")}</th>
							<th>${__("Remove Days")}</th>
							<th>${__("Fractional Hours")}</th>
							<th>${__("Action")}</th>
						</tr>
					</thead>
					<tbody>
	`;

	rows.forEach((row, i) => {
		html += `
			<tr>
				<td>${i + 1}</td>
				<td>${frappe.utils.escape_html(row.employee || "")}</td>
				<td>${frappe.utils.escape_html(row.employee_name || "")}</td>
				<td>${row.actual_salary || 0}</td>
				<td>${row.monthly_salary || 0}</td>
				<td>${row.calendar_days || 0}</td>
				<td>${row.full_days || 0}</td>
				<td>${row.holidays || 0}</td>
				<td>${row.present_days || 0}</td>
				<td>${row.remove_days || 0}</td>
				<td>${row.fractional_hours || 0}</td>
				<td>${frappe.utils.escape_html(row.action || "")}</td>
			</tr>
		`;
	});

	html += `
					</tbody>
				</table>
			</div>
		</details>
	`;

	frm.fields_dict.preview_html.$wrapper.html(html);
}

function set_shift_details(frm) {
	if (!frm.doc.from_date) return;

	frappe.db
		.get_list("Shift Assignment", {
			filters: {
				employee: frm.doc.employee,
				docstatus: 1,
				status: "Active",
			},
			fields: ["shift_type", "start_date", "end_date"],
			order_by: "start_date desc",
		})
		.then((res) => {
			let from_date = frm.doc.from_date;
			let matched_shift = null;

			for (let shift of res) {
				if (shift.end_date) {
					if (from_date >= shift.start_date && from_date <= shift.end_date) {
						matched_shift = shift;
						break;
					}
				} else if (from_date >= shift.start_date) {
					matched_shift = shift;
					break;
				}
			}

			if (matched_shift) {
				return apply_shift_time(frm, matched_shift.shift_type);
			}

			frappe.db.get_value("Employee", frm.doc.employee, "default_shift").then((emp) => {
				if (emp.message && emp.message.default_shift) {
					return apply_shift_time(frm, emp.message.default_shift);
				}
				frappe.throw(__("No Shift Assignment or Default Shift found"));
			});
		});
}

function apply_shift_time(frm, shift_type) {
	frappe.db.get_value("Shift Type", shift_type, ["start_time", "end_time"]).then((r) => {
		if (r.message) {
			frm.set_value("shift", shift_type);
			frm.set_value("custom_in_time", r.message.start_time);
			frm.set_value("custom_out_time", r.message.end_time);
		}
	});
}
