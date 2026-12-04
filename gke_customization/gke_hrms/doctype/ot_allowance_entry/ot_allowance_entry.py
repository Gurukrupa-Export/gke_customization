# Copyright (c) 2025, Gurukrupa Export and contributors
# For license information, please see license.txt

# import frappe
# from frappe.model.document import Document
# from frappe.utils import getdate, add_to_date, get_datetime, get_datetime_str, time_diff, getdate, get_timedelta, get_time
# from frappe import _
# from hrms.hr.doctype.shift_assignment.shift_assignment import get_employee_shift_timings
# from datetime import timedelta, datetime
# from frappe.query_builder import DocType
# from frappe.query_builder.functions import IfNull, Sum, Timestamp, Date
# from frappe.query_builder import CustomFunction
# from collections import defaultdict

# class OTAllowanceEntry(Document):
# 	def autoname(self):
# 		company_abbr = frappe.db.get_value("Company", self.company, "abbr")
# 		if company_abbr:
# 			if self.branch:
# 				branch_short = self.branch.split('-')[-2]
# 				series = f"{company_abbr}-{branch_short}-OTA-.#####"
# 			else:
# 				series = f"{company_abbr}-OTA-.#####"

# 			self.name = frappe.model.naming.make_autoname(series)

# 	def validate(self):
# 		self.locked_by = frappe.session.user
# 		if self.workflow_state == "Create OT":
# 			self.make_ot_logs()
# 		if self.employee:
# 			existing= frappe.db.get_all(
# 				"OT Allowance Entry",
# 				filters={
# 					"from_date": self.from_date,
# 					"to_date": self.to_date,
# 					"employee": self.employee,
# 					"name": ["!=", self.name]
# 				},
# 				fields=["name", "locked_by"]
# 			)

# 			for entry in existing:
# 				if entry.locked_by and entry.locked_by != self.locked_by or entry.locked_by == self.locked_by:
# 					form_link = f"/app/ot-allowance-entry/{entry.name}"
# 					frappe.throw(
# 						f"This entry for {self.employee} from  {self.from_date} to {self.to_date} locked by another user: <b>{entry.locked_by}</b><br>"
# 						f"<a href='{form_link}' target='_blank'>View entry</a>"
# 					)

# 	def make_ot_logs(self):
# 		for log in self.ot_details:
# 			if get_timedelta(log.allowed_ot) > get_timedelta(log.attn_ot_hrs):
# 				frappe.throw(_("Allowed OT cannot be greater than Attendance OT Hours"))
# 			# if log.attendance_date and log.employee and log.allow:
# 			# 	exit_ot = frappe.db.get_value("OT Log",{'employee': log.employee, 'attendance_date': log.attendance_date},['name'])
# 			# 	if exit_ot:
# 			# 		continue
# 			# 	else:
# 			create_ot_log(log)
# 		# self.ot_details=[]
# 		frappe.msgprint(_("Records Updated"))

# 	@frappe.whitelist()
# 	def get_ot_details(self, from_log=False):
# 		Attendance = frappe.qb.DocType("Attendance")
# 		ShiftType = frappe.qb.DocType("Shift Type")
# 		OTLog = frappe.qb.DocType("OT Log")
# 		Employee = frappe.qb.DocType("Employee")
# 		PersonalOutLog = frappe.qb.DocType("Personal Out Log")

# 		conditions = self.get_conditions(Attendance, Employee, OTLog, from_log)

# 		To_Seconds = CustomFunction("TIME_TO_SEC", ["date"])
# 		ifelse = CustomFunction("IF", ["condition", "then", "else"])
# 		Time_Diff = CustomFunction("TIMEDIFF", ["cur_date", "due_date"])
# 		Time = CustomFunction("Time", ["time"])
# 		Sec_To_Time = CustomFunction("SEC_TO_TIME", ["date"])

# 		sub_query_personal_out_log = (
# 			frappe.qb.from_(PersonalOutLog)
# 			.select(IfNull(Sum(To_Seconds(PersonalOutLog.total_hours)), 0))
# 			.where(
# 				(PersonalOutLog.is_cancelled == 0) &
# 				(PersonalOutLog.employee == Attendance.employee) &
# 				(PersonalOutLog.date == Attendance.attendance_date) &
# 				(PersonalOutLog.out_time >= ShiftType.end_time)
# 			)
# 		)

# 		ot_hours = (
# 			To_Seconds(
# 				Time_Diff(
# 					Attendance.out_time,
# 					Timestamp(Date(Attendance.in_time), ShiftType.end_time)
# 				)
# 			)
# 			+ ifelse(
# 				Timestamp(Date(Attendance.in_time), ShiftType.start_time) > Attendance.in_time,
# 				To_Seconds(
# 					Time_Diff(
# 						Timestamp(Date(Attendance.in_time), ShiftType.start_time), Attendance.in_time
# 					)
# 				),
# 				0
# 			)
# 			- sub_query_personal_out_log
# 		).as_("attn_ot_hrs")

# 		query = (
# 			frappe.qb.from_(Attendance)
# 			.left_join(ShiftType).on(Attendance.shift == ShiftType.name)
# 			.left_join(OTLog).on((OTLog.attendance == Attendance.name) & (OTLog.is_cancelled == 0))
# 			.left_join(Employee).on(Attendance.employee == Employee.name)
# 			.select(
# 				Attendance.name.as_("attendance"),
# 				Attendance.employee,
# 				Attendance.employee_name,
# 				Employee.company,
# 				Employee.designation,
# 				Employee.department,
# 				Employee.branch,
# 				Sec_To_Time(ot_hours).as_("attn_ot_hrs"),
# 				Attendance.shift,
# 				Attendance.attendance_date,
# 				Time(Attendance.in_time).as_("first_in"),
# 				Time(Attendance.out_time).as_("last_out"),
# 				OTLog.name.as_("ot_log"),
# 				OTLog.allow,
# 				OTLog.allowed_ot,
# 				OTLog.remarks
# 			)
# 			.where(
# 				(Attendance.docstatus == 1) &
# 				(To_Seconds(Time_Diff(Attendance.out_time, Timestamp(Date(Attendance.in_time), ShiftType.end_time))) > 0)
# 			)
# 		)

