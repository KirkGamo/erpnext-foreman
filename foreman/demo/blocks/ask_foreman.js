// The "Ask Foreman" block on the Tasman Ridge workspace. Desk runs this inside the block's shadow
// root with `root_element` in scope. It shows the user's own starter prompts, from the same
// endpoint the panel's empty state uses, and opens the panel with one of them or empty.
const box = root_element.querySelector(".fm-ask");
if (box && window.foreman && foreman.is_available && foreman.is_available()) {
	box.querySelector(".fm-ask__title").textContent = __("Ask Foreman");
	box.querySelector(".fm-ask__lead").textContent = __(
		"Ask about stock, jobs, orders or money. Foreman answers from these records and drafts documents for your sign-off."
	);
	const open = box.querySelector(".fm-ask__open");
	open.textContent = __("Open Foreman");
	open.addEventListener("click", () => foreman.open());
	const list = box.querySelector(".fm-ask__prompts");
	frappe
		.call({
			method: "foreman.api.get_starter_prompts",
			type: "GET",
			args: { page: JSON.stringify({ view: "workspace", route: window.location.pathname }) },
		})
		.then((response) => {
			const prompts = (response.message && response.message.prompts) || [];
			for (const prompt of prompts) {
				const item = document.createElement("li");
				const button = document.createElement("button");
				button.type = "button";
				button.className = "btn btn-default btn-sm";
				button.textContent = prompt.text;
				button.addEventListener("click", () => foreman.ask(prompt.text));
				item.append(button);
				list.append(item);
			}
		});
	box.hidden = false;
}
