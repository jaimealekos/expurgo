// Pestañas de consulta: mapa, Peak Files y registro.
(function () {
  const tabs = [...document.querySelectorAll('.tabs [role="tab"]')];
  const log = document.getElementById("log");
  const count = document.getElementById("logCount");

  function select(tab, focus) {
    for (const t of tabs) {
      const on = t === tab;
      t.setAttribute("aria-selected", String(on));
      t.tabIndex = on ? 0 : -1;
      document.getElementById(t.getAttribute("aria-controls")).hidden = !on;
    }
    if (focus) tab.focus();
    if (tab.id === "tab-registro") log.scrollTop = log.scrollHeight;
    refreshCount();
  }

  function refreshCount() {
    const n = log.querySelectorAll(".lv.warn, .lv.error").length;
    count.textContent = `▲${n}`;
    count.title = `${n} avisos en el registro`;
    count.hidden = n === 0;
  }

  tabs.forEach((tab, i) => {
    tab.addEventListener("click", () => select(tab));
    tab.addEventListener("keydown", (ev) => {
      const step = { ArrowRight: 1, ArrowLeft: -1 }[ev.key];
      if (step) select(tabs[(i + step + tabs.length) % tabs.length], true);
    });
  });

  // La simulación escribe su muestra en el registro: se enseña al terminar.
  let seen = 0;
  new MutationObserver(() => {
    refreshCount();
    const sims = (log.textContent.match(/simulación:/g) || []).length;
    if (sims > seen) select(document.getElementById("tab-registro"));
    seen = sims;
  }).observe(log, { childList: true });
})();