# 		for condition in conditions:
# 			query = query.where(condition)

# 		data = query.run(as_dict=True)

# 		self.ot_details = []

# 		data =  data + self.get_weekoffs_ot(from_log)

# 		if not data:
# 			frappe.msgprint(_("No Records were found for the current filters"))
# 			return
# 		data = sorted(data, key=lambda x:x.get("attendance_date"))

# 		for row in data:
# 			if self.branch:
# 				if row.get("branch") != self.branch:
# 					continue

# 			if not row.get("allowed_ot"):
# 				row["allowed_ot"] = row.get("attn_ot_hrs")
# 			if row.get("allowed_ot") < timedelta(minutes=30):	# for excluding OT that are less than 30 min
# 				continue
# 			if row["allowed_ot"].total_seconds() > 86399:  # OT > 23:59:59 it shows invalid date in ui
# 				continue

# 			self.append("ot_details", row)

# 	def get_weekoffs_ot(self, from_log=False):
# 		holidays = self.get_emp_list()
# 		res = []

# 		for holiday_list, emp_list in holidays.items():
# 			holidays_list = frappe.get_all("Holiday", {"parent": holiday_list,
# 					"holiday_date":["between",[self.from_date, self.to_date]]}, ["holiday_date","weekly_off"])
# 			for emp in emp_list:
# 				res += self.get_weekoffs_ot_per_employee(from_log, emp, holidays_list)
# 		return res

# 	def get_weekoffs_ot_per_employee(self, from_log=False, emp = None, holidays = []):
# 		res = []
# 		final_result = []
# 		for holiday in holidays:
# 			shift_ass = frappe.db.get_value("Shift Assignment",
# 					{"employee": self.employee,
# 	  					"start_date": ["<=", holiday.holiday_date],
# 						"end_date": [">=", holiday.holiday_date],
# 						"docstatus": 1
# 	  				},
# 					['name','shift_type'], as_dict=1)
# 			default_shift = ''
# 			holiday_date = getdate(holiday.holiday_date)

# 			if shift_ass:
# 				default_shift = shift_ass.shift_type
# 				shift_start_date = holiday_date - timedelta(days=1)
# 			else:
# 				default_shift = emp.default_shift
# 				shift_start_date = holiday_date
# 			shift = get_shift(emp.name, holiday.holiday_date, default_shift)

# 			start_time = get_time(shift.start_time)

# 			# date_time = datetime.combine(shift_start_date, start_time)
# 			date_time = datetime.combine(getdate(holiday.holiday_date), get_time(shift.start_time))

# 			shift_timings = get_employee_shift_timings(emp.name, get_datetime(date_time), True)[1]
# 			filters = {
# 					"time":["between",[get_datetime_str(shift_timings.actual_start), get_datetime_str(shift_timings.actual_end)]],
# 					"employee": emp.name
# 			}
# 			fields = ["date(time) as date", "log_type as type", "time(time) as time", "time as date_time", "source","name as employee_checkin",
# 						f"date('{holiday.holiday_date}') as holiday", "employee", "employee_name","shift"]

# 			data = frappe.get_list("Employee Checkin", filters= filters, fields=fields, order_by='date_time')
# 			checkin = {}
# 			for row in data:
# 				if not checkin and row.type == "IN":
# 					checkin = {
# 						"attendance_date": row.holiday,
# 						"date_time": row.date_time,
# 						"first_in": row.time,
# 						"employee": row.employee,
# 						"employee_name": row.employee_name,
# 						"shift": row.shift,
# 						"weekly_off": holiday.weekly_off,
# 						"company": emp.company,
# 						"department": emp.department,
# 						"designation": emp.designation,
# 						"branch": emp.branch
# 					}
# 				elif checkin and row.type == "OUT":
# 					ot_log = {}
# 					ot_log = frappe.db.get_value("OT Log",{"attendance_date": row.holiday, "employee": row.employee, "is_cancelled":0, "first_in": checkin.get("first_in")},
# 												["name as ot_log", "allow", "allowed_ot", "remarks","attendance_date"], as_dict=1) or {}
# 					checkin.update(ot_log)
# 					checkin["last_out"] = row.time
# 					checkin["attn_ot_hrs"] = time_diff(row.date_time, checkin.get("date_time"))
# 					if not checkin.get("allowed_ot"):
# 						checkin["allowed_ot"] = time_diff(row.date_time, checkin.get("date_time"))
# 					if from_log:
# 						if checkin.get("ot_log"):
# 							res.append(checkin)
# 						checkin = {}
# 						continue
# 					res.append(checkin)
# 					checkin = {}
# 		# Group by attendance_date logic of two parts ot in weekof
# 		grouped = defaultdict(list)
# 		for entry in res:
# 			grouped[entry['attendance_date']].append(entry)
# 		for date, entries in grouped.items():
# 			if len(entries) > 1:
# 				base = dict(entries[0])

# 				total_ot = sum((e.get("attn_ot_hrs", timedelta()) for e in entries), timedelta())
# 				total_allowed_ot = sum((e.get("allowed_ot", timedelta()) for e in entries), timedelta())

