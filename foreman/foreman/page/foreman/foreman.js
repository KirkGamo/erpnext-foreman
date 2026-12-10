// The full-page view at /desk/foreman. Desk caches this script in the browser, so it only hands
// over to the panel bundle (foreman.bundle.js, foreman.show_page), which draws the page.

frappe.pages["foreman"].on_page_load = function (wrapper) {
	foreman.show_page(wrapper);
};
