// Copyright (c) 2026, Gurukrupa Export and contributors
// For license information, please see license.txt
const HRD_REQ_COMPANY_TABS  = [
					"manpower_planning",
					"recruitment",
					"attrition_retention",
					"attendance_discipline",
					"leave_management",
					"payroll_cost",
					"hr_compliance",
					"branch_hr",
					"diamond_industry_dashboard",
					"hr_head_dashboard",
					"predictive_analytics"
				];
frappe.pages["hr-deskboard"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("HR Summary Dashboards"),
		single_column: true,
	});
	wrapper.hr_deskboard = new HRDeskboard(page);
};

frappe.pages["hr-deskboard"].on_page_show = function (wrapper) {
	wrapper.hr_deskboard && wrapper.hr_deskboard.refresh();
};


const HRD_DETAIL_METHOD = "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_kpi_details";
const HRD_MP_METHOD = "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_manpower_planning";
const HRD_MP_DETAIL_METHOD = "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_manpower_details";
const HRD_REC_METHOD = "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_recruitment";
const HRD_REC_DETAIL_METHOD = "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_recruitment_details";
const HRD_ATT_METHOD = "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_attrition";
const HRD_ATT_DETAIL_METHOD = "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_attrition_details";
const HRD_ADC_METHOD = "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_attendance";
const HRD_ADC_DETAIL_METHOD = "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_attendance_details";
const HRD_ADC_CARDS = [
	{ key: "present", label: __("Present") },
	{ key: "absent", label: __("Absent") },
	{ key: "late", label: __("Late Coming") },
	{ key: "leave", label: __("Leave") },
	{ key: "overtime", label: __("Overtime") },
];
// Paged report tables: [data key, title, columns {f: field, l: label, r: right aligned}, page size 5]
const HRD_ADC_REPORTS = {
	late_comers: { title: __("Habitual Late Comers(>=5)"), cols: [{ f: "employee", l: "employee" }, { f: "employee_name", l: "employee_name" }, { f: "days", l: __("Late Days"), r: 1 }] },
	shifts: { title: __("Shift Wise Attendance"), cols: [{ f: "shift", l: __("Shift") }, { f: "punched", l: __("Punched Employees"), r: 1 }] },
	absentees: { title: __("Habitual Absentees"), cols: [{ f: "employee", l: "employee" }, { f: "employee_name", l: "employee_name" }, { f: "days", l: __("Absent Days"), r: 1 }] },
	unauthorized: { title: __("Unauthorized Absence"), cols: [{ f: "employee", l: "employee" }, { f: "attendance_date", l: "attendance_date", d: 1 }], note: __("first 2000") },
	red_flag: { title: __("Red Flag Employees"), cols: [{ f: "employee", l: "employee" }, { f: "employee_name", l: "employee_name" }, { f: "absent_days", l: "absent_days", r: 1 }, { f: "late_days", l: "late_days", r: 1 }] },
};
const HRD_LV_METHOD = "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_leave";
const HRD_LV_DETAIL_METHOD = "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_leave_details";
// Leave Management paged reports (rendered by render_adc_report): f field, l label, r right-aligned, p decimals, d date, lk link doctype
const HRD_LV_REPORTS = {
	lv_balance: { title: __("Employee Leave Balance"), cols: [{ f: "employee", l: "employee", lk: "Employee" }, { f: "employee_name", l: "employee_name" }, { f: "allocated_leave", l: "allocated_leave", r: 1, p: 1 }, { f: "used_leave", l: "used_leave", r: 1, p: 1 }, { f: "balance", l: "balance", r: 1, p: 1 }] },
	lv_calendar: { title: __("Department Leave Calendar"), cols: [{ f: "department", l: "department" }, { f: "leave_type", l: "leave_type" }, { f: "from_date", l: "from_date", d: 1 }, { f: "to_date", l: "to_date", d: 1 }, { f: "total_leave_days", l: "total_leave_days", r: 1, p: 0 }, { f: "status", l: "status" }] },
	lv_long: { title: __("Long Leave Cases"), cols: [{ f: "employee", l: "employee" }, { f: "employee_name", l: "employee_name" }, { f: "department", l: "department" }, { f: "leave_type", l: "leave_type" }, { f: "from_date", l: "from_date", d: 1 }, { f: "to_date", l: "to_date", d: 1 }, { f: "total_leave_days", l: "total_leave_days", r: 1, p: 0 }, { f: "description", l: "description" }, { f: "status", l: "status" }] },
};
const HRD_BHR_METHOD = "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_branch_hr";
const HRD_BHR_DETAIL_METHOD = "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_branch_hr_details";
const HRD_CMP_METHOD = "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_compliance";
const HRD_CMP_DETAIL_METHOD = "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_compliance_details";
const HRD_CMP_CARDS = [
	{ key: "pf", label: __("Total Provident Fund") },
	{ key: "esic", label: __("Total ESIC (Employee State Insurance)") },
	{ key: "pt", label: __("Total Professional Tax") },
	{ key: "lwf", label: __("Total LWF (Labour Welfare Fund)") },
];
const HRD_PAY_METHOD = "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_payroll";
const HRD_PAY_DETAIL_METHOD = "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_payroll_details";
const HRD_PAY_CARDS = [
	{ key: "monthly_salary", label: __("Monthly Salary Cost") },
	{ key: "ot", label: __("OT Cost") },
	{ key: "incentive", label: __("Incentive Cost") },
	{ key: "statutory", label: __("Statutory Cost") },
	{ key: "compliance", label: __("Compliance Cost") },
];
const HRD_PAY_REPORTS = {
	cost_per_employee: { title: __("Cost Per Employee"), cols: [{ f: "month", l: __("Month") }, { f: "employees", l: __("Employees"), r: 1, p: 0 }, { f: "total_salary", l: __("Total Salary"), r: 1, p: 0 }, { f: "cost_per_employee", l: __("Cost Per Employee"), r: 1, p: 2 }] },
	cost_per_department: { title: __("Cost Per Department"), cols: [{ f: "department", l: __("Department") }, { f: "employees", l: __("Employees"), r: 1, p: 0 }, { f: "total_salary", l: __("Total Salary"), r: 1, p: 0 }, { f: "cost_per_employee", l: __("Cost Per Employee"), r: 1, p: 2 }] },
};
// compact amounts for bar labels (Indian units)
const hrd_short = (v) => (v >= 1e7 ? (v / 1e7).toFixed(2) + " Cr" : v >= 1e5 ? (v / 1e5).toFixed(2) + " L" : v >= 1e3 ? (v / 1e3).toFixed(1) + " K" : format_number(v, null, 0));
const HRD_METHOD = "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_key_kpis";

const HRD_CARDS = [
	{ key: "total_employee", label: __("Total Employee") },
	{ key: "active_employees", label: __("Active Employees") },
	{ key: "new_joining", label: __("New Joining Employees") },
	// { key: "actual_strength", label: __("Actual Strength") },
	{ key: "manpower_budget", label: __("Manpower Budget") },
	{ key: "resignation", label: __("Resignation") },
	{ key: "total_vacancies", label: __("Total Vacancies") },
	{ key: "termination", label: __("Termination") },
];

const HRD_MP_CARDS = [
	{ key: "sanctioned_strength", label: __("Sanctioned Strength") },
	{ key: "actual_strength", label: __("Actual Strength") },
	{ key: "open_positions", label: __("Open Positions") },
	{ key: "upcoming_workforce", label: __("Upcoming Workforce Requirement") },
];

const HRD_REC_CARDS = [
	{ key: "total_requisition", label: __("Total Requisition") },
	{ key: "open_positions", label: __("Open Positions") },
	{ key: "position_filled", label: __("Position Filled") },
	{ key: "time_to_fill", label: __("Time to Fill") },
	{ key: "time_to_hire", label: __("Time To Hire") },
	{ key: "joining_ratio", label: __("Joining Ratio") },
];

const HRD_TABS = [
	{ key: "key_kpis", label: __("Key KPIs") },
	{ key: "manpower_planning", label: __("Manpower Planning") },
	{ key: "recruitment", label: __("Recruitment") },
	{ key: "attrition_retention", label: __("Attrition & Retention") },
	{ key: "attendance_discipline", label: __("Attendance & Discipline") },
	{ key: "leave_management", label: __("Leave Management") },
	{ key: "payroll_cost", label: __("Payroll Cost") },
	{ key: "hr_compliance", label: __("HR Compliance") },
	{ key: "branch_hr", label: __("Branch HR") },
	{ key: "employee_lifecycle_dashboard", label: __("Employee Lifecycle") },
	{ key: "diamond_industry_dashboard", label: __("Industry Specific") },
	{ key: "hr_head_dashboard", label: __("HR Group") },
	{ key: "predictive_analytics", label: __("Analytics(AI Ready)") },
];

const chart_titles = {
	branch: __("Branch"),
	department: __("Department"),
	grade: __("Grade"),
	cost_centre: __("Cost Centre"),
};
const HRD_STATUS_COLORS = { Rejected: "#e55a5a", Accepted: "#84bb4c", Open: "#a989c5", Other: "#949aab" };
const HRD_PYR_COLORS = ["#509ee3", "#2679d4", "#88bf4d", "#5f9230", "#a989c5", "#7a4fa3", "#ef8c8c", "#e0383e", "#f9d45c", "#f2b705", "#f2a86f", "#d9822b"];

const HRD_ELC_METHOD = "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_employee_lifecycle";
const HRD_ELC_DETAIL_METHOD = "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_employee_lifecycle_details";
const HRD_ELC_CARDS = [
	{ key: "onboarding", label: __("Onboarding") },
	{ key: "probation", label: __("In Probation") },
	{ key: "promotions", label: __("Promotions") },
	{ key: "transfers", label: __("Transfers") },
];
const HRD_DIA_METHOD = "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_diamond_industry";
const HRD_DIA_DETAIL_METHOD = "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_diamond_industry_details";