# 				base["first_in"] = min(e.get("first_in") for e in entries)
# 				base["last_out"] = max(e.get("last_out") for e in entries)
# 				base["date_time"] = min(e.get("date_time") for e in entries)
# 				base["attn_ot_hrs"] = total_ot
# 				base["allowed_ot"] = total_ot
# 				base["attendance_date"] = base["attendance_date"]
# 				base["ot_log"] = base.get("ot_log")
# 				base["allow"] = base.get("allow")
# 				base["remarks"] = base.get("remarks")

# 				final_result.append(base)
# 			else:
# 				final_result.extend(entries)

# 		return final_result

# 	def get_emp_list(self):
# 		emp_list = []
# 		filters = {}
# 		if self.employee:
# 			filters["employee"] = self.employee
# 		if self.designation:
# 			filters["designation"] = self.designation
# 		if self.department:
# 			filters["department"] = self.department
# 		if self.company:
# 			filters["company"] = self.company

# 		emp_list = frappe.get_list("Employee", filters = filters, fields = ["default_shift","holiday_list","name","company", "designation", "department", "branch"])
# 		holidays = {}
# 		for emp in emp_list:
# 			if shift:=emp.get("default_shift") and not emp.get("holiday_list"):
# 				emp.holiday_list = frappe.db.get_value("Shift Type",shift,"holiday_list")

# 			if emp.holiday_list not in holidays:
# 				holidays[emp.holiday_list] = [emp]
# 			else:
# 				holidays[emp.holiday_list].append(emp)
# 		return holidays

# 	def get_conditions(self, Attendance, Employee, OTLog, from_log):
# 		from frappe.utils import getdate
# 		if not (self.from_date and self.to_date):
# 			frappe.throw(_("Invalid Date Range"))
# 		conditions = [
# 			(Attendance.attendance_date.between(getdate(self.from_date), getdate(self.to_date)))
# 		]
# 		if from_log:
# 			conditions.append((OTLog.name.isnotnull()))

# 		if self.punch_id or self.employee:
# 			if not self.employee:
# 				self.employee = frappe.db.get_value("Employee",{"attendance_device_id":self.punch_id},'name')
# 			conditions.append((Attendance.employee == self.employee))

# 		if self.employee_name:
# 			conditions.append((Attendance.employee_name.like(f"%{self.employee_name}%")))

# 		sub_query_filter = [
# 			(Employee.product_incentive_applicable == 1)
# 		]

# 		if self.company:
# 			sub_query_filter.append((Employee.company == self.company))
# 		else:
# 			frappe.throw(_("Company is mandatory"))

# 		if self.branch:
# 			sub_query_filter.append((Employee.branch == self.branch))

# 		if self.department:
# 			sub_query_filter.append((Employee.department == self.department))

# 		if self.designation:
# 			sub_query_filter.append((Employee.designation == self.designation))

# 		sub_query = (
# 			frappe.qb.from_(Employee)
# 			.select(Employee.name)
# 		)
# 		for filter in sub_query_filter:
# 			sub_query = sub_query.where(filter)

# 		conditions.append((Attendance.employee.isin(sub_query)))

# 		return conditions

# def create_ot_log(ref_doc):
# 	if ref_doc.ot_log:
# 		doc = frappe.get_doc("OT Log",ref_doc.ot_log)
# 		if doc.allow and not ref_doc.allow:
# 			doc.delete()
# 			return
# 		# if ref_doc.attendance_date == doc.attendance_date:
# 	else:
# 		if not ref_doc.allow:
# 			return
# 		doc = frappe.new_doc("OT Log")
# 	fields = ["employee","employee_name","attendance_date","attn_ot_hrs","allow","allowed_ot","first_in","last_out","attendance","remarks", "weekly_off","ot_allowance_entry"]
# 	data = {}
# 	for field in fields:
# 		# field == 'ot_allowance_entry'
# 		data[field] = ref_doc.get(field)

# 	doc.update(data)
# 	doc.save()
# 	return doc.name


# def get_shift(employee, date, default_shift):
# 	shift = frappe.db.get_value("Shift Assignment",
# 				{
# 					"employee": employee,
# 	 				"start_date": ["<=", date],
# 					"end_date": [">=",date],
# 					"status": "Active",
# 					"docstatus": 1
# 				},
# 			['shift_type'] )

# 	if not shift:
# 		shift = default_shift
# 	det = frappe.db.get_value("Shift Type", shift, ["name", "start_time", "end_time", "shift_hours", "begin_check_in_before_shift_start_time", "allow_check_out_after_shift_end_time"], as_dict=1)
# 	return det

# Copyright (c) 2025, Gurukrupa Export and contributors
# For license information, please see license.txt

from collections import defaultdict
from datetime import datetime, timedelta

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.query_builder import CustomFunction, DocType
from frappe.query_builder.functions import Date, Timestamp
from frappe.utils import (
    add_to_date,
    get_datetime,
    get_datetime_str,
    get_time,
    get_timedelta,
    getdate,
    time_diff,
)
from hrms.hr.doctype.shift_assignment.shift_assignment import get_employee_shift_timings
from pypika.terms import Case


