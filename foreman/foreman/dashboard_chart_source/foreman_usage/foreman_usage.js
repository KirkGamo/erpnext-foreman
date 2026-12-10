// The charts on the Foreman usage dashboard. The method answers System Managers only and picks
// the chart by the name the widget sends; the charts take no filters.
frappe.provide("frappe.dashboards.chart_sources");

frappe.dashboards.chart_sources["Foreman usage"] = {
	method: "foreman.usage.get_chart",
	filters: [],
};