const HRD_DIA_CARDS = [
	{ key: "direct_labour", label: __("Direct Labour Strength") },
	{ key: "indirect_labour", label: __("Indirect Labour Strength") },
	{ key: "apprentice_strength", label: __("Apprentice Strength") },
	{ key: "offrole_strength", label: __("Off-Role Strength") },
	{ key: "part_time_strength", label: __("Part-Time Strength") },
	{ key: "male_strength", label: __("Male Strength") },
	{ key: "female_strength", label: __("Female Strength") },
];

const HRD_HRH_METHOD = "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_hr_head_dashboard";
const HRD_HRH_DETAIL_METHOD = "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_hr_head_details";

const HRD_PRED_METHOD = "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_predictive_analytics";
const HRD_PRED_DETAIL_METHOD = "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_predictive_details";

const HRD_PRED_CARDS = [
	{ key: "likely_to_resign", label: __("Likely To Resign Employees") },
	{ key: "retirement_forecast", label: __("Retirement Forecast") },
	{ key: "recruitment_forecast", label: __("Recruitment Forecast") },
	{ key: "salary_budget_forecast", label: __("Salary Budget Forecast"), sublabel: __("Monthly Average")},
	{ key: "attrition_forecast", label: __("Attrition Forecast") },
];

class HRDeskboard {
	constructor(page) {
		this.page = page;
		this.make_filters();
		this.refresh();
	}

	elc_filters() {
		return {
			employee: this.employee.get_value(),
		};
	}

	make_filters() {
		// Markup is in hr_deskboard.html, styling in hr_deskboard.css
		this.page.main.html(
			frappe.render_template("hr_deskboard", {
				tabs: HRD_TABS,
				cards: HRD_CARDS,
				mp_cards: HRD_MP_CARDS,
				rec_cards: HRD_REC_CARDS,
				dia_cards: HRD_DIA_CARDS,
				pred_cards: HRD_PRED_CARDS,
				soon_tabs: HRD_TABS.slice(12),
				cmp_cards: HRD_CMP_CARDS,
				pay_cards: HRD_PAY_CARDS,
				lv_reports: Object.keys(HRD_LV_REPORTS).map((k) => ({ key: k, title: HRD_LV_REPORTS[k].title })),
				att_cards: HRD_ADC_CARDS,
				att_reports: ["late_comers", "shifts", "absentees", "unauthorized"].map((k) => ({ key: k, title: HRD_ADC_REPORTS[k].title })),
			})
		);
		this.page.main.addClass("hrd-root");
		this.page.main
			.find(".hrd-pane")
			.prepend(`<div class="hrd-loader"><div class="hrd-spinner"></div><div>${__("Loading...")}</div></div>`);
		this.page.main.on("click", "[data-mp-card]", (e) => {
			const k = $(e.currentTarget).data("mp-card");
			this.show_mp_details(k, null, $(e.currentTarget).find(".hrd-label").text());
		});
		this.page.main.on("click", "[data-mp-status]", (e) => {
			const v = $(e.currentTarget).data("mp-status");
			this.show_mp_details("applicants", v, `${__("Recruitment Status")}: ${v}`);
		});
		this.page.main.on("click", "[data-rec-card]", (e) => {
			const k = $(e.currentTarget).data("rec-card");
			this.show_rec_details(k, null, $(e.currentTarget).find(".hrd-label").text());
		});
		this.page.main.on("click", "[data-rec-offer]", (e) => {
			const $r = $(e.currentTarget);
			this.show_rec_details("offer_month", $r.attr("data-rec-offer"), `${__("Job Offers")}: ${$r.attr("data-label")}`);
		});
		this.page.main.on("click", "[data-rec-source]", (e) => {
			const v = $(e.currentTarget).attr("data-rec-source");
			this.show_rec_details("source", v, `${__("Source")}: ${v}`);
		});
		this.page.main.on("click", "[data-mp-pyr]", (e) => {
			const grade = $(e.currentTarget).attr("data-grade");
			this.show_mp_details("grade", grade, `${__("Grade")}: ${grade}`);
		});
		// this.page.main.on("click", "[data-att-card]", (e) => {
		// 	const k = $(e.currentTarget).data("att-card");
		// 	this.show_att_details(k, null, $(e.currentTarget).find(".hrd-label").text());
		// });
		// 1. Click on count number -> Opens popup modal
		this.page.main.on("click", "[data-att-card] .hrd-value", (e) => {
			e.stopPropagation();
			const $card = $(e.currentTarget).closest("[data-att-card]");
			const kind = $card.attr("data-att-card");
			if (!["all", "critical", "involuntary", "voluntary"].includes(kind)) return;

			this.show_att_details(kind, null, $card.find(".hrd-label").text());
		});

		// 2. Click on card body -> Shows & filters Branch, Department, and Reports
		this.page.main.on("click", "[data-att-card]", (e) => {
			const kind = $(e.currentTarget).attr("data-att-card");
			if (!["all", "critical", "involuntary", "voluntary"].includes(kind)) return;

			this.selected_att_type = this.selected_att_type === kind ? "" : kind;
			this.page.main.find("[data-att-card]").removeClass("is-active");
			if (this.selected_att_type) {
				this.page.main.find(`[data-att-card="${kind}"]`).addClass("is-active");
			}
			this.refresh_attrition();
		});

		this.page.main.on("click", "[data-att-reason]", (e) => {
			const v = $(e.currentTarget).attr("data-att-reason");
			this.show_att_details("reason", v, `${__("Reason")}: ${v}`);
		});
		this.page.main.on("click", "[data-att-legend] tr[data-att-kind]", (e) => {
			const $r = $(e.currentTarget);
			this.show_att_details($r.attr("data-att-kind"), $r.attr("data-att-val"), $r.attr("data-att-val"));
		});
		this.page.main.on("click", "[data-att-tenure-val]", (e) => {
			const v = $(e.currentTarget).attr("data-att-tenure-val");
			this.show_att_details("tenure", v, `${__("Tenure of resignation")}: ${v}`);
		});
		
		this.page.main.on("click", "[data-pay-card]", (e) => {
			const k = $(e.currentTarget).data("pay-card");
			this.pay_details(k, null, $(e.currentTarget).find(".hrd-label").text());
		});
		this.page.main.on("click", "[data-bhr-kind]", (e) => {
			const $c = $(e.currentTarget);
			const kind = $c.attr("data-bhr-kind");
			const branch = $c.attr("data-bhr-branch");
			const label = { head_count: __("Head Count (Active)"), attrition: __("Attrition"), attendance: __("Attendance") }[kind];
			this.show_details(kind, { method: HRD_BHR_DETAIL_METHOD, args: { kind, value: branch, filters: this.pay_filters() }, title: `${label}: ${$c.attr("data-bhr-name")}` });
		});
		this.page.main.on("click", "[data-cmp-card]", (e) => {
			const k = $(e.currentTarget).data("cmp-card");
			this.cmp_details(k, null, $(e.currentTarget).find(".hrd-label").text());
		});
		this.page.main.on("click", "[data-lv-card]", (e) => {
			const k = $(e.currentTarget).data("lv-card");
			this.show_details(k, { method: HRD_LV_DETAIL_METHOD, args: { kind: k, filters: this.lv_filters() }, title: $(e.currentTarget).find(".hrd-label").text() });
		});
		this.page.main.on("click", "[data-lv-type]", (e) => {
			const t = $(e.currentTarget).attr("data-lv-type");
			this.show_details("utilization", { method: HRD_LV_DETAIL_METHOD, args: { kind: "utilization", value: t, filters: this.lv_filters() }, title: `${__("Leave Utilization")}: ${t}` });
		});
		this.page.main.on("click", "[data-adc-card]", (e) => {
			const k = $(e.currentTarget).data("adc-card");
			const f = this.get_filters();
			this.show_details(k, { method: HRD_ADC_DETAIL_METHOD, args: { kind: k, filters: this.adc_filters() }, title: $(e.currentTarget).find(".hrd-label").text() });
		});
		this.page.main.on("click", "[data-adc-report] [data-pg-prev], [data-adc-report] [data-pg-next]", (e) => {
			const $b = $(e.currentTarget);
			const key = $b.closest("[data-adc-report]").attr("data-adc-report");
			const st = this.adc_state[key];
			if (!st) return;
			const pages = Math.max(1, Math.ceil(st.rows.length / 5));
			st.pg = Math.min(pages - 1, Math.max(0, st.pg + ($b.is("[data-pg-next]") ? 1 : -1)));
			this.render_adc_report(key);
		});
		this.page.main.on("click", "[data-att-prev]", () => this.att_page(-1));
		this.page.main.on("click", "[data-att-next]", () => this.att_page(1));
		this.page.main.on("click", ".hrd-card[data-key]", (e) => {
			const key = $(e.currentTarget).data("key");
			if (key) this.show_details(key);
		});
		this.page.main.on("click", ".hrd-tab", (e) => this.show_tab($(e.currentTarget).data("tab")));
		this.show_tab("key_kpis");
		const $row = this.page.main.find(".hrd-filters");
		const today = frappe.datetime.get_today();
		// const add = (fieldname, label, fieldtype, options, extra = {}) => {
		// 	const $col = $('<div class="col-sm-2 col-xs-6"></div>').appendTo($row);
		// 	const control = frappe.ui.form.make_control(
		// 		Object.assign(
		// 			{
		// 				parent: $col,
		// 				df: Object.assign(
		// 					{ fieldname, label: __(label), fieldtype, options },
		// 					extra.df || {}
		// 				),
		// 				render_input: true,
		// 			},
		// 			{}
		// 		)
		// 	);
		// 	control.$col = $col;
		// 	if (extra.value) control.set_value(extra.value);
		// 	control.df.change = () => this.refresh();
		// 	return control;
		// };
		const add = (fieldname, label, fieldtype, options, extra = {}) => {
		const $col = $('<div class="col-sm-2 col-xs-6"></div>').appendTo($row);
		const control = frappe.ui.form.make_control({
				parent: $col,
				df: Object.assign(
					{ fieldname, label: __(label), fieldtype, options },
					extra.df || {}
				),
				only_input: extra.only_input || false,
				render_input: true,
			});
			control.$col = $col;
			if (extra.only_input) {
				$col.prepend(`<label class="control-label" style="font-size:12px;margin-bottom:4px;">${__(label)}</label>`);
			}
			if (extra.value) control.set_value(extra.value);
			control.df.change = () => this.refresh();
			return control;
		};

		this.page.main.on("click", "[data-elc-card]", (e) => {
			const k = $(e.currentTarget).data("elc-card");
			this.show_details(k, {
				method: HRD_ELC_DETAIL_METHOD,
				args: { kind: k, filters: this.elc_filters() },
				title: $(e.currentTarget).find(".hrd-label").text(),
			});
		});

		// Add this for Skill Category Wise & Level Wise table rows
		this.page.main.on("click", "[data-dia-card]", (e) => {
			const k = $(e.currentTarget).data("dia-card");
			this.show_details(k, {
				method: HRD_DIA_DETAIL_METHOD,
				args: { kind: k, filters: this.get_filters() },
				title: $(e.currentTarget).find(".hrd-label").text(),
			});
		});

		this.page.main.on("click", "[data-dia-row]", (e) => {
			const $el = $(e.currentTarget);
			const kind = $el.data("dia-row");
			const value = $el.data("dia-val");
			const label = $el.find("td:first").text().trim();

			this.show_details(`${kind}_${value}`, {
				method: HRD_DIA_DETAIL_METHOD,
				args: { kind: kind, value: value, filters: this.get_filters() },
				title: label,
			});
		});

		this.page.main.on("click", "[data-hrh-card]", (e) => {
			const k = $(e.currentTarget).data("hrh-card");
			this.show_details(`hrh_${k}`, {
				method: HRD_HRH_DETAIL_METHOD,
				args: { kind: k, filters: this.get_filters() },
				title: $(e.currentTarget).find(".hrd-label").text(),
			});
		});

		this.page.main.on("click", "[data-hrh-dept]", (e) => {
			const dept = $(e.currentTarget).data("hrh-dept");
			this.show_details(`hrh_sal_${dept}`, {
				method: HRD_HRH_DETAIL_METHOD,
				args: { kind: "salary_dept", value: dept, filters: this.get_filters() },
				title: `${dept} - ${__("Salary Cost")}`,
			});
		});

		this.from_date = add("from_date", "From Date", "Date", null, {
			value: frappe.datetime.year_start(),
		});
		this.to_date = add("to_date", "To Date", "Date", null, { value: today });

		const $comp_col = $('<div class="col-sm-2 col-xs-6"></div>').appendTo($row);

		// only showing Gurukrupa Export Private Limited company filter
		const ALLOWED_COMPANY = "Gurukrupa Export Private Limited";
		$comp_col.html(`
			<label class="control-label" style="font-size:12px;margin-bottom:4px;">${__("Company")}</label>
			<div class="dropdown hrd-comp-dd" style="position:relative;">
				<button type="button" class="btn btn-default btn-sm dropdown-toggle" data-toggle="dropdown"
					style="width:100%;text-align:left;display:flex;justify-content:space-between;align-items:center;height:28px;background:var(--control-bg);border:1px solid var(--border-color);">
					<span class="hrd-comp-label" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${ALLOWED_COMPANY}</span>
					<span class="caret"></span>
				</button>
			</div>
		`);

		let selected_companies = [ALLOWED_COMPANY];
		const update_comp_label = () => {
			$comp_col.find(".hrd-comp-label").text(ALLOWED_COMPANY);
		};

		this.company = {
			$col: $comp_col,
			df: { reqd: 0 },
			get_value: () => [ALLOWED_COMPANY],
			set_value: () => {
				selected_companies = [ALLOWED_COMPANY];
				update_comp_label();
			},
		};

		this.branch = add("branch", "Branch", "Link", "Branch");
		this.department = add("department", "Department", "Link", "Department");
		this.employee = add("employee", "Employee Code", "Link", "Employee");
		this.employee.$col.hide();
		this.refresh();
		// Month (HR Compliance): last 24 months, filters Salary Slip end_date
		const months = [];
		const d = new Date();
		for (let i = 0; i < 24; i++) {
			const x = new Date(d.getFullYear(), d.getMonth() - i, 1);
			const v = `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, "0")}`;
			months.push({ value: v, label: `${x.toLocaleString("en", { month: "short" })}'${String(x.getFullYear()).slice(2)}` });
		}
		this.month = add("month", "Month", "Select", months);
		this.month.set_value(months[0].value);
		this.month.$col.hide();
	}