class OTAllowanceEntry(Document):
    def autoname(self):
        company_abbr = frappe.db.get_value("Company", self.company, "abbr")
        if company_abbr:
            if self.branch:
                branch_short = self.branch.split("-")[-2]
                series = f"{company_abbr}-{branch_short}-OTA-.#####"
            else:
                series = f"{company_abbr}-OTA-.#####"

            self.name = frappe.model.naming.make_autoname(series)

    def validate(self):
        self.locked_by = frappe.session.user
        if self.workflow_state == "Create OT":
            self.make_ot_logs()
        if self.employee:
            existing = frappe.db.get_all(
                "OT Allowance Entry",
                filters={
                    "from_date": self.from_date,
                    "to_date": self.to_date,
                    "employee": self.employee,
                    "name": ["!=", self.name],
                },
                fields=["name", "locked_by"],
            )

            for entry in existing:
                if (
                    entry.locked_by
                    and entry.locked_by != self.locked_by
                    or entry.locked_by == self.locked_by
                ):
                    form_link = f"/app/ot-allowance-entry/{entry.name}"
                    frappe.throw(
                        f"This entry for {self.employee} from  {self.from_date} to {self.to_date} locked by another user: <b>{entry.locked_by}</b><br>"
                        f"<a href='{form_link}' target='_blank'>View entry</a>"
                    )

    def make_ot_logs(self):
        logged_days = self.get_days_with_active_ot_log()
        for log in self.ot_details:
            if not log.allow_excess_ot and get_timedelta(
                log.allowed_ot
            ) > get_timedelta(log.attn_ot_hrs):
                frappe.throw(_("Allowed OT cannot be greater than Attendance OT Hours"))

            if (
                not log.ot_log
                and (log.employee, getdate(log.attendance_date)) in logged_days
            ):
                continue

            create_ot_log(ref_doc=log)
        frappe.msgprint(_("Records Updated"))

    def get_days_with_active_ot_log(self):
        """(employee, date) pairs that already have an uncancelled OT Log,
        such as one created automatically on attendance submit."""
        employees = list(
            {log.employee for log in self.ot_details if not log.ot_log and log.employee}
        )
        if not employees:
            return set()
        dates = [
            getdate(log.attendance_date)
            for log in self.ot_details
            if log.attendance_date
        ]
        active_logs = frappe.get_all(
            "OT Log",
            filters=[
                ["employee", "in", employees],
                ["attendance_date", "between", [min(dates), max(dates)]],
                ["is_cancelled", "=", 0],
            ],
            fields=["employee", "attendance_date"],
        )
        return {(log.employee, getdate(log.attendance_date)) for log in active_logs}

    @frappe.whitelist()
    def get_ot_details(self, from_log=False):
        Attendance = frappe.qb.DocType("Attendance")
        ShiftType = frappe.qb.DocType("Shift Type")
        OTLog = frappe.qb.DocType("OT Log")
        Employee = frappe.qb.DocType("Employee")

        conditions = self.get_conditions(Attendance, Employee, OTLog, from_log)
        To_Seconds = CustomFunction("TIME_TO_SEC", ["date"])
        ifelse = CustomFunction("IF", ["condition", "then", "else"])
        Time_Diff = CustomFunction("TIMEDIFF", ["cur_date", "due_date"])
        Time = CustomFunction("Time", ["time"])
        Sec_To_Time = CustomFunction("SEC_TO_TIME", ["date"])

        shift_start_ts = Timestamp(Date(Attendance.in_time), ShiftType.start_time)
        shift_end_ts = (
            Case()
            .when(
                ShiftType.end_time < ShiftType.start_time,
                Timestamp(Date(Attendance.in_time) + 1, ShiftType.end_time),
            )
            .else_(Timestamp(Date(Attendance.in_time), ShiftType.end_time))
        )

        # Rough pre-filter only — kept from before, just to decide which
        # attendances are OT candidates. Real OT is recomputed below from
        # actual checkin pairs, since this figure only looks at first_in/last_out.
        ot_hours = (
            ifelse(
                Attendance.out_time > shift_end_ts,
                To_Seconds(Time_Diff(Attendance.out_time, shift_end_ts)),
                0,
            )
            + ifelse(
                shift_start_ts > Attendance.in_time,
                To_Seconds(Time_Diff(shift_start_ts, Attendance.in_time)),
                0,
            )
        ).as_("attn_ot_hrs")

        query = (
            frappe.qb.from_(Attendance)
            .left_join(ShiftType)
            .on(Attendance.shift == ShiftType.name)
            .left_join(OTLog)
            .on((OTLog.attendance == Attendance.name) & (OTLog.is_cancelled == 0))
            .left_join(Employee)
            .on(Attendance.employee == Employee.name)
            .select(
                Attendance.name.as_("attendance"),
                Attendance.employee,
                Employee.company,
                Employee.designation,
                Employee.department,
                Employee.branch,
                Employee.old_employee_code,
                Sec_To_Time(ot_hours).as_("attn_ot_hrs"),
                Attendance.shift,
                Attendance.attendance_date,
                Time(Attendance.in_time).as_("first_in"),
                Time(Attendance.out_time).as_("last_out"),
                OTLog.name.as_("ot_log"),
                OTLog.allow,
                OTLog.allowed_ot,
                OTLog.remarks,
            )
            .where(
                (Attendance.docstatus == 1)
                & (Attendance.in_time.isnotnull())
                & (Attendance.out_time.isnotnull())
                & (
                    (shift_start_ts > Attendance.in_time)
                    | (To_Seconds(Time_Diff(Attendance.out_time, shift_end_ts)) > 0)
                )
            )
        )

        for condition in conditions:
            query = query.where(condition)

        filtered_data = query.run(as_dict=True)

        attendance_checkin_times = self.get_attendance_checkin_times(filtered_data)

        data = []
        for row in filtered_data:
            if row.get("attendance"):
                if len(attendance_checkin_times.get(row["attendance"], [])) % 2 != 0:
                    continue
            data.append(row)

        self.ot_details = []

        data = data + self.get_weekoffs_ot(from_log)

        if not data:
            if not frappe.flags.in_ot_auto_sync:
                frappe.msgprint(_("No Records were found for the current filters"))
            return
        # data = sorted(data, key=lambda x:x.get("attendance_date"))
        data = sorted(
            data,
            key=lambda x: (x.get("old_employee_code") or "", x.get("attendance_date")),
        )

        shift_times = {}
        attendance_employee_names, employee_names = self.get_employee_names(data)
        ot_request_hours = self.get_ot_request_hrs_map(data)

        for row in data:
            if self.branch:
                if row.get("branch") != self.branch:
                    continue

            # --- Recompute real OT from checkin pairs (fixes the personal-out gap bug) ---
            if row.get("attendance") and row.get("shift"):
                start_td, end_td = self.get_shift_times(shift_times, row["shift"])

                logs = [
                    frappe._dict(time=time)
                    for time in attendance_checkin_times.get(row["attendance"], [])
                ]

                if len(logs) >= 2:
                    day = get_datetime(get_datetime(logs[0].time).date())
                    shift_start = day + start_td
                    shift_end = day + end_td
                    if end_td <= start_td:  # night shift crossing midnight
                        shift_end += timedelta(days=1)

                    early_floor = shift_start - timedelta(hours=12)
                    late_ceiling = shift_end + timedelta(hours=12)

                    ot_seconds = 0
                    for i in range(0, len(logs) - 1, 2):  # IN/OUT pairs
                        p_in, p_out = (
                            get_datetime(logs[i].time),
                            get_datetime(logs[i + 1].time),
                        )

                        # early OT: overlap of this pair with the pre-shift window
                        ot_seconds += max(
                            0,
                            (
                                min(p_out, shift_start) - max(p_in, early_floor)
                            ).total_seconds(),
                        )

                        # late OT: overlap of this pair with the post-shift window
                        ot_seconds += max(
                            0,
                            (
                                min(p_out, late_ceiling) - max(p_in, shift_end)
                            ).total_seconds(),
                        )

                    row["attn_ot_hrs"] = timedelta(seconds=ot_seconds)

            shift_start = self.get_shift_times(shift_times, row["shift"])[0]

            if row.get("first_in") and shift_start and row["first_in"] < shift_start:
                row["allowed_ot"] = row["attn_ot_hrs"]

            if not row.get("allowed_ot"):
                row["allowed_ot"] = row["attn_ot_hrs"]
            if row.get("allowed_ot") < timedelta(minutes=30):
                continue
            if row["allowed_ot"].total_seconds() > 86399:
                continue

            if row.get("attendance"):
                row.update(
                    {"employee_name": attendance_employee_names.get(row["attendance"])}
                )
            else:
                row.update({"employee_name": employee_names.get(row["employee"])})

            row["ot_request_hrs"] = None
            if row.get("employee") and row.get("attendance_date"):
                row["ot_request_hrs"] = ot_request_hours.get(
                    (row["employee"], getdate(row["attendance_date"]))
                )
            self.append("ot_details", row)

    def get_employee_names(self, data):
        attendance_names = list(
            {row["attendance"] for row in data if row.get("attendance")}
        )
        employees = list({row["employee"] for row in data if not row.get("attendance")})

        attendance_employee_names = {}
        if attendance_names:
            attendance_employee_names = dict(
                frappe.get_all(
                    "Attendance",
                    filters={"name": ["in", attendance_names]},
                    fields=["name", "employee_name"],
                    as_list=True,
                )
            )

        employee_names = {}
        if employees:
            employee_names = dict(
                frappe.get_all(
                    "Employee",
                    filters={"name": ["in", employees]},
                    fields=["name", "employee_name"],
                    as_list=True,
                )
            )

        return attendance_employee_names, employee_names

    def get_ot_request_hrs_map(self, data):
        """Batch version of get_ot_request_hrs, keyed by (employee, work start date)."""
        employees = list({row["employee"] for row in data if row.get("employee")})
        if not employees:
            return {}

        OTRequest = frappe.qb.DocType("OT Request")
        OTRequestDetail = frappe.qb.DocType("Overtime Request Details")

        rows = (
            frappe.qb.from_(OTRequestDetail)
            .inner_join(OTRequest)
            .on(OTRequestDetail.parent == OTRequest.name)
            .select(
                OTRequestDetail.employee_id,
                OTRequestDetail.work_start_date,
                OTRequestDetail.ot_hours,
            )
            .where(
                (OTRequest.docstatus == 1)
                & (OTRequest.workflow_state == "Create Checkin")
                & (OTRequestDetail.enable_ot_duration == 1)
                & (OTRequestDetail.employee_id.isin(employees))
                & (OTRequestDetail.work_start_date >= getdate(self.from_date))
                & (
                    OTRequestDetail.work_start_date
                    < add_to_date(getdate(self.to_date), days=1)
                )
            )
            .run(as_dict=True)
        )

        ot_request_hours = {}
        for row in rows:
            ot_request_hours.setdefault(
                (row.employee_id, getdate(row.work_start_date)), row.ot_hours
            )
        return ot_request_hours

    def get_attendance_checkin_times(self, rows):
        attendance_names = list(
            {row["attendance"] for row in rows if row.get("attendance")}
        )
        attendance_checkin_times = defaultdict(list)
        if not attendance_names:
            return attendance_checkin_times

        checkins = frappe.get_all(
            "Employee Checkin",
            filters={"attendance": ["in", attendance_names]},
            fields=["attendance", "time"],
            order_by="time asc",
        )
        for checkin in checkins:
            attendance_checkin_times[checkin.attendance].append(checkin.time)
        return attendance_checkin_times

    def get_shift_times(self, shift_times, shift):
        if shift not in shift_times:
            shift_times[shift] = frappe.db.get_value(
                "Shift Type", shift, ["start_time", "end_time"]
            )
        return shift_times[shift]

    def get_ot_request_hrs(self, employee, attendance_date):
        """Fetch ot_hours from Overtime Request Details child table of a submitted OT Request.

        Conditions:
        - Parent OT Request: workflow_state = 'Create Checkin', docstatus = 1 (submitted)
        - Child Overtime Request Details: enable_ot_duration = 1
        - Child: employee_id matches the given employee
        - Child: DATE(work_start_date) matches attendance_date
        """
        if not employee or not attendance_date:
            return None

        OTRequest = frappe.qb.DocType("OT Request")
        OTRequestDetail = frappe.qb.DocType("Overtime Request Details")
        DateFunc = CustomFunction("DATE", ["dt"])

        result = (
            frappe.qb.from_(OTRequestDetail)
            .inner_join(OTRequest)
            .on(OTRequestDetail.parent == OTRequest.name)
            .select(OTRequestDetail.ot_hours)
            .where(
                (OTRequest.docstatus == 1)
                & (OTRequest.workflow_state == "Create Checkin")
                & (OTRequestDetail.enable_ot_duration == 1)
                & (OTRequestDetail.employee_id == employee)
                & (
                    DateFunc(OTRequestDetail.work_start_date)
                    == getdate(attendance_date)
                )
            )
            .limit(1)
            .run(as_dict=True)
        )

        if result:
            return result[0].get("ot_hours")
        return None

    def get_weekoffs_ot(self, from_log=False):
        holidays = self.get_emp_list()
        res = []

        for holiday_list, emp_list in holidays.items():
            holidays_list = frappe.get_all(
                "Holiday",
                {
                    "parent": holiday_list,
                    "holiday_date": [
                        "between",
                        [getdate(self.from_date), getdate(self.to_date)],
                    ],
                },
                ["holiday_date", "weekly_off"],
            )
            for emp in emp_list:
                res += self.get_weekoffs_ot_per_employee(from_log, emp, holidays_list)
        return res

    def get_weekoffs_ot_per_employee(self, from_log=False, emp=None, holidays=[]):
        res = []
        final_result = []
        shift_assignments = self.__dict__.setdefault(
            "_weekly_off_shift_assignments", {}
        )
        for holiday in holidays:
            # The lookup uses self.employee, so the result is the same for every employee on a given holiday
            shift_assignment_key = (self.employee, getdate(holiday.holiday_date))
            if shift_assignment_key not in shift_assignments:
                shift_assignments[shift_assignment_key] = frappe.db.get_value(
                    "Shift Assignment",
                    {
                        "employee": self.employee,
                        "start_date": ["<=", holiday.holiday_date],
                        "end_date": [">=", holiday.holiday_date],
                        "docstatus": 1,
                    },
                    ["name", "shift_type"],
                    as_dict=1,
                )
            shift_ass = shift_assignments[shift_assignment_key]
            default_shift = ""

            if shift_ass:
                default_shift = shift_ass.shift_type
            else:
                default_shift = emp.default_shift
            shift = get_shift(emp.name, holiday.holiday_date, default_shift)

            date_time = datetime.combine(
                getdate(holiday.holiday_date), get_time(shift.start_time)
            )

            shift_timings = get_employee_shift_timings(
                emp.name, get_datetime(date_time), True
            )[1]
            # filters = {
            # 		"time":["between",[get_datetime_str(shift_timings.actual_start), get_datetime_str(shift_timings.actual_end)]],
            # 		"employee": emp.name
            # }
            # fields = ["date(time) as date", "log_type as type", "time(time) as time", "time as date_time", "source","name as employee_checkin",
            # 			f"date('{holiday.holiday_date}') as holiday", "employee", "shift"]
            # 			# f"date('{holiday.holiday_date}') as holiday", "employee", "employee_name","shift"]

            # data = frappe.get_list("Employee Checkin", filters= filters, fields=fields, order_by='date_time')
            Checkin = DocType("Employee Checkin")
            Date = CustomFunction("DATE", ["time"])
            Time = CustomFunction("TIME", ["time"])

            query = (
                frappe.qb.from_(Checkin)
                .select(
                    Date(Checkin.time).as_("date"),
                    Checkin.log_type.as_("type"),
                    Time(Checkin.time).as_("time"),
                    Checkin.time.as_("date_time"),
                    Checkin.source,
                    Checkin.name.as_("employee_checkin"),
                    Date(frappe.utils.cstr(holiday.holiday_date)).as_("holiday"),
                    Checkin.employee,
                    Checkin.shift,
                )
                .where(Checkin.employee == emp.name)
                .where(
                    Checkin.time.between(
                        get_datetime_str(shift_timings.actual_start),
                        get_datetime_str(shift_timings.actual_end),
                    )
                )
                .orderby(Checkin.date_time)
            )

            data = query.run(as_dict=1)
            checkin = {}
            for row in data:
                if not checkin and row.type == "IN":
                    checkin = {
                        "attendance_date": row.holiday,
                        "date_time": row.date_time,
                        "first_in": row.time,
                        "employee": row.employee,
                        "employee_name": row.employee_name,
                        "shift": row.shift,
                        "weekly_off": holiday.weekly_off,
                        "old_employee_code": emp.old_employee_code,
                        "company": emp.company,
                        "department": emp.department,
                        "designation": emp.designation,
                        "branch": emp.branch,
                    }
                elif checkin and row.type == "OUT":
                    ot_log = {}
                    ot_log = (
                        frappe.db.get_value(
                            "OT Log",
                            {
                                "attendance_date": row.holiday,
                                "employee": row.employee,
                                "is_cancelled": 0,
                                "first_in": checkin.get("first_in"),
                            },
                            [
                                "name as ot_log",
                                "allow",
                                "allowed_ot",
                                "remarks",
                                "attendance_date",
                            ],
                            as_dict=1,
                        )
                        or {}
                    )
                    checkin.update(ot_log)
                    checkin["last_out"] = row.time
                    checkin["attn_ot_hrs"] = time_diff(
                        row.date_time, checkin.get("date_time")
                    )
                    if not checkin.get("allowed_ot"):
                        checkin["allowed_ot"] = time_diff(
                            row.date_time, checkin.get("date_time")
                        )
                    if from_log:
                        if checkin.get("ot_log"):
                            res.append(checkin)
                        checkin = {}
                        continue
                    res.append(checkin)
                    checkin = {}
        # Group by attendance_date logic of two parts ot in weekof
        grouped = defaultdict(list)
        for entry in res:
            grouped[entry["attendance_date"]].append(entry)
        for date, entries in grouped.items():
            if len(entries) > 1:
                base = dict(entries[0])

                total_ot = sum(
                    (e.get("attn_ot_hrs", timedelta()) for e in entries), timedelta()
                )

                base["first_in"] = min(e.get("first_in") for e in entries)
                base["last_out"] = max(e.get("last_out") for e in entries)
                base["date_time"] = min(e.get("date_time") for e in entries)
                base["attn_ot_hrs"] = total_ot
                base["allowed_ot"] = total_ot
                base["attendance_date"] = base["attendance_date"]
                base["ot_log"] = base.get("ot_log")
                base["allow"] = base.get("allow")
                base["remarks"] = base.get("remarks")

                final_result.append(base)
            else:
                final_result.extend(entries)

        return final_result

    def get_emp_list(self):
        # emp_list = []
        # filters = {}
        # if self.employee:
        # 	filters["employee"] = self.employee
        # if self.designation:
        # 	filters["designation"] = self.designation
        # if self.department:
        # 	filters["department"] = self.department
        # if self.company:
        # 	filters["company"] = self.company

        # emp_list = frappe.get_list("Employee", filters = filters, fields = ["default_shift","holiday_list","name","company", "designation", "department", "branch"])
        Employee = DocType("Employee")

        query = frappe.qb.from_(Employee).select(
            Employee.default_shift,
            Employee.holiday_list,
            Employee.name,
            Employee.company,
            Employee.designation,
            Employee.department,
            Employee.branch,
            Employee.old_employee_code,
        )
        if self.employee:
            query = query.where(Employee.name == self.employee)
        if self.designation:
            query = query.where(Employee.designation == self.designation)
        if self.department:
            query = query.where(Employee.department == self.department)
        if self.company:
            query = query.where(Employee.company == self.company)

        emp_list = query.run(as_dict=1)
        holidays = {}
        for emp in emp_list:
            if shift := emp.get("default_shift") and not emp.get("holiday_list"):
                emp.holiday_list = frappe.db.get_value(
                    "Shift Type", shift, "holiday_list"
                )

            if emp.holiday_list not in holidays:
                holidays[emp.holiday_list] = [emp]
            else:
                holidays[emp.holiday_list].append(emp)
        return holidays

    def get_conditions(self, Attendance, Employee, OTLog, from_log):
        from frappe.utils import getdate

        if not (self.from_date and self.to_date):
            frappe.throw(_("Invalid Date Range"))
        conditions = [
            (
                Attendance.attendance_date.between(
                    getdate(self.from_date), getdate(self.to_date)
                )
            )
        ]
        if from_log:
            conditions.append(OTLog.name.isnotnull())

        if self.punch_id or self.employee:
            if not self.employee:
                self.employee = frappe.db.get_value(
                    "Employee", {"attendance_device_id": self.punch_id}, "name"
                )
            conditions.append(Attendance.employee == self.employee)

        # if self.employee_name:
        # 	conditions.append((Attendance.employee_name.like(f"%{self.employee_name}%")))

        sub_query_filter = [(Employee.product_incentive_applicable == 1)]

        if self.company:
            sub_query_filter.append(Employee.company == self.company)
        else:
            frappe.throw(_("Company is mandatory"))

        if self.branch:
            sub_query_filter.append(Employee.branch == self.branch)

        if self.department:
            sub_query_filter.append(Employee.department == self.department)

        if self.designation:
            sub_query_filter.append(Employee.designation == self.designation)

        sub_query = frappe.qb.from_(Employee).select(Employee.name)
        for filter in sub_query_filter:
            sub_query = sub_query.where(filter)

        conditions.append(Attendance.employee.isin(sub_query))

        return conditions


