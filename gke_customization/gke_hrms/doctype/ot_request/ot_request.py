# Copyright (c) 2024, Gurukrupa Export and contributors
# For license information, please see license.txt

import datetime

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import (
	add_days,
	cint,
	flt,
	get_datetime,
	get_time,
	get_timedelta,
	getdate,
	time_diff_in_hours,
)
from hrms.hr.doctype.shift_assignment.shift_assignment import get_employee_shift_timings

MANAGER_ROLES = ("GK MFG Department HOD", "Manufacturer HOD")
HR_ROLES = ("GK HR Hod", "HR Manager", "GK HR")
WORK_LOCATION_BY_REASON = {"Work From Home": "WFH", "On Duty": "OD"}


def user_has_any_role(roles):
	user_roles = set(frappe.get_roles())
	return "System Manager" in user_roles or bool(user_roles.intersection(roles))


def is_ot_row_allowed(row):
	return bool(row.allow) and get_timedelta(row.allowed_ot) > datetime.timedelta(0)


class OTRequest(Document):
	def autoname(self):
		# Get company abbreviation
		company_abbr = frappe.db.get_value("Company", self.company, "abbr")
		if company_abbr:
			if self.branch:
				branch_short = self.branch.split("-")[-2]
				series = f"{company_abbr}-{branch_short}-OT-.#####"
			else:
				series = f"{company_abbr}-OT-.#####"

			self.name = frappe.model.naming.make_autoname(series)

	def validate(self):
		for child in self.order_request:

			# Validate OT Hours
			if child.ot_hours:
				try:
					ot_value = child.ot_hours

					# Convert string to time
					if isinstance(ot_value, str):
						try:
							ot_time = datetime.datetime.strptime(ot_value, "%H:%M:%S").time()
						except ValueError:
							frappe.throw(
								_("Row {0}: Invalid OT Hours format '{1}'. Please use HH:MM:SS format.").format(
									child.idx, ot_value
								)
							)

					# If timedelta
					elif isinstance(ot_value, datetime.timedelta):
						total_hours = ot_value.total_seconds() / 3600
						ot_time = None

					# If time object
					elif isinstance(ot_value, datetime.time):
						ot_time = ot_value

					else:
						frappe.throw(_("Row {0}: Unsupported OT Hours type.").format(child.idx))

					# Convert time → total hours
					if isinstance(ot_value, datetime.timedelta):
						pass  # already calculated
					else:
						total_hours = (
							ot_time.hour
							+ (ot_time.minute / 60)
							+ (ot_time.second / 3600)
						)

					# Eligibility rule (1 hour or more)
					child.food_eligibility = (
						"Eligible" if total_hours >= 1 else "Not Eligible"
					)

				except Exception as e:
					frappe.throw(_("Row {0}: Error processing OT Hours. {1}").format(child.idx, str(e)))

			# Validate Work Date & Checkin
			if child.work_start_date and child.employee_id:

				work_date = getdate(child.work_start_date)

				shift_timings = get_employee_shift_timings(child.employee_id, get_datetime(child.work_start_date), True)[1]

				start_datetime = shift_timings.get("actual_start") or get_datetime(f"{work_date} 00:00:00")
				end_datetime = shift_timings.get("actual_end") or get_datetime(f"{work_date} 23:59:59")

				checkins = frappe.get_all(
					"Employee Checkin",
					filters={
						"employee": child.employee_id,
						"time": ["between", [start_datetime, end_datetime]],
					},
					fields=["name", "time"],
					order_by="time desc",
					limit=1
				)

				if checkins:
					last_checkin_time = checkins[0].time
					frappe.msgprint(
						_("Row {0}: Last Checkin for Employee {1} on {2} was at {3}.").format(
							child.idx, child.employee_id, work_date, last_checkin_time
						)
					)

		self.set_max_ot_hrs()
		if self.ot_details:
			self.validate_ot_attendance_details()

	def set_max_ot_hrs(self):
		if self.order_request:
			max_ot = max(
				(get_time(i.ot_hours) for i in self.order_request if i.ot_hours),
				default=None
			)

			if max_ot:
				self.ot_hours = max_ot

	def on_update_after_submit(self):
		if self.get("workflow_state") == "Create Checkin":
			self.check_attendance_request_exists(throw_error=True)
			self.create_checkin()

	def create_checkin(self):
		if not self.order_request:
			frappe.throw(_("Please add order request"))

		save_point = "ot_attendance"
		frappe.db.savepoint(save_point)

		try:
			for child in self.order_request:
				if child.employee_id and child.ot_hours and child.enable_ot_duration:
					out_time = get_datetime(child.work_end_date)
					in_time = get_datetime(child.work_start_date)
					attendance_date = getdate(child.work_start_date)

					# Create Check-in Entries
					checkin_in_id = self._create_employee_checkin(child.employee_id, in_time, "IN")
					checkin_out_id = self._create_employee_checkin(child.employee_id, out_time, "OUT")

					checkin_ids = [checkin_in_id, checkin_out_id]

					# Handle Attendance
					self._handle_attendance(child.employee_id, attendance_date, in_time, out_time, checkin_ids, get_time(child.ot_hours))

		except Exception as e:
			frappe.db.rollback(save_point=save_point)
			frappe.log_error(
				title=_("Error in creating checkin/attendance"),
				message=frappe.get_traceback(),
				reference_doctype=self.doctype,
				reference_name=self.name,
			)
			frappe.throw(str(e))

	def check_attendance_request_exists(self, throw_error=False):
		"""
		Check if Attendance Request exists for an employee on a given date.

		:param employee: Employee ID
		:param work_date: date or datetime
		:param throw_error: bool (raise exception if found)
		:return: Attendance Request name or None
		"""
		messages = []
		for child in self.order_request:
			work_date = getdate(child.work_start_date)

			# Check if Attendance already exists
			attendance = frappe.db.exists(
				"Attendance",
				{
					"employee": child.employee_id,
					"attendance_date": work_date,
					"docstatus": 1,
				},
			)

			# If attendance exists → bypass
			if attendance:
				continue

			# Check Attendance Request
			attendance_request = frappe.get_all(
				"Attendance Request",
				filters={
					"employee": child.employee_id,
					"from_date": ["<=", work_date],
					"to_date": [">=", work_date],
					"docstatus": 1,
				},
				fields=["name"],
				limit=1,
			)

			if not attendance_request:
				messages.append(
					_("Row {0}: No Attendance Request for Employee <b>{1}</b> on <b>{2}</b>").format(
						child.idx, child.employee_id, work_date
					)
				)

		if messages:
			msg = "<br>".join(messages)

			if throw_error:
				frappe.throw(msg)
			else:
				frappe.msgprint(msg)

	def _create_employee_checkin(self, employee, checkin_time, log_type):
		"""Creates an Employee Checkin record."""
		checkin = frappe.new_doc("Employee Checkin")
		checkin.employee = employee
		checkin.time = checkin_time
		checkin.log_type = log_type
		checkin.source = "Manual Punch"
		checkin.save(ignore_permissions=True)
		return checkin.name

	def _handle_attendance(self, employee, attendance_date, in_time, out_time, checkin_ids, ot_hours):
		"""Updates the submitted Attendance of the employee for the date, if it exists."""
		attendance = frappe.db.get_value(
			"Attendance",
			{"employee": employee, "attendance_date": attendance_date, "docstatus": 1},
			["name", "in_time", "out_time", "working_hours"],
			as_dict=True,
		)
		if not attendance:
			return

		ot_time = get_time(ot_hours)
		ot_duration_hours = (ot_time.hour * 3600 + ot_time.minute * 60 + ot_time.second) / 3600
		self._update_existing_attendance(attendance, in_time, out_time, checkin_ids, ot_duration_hours)

	def _update_existing_attendance(self, attendance, in_time, out_time, checkin_ids, ot_duration_hours):
		"""Widens the submitted Attendance in/out times, adds the OT duration to working hours and links
		the checkins.

		`attendance` is a dict with name, in_time, out_time and working_hours. It is updated in place so
		that several rows for the same Attendance add up correctly.
		"""
		in_time = get_datetime(in_time)
		out_time = get_datetime(out_time)

		if attendance.in_time:
			attendance.in_time = min(get_datetime(attendance.in_time), in_time)
		else:
			attendance.in_time = in_time

		if attendance.out_time:
			attendance.out_time = max(get_datetime(attendance.out_time), out_time)
		else:
			attendance.out_time = out_time

		attendance.working_hours = flt((attendance.working_hours or 0) + ot_duration_hours, 2)

		frappe.db.set_value(
			"Attendance",
			attendance.name,
			{
				"in_time": attendance.in_time,
				"out_time": attendance.out_time,
				"working_hours": attendance.working_hours,
			},
		)
		self._link_checkins_to_attendance(checkin_ids, attendance.name)

	def _link_checkins_to_attendance(self, checkin_ids, attendance_name):
		"""Links the checkin records to the attendance."""
		if checkin_ids and attendance_name:
			EmployeeCheckin = frappe.qb.DocType("Employee Checkin")
			(
				frappe.qb.update(EmployeeCheckin)
				.set(EmployeeCheckin.attendance, attendance_name)
				.where(EmployeeCheckin.name.isin(checkin_ids))
			).run()

	def validate_ot_action_allowed(self, roles, action=None):
		if self.docstatus != 1:
			frappe.throw(_("OT Request must be submitted before this action."))

		if self.workflow_state not in ("Approved", "Verify OT", "Update OT"):
			frappe.throw(
				_("{0} is not allowed in the {1} state.").format(action or _("Search"), self.workflow_state)
			)

		if not user_has_any_role(roles):
			frappe.throw(_("You are not permitted to perform this action."), frappe.PermissionError)

	@frappe.whitelist()
	def get_ot_details(self):
		self.validate_ot_action_allowed(MANAGER_ROLES + HR_ROLES)

		if not self.work_location:
			frappe.throw(_("Please select Work Location."))
		if not self.date or not self.company:
			frappe.throw(_("Date and Company are required to fetch OT details."))

		requested_ot_hours = {}
		for row in self.order_request:
			if row.employee_id and row.employee_id not in requested_ot_hours:
				requested_ot_hours[row.employee_id] = row.ot_hours

		if not requested_ot_hours:
			frappe.throw(_("Please add employees in Order Request."))

		self.ot_details = []

		if self.work_location in ("Office", "Both"):
			self.add_office_ot_rows(requested_ot_hours)
		if self.work_location in ("OD/WFH", "Both"):
			self.add_remote_ot_rows(requested_ot_hours)

		self.flags.from_ot_search = True
		self.save()

		self.show_employees_not_eligible_for_ot(list(requested_ot_hours))

		if not self.ot_details:
			frappe.msgprint(_("No OT records were found for the requested employees."))

	def show_employees_not_eligible_for_ot(self, employees):
		"""OT is fetched only for employees with Product Incentive Applicable enabled."""
		not_eligible = frappe.get_all(
			"Employee",
			filters={"name": ["in", employees], "product_incentive_applicable": 0},
			pluck="name",
		)
		if not_eligible:
			frappe.msgprint(
				_(
					"OT was not fetched for the following employees because Product Incentive Applicable is not enabled in their Employee record: {0}"
				).format(", ".join(not_eligible)),
				title=_("Employees Not Eligible for OT"),
				indicator="orange",
			)

	def add_office_ot_rows(self, requested_ot_hours):
		entry = frappe.new_doc("OT Allowance Entry")
		entry.company = self.company
		entry.from_date = self.date
		entry.to_date = self.date

		frappe.flags.in_ot_auto_sync = True
		try:
			for employee, ot_request_hrs in requested_ot_hours.items():
				entry.employee = employee
				entry.get_ot_details()

				for ot_row in entry.ot_details or []:
					row_data = ot_row.as_dict(no_default_fields=True, no_child_table_fields=True)
					row_data.update({"work_location": "Office", "ot_log": None, "ot_request_hrs": ot_request_hrs})
					self.append("ot_details", row_data)
		finally:
			frappe.flags.in_ot_auto_sync = False

	def add_remote_ot_rows(self, requested_ot_hours):
		employee_details = {
			employee.name: employee
			for employee in frappe.get_all(
				"Employee",
				filters={"name": ["in", list(requested_ot_hours)], "product_incentive_applicable": 1},
				fields=[
					"name",
					"employee_name",
					"company",
					"designation",
					"department",
					"branch",
					"old_employee_code",
					"default_shift",
				],
			)
		}
		if not employee_details:
			return

		attendance_requests = frappe.get_all(
			"Attendance Request",
			filters=[
				["employee", "in", list(employee_details)],
				["from_date", "<=", self.date],
				["to_date", ">=", self.date],
				["docstatus", "=", 1],
				["reason", "in", list(WORK_LOCATION_BY_REASON)],
			],
			fields=["employee", "reason", "shift"],
		)

		for request in attendance_requests:
			employee = employee_details[request.employee]
			self.append(
				"ot_details",
				{
					"employee": request.employee,
					"employee_name": employee.employee_name,
					"company": employee.company,
					"designation": employee.designation,
					"department": employee.department,
					"branch": employee.branch,
					"old_employee_code": employee.old_employee_code,
					"attendance_date": self.date,
					"shift": request.shift or employee.default_shift,
					"work_location": WORK_LOCATION_BY_REASON[request.reason],
					"ot_request_hrs": requested_ot_hours.get(request.employee),
				},
			)

	def validate_ot_attendance_details(self):
		self.validate_employees_eligible_for_ot()

		rows_by_employee = {}
		for row in self.ot_details:
			has_time_range = row.from_time and row.to_time
			if (row.attendance or row.attn_ot_hrs) and not row.allow_excess_ot and not has_time_range:
				if get_timedelta(row.allowed_ot) > get_timedelta(row.attn_ot_hrs):
					frappe.throw(
						_("Row {0}: Allowed OT cannot be greater than Attendance OT Hours.").format(row.idx)
					)

			if row.employee and row.from_time and row.to_time:
				rows_by_employee.setdefault(row.employee, []).append(row)

		for rows in rows_by_employee.values():
			for index, row in enumerate(rows):
				for other_row in rows[index + 1 :]:
					if self.is_time_overlapping(row, other_row):
						frappe.throw(
							_("Row {0} and Row {1}: OT time overlaps for Employee {2}.").format(
								row.idx, other_row.idx, row.employee
							)
						)

	def validate_employees_eligible_for_ot(self):
		allowed_employees = {row.employee for row in self.ot_details if row.employee and row.allow}
		if not allowed_employees:
			return

		not_eligible = frappe.get_all(
			"Employee",
			filters={"name": ["in", list(allowed_employees)], "product_incentive_applicable": 0},
			pluck="name",
		)
		if not_eligible:
			frappe.throw(
				_(
					"OT cannot be allowed for the following employees because Product Incentive Applicable is not enabled in their Employee record: {0}"
				).format(", ".join(not_eligible)),
				title=_("Employees Not Eligible for OT"),
			)

	def is_time_overlapping(self, row, other_row):
		return get_timedelta(row.from_time) < get_timedelta(other_row.to_time) and get_timedelta(
			other_row.from_time
		) < get_timedelta(row.to_time)

	def before_update_after_submit(self):
		if self.ot_details:
			self.validate_ot_attendance_details()
		self.validate_order_request_rows_after_submit()

		doc_before_save = self.get_doc_before_save()
		state_changed = not doc_before_save or doc_before_save.get("workflow_state") != self.workflow_state

		if self.workflow_state == "Verify OT" and state_changed and not self.ot_details:
			frappe.throw(_("Please run Search to fetch OT details before verifying."))

		self.reverse_checkins_for_changed_ot_rows()

		if self.workflow_state == "Create OT":
			self.create_checkins_from_ot_details()
			self.create_ot_logs()
			frappe.msgprint(_("Records Updated"))

	def validate_order_request_rows_after_submit(self):
		if self.flags.from_ot_search:
			return

		doc_before_save = self.get_doc_before_save()
		if not doc_before_save:
			return

		existing_rows = {row.name for row in doc_before_save.order_request}
		has_new_rows = any(row.name not in existing_rows for row in self.order_request)

		if has_new_rows and not user_has_any_role(HR_ROLES):
			frappe.throw(_("Only HR can add employees after approval."))

	def create_checkins_from_ot_details(self):
		"""Create IN/OUT checkins from the OT Details From/To Time and update the employee's Attendance."""
		rows = [
			row
			for row in self.ot_details
			if row.from_time
			and row.to_time
			and is_ot_row_allowed(row)
			and not (row.in_checkin or row.out_checkin)
		]
		if not rows:
			return

		self.validate_ot_time_range(rows)
		attendance_by_employee_date = self.get_attendance_for_ot_rows(rows)
		self.validate_ot_time_not_overlapping_checkins(rows, attendance_by_employee_date)
		existing_checkins = self.get_existing_checkins_for_ot_rows(rows)

		save_point = "ot_details_checkin"
		frappe.db.savepoint(save_point)

		try:
			for row in rows:
				attendance = attendance_by_employee_date[(row.employee, getdate(row.attendance_date))]
				in_time = get_datetime(row.from_time).replace(microsecond=0)
				out_time = get_datetime(row.to_time).replace(microsecond=0)

				new_checkin_ids = []
				checkin_names = {}
				for log_type, checkin_time in (("IN", in_time), ("OUT", out_time)):
					key = (row.employee, checkin_time, log_type)
					checkin_name = existing_checkins.get(key)
					if not checkin_name:
						checkin_name = self._create_employee_checkin(row.employee, checkin_time, log_type)
						existing_checkins[key] = checkin_name
						new_checkin_ids.append(checkin_name)
					checkin_names[log_type] = checkin_name

				if new_checkin_ids:
					# A reused punch means part of this window is already counted, so add hours only for a new pair.
					ot_duration_hours = (
						time_diff_in_hours(out_time, in_time) if len(new_checkin_ids) == 2 else 0
					)
					self._update_existing_attendance(
						attendance,
						in_time,
						out_time,
						new_checkin_ids,
						ot_duration_hours,
					)

				row.in_checkin = checkin_names["IN"] if checkin_names["IN"] in new_checkin_ids else None
				row.out_checkin = checkin_names["OUT"] if checkin_names["OUT"] in new_checkin_ids else None
				row.attendance = attendance.name
				if attendance.in_time:
					row.first_in = get_datetime(attendance.in_time).strftime("%H:%M:%S")
				if attendance.out_time:
					row.last_out = get_datetime(attendance.out_time).strftime("%H:%M:%S")

			self.recalculate_ot_hours_for_ot_rows(rows, attendance_by_employee_date)

		except Exception:
			frappe.db.rollback(save_point=save_point)
			frappe.log_error(
				title=_("Error in creating checkins from OT Details"),
				message=frappe.get_traceback(),
				reference_doctype=self.doctype,
				reference_name=self.name,
			)
			raise

	def validate_ot_time_range(self, rows):
		errors = []
		for row in rows:
			from_time = get_datetime(row.from_time)
			to_time = get_datetime(row.to_time)
			attendance_date = getdate(row.attendance_date)

			if to_time <= from_time:
				errors.append(_("Row {0}: To Time must be after From Time.").format(row.idx))
			elif getdate(from_time) != attendance_date:
				errors.append(
					_("Row {0}: From Time must be on the Attendance Date {1}.").format(
						row.idx, frappe.format(attendance_date, "Date")
					)
				)
			elif getdate(to_time) not in (attendance_date, add_days(attendance_date, 1)):
				errors.append(
					_("Row {0}: To Time must be on the Attendance Date {1} or the next day.").format(
						row.idx, frappe.format(attendance_date, "Date")
					)
				)

		if errors:
			frappe.throw("<br>".join(errors), title=_("Invalid OT Time"))

	def get_attendance_for_ot_rows(self, rows):
		employees = list({row.employee for row in rows})
		attendance_dates = list({getdate(row.attendance_date) for row in rows})

		attendance_list = frappe.get_all(
			"Attendance",
			filters=[
				["employee", "in", employees],
				["attendance_date", "in", attendance_dates],
				["docstatus", "=", 1],
			],
			fields=["name", "employee", "attendance_date", "shift", "in_time", "out_time", "working_hours"],
		)
		attendance_by_employee_date = {
			(attendance.employee, getdate(attendance.attendance_date)): attendance
			for attendance in attendance_list
		}

		missing = [
			_("Row {0}: No submitted Attendance for Employee <b>{1}</b> on <b>{2}</b>").format(
				row.idx, row.employee, frappe.format(row.attendance_date, "Date")
			)
			for row in rows
			if (row.employee, getdate(row.attendance_date)) not in attendance_by_employee_date
		]
		if missing:
			frappe.throw("<br>".join(missing), title=_("Attendance Not Found"))

		return attendance_by_employee_date

	def get_existing_checkins_for_ot_rows(self, rows):
		employees = list({row.employee for row in rows})
		checkin_times = list(
			{get_datetime(row.from_time).replace(microsecond=0) for row in rows}
			| {get_datetime(row.to_time).replace(microsecond=0) for row in rows}
		)

		checkins = frappe.get_all(
			"Employee Checkin",
			filters=[["employee", "in", employees], ["time", "in", checkin_times]],
			fields=["name", "employee", "time", "log_type"],
		)
		return {
			(checkin.employee, get_datetime(checkin.time).replace(microsecond=0), checkin.log_type): checkin.name
			for checkin in checkins
		}

	def validate_ot_time_not_overlapping_checkins(self, rows, attendance_by_employee_date):
		"""Throw if the From/To window of a row lies inside or across the employee's existing punches.
		OT must be entered outside the punched time, for example after the shift. Touching a punch
		at the boundary is allowed."""
		employees = list({row.employee for row in rows})
		window_start = min(get_datetime(row.from_time).replace(microsecond=0) for row in rows)
		window_end = max(get_datetime(row.to_time).replace(microsecond=0) for row in rows)
		own_checkins = {
			name for row in self.ot_details for name in (row.in_checkin, row.out_checkin) if name
		}

		checkin_times_by_employee = {}
		for checkin in frappe.get_all(
			"Employee Checkin",
			filters=[
				["employee", "in", employees],
				["time", ">", window_start],
				["time", "<", window_end],
			],
			fields=["name", "employee", "time"],
		):
			if checkin.name not in own_checkins:
				checkin_times_by_employee.setdefault(checkin.employee, []).append(get_datetime(checkin.time))

		errors = []
		for row in rows:
			from_time = get_datetime(row.from_time).replace(microsecond=0)
			to_time = get_datetime(row.to_time).replace(microsecond=0)
			attendance = attendance_by_employee_date[(row.employee, getdate(row.attendance_date))]

			overlaps_attendance = (
				attendance.in_time
				and attendance.out_time
				and from_time < get_datetime(attendance.out_time)
				and to_time > get_datetime(attendance.in_time)
			)
			overlaps_checkin = any(
				from_time < checkin_time < to_time
				for checkin_time in checkin_times_by_employee.get(row.employee, [])
			)

			if overlaps_attendance or overlaps_checkin:
				errors.append(
					_(
						"Row {0}: From Time and To Time overlap the existing checkins of Employee <b>{1}</b>. Enter the OT time outside the punched time."
					).format(row.idx, row.employee)
				)

		if errors:
			frappe.throw("<br>".join(errors), title=_("Overlapping Checkins"))

	def recalculate_ot_hours_for_ot_rows(self, rows, attendance_by_employee_date):
		"""Set Attn OT Hrs and Allowed OT from the Attendance in/out against the shift, the same way
		OT Allowance Entry calculates them."""
		shifts = list({attendance.shift for attendance in attendance_by_employee_date.values() if attendance.shift})
		if not shifts:
			return

		shift_types = {
			shift_type.name: shift_type
			for shift_type in frappe.get_all(
				"Shift Type",
				filters={"name": ["in", shifts]},
				fields=["name", "start_time", "end_time"],
			)
		}
		personal_out_logs = self.get_personal_out_logs_for_ot_rows(rows)

		for row in rows:
			attendance_date = getdate(row.attendance_date)
			attendance = attendance_by_employee_date[(row.employee, attendance_date)]
			shift_type = shift_types.get(attendance.shift)
			if not (shift_type and attendance.in_time and attendance.out_time):
				continue

			in_time = get_datetime(attendance.in_time)
			out_time = get_datetime(attendance.out_time)
			start_time = get_timedelta(shift_type.start_time)
			end_time = get_timedelta(shift_type.end_time)

			shift_date = get_datetime(getdate(in_time))
			shift_start = shift_date + start_time
			shift_end = shift_date + end_time
			if end_time < start_time:
				shift_end += datetime.timedelta(days=1)

			ot_seconds = max((out_time - shift_end).total_seconds(), 0) + max(
				(shift_start - in_time).total_seconds(), 0
			)
			ot_seconds -= self.get_personal_out_seconds_after_shift(
				personal_out_logs.get((row.employee, attendance_date), []), shift_end
			)

			if ot_seconds < 30 * 60:
				ot_seconds = 0
			elif ot_seconds > 86399:
				continue

			ot_hours = str(datetime.timedelta(seconds=int(ot_seconds)))
			row.attn_ot_hrs = ot_hours
			row.allowed_ot = ot_hours

	def get_personal_out_logs_for_ot_rows(self, rows):
		personal_out_logs = {}
		for log in frappe.get_all(
			"Personal Out Log",
			filters=[
				["employee", "in", list({row.employee for row in rows})],
				["date", "in", list({getdate(row.attendance_date) for row in rows})],
				["is_cancelled", "=", 0],
			],
			fields=["employee", "date", "out_time", "in_time"],
		):
			personal_out_logs.setdefault((log.employee, getdate(log.date)), []).append(log)

		return personal_out_logs

	def get_personal_out_seconds_after_shift(self, personal_out_logs, shift_end):
		"""Personal out time that ends after the shift end, counted only from the shift end onwards."""
		shift_end_time = get_timedelta(shift_end.strftime("%H:%M:%S"))
		total_seconds = 0
		for log in personal_out_logs:
			if not (log.in_time and log.out_time):
				continue

			returned_at = get_timedelta(log.in_time)
			if returned_at <= shift_end_time:
				continue

			left_at = max(get_timedelta(log.out_time), shift_end_time)
			total_seconds += (returned_at - left_at).total_seconds()

		return total_seconds

	def create_ot_logs(self):
		"""Sync OT Logs with the OT Details rows, the same way OT Allowance Entry does."""
		rows_to_remove = [row for row in self.ot_details if row.ot_log and not is_ot_row_allowed(row)]
		linked_rows = [row for row in self.ot_details if row.ot_log and is_ot_row_allowed(row)]

		frappe.flags.in_ot_auto_sync = True
		try:
			self.remove_disallowed_ot_logs(rows_to_remove)
			self.update_linked_ot_logs(linked_rows)
			self.create_or_link_ot_logs(
				[row for row in self.ot_details if not row.ot_log and is_ot_row_allowed(row)]
			)
		finally:
			frappe.flags.in_ot_auto_sync = False

	def remove_disallowed_ot_logs(self, rows):
		if not rows:
			return

		ot_log_names = list({row.ot_log for row in rows})

		# Clear this request's saved links first, otherwise delete_doc finds them and raises LinkExistsError.
		OTDetails = frappe.qb.DocType("OT Details")
		(
			frappe.qb.update(OTDetails)
			.set(OTDetails.ot_log, None)
			.where(OTDetails.parenttype == self.doctype)
			.where(OTDetails.parent == self.name)
			.where(OTDetails.ot_log.isin(ot_log_names))
		).run()

		existing_ot_logs = set(frappe.get_all("OT Log", filters={"name": ["in", ot_log_names]}, pluck="name"))
		for ot_log_name in ot_log_names:
			if ot_log_name in existing_ot_logs:
				self.delete_or_cancel_ot_log(ot_log_name)

		for row in rows:
			row.ot_log = None

	def delete_or_cancel_ot_log(self, ot_log_name):
		"""Delete the OT Log. If another document still links to it, mark it cancelled instead."""
		save_point = "ot_request_delete_ot_log"
		frappe.db.savepoint(save_point)
		try:
			frappe.delete_doc("OT Log", ot_log_name, ignore_permissions=True)
		except frappe.LinkExistsError:
			frappe.db.rollback(save_point=save_point)
			frappe.clear_last_message()

			ot_log = frappe.get_doc("OT Log", ot_log_name)
			ot_log.is_cancelled = 1
			ot_log.save(ignore_permissions=True)
			ot_log.update_monthly_in_out_log()
			frappe.msgprint(_("OT Log {0} cancelled").format(ot_log_name))
		else:
			frappe.msgprint(_("OT Log {0} deleted").format(ot_log_name))

	def update_linked_ot_logs(self, rows):
		if not rows:
			return

		ot_logs = {
			ot_log.name: ot_log
			for ot_log in frappe.get_all(
				"OT Log",
				filters={"name": ["in", list({row.ot_log for row in rows})], "is_cancelled": 0},
				fields=[
					"name",
					"attn_ot_hrs",
					"allow",
					"allowed_ot",
					"remarks",
					"first_in",
					"last_out",
					"attendance",
				],
			)
		}

		for row in rows:
			ot_log = ot_logs.get(row.ot_log)
			if not ot_log:
				# The linked OT Log was removed or cancelled outside this request, so create a new one.
				row.ot_log = None
				continue

			if not self.is_ot_log_changed(ot_log, row):
				continue

			ot_log_doc = frappe.get_doc("OT Log", ot_log.name)
			ot_log_doc.update(
				{
					"attn_ot_hrs": row.attn_ot_hrs,
					"allow": row.allow,
					"allowed_ot": row.allowed_ot,
					"remarks": row.remarks,
					"first_in": row.first_in,
					"last_out": row.last_out,
					"attendance": row.attendance,
				}
			)
			ot_log_doc.save(ignore_permissions=True)
			ot_log_doc.update_monthly_in_out_log()

	def is_ot_log_changed(self, ot_log, row):
		return (
			cint(ot_log.allow) != cint(row.allow)
			or get_timedelta(ot_log.attn_ot_hrs) != get_timedelta(row.attn_ot_hrs)
			or get_timedelta(ot_log.allowed_ot) != get_timedelta(row.allowed_ot)
			or (ot_log.remarks or "") != (row.remarks or "")
			or get_timedelta(ot_log.first_in) != get_timedelta(row.first_in)
			or get_timedelta(ot_log.last_out) != get_timedelta(row.last_out)
			or (ot_log.attendance or "") != (row.attendance or "")
		)

	def create_or_link_ot_logs(self, rows):
		if not rows:
			return

		existing_logs = {}
		for log in frappe.get_all(
			"OT Log",
			filters=[
				["employee", "in", list({row.employee for row in rows})],
				["attendance_date", "in", list({row.attendance_date for row in rows})],
				["is_cancelled", "=", 0],
			],
			fields=["name", "employee", "attendance_date", "is_system_generated", "ot_request"],
		):
			existing_logs[(log.employee, getdate(log.attendance_date))] = log

		skipped_rows = []
		for row in rows:
			existing_log = existing_logs.get((row.employee, getdate(row.attendance_date)))

			if not existing_log:
				row.ot_log = self.create_ot_log(row)
			elif existing_log.ot_request == self.name:
				row.ot_log = existing_log.name
				self.update_system_generated_ot_log(existing_log.name, row)
			elif existing_log.is_system_generated:
				self.update_system_generated_ot_log(existing_log.name, row)
				row.ot_log = existing_log.name
			else:
				skipped_rows.append(row.idx)

		if skipped_rows:
			frappe.msgprint(
				_("OT Log was not created for rows {0} because a manual OT Log already exists.").format(
					", ".join(str(idx) for idx in skipped_rows)
				)
			)

	def create_ot_log(self, row):
		ot_log = frappe.new_doc("OT Log")
		ot_log.update(
			{
				"employee": row.employee,
				"employee_name": row.employee_name,
				"attendance_date": row.attendance_date,
				"attn_ot_hrs": row.attn_ot_hrs,
				"allow": row.allow,
				"allowed_ot": row.allowed_ot,
				"first_in": row.first_in,
				"last_out": row.last_out,
				"attendance": row.attendance,
				"remarks": row.remarks,
				"weekly_off": row.weekly_off,
				"company": row.company or self.company,
				"department": row.department,
				"branch": row.branch,
				"designation": row.designation,
				"is_system_generated": 0,
				"ot_request": self.name,
			}
		)
		ot_log.insert(ignore_permissions=True)
		return ot_log.name

	def update_system_generated_ot_log(self, ot_log_name, row):
		ot_log = frappe.get_doc("OT Log", ot_log_name)
		ot_log.update(
			{
				"attn_ot_hrs": row.attn_ot_hrs,
				"allow": row.allow,
				"allowed_ot": row.allowed_ot,
				"remarks": row.remarks,
				"first_in": row.first_in,
				"last_out": row.last_out,
				"attendance": row.attendance,
				"ot_request": self.name,
				"is_system_generated": 0,
			}
		)
		ot_log.save(ignore_permissions=True)
		ot_log.update_monthly_in_out_log()

	def before_insert(self):
		if self.amended_from:
			self.ot_details = []

	def on_cancel(self):
		self.delete_checkins_from_ot_details()

		ot_logs = frappe.get_all(
			"OT Log", filters={"ot_request": self.name, "is_cancelled": 0}, pluck="name"
		)
		for ot_log_name in ot_logs:
			ot_log = frappe.get_doc("OT Log", ot_log_name)
			ot_log.is_cancelled = 1
			ot_log.save(ignore_permissions=True)
			ot_log.update_monthly_in_out_log()

	def delete_checkins_from_ot_details(self):
		rows_with_checkins = [
			row for row in self.ot_details if row.in_checkin or row.out_checkin
		]
		self.delete_ot_row_checkins(rows_with_checkins)

	def reverse_checkins_for_changed_ot_rows(self):
		"""Remove the checkins of rows whose From Time or To Time changed, or that were removed, so the
		next Create OT creates them again with the new times."""
		doc_before_save = self.get_doc_before_save()
		if not doc_before_save:
			return

		current_rows = {row.name: row for row in self.ot_details}
		changed_rows = []
		for previous_row in doc_before_save.get("ot_details", []):
			if not (previous_row.in_checkin or previous_row.out_checkin):
				continue

			row = current_rows.get(previous_row.name)
			if row and not self.is_ot_time_changed(row, previous_row):
				continue

			changed_rows.append(previous_row)
			if row:
				row.in_checkin = None
				row.out_checkin = None

		if not changed_rows:
			return

		self.delete_ot_row_checkins(changed_rows)
		frappe.msgprint(
			_(
				"Checkins of rows {0} were removed because From Time or To Time changed or the row was removed."
			).format(", ".join(str(row.idx) for row in changed_rows))
		)

	def is_ot_time_changed(self, row, previous_row):
		if not row.from_time or not row.to_time:
			return True

		return get_datetime(row.from_time) != get_datetime(previous_row.from_time) or get_datetime(
			row.to_time
		) != get_datetime(previous_row.to_time)

	def delete_ot_row_checkins(self, rows):
		"""Delete the checkins created from the given OT Details rows and remove their OT duration from the
		linked Attendance."""
		checkin_names = []
		ot_hours_by_attendance = {}
		for row in rows:
			row_checkins = [name for name in (row.in_checkin, row.out_checkin) if name]
			if not row_checkins:
				continue

			checkin_names.extend(row_checkins)
			# Hours were added only when both checkins were created, so subtract them only in that case.
			if row.attendance and row.from_time and row.to_time and row.in_checkin and row.out_checkin:
				ot_hours_by_attendance[row.attendance] = ot_hours_by_attendance.get(
					row.attendance, 0
				) + time_diff_in_hours(row.to_time, row.from_time)

		if not checkin_names:
			return

		# Clear the saved links first, otherwise the link check blocks deleting the checkins.
		OTDetails = frappe.qb.DocType("OT Details")
		(
			frappe.qb.update(OTDetails)
			.set(OTDetails.in_checkin, None)
			.set(OTDetails.out_checkin, None)
			.where(OTDetails.parenttype == self.doctype)
			.where(OTDetails.parent == self.name)
			.where(OTDetails.name.isin([row.name for row in rows]))
		).run()

		existing_checkins = frappe.get_all(
			"Employee Checkin", filters={"name": ["in", checkin_names]}, pluck="name"
		)
		for checkin_name in existing_checkins:
			frappe.delete_doc("Employee Checkin", checkin_name, ignore_permissions=True)

		self.restore_attendance_after_checkin_delete(ot_hours_by_attendance)

	def restore_attendance_after_checkin_delete(self, ot_hours_by_attendance):
		"""Subtract the removed OT hours from the Attendance working hours and set in/out to the first and
		last remaining punch. Attendance without any remaining punch keeps its in/out times."""
		if not ot_hours_by_attendance:
			return

		attendance_names = list(ot_hours_by_attendance)
		working_hours_by_attendance = {
			attendance.name: attendance.working_hours
			for attendance in frappe.get_all(
				"Attendance",
				filters={"name": ["in", attendance_names]},
				fields=["name", "working_hours"],
			)
		}

		checkin_times_by_attendance = {}
		for checkin in frappe.get_all(
			"Employee Checkin",
			filters={"attendance": ["in", attendance_names]},
			fields=["attendance", "time"],
		):
			checkin_times_by_attendance.setdefault(checkin.attendance, []).append(get_datetime(checkin.time))

		for attendance_name, working_hours in working_hours_by_attendance.items():
			values = {
				"working_hours": flt(
					max(0, (working_hours or 0) - ot_hours_by_attendance[attendance_name]), 2
				)
			}
			checkin_times = checkin_times_by_attendance.get(attendance_name)
			if checkin_times:
				values["in_time"] = min(checkin_times)
				values["out_time"] = max(checkin_times)

			frappe.db.set_value("Attendance", attendance_name, values)


@frappe.whitelist()
def fill_employee_details(department_head, branch=None, gender=None):
	filters = {"reports_to": department_head, "status": "Active"}
	if branch:
		filters["branch"] = branch
	if gender:
		filters["gender"] = gender

	employees = frappe.get_all("Employee", filters=filters, fields=["name", "employee_name"])
	if employees:
		return employees

	frappe.msgprint(_("There is no Employees for Selected Department Head."))