	show_tab(key) {
		this.page.main.find(".hrd-tab").removeClass("active");
		this.page.main.find(`.hrd-tab[data-tab="${key}"]`).addClass("active");
		this.page.main.find(".hrd-pane").hide();
		this.page.main.find(`.hrd-pane[data-pane="${key}"]`).show();
		// Attendance & Discipline works on a day (default today); other tabs keep the year-to-date range
		if (this.from_date) {
			const adc = key === "attendance_discipline";
			if (adc !== this.adc_dates) {
				const yday = frappe.datetime.get_today(); // default day for Attendance & Discipline
				this.saved_dates = this.saved_dates || {};
				this.saved_dates[this.adc_dates ? "adc" : "other"] = [this.from_date.get_value(), this.to_date.get_value()];
				const [f, t] = this.saved_dates[adc ? "adc" : "other"] || (adc ? [yday, yday] : [frappe.datetime.year_start(), frappe.datetime.get_today()]);
				this.from_date.set_value(f);
				this.to_date.set_value(t);
				this.adc_dates = adc;
			}
		}
		this.tab = key;
		// Manpower Planning uses only Company and Branch
		// Recruitment uses only Company and Department
		
		const mp = key === "manpower_planning";
		const rec = key === "recruitment";
		const att = key === "attrition_retention"; // Company, Branch, Department
		const adc = key === "attendance_discipline"; // Date range, Company, Department
		const lv = key === "leave_management"; // Company, Department
		const hr = key === "hr_compliance";
		const pay = key === "payroll_cost" || key === "branch_hr"; // Company, Branch, Department
		const elc = key === "employee_lifecycle_dashboard";
		const dia = key === "diamond_industry_dashboard";
		const hrh = key === "hr_head_dashboard";
		const pred = key === "predictive_analytics"; 
		if (this.from_date) {
			this.from_date.$col.toggle(!hr && !elc && !pred);
			this.to_date.$col.toggle(!hr && !elc && !pred);
			this.month.$col.toggle(key === "hr_compliance");
			this.company.$col.toggle(!elc);
			this.company.df.reqd = !elc ? 1 : 0;
			this.company.$col.find(".control-label").toggleClass("reqd", !elc);
			this.department.$col.toggle(!mp && !elc);
			this.branch.$col.toggle(!rec && !lv && !elc);
			this.employee.$col.toggle(elc || lv);
		}
		if (this.company) this.refresh();
	}

	render_chart(name, rows, type = "bar") {
		const $el = this.page.main.find(`[data-mp-chart="${name}"]`).empty();
		if (!rows || !rows.length) {
			$el.html(`<div class="hrd-empty">${__("No results!")}</div>`);
			return;
		}
		if (name === "branch" || name === "department") return this.render_vbars(name, $el, rows);
		const colors = name === "recruitment" ? rows.map((r) => HRD_STATUS_COLORS[r.label]) : ["#ef8c8c"];
		this[`chart_${name}`] = new frappe.Chart($el[0], {
			type,
			height: type === "donut" ? 200 : 280,
			showLegend: type !== "donut",
			colors,
			data: { labels: rows.map((r) => r.label), datasets: [{ values: rows.map((r) => r.value) }] },
			barOptions: { spaceRatio: 0.4 },
			axisOptions: { xAxisMode: "tick", xIsSeries: false },
			isNavigable: true,
			tooltipOptions: { formatTooltipY: (v) => format_number(v, null, 0) },
		});
		$el.css("cursor", "pointer");
		$el[0].addEventListener("data-select", (e) => {
			const label = rows[e.index] && rows[e.index].label;
			if (!label) return;
			if (name === "recruitment")
				this.show_mp_details("applicants", label, `${__("Recruitment Status")}: ${label}`);
			else this.show_mp_details(name, label, `${chart_titles[name]}: ${label}`);
		});
	}

	// Vertical bars with full, tilted (45 degrees) labels - used where names are long (Branch / Department)
	render_vbars(name, $el, rows, onclick) {
		const esc = frappe.utils.escape_html;
		const max = Math.max(1, ...rows.map((r) => r.value));
		const longest = Math.max(...rows.map((r) => String(r.label).length));
		const labH = Math.min(220, Math.round(longest * 6.4 * 0.72) + 14);
		const barH = 200;
		$el.html(`<div class="hrd-vbars" style="padding-left:${Math.min(labH, 160)}px">${rows
			.map(
				(r) => `<div class="hrd-vb hrd-click" data-vb="${esc(r.label)}" title="${esc(r.label)}: ${format_number(r.value, null, 2)}">
					<div class="hrd-vb-val">${onclick ? hrd_short(r.value) : format_number(r.value, null, 0)}</div>
					<div class="hrd-vb-bar" style="height:${Math.max(2, (r.value * barH) / max)}px"></div>
					<div class="hrd-vb-lab" style="height:${labH}px"><span>${esc(r.label)}</span></div></div>`
			)
			.join("")}</div>`);
		$el.off("click.vb").on("click.vb", "[data-vb]", (e) => {
			const label = $(e.currentTarget).attr("data-vb");
			if (onclick) return onclick(label);
			this.show_mp_details(name, label, `${chart_titles[name]}: ${label}`);
		});
	}