def create_ot_log(ref_doc):
    if ref_doc.ot_log:
        doc = frappe.get_doc("OT Log", ref_doc.ot_log)
        if doc.allow and not ref_doc.allow:
            ref_doc.ot_log = None
            doc.delete()
            frappe.msgprint(f"OT Log {doc.name} deleted")
            return
    else:
        if not ref_doc.allow:
            return

        # check if ot log already exists
        if frappe.db.exists(
            "OT Log",
            {
                "attendance_date": ref_doc.attendance_date,
                "employee": ref_doc.employee,
                "is_cancelled": 0,
            },
        ):
            frappe.throw(_("OT Log already exists for this employee on this date"))
            return

        doc = frappe.new_doc("OT Log")
    fields = [
        "employee",
        "employee_name",
        "attendance_date",
        "attn_ot_hrs",
        "allow",
        "allowed_ot",
        "first_in",
        "last_out",
        "attendance",
        "remarks",
        "weekly_off",
        "ot_allowance_entry",
    ]
    data = {}
    for field in fields:
        # field == 'ot_allowance_entry'
        data[field] = ref_doc.get(field)

    ################## Edited By Aditya at 27-01-2026 ##################
    # update employe name as per attendance log
    data["employee_name"] = frappe.db.get_value(
        "Attendance", ref_doc.attendance, "employee_name"
    )
    data["ot_allowance_entry"] = ref_doc.get("parent", "")
    ################## Edited By Aditya at 27-01-2026 ##################
    # once HR reviews a log it is manual, so auto-sync must not overwrite it
    data["is_system_generated"] = 0

    doc.update(data)
    doc.save()
    ref_doc.ot_log = doc.name
    return doc.name


