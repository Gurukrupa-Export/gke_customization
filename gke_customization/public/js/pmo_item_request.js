// Create Item Request button for the PMO "Item Codes Not Found" message.
//
// The message is built in gke_order_forms/pmo_item_requests.py. Its PMO name links to
// /desk/parent-manufacturing-order/<name>?missing_items=request|none ("request" when an item
// can be requested); msgprint strips every other attribute, so the link is the marker. The
// message reaches the browser through frappe.msgprint both on submit from the PMO form and
// in the bulk "Workflow Status" popup, so the button is added after frappe.msgprint shows a
// message holding such a link. One button covers every PMO in the dialog.
(function () {
	const MARKER_LINK = 'a[href*="/parent-manufacturing-order/"][href*="missing_items="]';
	const ACTION_CLASS = "pmo-item-request-action";
	const METHOD = "gke_customization.gke_order_forms.pmo_item_requests.create_item_requests";

	const original_msgprint = frappe.msgprint;

	frappe.msgprint = function (...args) {
		const dialog = original_msgprint.apply(this, args);
		try {
			add_create_button(dialog);
		} catch (e) {
			console.error(e);
		}
		return dialog;
	};
	window.msgprint = frappe.msgprint;

	function add_create_button(dialog) {
		const $area = dialog && dialog.msg_area;
		if (!$area) return;

		const $links = $area.find(MARKER_LINK);
		if (!$links.length) return;
		if (!frappe.model.can_create("Item Request")) return;

		const pmos = get_requestable_pmos($links);
		let $action = $area.children("." + ACTION_CLASS);

		if ($action.length) {
			// The bulk popup can add more messages to the open dialog: keep one button,
			// at the bottom, covering every PMO now listed.
			if ($action.data("done")) return;
			$action.data("pmos", pmos).appendTo($area);
			return;
		}
		if (!pmos.length) return;

		$action = $(`<div class="${ACTION_CLASS}" style="margin-top: var(--margin-md)">
				<button class="btn btn-primary btn-sm">${__("Create Item Request")}</button>
			</div>`)
			.data("pmos", pmos)
			.appendTo($area);

		$action.find("button").on("click", function () {
			create_requests($action, $(this));
		});
	}

	function get_requestable_pmos($links) {
		const pmos = [];
		$links.each(function () {
			const url = new URL($(this).attr("href"), window.location.origin);
			if (url.searchParams.get("missing_items") !== "request") return;
			const pmo = decodeURIComponent(url.pathname.split("/").pop());
			if (pmo && !pmos.includes(pmo)) pmos.push(pmo);
		});
		return pmos;
	}

	function create_requests($action, $button) {
		$button.prop("disabled", true).text(__("Creating..."));

		frappe.call({
			method: METHOD,
			args: { pmos: JSON.stringify($action.data("pmos")) },
			callback(r) {
				$action.data("done", true).html(render_result(r.message || {}));
			},
			error() {
				$button.prop("disabled", false).text(__("Create Item Request"));
			},
		});
	}

	function render_result(result) {
		const esc = frappe.utils.escape_html;
		const link = (name) => frappe.utils.get_form_link("Item Request", name, true);
		const rows = (entry) =>
			entry.rows && entry.rows.length
				? ` (${__("row")} ${entry.rows.join(", ")})`
				: "";
		const item = (entry) =>
			entry.raw_material ? `<b>${esc(__(entry.raw_material))}</b>${rows(entry)}: ` : "";

		let html = "";
		for (const [pmo, outcome] of Object.entries(result)) {
			const lines = [];
			if (outcome.created.length) {
				lines.push(
					`<li>${__("{0} Item Request(s) created: {1}", [
						outcome.created.length,
						outcome.created.map((entry) => link(entry.request)).join(", "),
					])}</li>`
				);
			}
			for (const entry of outcome.skipped) {
				lines.push(
					`<li>${item(entry)}${__("already requested in {0} ({1})", [
						link(entry.request),
						esc(__(entry.workflow_state)),
					])}</li>`
				);
			}
			for (const entry of outcome.failed) {
				lines.push(
					`<li class="text-danger">${item(entry)}${__("not created: {0}", [
						esc(entry.reason),
					])}</li>`
				);
			}
			if (!lines.length) {
				lines.push(`<li>${__("No missing items left to request.")}</li>`);
			}
			html += `<p><b>${esc(pmo)}</b></p><ul>${lines.join("")}</ul>`;
		}
		return html || `<p>${__("No Item Requests were created.")}</p>`;
	}
})();