	refresh_manpower() {
		const f = this.get_filters();
		const tok = this.begin_loading("manpower_planning");
		frappe.call({
			method: HRD_MP_METHOD,
			args: {
				filters: {
					company: f.company,
					branch: f.branch,
					from_date: f.from_date,
					to_date: f.to_date
				}
			},			
			error: () => this.end_loading("manpower_planning", tok),
			callback: (r) => {
				this.end_loading("manpower_planning", tok); // show the pane first so charts get their width
				const d = r.message || {};
				const $m = this.page.main;
				["sanctioned_strength", "actual_strength", "open_positions", "upcoming_workforce"].forEach((k) =>
					$m.find(`[data-mp="${k}"]`).text(format_number(d[k] || 0, null, 0))
				);
				const rs = d.recruitment_status || [];
				const total = rs.reduce((a, b) => a + b.value, 0);
				$m.find("[data-mp-legend]").html(
					rs
						.map(
							(x) => `<tr data-mp-status="${x.label}" class="hrd-click"><td><span class="hrd-dot" style="background:${HRD_STATUS_COLORS[x.label]}"></span>${__(x.label)}</td>
							<td style="text-align:right;white-space:nowrap">${format_number(x.value, null, 0)} (${total ? ((x.value * 100) / total).toFixed(2) : "0.00"}%)</td></tr>`
						)
						.join("") +
					`<tr style="border-top:1px solid var(--border-color)"><td><b>${__("Total")}</b></td><td><b>${format_number(total, null, 0)}</b></td></tr>`
				);
				this.render_chart("recruitment", total ? rs : [], "donut");
				["branch", "department", "grade", "cost_centre"].forEach((k) => this.render_chart(k, d[k]));

				// Manpower pyramid: Active headcount per RL level (grade), horizontal bars
				// const pyr = d.grade || [];
				// const esc = frappe.utils.escape_html;
				// const max = Math.max(1, ...pyr.map((r) => r.value));
				// $m.find("[data-mp-pyramid]").html(
				// 	pyr.length
				// 		? pyr
				// 			.map(
				// 				(r, i) => `<div class="hrd-pyr-row hrd-click" data-mp-pyr data-grade="${esc(r.label)}" title="${esc(r.label)}">
				// 					<div class="hrd-pyr-label">${esc(r.label)}</div>
				// 					<div class="hrd-pyr-bar" style="width:${(r.value * 70) / max}%;background:${HRD_PYR_COLORS[i % HRD_PYR_COLORS.length]}"></div>
				// 					<div class="hrd-pyr-val">${format_number(r.value, null, 0)}</div></div>`
				// 			)
				// 			.join("")
				// 		: `<div class="hrd-empty">${__("No results!")}</div>`
				// );
				// Manpower pyramid: Default Pyramid View + inline employee list on click
				// Manpower pyramid: Default Pyramid View + fetch & show employee_name on click
				const pyr = d.grade || [];
				const esc = frappe.utils.escape_html;
				const totalTiers = Math.max(1, pyr.length);
				const $box = $m.find("[data-mp-pyramid]");

				if (!pyr.length) {
					$box.html(`<div class="hrd-empty">${__("No results!")}</div>`);
				} else {
					$box.css({
						"display": "flex",
						"flex-direction": "column",
						"align-items": "center",
						"gap": "10px",
						"padding": "12px 6px"
					}).html(
						pyr
							.map((r, i) => {
								const widthPct = Math.round(40 + ((i + 1) / totalTiers) * 60);
								const bg = HRD_PYR_COLORS[i % HRD_PYR_COLORS.length];

								return `
								<div class="hrd-pyr-tier hrd-click" data-mp-pyr data-grade="${esc(r.label)}"
									style="width:${widthPct}%; min-width:260px; background:${bg}; color:#ffffff; border-radius:8px; padding:10px 14px; text-align:center; cursor:pointer; box-shadow:0 2px 4px rgba(0,0,0,0.08);">
									<div style="font-size:13.5px; font-weight:800;">
										${esc(r.label)} — ${format_number(r.value, null, 0)}
									</div>
									<div class="hrd-pyr-emps" style="display:none; margin-top:8px; padding-top:8px; border-top:1px solid rgba(255,255,255,0.25); flex-wrap:wrap; justify-content:center; gap:4px;"></div>
								</div>`;
							})
							.join("")
					);

					// Remove any outer popup click listener on [data-mp-pyr]
				$box.off("click", "[data-mp-pyr]").on("click", "[data-mp-pyr]", function (e) {
				e.preventDefault();
				e.stopImmediatePropagation();

				const $tier = $(this);
				const grade = $tier.attr("data-grade");
				const $emps = $tier.find(".hrd-pyr-emps");

				if ($emps.is(":visible")) {
					$emps.slideUp(150);
					return;
				}

				if ($emps.data("loaded")) {
					$emps.css("display", "flex").hide().slideDown(150);
					return;
				}

				$emps.html(`<span style="font-size:11px; opacity:0.85;">${__("Loading...")}</span>`)
					.css("display", "flex")
					.hide()
					.slideDown(150);

				frappe.call({
					method: "gke_customization.gke_catalog.page.hr_deskboard.hr_deskboard.get_manpower_details",
					args: {
						kind: "grade",
						value: grade,
						filters: { company: f.company, branch: f.branch }
					},
					error: (err) => {
						console.error("Manpower pyramid load error:", err);
						$emps.html(`<span style="font-size:11px; color:#fee2e2;">${__("Failed to load employees")}</span>`);
					},
					callback: (res) => {
						const rows = (res.message && res.message.rows) || [];
						$emps.data("loaded", true);

						if (!rows.length) {
							$emps.html(`<span style="font-size:11px; opacity:0.85;">${__("No employees found")}</span>`);
							return;
						}

						const badges = rows
							.map(
								(emp) =>
									`<span style="display:inline-block; background:rgba(255,255,255,0.22); color:#ffffff; font-size:11px; font-weight:600; padding:2px 9px; border-radius:12px;">
										${esc(emp.employee_name)}
									</span>`
							)
							.join("");

						$emps.html(badges);
					}
				});
			});

				}

			},
		});
	}

	get_filters() {
		const companies = this.company.get_value();
		return {
			from_date: this.from_date.get_value(),
			to_date: this.to_date.get_value(),
			company: Array.isArray(companies) && companies.length ? companies : null,
			branch: this.branch?.get_value(),
			department: this.department.get_value(),
			employee: this.employee.get_value(),
		};
	}

	show_rec_details(kind, value, title) {
		const f = this.get_filters();
		this.show_details(kind, {
			method: HRD_REC_DETAIL_METHOD,
			args: { kind, value, filters: { company: f.company, department: f.department } },
			title,
		});
	}

	refresh_recruitment() {
		const f = this.get_filters();
		const tok = this.begin_loading("recruitment");
		frappe.call({
			method: HRD_REC_METHOD,
			args: { filters: { company: f.company, department: f.department, from_date: f.from_date, to_date: f.to_date } },
			error: () => this.end_loading("recruitment", tok),
			callback: (r) => {
				this.end_loading("recruitment", tok);
				const d = r.message || {};
				const $m = this.page.main;
				["total_requisition","open_positions", "position_filled", "time_to_fill", "time_to_hire", "joining_ratio"].forEach((k) =>
					$m.find(`[data-rec="${k}"]`).text(format_number(d[k] || 0, null, k === "joining_ratio" ? 2 : 0))
				);
				const esc = frappe.utils.escape_html;
				$m.find("[data-rec-offers]").html(
					(d.offer_rate || []).length
						? d.offer_rate
							.map(
								(x) => `<tr data-rec-offer="${esc(x.key)}" data-label="${esc(x.month)}" class="hrd-click"><td>${esc(x.month)}</td>
									<td class="hrd-r">${format_number(x.offered, null, 0)}</td>
									<td class="hrd-r">${format_number(x.accepted, null, 0)}</td>
									<td class="hrd-r">${format_number(x.percent, null, 2)}%</td></tr>`
							)
							.join("")
						: `<tr><td colspan="4" class="hrd-empty">${__("No results!")}</td></tr>`
				);
				$m.find("[data-rec-sources]").html(
					(d.sources || []).length
						? d.sources
							.map(
								(x) => `<tr data-rec-source="${esc(x.source)}" class="hrd-click"><td>${esc(x.source)}</td>
									<td class="hrd-r">${format_number(x.cvs, null, 0)}</td></tr>`
							)
							.join("")
						: `<tr><td colspan="2" class="text-muted text-center">${__("No results!")}</td></tr>`
				);
			},
		});
	}

	show_mp_details(kind, value, title) {
		const f = this.get_filters();
		this.show_details(kind, {
			method: HRD_MP_DETAIL_METHOD,
			args: { kind, value, filters: { company: f.company, branch: f.branch } },
			title,
		});
	}

