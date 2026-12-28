// La marca de la cabecera y la ventana «Acerca de» que abre.
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const button = $("aboutBtn");
  const view = $("aboutView");

  // En reposo está entera y quieta: vuela con el puntero encima y se rehace al salir.
  ExpurgoMark.mount($("mark"), { trigger: button });
  ExpurgoMark.mount($("aboutMark"), { fine: true });

  async function loadTexts() {
    const about = await window.pywebview.api.about();
    $("aboutName").textContent = `Expurgo ${about.version}`;
    $("aboutSynopsis").textContent = about.synopsis;
    $("aboutDescription").textContent = about.description;
    $("aboutLink").textContent = about.repository;
    $("aboutLink").href = about.repository;
  }

  button.addEventListener("click", async () => {
    try {
      await loadTexts();
      view.showModal();
    } catch (err) {
      const message = `No se pudo abrir «Acerca de»: ${err && err.message ? err.message : String(err)}`;
      if (window.expurgo && window.expurgo.onEvent) {
        window.expurgo.onEvent({ type: "log", level: "error", text: message });
      } else {
        console.error(message);
      }
    }
  });

  // Con la ventana abierta, los atajos de la aplicación (analizar, purgar…) no actúan.
  window.addEventListener("keydown", (ev) => { if (view.open) ev.stopPropagation(); }, true);
})();
