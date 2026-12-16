/*
 * Advisory work-code warnings for Today/Yesterday and Weekly time entry.
 * The server enforces the rule at submission; incomplete drafts may autosave.
 */
(function () {
  "use strict";

  function updateWarnings(form) {
    let missing = 0;
    form.querySelectorAll("[data-work-code-field]").forEach(function (select) {
      const row = select.closest("tr");
      const job = row.querySelector('input[name$="_job_number"]');
      const hours = row.querySelectorAll(
        'input[name$="_regular_hours"], input[name$="_overtime_hours"], input[name$="_doubletime_hours"]'
      );
      const warning = row.querySelector("[data-work-code-warning]");
      const needsCode = Boolean(job && job.value.trim())
        && Array.from(hours).some(function (input) {
          return Number.isFinite(input.valueAsNumber) && input.valueAsNumber > 0;
        })
        && !select.value;

      ["border-warning", "bg-warning-subtle", "text-warning-emphasis"].forEach(function (name) {
        select.classList.toggle(name, needsCode);
      });
      warning.classList.toggle("d-none", !needsCode);
      if (needsCode) {
        select.setAttribute("aria-invalid", "true");
        missing += 1;
      } else {
        select.removeAttribute("aria-invalid");
      }
    });

    const summary = form.querySelector("[data-work-code-summary]");
    const count = summary.querySelector("[data-work-code-summary-count]");
    const message = missing === 1 ? "1 time entry needs a work code." : missing + " time entries need work codes.";
    if (count.textContent !== message) {
      count.textContent = message;
    }
    summary.classList.toggle("d-none", missing === 0);
  }

  document.querySelectorAll("form[data-live-form]").forEach(function (form) {
    if (!form.querySelector("[data-work-code-summary]")) return;
    function handleChange(event) {
      if (event.target.matches(
        "[data-work-code-field], input[name$='_job_number'], input[name$='_regular_hours'], input[name$='_overtime_hours'], input[name$='_doubletime_hours']"
      )) {
        updateWarnings(form);
      }
    }
    form.addEventListener("input", handleChange);
    form.addEventListener("change", handleChange);
    updateWarnings(form);
  });
})();