	show_details(kpi, opts = {}) {
		const card = { label: opts.title || (HRD_CARDS.find((c) => c.key === kpi) || {}).label };
		frappe.call({
			method: opts.method || HRD_DETAIL_METHOD,
			args: opts.args || { kpi, filters: this.get_filters() },
			freeze: true,
			callback: (r) => {
				const { columns = [], rows = [] } = r.message || {};
				const esc = frappe.utils.escape_html;

				const format_raw = (col, v) => {
					if (v === null || v === undefined || v === "") return "";
					if (col.fieldtype === "Date") return frappe.datetime.str_to_user(v);
					return String(v);
				};

				const cell = (col, v) => {
					const raw = format_raw(col, v);
					if (!raw) return "";
					if (col.fieldtype === "Link") {
						return `<a href="/app/${frappe.router.slug(col.options)}/${encodeURIComponent(v)}" target="_blank">${esc(raw)}</a>`;
					}
					return esc(raw);
				};

				const colMap = Object.fromEntries(columns.map((c) => [c.fieldname, c]));
				const getSubCol = (col) => colMap[`${col.fieldname}_name`] || null;

				const uniqueItems = columns.map((c) => {
					const subCol = getSubCol(c);
					const map = new Map();
					rows.forEach((row) => {
						const val = format_raw(c, row[c.fieldname]);
						if (!map.has(val)) {
							map.set(val, subCol ? format_raw(subCol, row[subCol.fieldname]) : "");
						}
					});
					return Array.from(map.entries())
						.map(([val, sub]) => ({ val, sub }))
						.sort((a, b) => a.val.localeCompare(b.val, undefined, { numeric: true }));
				});

				const styles = `
					<style>
						.hrd-ms-wrap { position: relative; min-width: 135px; }
						.hrd-ms-box {
							display: flex; flex-wrap: wrap; align-items: center; gap: 4px;
							min-height: 28px; padding: 2px 8px;
							background: var(--control-bg, #f4f5f6);
							border: 1px solid var(--border-color, #d1d8dd);
							border-radius: 6px; cursor: text; transition: all 0.15s ease;
						}
						.hrd-ms-box:focus-within {
							background: var(--card-bg, #fff);
							border-color: var(--gray-500, #8d99a6);
							box-shadow: 0 0 0 2px rgba(36, 144, 239, 0.15);
						}
						.hrd-ms-input {
							border: none !important; outline: none !important; box-shadow: none !important;
							background: transparent !important; padding: 2px 0 !important;
							font-size: 12px; flex: 1; min-width: 60px; color: var(--text-color);
						}
						.hrd-ms-chip {
							display: inline-flex; align-items: center; gap: 4px;
							background: var(--card-bg, #fff); border: 1px solid var(--border-color, #d1d8dd);
							border-radius: 4px; padding: 1px 6px; font-size: 11px; font-weight: 600;
							color: var(--text-color); max-width: 110px;
						}
						.hrd-ms-chip span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
						.hrd-ms-chip i { cursor: pointer; opacity: 0.6; font-style: normal; }
						.hrd-ms-chip i:hover { opacity: 1; }
						.hrd-ms-menu {
							display: none; position: absolute; top: calc(100% + 4px); left: 0;
							min-width: 240px; max-height: 260px; overflow-y: auto;
							background: var(--card-bg, #fff);
							border: 1px solid var(--border-color, #e2e6ea);
							border-radius: 8px; padding: 6px;
							box-shadow: 0 6px 18px rgba(0, 0, 0, 0.12); z-index: 1050;
						}
						.hrd-ms-menu.open { display: block; }
						.hrd-ms-opt {
							display: flex; align-items: flex-start; gap: 8px;
							padding: 7px 10px; border-radius: 6px; cursor: pointer;
							transition: background 0.1s ease; margin-bottom: 2px;
						}
						.hrd-ms-opt:hover, .hrd-ms-opt.is-selected {
							background: var(--control-bg, #f3f4f6);
						}
						.hrd-ms-opt input[type="checkbox"] {
							margin-top: 3px; cursor: pointer; accent-color: var(--primary, #2490ef);
						}
						.hrd-ms-opt-text { display: flex; flex-direction: column; line-height: 1.3; }
						.hrd-ms-opt-main { font-size: 12.5px; font-weight: 700; color: var(--text-color, #1f272e); }
						.hrd-ms-opt-sub { font-size: 11.5px; font-weight: 400; color: var(--text-muted, #687178); margin-top: 2px; }
					</style>
				`;

				const html = rows.length
					? `${styles}
					<div style="max-height:60vh;overflow:auto">
						<table class="table table-bordered table-sm" style="margin:0">
							<thead>
								<tr class="hrd-head">
									<th>#</th>
									${columns.map((c) => `<th>${__(c.label)}</th>`).join("")}
								</tr>
								<tr class="hrd-filter-row">
									<th></th>
									${columns
										.map(
											(c, i) => `
										<th>
											<div class="hrd-ms-wrap" data-col="${i}">
												<div class="hrd-ms-box">
													<input type="text" class="hrd-ms-input" placeholder="${esc(__(c.label))}">
												</div>
												<div class="hrd-ms-menu">
													${uniqueItems[i]
														.map(
															(item) => `
														<div class="hrd-ms-opt" data-val="${esc(item.val)}" data-search="${esc((item.val + " " + item.sub).toLowerCase())}">
															<input type="checkbox" class="hrd-ms-chk" value="${esc(item.val)}">
															<div class="hrd-ms-opt-text">
																<span class="hrd-ms-opt-main">${item.val ? esc(item.val) : `<em class="text-muted">(${__("Blank")})</em>`}</span>
																${item.sub ? `<span class="hrd-ms-opt-sub">${esc(item.sub)}</span>` : ""}
															</div>
														</div>`
														)
														.join("")}
												</div>
											</div>
										</th>`
										)
										.join("")}
								</tr>
							</thead>
							<tbody>
								${rows
									.map(
										(row, i) => `
									<tr>
										<td>${i + 1}</td>
										${columns
											.map((c) => {
												const raw = format_raw(c, row[c.fieldname]);
												return `<td data-raw="${esc(raw)}">${cell(c, row[c.fieldname])}</td>`;
											})
											.join("")}
									</tr>`
									)
									.join("")}
							</tbody>
						</table>
					</div>`
					: `<div class="text-muted text-center" style="padding:40px">${__("No records found")}</div>`;

				const d = new frappe.ui.Dialog({
					title: `${card.label} (${rows.length})`,
					size: "extra-large",
					fields: [{ fieldtype: "HTML", fieldname: "body", options: html }],
				});
				d.show();

				const $body = d.$wrapper;
				const $title = $body.find(".modal-title");

				$body.find(".modal-body").css("overflow", "visible");
				$body.find("thead th").css({
					position: "sticky",
					background: "var(--card-bg)",
					zIndex: 3,
				});
				$body.find(".hrd-head th").css("top", 0);
				$body.find(".hrd-filter-row th").css({
					top: $body.find(".hrd-head").outerHeight() + "px",
					padding: "4px",
					zIndex: 4,
				});

				// Open dropdown on input focus/click
				$body.on("click focusin", ".hrd-ms-box, .hrd-ms-input", function (e) {
					e.stopPropagation();
					const $wrap = $(this).closest(".hrd-ms-wrap");
					$body.find(".hrd-ms-menu").not($wrap.find(".hrd-ms-menu")).removeClass("open");
					$wrap.find(".hrd-ms-menu").addClass("open");
					$wrap.find(".hrd-ms-input").focus();
				});

				// Close dropdowns when clicking outside
				$body.on("click", function (e) {
					if (!$(e.target).closest(".hrd-ms-wrap").length) {
						$body.find(".hrd-ms-menu").removeClass("open");
					}
				});

				// Filter dropdown options as user types
				$body.on("input", ".hrd-ms-input", function () {
					const q = $(this).val().toLowerCase().trim();
					const $menu = $(this).closest(".hrd-ms-wrap").find(".hrd-ms-menu");
					$menu.addClass("open");
					$menu.find(".hrd-ms-opt").each(function () {
						$(this).toggle($(this).attr("data-search").includes(q));
					});
				});

				// Sync chips & filter table rows
				const apply = () => {
					const activeFilters = [];
					$body.find(".hrd-ms-wrap").each(function () {
						const $wrap = $(this);
						const colIdx = parseInt($wrap.attr("data-col")) + 1;
						const $box = $wrap.find(".hrd-ms-box");
						const $input = $wrap.find(".hrd-ms-input");

						const selected = $wrap
							.find(".hrd-ms-chk:checked")
							.map((_, el) => $(el).val())
							.get();

						$box.find(".hrd-ms-chip").remove();
						selected.forEach((val) => {
							const label = val || `(${__("Blank")})`;
							$(`<span class="hrd-ms-chip" data-val="${esc(val)}"><span>${esc(label)}</span><i>&times;</i></span>`).insertBefore($input);
						});
						$input.attr("placeholder", selected.length ? "" : __(columns[colIdx - 1].label));

						if (selected.length) {
							activeFilters.push([colIdx, new Set(selected)]);
						}
					});

					let shown = 0;
					$body.find("tbody tr").each(function () {
						const $td = $(this).children();
						const match = activeFilters.every(([idx, allowedSet]) =>
							allowedSet.has($td.eq(idx).attr("data-raw"))
						);
						$(this).toggle(match);
						if (match) shown++;
					});

					$title.text(`${card.label} (${shown}${activeFilters.length ? " / " + rows.length : ""})`);
				};

				// Clicking anywhere on an option row toggles its checkbox & clears typed search text
				$body.on("click", ".hrd-ms-opt", function (e) {
					e.stopPropagation();
					const $chk = $(this).find(".hrd-ms-chk");
					if (!$(e.target).is(".hrd-ms-chk")) {
						$chk.prop("checked", !$chk.is(":checked"));
					}
					$(this).toggleClass("is-selected", $chk.is(":checked"));

					const $wrap = $(this).closest(".hrd-ms-wrap");
					$wrap.find(".hrd-ms-input").val("");
					$wrap.find(".hrd-ms-opt").show();
					$wrap.find(".hrd-ms-menu").removeClass("open");

					apply();
				});

				// Clicking 'x' on a selected chip removes it
				$body.on("click", ".hrd-ms-chip i", function (e) {
					e.stopPropagation();
					const val = $(this).closest(".hrd-ms-chip").attr("data-val");
					const $wrap = $(this).closest(".hrd-ms-wrap");
					$wrap
						.find(".hrd-ms-chk")
						.filter((_, el) => $(el).val() === val)
						.prop("checked", false)
						.closest(".hrd-ms-opt")
						.removeClass("is-selected");
					apply();
				});
			},
		});
	}



