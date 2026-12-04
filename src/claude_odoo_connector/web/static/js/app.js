// Comportamientos mínimos del panel (sin scripts en línea: compatible con la CSP estricta).
document.addEventListener("click", (ev) => {
  const copy = ev.target.closest("[data-copy]");
  if (copy) {
    const el = document.getElementById(copy.dataset.copy);
    if (el) {
      navigator.clipboard.writeText(el.textContent.trim()).then(() => {
        const old = copy.textContent;
        copy.textContent = "Copiado ✓";
        setTimeout(() => (copy.textContent = old), 1800);
      });
    }
  }
});

document.addEventListener("submit", (ev) => {
  const msg = ev.target.dataset.confirm;
  if (msg && !window.confirm(msg)) ev.preventDefault();
});

document.addEventListener("change", (ev) => {
  const t = ev.target;
  if (t.matches("[data-toggle-all]")) {
    document.querySelectorAll(t.dataset.toggleAll).forEach((el) => {
      el.disabled = t.checked;
      el.closest(".check")?.classList.toggle("muted", t.checked);
    });
  }
  if (t.matches("select[data-autosubmit]")) t.form.submit();
});

document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("[data-toggle-all]").forEach((t) => t.dispatchEvent(new Event("change", { bubbles: true })));
});