def get_shift(employee, date, default_shift):
    shift = frappe.db.get_value(
        "Shift Assignment",
        {
            "employee": employee,
            "start_date": ["<=", date],
            "end_date": [">=", date],
            "status": "Active",
            "docstatus": 1,
        },
        ["shift_type"],
    )

    if not shift:
        shift = default_shift
    det = frappe.db.get_value(
        "Shift Type",
        shift,
        [
            "name",
            "start_time",
            "end_time",
            "shift_hours",
            "begin_check_in_before_shift_start_time",
            "allow_check_out_after_shift_end_time",
        ],
        as_dict=1,
    )
    return det


SEARCH_RESULT_EXPIRY_IN_SECONDS = 3600
SEARCH_BACKGROUND_TIMEOUT_IN_SECONDS = 900
# Searches covering more employee days than this run in the background
SEARCH_BACKGROUND_THRESHOLD = 1000


@frappe.whitelist()
def start_get_ot_details(doc, from_log=False):
    """Run small searches inline and queue large ones so they are not limited by the request timeout."""
    doc_dict = frappe.parse_json(doc)
    entry = frappe.get_doc(doc_dict)
    entry.check_permission("read")

    if get_employee_days_to_search(doc_dict) <= SEARCH_BACKGROUND_THRESHOLD:
        entry.get_ot_details(from_log)
        return {
            "background": False,
            "ot_details": [row.as_dict() for row in entry.ot_details],
        }

    job_id = f"ot_allowance_entry_search::{frappe.session.user}::{doc_dict.get('name')}"
    job = frappe.enqueue(
        "gke_customization.gke_hrms.doctype.ot_allowance_entry.ot_allowance_entry.run_get_ot_details",
        queue="long",
        timeout=SEARCH_BACKGROUND_TIMEOUT_IN_SECONDS,
        job_id=job_id,
        deduplicate=True,
        doc=doc_dict,
        from_log=from_log,
        user=frappe.session.user,
    )
    if not job:
        frappe.throw(
            _(
                "A search is already running for this entry. Please wait for it to finish."
            )
        )
    return {"background": True}