	// Loader: while a tab loads, its pane shows only a spinner; the report appears once all data has arrived
	begin_loading(key) {
		this.load_tok = this.load_tok || {};
		const tok = (this.load_tok[key] = (this.load_tok[key] || 0) + 1);
		this.page.main.find(`[data-pane="${key}"]`).addClass("hrd-loading");
		return tok;
	}

	end_loading(key, tok) {
		if (tok === this.load_tok[key]) this.page.main.find(`[data-pane="${key}"]`).removeClass("hrd-loading");
	}

	pay_filters() {
		const f = this.get_filters();
		return {
			company: f.company,
			branch: f.branch,
			department: f.department,
			from_date: f.from_date,
			to_date: f.to_date,
		};
	}

	pay_details(kind, value, title) {
		this.show_details(kind, { method: HRD_PAY_DETAIL_METHOD, args: { kind, value, filters: this.pay_filters() }, title });
	}

	refresh_branch_hr() {
		const tok = this.begin_loading("branch_hr");
		frappe.call({
			method: HRD_BHR_METHOD,
			args: { filters: this.pay_filters() },
			error: () => this.end_loading("branch_hr", tok),
			callback: (r) => {
				this.end_loading("branch_hr", tok);
				const esc = frappe.utils.escape_html;
				const rows = (r.message || {}).rows || [];
				const num = (x, kind) =>
					`<td class="hrd-r"><a class="hrd-click" data-bhr-kind="${kind}" data-bhr-branch="${esc(x.branch || "__none__")}" data-bhr-name="${esc(x.branch_name)}">${format_number(x[kind], null, 0)}</a></td>`;
				this.page.main.find("[data-bhr-rows]").html(
					rows.length
						? rows.map((x) => `<tr><td>${esc(x.branch_name)}</td>${num(x, "head_count")}${num(x, "attrition")}${num(x, "attendance")}<td class="hrd-r">–</td></tr>`).join("")
						: `<tr><td colspan="5" class="hrd-empty">${__("No results!")}</td></tr>`
				);
			},
		});
	}

	cmp_filters() {
		return Object.assign(this.pay_filters(), { month: this.month.get_value() });
	}

	cmp_details(kind, value, title) {
		this.show_details(kind, { method: HRD_CMP_DETAIL_METHOD, args: { kind, value, filters: this.cmp_filters() }, title });
	}

	refresh_compliance() {
		const parts = HRD_CMP_CARDS.map((c) => c.key);
		const tok = this.begin_loading("hr_compliance");
		const results = {};
		let pending = parts.length;
		const done = () => {
			if (--pending || tok !== this.load_tok.hr_compliance) return;
			HRD_CMP_CARDS.forEach((c) => this.page.main.find(`[data-cmp="${c.key}"]`).text(format_number(results[c.key] || 0, null, 0)));
			this.end_loading("hr_compliance", tok);
		};
		parts.forEach((part) =>
			frappe.call({
				method: HRD_CMP_METHOD,
				args: { part, filters: this.cmp_filters() },
				callback: (r) => {
					results[part] = r.message;
					done();
				},
				error: () => done(),
			})
		);
	}

	refresh_payroll() {
		// parts load in parallel; the tab shows the loader until all of them are in
		const parts = [...HRD_PAY_CARDS.map((c) => c.key), "branch", "department", "trend", "cost_per_department", "cost_per_employee"];
		const tok = this.begin_loading("payroll_cost");
		const results = {};
		let pending = parts.length;
		const done = () => {
			if (--pending || tok !== this.load_tok.payroll_cost) return;
			const $m = this.page.main;
			HRD_PAY_CARDS.forEach((c) => $m.find(`[data-pay="${c.key}"]`).text(format_number(results[c.key] || 0, null, 0)));
			const empty = `<div class="hrd-empty">${__("No results!")}</div>`;
			const bars = (name, kind, rows, title) => {
				const $el = $m.find(`[data-pay-chart="${name}"]`).empty();
				if (!rows || !rows.length) return $el.html(empty);
				this.render_vbars(name, $el, rows, (label) => {
					const row = rows.find((r) => r.label === label) || {};
					this.pay_details(kind, row.key || label, `${title}: ${label}`);
				});
			};
			bars("branch", "branch", results.branch, __("Branch"));
			bars("department", "department", results.department, __("Department"));
			bars("trend", "trend", results.trend, __("Salary Trend"));
			this.adc_state = this.adc_state || {};
			this.adc_state.cost_per_employee = { rows: results.cost_per_employee || [], pg: 0 };
			this.render_adc_report("cost_per_employee");
			this.adc_state.cost_per_department = { rows: results.cost_per_department || [], pg: 0 };
			this.render_adc_report("cost_per_department");
			this.end_loading("payroll_cost", tok);
		};
		parts.forEach((part) =>
			frappe.call({
				method: HRD_PAY_METHOD,
				args: { part, filters: this.pay_filters() },
				callback: (r) => {
					results[part] = r.message;
					done();
				},
				error: () => done(),
			})
		);
	}

	lv_filters() {
		const f = this.get_filters();
		return {
			company: f.company,
			department: f.department,
			employee: f.employee,
			from_date: f.from_date,
			to_date: f.to_date,
		};
	}

	refresh_leave() {
		// parts load in parallel; the tab shows the loader until all of them are in
		const parts = ["leave_balance", "encashment", "trend", "utilization", ...Object.keys(HRD_LV_REPORTS)];
		const tok = this.begin_loading("leave_management");
		const results = {};
		let pending = parts.length;
		const done = () => {
			if (--pending || tok !== this.load_tok.leave_management) return;
			const esc = frappe.utils.escape_html;
			const $m = this.page.main;
			$m.find('[data-lv="leave_balance"]').text(format_number(results.leave_balance || 0, null, 1));
			$m.find('[data-lv="encashment"]').text(format_number(results.encashment || 0, null, 0));
			$m.find('[data-lv="trend"]').text(format_number(results.trend || 0, null, 0));
			const u = results.utilization || [];
			$m.find("[data-lv-util]").closest("table").find("thead").html(`<tr>${u.map((x) => `<th class="hrd-r">${esc(x.leave_type)}</th>`).join("")}</tr>`);
			$m.find("[data-lv-util]").html(`<tr>${u.map((x) => `<td class="hrd-r hrd-click" data-lv-type="${esc(x.leave_type)}">${format_number(x.days, null, 0)}</td>`).join("")}</tr>`);
			this.adc_state = this.adc_state || {};
			Object.keys(HRD_LV_REPORTS).forEach((k) => {
				this.adc_state[k] = { rows: results[k] || [], pg: 0 };
				this.render_adc_report(k);
			});
			this.end_loading("leave_management", tok);
		};
		parts.forEach((part) =>
			frappe.call({
				method: HRD_LV_METHOD,
				args: { part, filters: this.lv_filters() },
				callback: (r) => {
					results[part] = r.message;
					done();
				},
				error: () => done(),
			})
		);
	}

	adc_filters() {
		const f = this.get_filters();
		return { from_date: f.from_date, to_date: f.to_date, company: f.company, branch: f.branch ,department: f.department };
	}

	render_adc_report(key) {
		const spec = HRD_ADC_REPORTS[key] || HRD_LV_REPORTS[key] || HRD_PAY_REPORTS[key];
		const st = this.adc_state[key];
		const esc = frappe.utils.escape_html;
		const $box = this.page.main.find(`[data-adc-report="${key}"]`);
		$box.find("thead").html(`<tr>${spec.cols.map((c) => `<th class="${c.r ? "hrd-r" : ""}">${esc(c.l)}</th>`).join("")}</tr>`);
		const page = st.rows.slice(st.pg * 5, st.pg * 5 + 5);
		$box.find("tbody").html(
			page.map((row) => `<tr>${spec.cols.map((c) => {
				const v = row[c.f];
				const txt = c.d
					? frappe.datetime.str_to_user(v)
					: c.lk
						? `<a href="/app/${frappe.router.slug(c.lk)}/${encodeURIComponent(v)}" target="_blank">${esc(v)}</a>`
						: c.r
							? format_number(v, null, c.p == null ? 0 : c.p)
							: esc(v == null ? "" : String(v));
				return `<td class="${c.r ? "hrd-r" : ""}">${txt}</td>`;
			}).join("")}</tr>`).join("") || `<tr><td colspan="${spec.cols.length}" class="text-muted text-center">${__("No results!")}</td></tr>`
		);
		const n = st.rows.length;
		$box.find("[data-pageinfo]").text(n ? `${__("Rows")} ${st.pg * 5 + 1}-${Math.min(n, st.pg * 5 + 5)} ${__("of")} ${spec.note ? spec.note + " " : ""}${n}` : "");
	}

	refresh_attendance() {
		// Each card / report is its own request (run in parallel); the pane shows the loader and displays nothing
		// until every request has finished.
		const args = { filters: this.adc_filters() };
		const parts = [...HRD_ADC_CARDS.map((c) => c.key), ...Object.keys(HRD_ADC_REPORTS)];
		const tok = this.begin_loading("attendance_discipline");
		const results = {};
		let pending = parts.length;
		const done = () => {
			if (--pending) return;
			if (tok !== this.load_tok.attendance_discipline) return; // a newer refresh has started
			this.adc_state = this.adc_state || {};
			parts.forEach((part) => {
				if (HRD_ADC_REPORTS[part]) {
					this.adc_state[part] = { rows: results[part] || [], pg: 0 };
					this.render_adc_report(part);
				} else this.page.main.find(`[data-adc="${part}"]`).text(format_number(results[part] || 0, null, 0));
			});
			this.end_loading("attendance_discipline", tok);
		};
		parts.forEach((part) =>
			frappe.call({
				method: HRD_ADC_METHOD,
				args: Object.assign({ part }, args),
				callback: (r) => {
					results[part] = r.message;
					done();
				},
				error: () => done(),
			})
		);
	}

