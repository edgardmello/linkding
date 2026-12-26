document.addEventListener("change", (event) => {
  const input = event.target;
  const form = input.form;
  if (form?.id !== "maintenance-selection") return;
  if (input.type === "radio") {
    const group = input
      .closest(".maintenance-group")
      .querySelector("[name=selected]");
    if (!group.checked) group.click();
    return;
  }
  if (input.type !== "checkbox") return;

  const all = form.querySelector("[data-total]");
  const page = form.querySelector("[data-page]");
  const rows = Array.from(form.elements).filter((el) => el.name === "selected");
  if (input === all || input === page) {
    for (const row of rows) row.checked = input.checked;
  }
  const selected = rows.filter((row) => row.checked);
  const fullPage = rows.length > 0 && selected.length === rows.length;
  if (page) {
    page.checked = fullPage;
    page.indeterminate = !fullPage && selected.length > 0;
    if (input !== all) all.checked = false;
  } else {
    all.checked = fullPage;
    all.indeterminate = !fullPage && selected.length > 0;
  }
  const count = all.checked ? Number(all.dataset.total) : selected.length;
  form.querySelector("[data-count]").textContent = count + " selected";
  for (const button of form.querySelectorAll("button")) {
    button.dataset.confirmQuestion = button.dataset.question.replace(
      "{count}",
      count,
    );
    button.disabled =
      !count ||
      (button.matches("[data-broken-only]") &&
        !all.checked &&
        !selected.some((row) => row.hasAttribute("data-broken")));
  }
});