def get_employee_days_to_search(doc_dict):
    if doc_dict.get("employee") or doc_dict.get("punch_id"):
        employee_count = 1
    else:
        # Branch is left out on purpose: the weekly off pass walks every employee of these filters
        filters = {
            fieldname: doc_dict[fieldname]
            for fieldname in ("company", "department", "designation")
            if doc_dict.get(fieldname)
        }
        employee_count = frappe.db.count("Employee", filters)

    if not (doc_dict.get("from_date") and doc_dict.get("to_date")):
        return 0
    days = (getdate(doc_dict["to_date"]) - getdate(doc_dict["from_date"])).days + 1
    return employee_count * max(days, 1)


def get_search_result_key(user, docname):
    return f"ot_allowance_entry_search_result::{user}::{docname}"


def run_get_ot_details(doc, from_log, user):
    docname = doc.get("name")
    try:
        entry = frappe.get_doc(doc)
        entry.get_ot_details(from_log)
        messages = list(frappe.local.message_log)
        frappe.local.message_log = []

        # A saved draft keeps the result even if the user has left the form.
        # Entries in the Create OT state are not saved here because saving creates OT Logs.
        if (
            entry.docstatus == 0
            and entry.workflow_state != "Create OT"
            and frappe.db.exists("OT Allowance Entry", entry.name)
        ):
            entry.save()
            frappe.db.commit()
            frappe.publish_realtime(
                "ot_allowance_entry_search_done",
                {
                    "success": True,
                    "saved": True,
                    "docname": entry.name,
                    "messages": messages,
                },
                user=user,
            )
            return

        result = {
            "ot_details": [row.as_dict() for row in entry.ot_details],
            "messages": messages,
        }
        frappe.cache.set_value(
            get_search_result_key(user, docname),
            frappe.as_json(result),
            expires_in_sec=SEARCH_RESULT_EXPIRY_IN_SECONDS,
        )
        frappe.publish_realtime(
            "ot_allowance_entry_search_done",
            {"success": True, "saved": False, "docname": docname},
            user=user,
        )
    except Exception:
        frappe.db.rollback()
        frappe.log_error(title="OT Allowance Entry Search Failed")
        frappe.publish_realtime(
            "ot_allowance_entry_search_done",
            {
                "success": False,
                "docname": docname,
                "error": frappe.get_traceback(with_context=False).splitlines()[-1],
            },
            user=user,
        )


@frappe.whitelist()
def get_ot_details_result(docname):
    if frappe.db.exists("OT Allowance Entry", docname):
        frappe.get_doc("OT Allowance Entry", docname).check_permission("read")
    else:
        # Unsaved entry: only the doctype level permission can be checked
        frappe.has_permission("OT Allowance Entry", "read", throw=True)
    result_key = get_search_result_key(frappe.session.user, docname)
    result = frappe.cache.get_value(result_key)
    frappe.cache.delete_value(result_key)
    return result