	att_filters() {
		const f = this.get_filters();
		return {
			company: f.company,
			branch: f.branch,
			department: f.department,
			from_date: f.from_date,
			to_date: f.to_date,
			att_type: this.selected_att_type || "",
		};
	}

	show_att_details(kind, value, title) {
		this.show_details(kind, { method: HRD_ATT_DETAIL_METHOD, args: { kind, value, filters: this.att_filters() }, title });
	}

	att_page(step) {
		const pages = Math.max(1, Math.ceil((this.att_reasons || []).length / 5));
		this.att_pg = Math.min(pages - 1, Math.max(0, (this.att_pg || 0) + step));
		this.render_att_reasons();
	}

	render_att_reasons() {
		const rows = this.att_reasons || [];
		const pg = this.att_pg || 0;
		const esc = frappe.utils.escape_html;
		const $m = this.page.main;
		$m.find("[data-att-reasons]").html(
			rows.slice(pg * 5, pg * 5 + 5)
				.map((x) => `<tr><td><a class="hrd-click" data-att-reason="${esc(x.reason)}">${esc(x.reason)}</a></td><td class="hrd-r">${format_number(x.count, null, 0)}</td></tr>`)
				.join("") || `<tr><td colspan="2" class="text-muted text-center">${__("No results!")}</td></tr>`
		);
		$m.find("[data-att-pageinfo]").text(rows.length ? `${__("Rows")} ${pg * 5 + 1}-${Math.min(rows.length, pg * 5 + 5)} ${__("of")} ${rows.length}` : "");
	}

	render_att_donut(name, rows) {
		const $m = this.page.main;
		const esc = frappe.utils.escape_html;
		const colors = ["#ef8c8c", "#f2a86f", "#98d9d9", "#88bf4d", "#a989c5", "#509ee3", "#f9d45c", "#7172ad", "#949aab", "#c4a484"];
		const total = rows.reduce((a, b) => a + b.value, 0);
		const $el = $m.find(`[data-att-chart="${name}"]`).empty();
		$m.find(`[data-att-legend="${name}"]`).html(
			rows.map((x, i) => `<tr class="hrd-click" data-att-kind="${name}" data-att-val="${esc(x.label)}" title="${esc(x.label)}"><td><span class="hrd-dot" style="background:${colors[i % colors.length]}"></span>${esc(x.label)}</td><td class="hrd-leg-val">${x.value} (${((x.value * 100) / total).toFixed(1)}%)</td></tr>`).join("") +
			(total ? `<tr style="border-top:1px solid var(--border-color)"><td><b>${__("Total")}</b></td><td class="hrd-leg-val"><b>${total}</b></td></tr>` : "")
		);
		if (!total) return $el.html(`<div class="hrd-empty">${__("No results!")}</div>`);
		new frappe.Chart($el[0], {
			type: "donut", height: 200, showLegend: false, colors: rows.map((x, i) => colors[i % colors.length]),
			data: { labels: rows.map((x) => x.label), datasets: [{ values: rows.map((x) => x.value) }] },
			isNavigable: true,
		});
		$el.css("cursor", "pointer");
		$el[0].addEventListener("data-select", (e) => {
			const l = rows[e.index] && rows[e.index].label;
			if (l) this.show_att_details(name, l, l);
		});
	}

	// refresh_attrition() {
	// 	const tok = this.begin_loading("attrition_retention");
	// 	frappe.call({
	// 		method: HRD_ATT_METHOD,
	// 		args: { filters: this.att_filters() },
	// 		error: () => this.end_loading("attrition_retention", tok),
	// 		callback: (r) => {
	// 			this.end_loading("attrition_retention", tok);
	// 			const d = r.message || {};
	// 			["critical", "monthly_attrition", "involuntary", "voluntary"].forEach((k) =>
	// 				this.page.main.find(`[data-att="${k}"]`).text(format_number(d[k] || 0, null, 0))
	// 			);
	// 			this.render_att_donut("branch", d.branch || []);
	// 			this.render_att_donut("department", d.department || []);
	// 			this.att_reasons = d.reasons || [];
	// 			this.att_pg = 0;
	// 			this.render_att_reasons();
	// 		},
	// 	});
	// }
	render_att_tenure(rows) {
		const esc = frappe.utils.escape_html;
		const grandTotal = rows.reduce((sum, r) => sum + (r.count || 0), 0);
	
		this.page.main.find("[data-att-tenure]").html(
			rows.map((r) => `
				<tr class="hrd-click" data-att-tenure-val="${esc(r.label)}">
					<td>${esc(r.label)}</td>
					<td class="hrd-r">${format_number(r.count || 0, null, 0)}</td>
				</tr>
			`).join("")
		);
	
		this.page.main.find("[data-att-tenure-total]").html(`
			<tr style="font-weight: 700; background: var(--control-bg, #f4f5f6);">
				<td>${__("Grand Total")}</td>
				<td class="hrd-r">${format_number(grandTotal, null, 0)}</td>
			</tr>
		`);
	}
	
	refresh_attrition() {
		const tok = this.begin_loading("attrition_retention");
		frappe.call({
			method: HRD_ATT_METHOD,
			args: { filters: this.att_filters() },
			error: () => this.end_loading("attrition_retention", tok),
			callback: (r) => {
				this.end_loading("attrition_retention", tok);
				const d = r.message || {};
	
				["all", "critical", "involuntary", "voluntary"].forEach((k) =>
					this.page.main.find(`[data-att="${k}"]`).text(format_number(d[k] || 0, null, 0))
				);
	
				const pctText = `${flt(d.monthly_attrition_pct || 0, 2)}%`;
				this.page.main.find(`[data-att="monthly_attrition_pct"]`).text(pctText);
				this.page.main.find(`[data-att="monthly_attrition"]`).text(pctText);
	
				const yearlyPctText = `${flt(d.yearly_attrition_pct || 0, 2)}%`;
				this.page.main.find(`[data-att="yearly_attrition"]`).text(yearlyPctText);
	
				const $sec = this.page.main.find("[data-att-details-section]");
				if (this.selected_att_type) {
					$sec.show();
					this.render_att_donut("branch", d.branch || []);
					this.render_att_donut("department", d.department || []);
					this.att_reasons = d.reasons || [];
					this.att_pg = 0;
					this.render_att_reasons();
					this.render_att_tenure(d.tenure || []);
				} else {
					$sec.hide();
				}
			},
		});
	}

	refresh_employee_lifecycle() {
		const emp = this.employee ? this.employee.get_value() : null;
		const $pane = this.page.main.find('[data-pane="employee_lifecycle_dashboard"]');

		if (!emp) {
			$pane.find(".hrd-elc-content").hide();
			$pane.find(".hrd-elc-empty").show();
			return;
		}

		const tok = this.begin_loading("employee_lifecycle_dashboard");
		frappe.call({
			method: HRD_ELC_METHOD,
			args: { filters: { employee: emp } },
			error: () => this.end_loading("employee_lifecycle_dashboard", tok),
			callback: (r) => {
				this.end_loading("employee_lifecycle_dashboard", tok);
				const timeline = (r.message && r.message.timeline) || [];
				if (!timeline.length) {
					$pane.find(".hrd-elc-content").hide();
					$pane.find(".hrd-elc-empty").show();
					return;
				}

				$pane.find(".hrd-elc-empty").hide();
				$pane.find(".hrd-elc-content").show();

				const $tl = $pane.find("[data-elc-timeline]").empty();
				timeline.forEach((item) => {
					$tl.append(`
						<div class="elc-tl-item">
							<span class="elc-tl-dot" style="background:${item.color || "#9ca3af"}"></span>
							<div class="elc-tl-card ${item.completed ? "" : "pending"}">
								<div class="elc-tl-top">
									<span class="elc-tl-title" style="color:${item.color || "#6b7280"}">${frappe.utils.escape_html(item.stage)}</span>
									<span class="elc-tl-date">${frappe.utils.escape_html(item.date || "-")}</span>
								</div>
								<div class="elc-tl-desc">${frappe.utils.escape_html(item.details || "")}</div>
							</div>
						</div>
					`);
				});
			},
		});
	}
	
	refresh_diamond_industry() {
	if (this.page.fields_dict.from_date) {
		this.page.fields_dict.from_date.$wrapper.hide();
	}
	if (this.page.fields_dict.to_date) {
		this.page.fields_dict.to_date.$wrapper.hide();
	}

	const tok = this.begin_loading("diamond_industry_dashboard");
	const filters = this.get_filters();
	frappe.call({
		method: HRD_DIA_METHOD,
		args: { filters },
		error: () => this.end_loading("diamond_industry_dashboard", tok),
		callback: (r) => {
			this.end_loading("diamond_industry_dashboard", tok);
			const d = r.message || {};

			// 1. Update Top Cards
			HRD_DIA_CARDS.forEach((c) => {
				this.page.main
					.find(`[data-dia="${c.key}"]`)
					.text(format_number(d[c.key] || 0, null, 0));
			});

			// 2. Render 3 Skill Category Wise Tables (Skilled, Semi-Skilled, Unskilled)
			const renderSkillTable = (tableName, rows) => {
				const filtered = (rows || []).filter((row) => (row.count || 0) > 0);
				const html = filtered.length
					? filtered
							.map(
								(row) => `
								<tr class="hrd-click" data-dia-row="skill_wise" data-dia-val="${frappe.utils.escape_html(row.key)}">
									<td>${frappe.utils.escape_html(row.category)}</td>
									<td class="text-right"><strong>${format_number(row.count || 0, null, 0)}</strong></td>
								</tr>`
							)
							.join("")
					: `<tr><td colspan="2" class="text-muted text-center">${__("No active employees")}</td></tr>`;
				this.page.main.find(`[data-dia-table="${tableName}"]`).html(html);
			};

			renderSkillTable("skilled_wise", d.skilled_wise);
			renderSkillTable("semi_skilled_wise", d.semi_skilled_wise);
			renderSkillTable("unskilled_wise", d.unskilled_wise);

			// 3. Render Level Wise Table (Only count > 0)
			const filteredLevels = (d.level_wise || []).filter((row) => (row.count || 0) > 0);
			const levelRows = filteredLevels.length
				? filteredLevels
						.map(
							(row) => `
							<tr class="hrd-click" data-dia-row="level_wise" data-dia-val="${frappe.utils.escape_html(row.level)}">
								<td>${frappe.utils.escape_html(row.level)}</td>
								<td class="text-right"><strong>${format_number(row.count || 0, null, 0)}</strong></td>
							</tr>`
						)
						.join("")
				: `<tr><td colspan="2" class="text-muted text-center">${__("No active employees")}</td></tr>`;
			this.page.main.find('[data-dia-table="level_wise"]').html(levelRows);
		},
	});
	}

	refresh_hr_head() {
		const tok = this.begin_loading("hr_head_dashboard");
		frappe.call({
			method: HRD_HRH_METHOD,
			args: { filters: this.get_filters() },
			error: () => this.end_loading("hr_head_dashboard", tok),
			callback: (r) => {
				this.end_loading("hr_head_dashboard", tok);
				const d = r.message || {};

				// 1. Update Top KPI Cards
				this.page.main.find('[data-hrh="total_employees"]').text(format_number(d.total_employees || 0, null, 0));
				this.page.main.find('[data-hrh="current_vacancies"]').text(format_number(d.current_vacancies || 0, null, 0));
				this.page.main.find('[data-hrh="monthly_attrition_pct"]').text(`${d.monthly_attrition_pct || 0}%`);
				this.page.main.find('[data-hrh="new_joiners"]').text(format_number(d.new_joiners || 0, null, 0));
				this.page.main.find('[data-hrh="attendance_pct"]').text(`${d.attendance_pct || 0}%`);
				this.page.main.find('[data-hrh="total_monthly_ctc"]').text(format_currency(d.total_monthly_ctc || 0));

				// 2. Render Recruitment Status Table
				const recHtml = (d.recruitment_status || [])
					.map(
						(row) => `
						<tr>
							<td>${frappe.utils.escape_html(row.label)}</td>
							<td class="text-right"><strong>${format_number(row.value || 0, null, 0)}</strong></td>
						</tr>`
					)
					.join("");
				this.page.main.find('[data-hrh-table="recruitment_status"]').html(recHtml);

				// 3. Render Department-Wise Salary Cost Table
				const salHtml = (d.salary_cost_dept || [])
					.map(
						(row) => `
						<tr class="hrd-click" data-hrh-dept="${frappe.utils.escape_html(row.department)}">
							<td>${frappe.utils.escape_html(row.department)}</td>
							<td class="text-right">${format_number(row.employee_count || 0, null, 0)}</td>
							<td class="text-right">${format_currency(row.annual_ctc || 0)}</td>
							<td class="text-right"><strong>${format_currency(row.monthly_ctc || 0)}</strong></td>
						</tr>`
					)
					.join("");
				this.page.main.find('[data-hrh-table="salary_cost_dept"]').html(salHtml);
			},
		});
	}

	pred_filters() {
		const f = this.get_filters();
		return { company: f.company, branch: f.branch, department: f.department };
	}

	refresh_predictive() {
		const tok = this.begin_loading("predictive_analytics");
		frappe.call({
			method: HRD_PRED_METHOD,
			args: { filters: this.pred_filters() },
			error: () => this.end_loading("predictive_analytics", tok),
			callback: (r) => {
				this.end_loading("predictive_analytics", tok);
				const d = r.message || {};
				const esc = frappe.utils.escape_html;

				// 1. Update Top 5 KPI Cards
				this.page.main.find('[data-pred="likely_to_resign"]').text(format_number(d.likely_to_resign_count || 0, null, 0));
				this.page.main.find('[data-pred="retirement_forecast"]').text(format_number(d.retirement_forecast_count || 0, null, 0));
				this.page.main.find('[data-pred="recruitment_forecast"]').text(format_number(d.recruitment_forecast_count || 0, null, 0));
				this.page.main.find('[data-pred="salary_budget_forecast"]').text(format_currency(Math.round(d.salary_budget_forecast || 0), null, 0));
				this.page.main.find('[data-pred="attrition_forecast"]').text(`${d.forecast_attrition_pct || 0}%`);


				// 2. Render Department-Wise Salary Budget Forecast Table
				const salHtml = (d.salary_forecast || []).length
					? d.salary_forecast
						.map(
							(row) => `
							<tr class="hrd-click" data-pred-dept="${esc(row.department)}">
								<td>${esc(row.department)}</td>
								<td class="hrd-r">${format_number(row.active_employees || 0, null, 0)}</td>
								<td class="hrd-r">${format_currency(row.current_monthly_ctc || 0)}</td>
								<td class="hrd-r"><strong>${format_currency(row.predicted_monthly_ctc || 0)}</strong></td>
							</tr>`
						)
						.join("")
					: `<tr><td colspan="4" class="hrd-empty">${__("No results!")}</td></tr>`;
				this.page.main.find('[data-pred-table="salary_forecast"]').html(salHtml);

				// 3. Render Attrition Forecast Summary Table
				const att = d.attrition_forecast || {};
				this.page.main.find('[data-pred-table="attrition_forecast"]').html(`
					<tr><td>${__("Current Headcount")}</td><td class="hrd-r"><strong>${format_number(att.current_headcount || 0, null, 0)}</strong></td></tr>
					<tr><td>${__("Confirmed Upcoming Exits (Next 5M)")}</td><td class="hrd-r"><strong>${format_number(att.confirmed_upcoming_exits || 0, null, 0)}</strong></td></tr>
					<tr><td>${__("Projected Unplanned Exits (Next 5M)")}</td><td class="hrd-r"><strong>${format_number(att.projected_unplanned_exits || 0, null, 0)}</strong></td></tr>
					<tr><td>${__("Total Forecast Exits (Next 5M)")}</td><td class="hrd-r"><strong>${format_number(att.total_forecast_exits || 0, null, 0)}</strong></td></tr>
					<tr><td>${__("Forecast Attrition %")}</td><td class="hrd-r"><strong>${att.forecast_attrition_pct || 0}%</strong></td></tr>
				`);
			},
		});
	}

	toggle_company_placeholder(tab_key, show_msg) {
		const key = tab_key || this.tab || "key_kpis";
		const $pane = this.page.main.find(`.hrd-pane[data-pane="${key}"]`);
		if (!$pane.length) return;

		let $msg = $pane.find(".hrd-no-company-msg");
		if (show_msg) {
			$pane.children().not(".hrd-no-company-msg, .hrd-loader").hide();
			if (!$msg.length) {
				$msg = $(`
					<div class="hrd-no-company-msg text-muted text-center" style="padding: 80px 20px; font-size: 15px;">
						<i class="fa fa-building-o" style="font-size: 28px; display: block; margin-bottom: 10px; opacity: 0.6;"></i>
						${__("Please select at least one Company to view dashboard data.")}
					</div>
				`).appendTo($pane);
			}
			$msg.show();
		} else {
			$msg.hide();
			$pane.children().not(".hrd-no-company-msg, .hrd-loader").css("display", "");
			$pane.find(".hrd-cards").css({
				"display": "flex",
				"flex-direction": "row",
				"gap": "14px",
				"width": "100%"
			});
			$pane.find(".hrd-card").css({
				"flex": "1 1 0",
				"min-width": "0",
				"width": "auto"
			});
		}
	}

	refresh() {
		const tab = this.tab || "key_kpis";
		const f = this.get_filters();
		const mandatory_tabs = [
			"manpower_planning",
			"recruitment",
			"attrition_retention",
			"attendance_discipline",
			"leave_management",
			"payroll_cost",
			"hr_compliance",
			"branch_hr",
			"diamond_industry_dashboard",
			"hr_head_dashboard",
			"predictive_analytics",
		];

		if (mandatory_tabs.includes(tab) && !f.company) {
			this.toggle_company_placeholder(tab, true);
			return;
		}
		this.toggle_company_placeholder(tab, false);
		if (this.tab === "payroll_cost") return this.refresh_payroll();
		if (this.tab === "hr_compliance") return this.refresh_compliance();
		if (this.tab === "branch_hr") return this.refresh_branch_hr();
		if (this.tab === "leave_management") return this.refresh_leave();
		if (this.tab === "attendance_discipline") return this.refresh_attendance();
		if (this.tab === "attrition_retention") return this.refresh_attrition();
		if (this.tab === "manpower_planning") return this.refresh_manpower();
		if (this.tab === "recruitment") return this.refresh_recruitment();
		if (this.tab === "employee_lifecycle_dashboard") return this.refresh_employee_lifecycle();
		if (this.tab === "diamond_industry_dashboard") return this.refresh_diamond_industry();
		if (this.tab === "hr_head_dashboard") return this.refresh_hr_head();
		if (this.tab === "predictive_analytics") return this.refresh_predictive();

		if (this.tab && this.tab !== "key_kpis") return;
		const tok = this.begin_loading("key_kpis");
		frappe.call({
			method: HRD_METHOD,
			args: {
				filters: {
					from_date: this.from_date.get_value(),
					to_date: this.to_date.get_value(),
					company: this.company.get_value(),
					branch: this.branch.get_value(),
					department: this.department.get_value(),
				},
			},
			error: () => this.end_loading("key_kpis", tok),
			callback: (r) => {
				this.end_loading("key_kpis", tok);
				const d = r.message || {};
				HRD_CARDS.forEach((c) => {
					this.page.main
						.find(`.hrd-value[data-key="${c.key}"]`)
						.text(format_number(d[c.key] || 0, null, 0));
				});
			},
		});
	}
}
