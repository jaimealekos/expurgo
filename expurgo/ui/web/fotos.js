/* Vista Fotos: medidor de suciedad, archivo, fotos, recuperación y medios. */
(() => {
  "use strict";

  const BAD_NAME_CHARS = /[<>:"/\\|?*]/;
  const ARMED_MS = 5000;
  const DETAIL_DELAY_MS = 150;
  const PHASE_NAMES = {
    ficheros: "ficheros",
    fichas: "fichas",
    proyectos: "proyectos",
    purga: "purga",
    foto: "guardando la foto",
    comparar: "comparando",
    recuperar: "copiando de la foto",
    medios: "buscando medios",
  };
  const TASK_FALLBACK = {
    create: "guardando la foto…",
    update: "guardando la foto…",
    compare: "comparando…",
    restore: "copiando de la foto…",
    missing_media: "buscando medios…",
    delete: "borrando la foto…",
    undo: "deshaciendo la recuperación…",
    discard_undo: "liberando espacio…",
  };
  const NO_CANCEL_TASKS = ["delete", "undo", "discard_undo"];
  const APP_ACTIONS = {
    create: "crear la foto",
    update: "actualizar",
    restore: "recuperar",
    undo: "deshacer",
  };
  const GROUP_KIND_LABEL = {
    project: "Proyectos",
    media_folder: "Carpetas de medios",
    special: "Especiales",
  };
  const GROUP_KIND_ORDER = ["project", "media_folder", "special"];
  const MODE_LABEL = {
    exacta: "Toda la foto",
    conservar: "Toda la foto, respetando lo marcado «conservar»",
    parcial: "Solo algunos proyectos o carpetas",
  };
  const UPDATE_TITLE =
    "Añade a la foto la caché actual de lo marcado «conservar». No quita nada.";
  const KEEP_HELP =
    "Igual, pero no toca la caché de lo que tienes marcado ahora.";

  function createPhotoState() {
    return {
      open: false,
      overview: null,
      task: null,
      panel: "detail",
      selected: null,
      detail: null,
      detailLoading: false,
      detailTimer: null,
      requestToken: 0,
      pendingDetail: null,
      pendingOverview: false,
      mode: "exacta",
      selectedGroups: new Set(),
      diff: null,
      diffToken: 0,
      compareToken: 0,
      media: null,
      mediaTitle: "",
      newDraft: { name: "", note: "", touched: false },
      newKind: "limpia",
      armed: null,
      lastFocus: null,
      msg: "",
      msgOk: true,
      deleteContext: null,
      mediaContext: null,
      undoBytesBefore: 0,
    };
  }

  window.createPhotosView = function createPhotosView(deps) {
    const {
      state,
      $,
      esc,
      fmt,
      fmtInt,
      fmtBytes,
      call,
      addLog,
      showPanelError,
      requestCancel,
      renderAll,
      allowTwoStepPress,
    } = deps;
    const photos = (state.photos = createPhotoState());

    /* ───────────── utilidades ───────────── */

    function apiCall(name, ...args) {
      const api = window.pywebview && window.pywebview.api;
      return api[name](...args);
    }

    function setLive(text) {
      const el = $("photosLive");
      if (el) el.textContent = String(text ?? "");
    }

    function clearPhotosError() {
      showPanelError("Photos", "");
    }

    function clearArmed() {
      if (!photos.armed) return;
      clearTimeout(photos.armed.timer);
      photos.armed = null;
    }

    function hasCache() {
      return Boolean(state.service && state.service.cache_dir);
    }

    function hasAnalysis() {
      return Boolean(state.service && state.service.analyzed);
    }

    function appsText() {
      return state.apps.join(", ");
    }

    function planRows() {
      const plan = state.view && state.view.plan;
      return Array.isArray(plan && plan.rows) ? plan.rows : [];
    }

    function keptRows() {
      return planRows().filter((row) => Boolean(row.keep));
    }

    function overviewPhotos() {
      const list = photos.overview && photos.overview.photos;
      return Array.isArray(list) ? list : [];
    }

    function selectedSummary() {
      const title = photos.selected;
      if (!title) return null;
      return overviewPhotos().find((photo) => photo.title === title) || null;
    }

    function selectedPhoto() {
      const detail = photos.detail;
      if (detail && detail.photo && detail.photo.title === photos.selected) {
        return detail.photo;
      }
      return selectedSummary();
    }

    function detailGroups() {
      const detail = photos.detail;
      if (!detail || !Array.isArray(detail.groups)) return [];
      if (!detail.photo || detail.photo.title !== photos.selected) return [];
      return detail.groups;
    }

    function groupId(group) {
      return `${group.kind}\u0000${group.key}`;
    }

    function selectedGroupCount() {
      return photos.selectedGroups.size;
    }

    function blocker(action, clean = false) {
      if (state.busy || photos.task) return "Hay una tarea en curso.";
      if (!hasCache()) {
        return "Elige antes la carpeta de caché en la pantalla principal.";
      }
      const ov = photos.overview;
      if (ov && ov.pending && state.apps.length) {
        return `Hay una recuperación a medias. Cierra ${appsText()} para terminarla.`;
      }
      if (state.apps.length && APP_ACTIONS[action]) {
        return `Cierra ${appsText()} para ${APP_ACTIONS[action]}: usa la caché.`;
      }
      if ((action === "create" || action === "update") && !hasAnalysis()) {
        const verb = action === "create" ? "crear la foto" : "actualizar";
        return `Analiza la caché en la pantalla principal para ${verb}.`;
      }
      if (
        (action === "update" || (action === "create" && clean)) &&
        !keptRows().length
      ) {
        return "Marca antes qué proyectos o carpetas se conservan.";
      }
      if (
        action === "compare" &&
        photos.mode === "parcial" &&
        selectedGroupCount() === 0
      ) {
        return "Elige al menos un proyecto o carpeta.";
      }
      return "";
    }

    function simpleBlocker() {
      if (state.busy || photos.task) return "Hay una tarea en curso.";
      return "";
    }

    function formatDate(value) {
      if (!value) return "";
      return String(value).replace("T", " ").slice(0, 16);
    }

    function todayStamp() {
      const d = new Date();
      const pad = (n) => String(n).padStart(2, "0");
      return `${d.getFullYear()}.${pad(d.getMonth() + 1)}.${pad(d.getDate())}`;
    }

    function nameCheck(name) {
      const trimmed = String(name ?? "").trim();
      if (!trimmed) {
        return { ok: false, message: "Escribe un nombre." };
      }
      const badChars =
        BAD_NAME_CHARS.test(trimmed) ||
        Array.from(trimmed).some(
          (ch) => ch.charCodeAt(0) < 32 || ch.charCodeAt(0) === 127
        );
      if (badChars || trimmed.endsWith(".")) {
        return {
          ok: false,
          message: 'El nombre no puede llevar < > : " / \\ | ? * ni acabar en punto.',
        };
      }
      return {
        ok: true,
        message: `Se guardará como «${todayStamp()} - ${trimmed}».`,
      };
    }

    /* ───────────── medidor y botón principal ───────────── */

    function renderMeter() {
      const dirt = $("dirt");
      if (!dirt) return;
      const text = $("dirtText");
      const bar = $("dirtBar");
      const fill = $("dirtFill");
      const ov = photos.overview;
      let cls = "";
      let showBar = false;
      let pct = 0;
      let label = "";
      let title = "";
      if (!ov) {
        label = "suciedad: sin medir";
      } else if (!ov.reference) {
        label = "sin foto de referencia";
      } else {
        const viewDirt = state.view && state.view.dirt;
        if (ov.reference_missing || (viewDirt && viewDirt.error)) {
          cls = "error";
          label = "la referencia no se puede leer";
          if (viewDirt && viewDirt.error) title = viewDirt.error;
        } else if (!viewDirt || viewDirt.reference !== ov.reference) {
          label = "suciedad: analiza para medirla";
        } else {
          const extra = Number(viewDirt.extra_bytes) || 0;
          const limit = Number(ov.dirt_limit_gb) || 0;
          title =
            `${fmtInt(viewDirt.extra_files)} ficheros no están en «${ov.reference}» (${fmtBytes(extra)}). ` +
            `Faltan ${fmtInt(viewDirt.missing_files)} ficheros de la foto (${fmtBytes(viewDirt.missing_bytes)}).`;
          if (limit > 0 && extra > limit * 1024 ** 3) {
            cls = "over";
            showBar = true;
            pct = 100;
            label = `suciedad ${fmtBytes(extra)} · pasa de ${fmtInt(limit)} GB`;
          } else if (limit === 0) {
            cls = "ok";
            label = `suciedad ${fmtBytes(extra)} · sin límite`;
          } else {
            cls = "ok";
            showBar = true;
            pct = Math.max(
              0,
              Math.min(100, (extra / (limit * 1024 ** 3)) * 100)
            );
            label = `suciedad ${fmtBytes(extra)} · límite ${fmtInt(limit)} GB`;
          }
          if (viewDirt.error) title = viewDirt.error;
        }
      }
      dirt.className = cls ? `dirt ${cls}` : "dirt";
      dirt.title = title;
      text.textContent = label;
      bar.hidden = !showBar;
      fill.style.width = showBar ? `${pct.toFixed(1)}%` : "0%";
    }

    function cleanReason() {
      const ov = photos.overview;
      if (state.busy || photos.task) return "Hay una tarea en curso.";
      if (!hasCache()) {
        return "Elige antes la carpeta de caché en la pantalla principal.";
      }
      if (!ov) return "";
      if (!ov.reference) return "Marca antes una foto como referencia.";
      if (ov.reference_missing) {
        return "La foto de referencia no se puede leer.";
      }
      if (state.view && state.view.dirt && state.view.dirt.error) {
        return "La foto de referencia no se puede leer.";
      }
      if (ov.pending && state.apps.length) {
        return `Hay una recuperación a medias. Cierra ${appsText()} para terminarla.`;
      }
      if (state.apps.length) {
        return `Cierra ${appsText()} para recuperar: usa la caché.`;
      }
      return "";
    }

    function renderCleanButton() {
      const btn = $("cleanBtn");
      if (!btn) return;
      const reason = cleanReason();
      const ready = Boolean(photos.overview) && reason === "";
      btn.disabled = !ready;
      btn.title = ready ? "" : reason;
    }

    /* ───────────── lista de fotos ───────────── */

    function photoRowHtml(photo, index) {
      const selected = photo.title === photos.selected;
      const isRef = Boolean(photo.is_reference);
      let statusHtml;
      if (photo.error) statusHtml = '<span class="st bad">error</span>';
      else if (photo.other_root) statusHtml = '<span class="st">otra caché</span>';
      else if (isRef) statusHtml = '<span class="st ref">referencia</span>';
      else statusHtml = '<span class="st"></span>';
      const mark = isRef ? "◆" : "";
      let small;
      if (photo.error) {
        small = photo.error;
      } else {
        const files = Number(photo.files) || 0;
        small = `${photo.kind || ""} · ${fmtBytes(photo.bytes)} · ${fmtInt(files)} ${files === 1 ? "fichero" : "ficheros"}`;
      }
      return `<div class="ph-row ph-photo" role="option" id="photo-${index}" aria-selected="${selected ? "true" : "false"}" data-i="${index}" title="${esc(photo.title)}"><span class="mark" aria-hidden="true">${mark}</span><span><b title="${esc(photo.title)}">${esc(photo.title)}</b><small title="${esc(small)}">${esc(small)}</small></span>${statusHtml}</div>`;
    }

    function renderPhotoList() {
      const listEl = $("photoList");
      const emptyEl = $("photosEmpty");
      const metaEl = $("photosMeta");
      if (!listEl) return;
      const list = overviewPhotos();
      const count = list.length;
      metaEl.textContent =
        count === 0 ? "0 fotos" : count === 1 ? "1 foto" : `${fmtInt(count)} fotos`;
      listEl.innerHTML = list.map(photoRowHtml).join("");
      if (!photos.overview) {
        if (state.busy) {
          emptyEl.hidden = false;
          emptyEl.textContent =
            "La lista se cargará al terminar la tarea en curso.";
        } else {
          emptyEl.hidden = true;
          emptyEl.textContent = "";
        }
      } else if (count === 0) {
        emptyEl.hidden = false;
        emptyEl.innerHTML =
          "<b>Todavía no hay fotos.</b> Una foto es una copia de la caché a la que puedes volver cuando quieras. Marca en la pantalla principal lo que se conserva y crea una foto limpia: servirá de referencia para medir la suciedad.";
      } else {
        emptyEl.hidden = true;
        emptyEl.textContent = "";
      }
      const index = list.findIndex((p) => p.title === photos.selected);
      if (index >= 0) {
        listEl.setAttribute("aria-activedescendant", `photo-${index}`);
      } else {
        listEl.removeAttribute("aria-activedescendant");
      }
    }

    /* ───────────── filas de grupos ───────────── */

    function groupRowsHtml(groups, checkable) {
      if (!groups || !groups.length) return "";
      const indexed = groups.map((group, index) => ({ group, index }));
      let html =
        '<div class="ph-row ph-group head"><span>grupo</span><span class="r">ficheros</span><span class="r">medios</span><span class="r">tamaño</span></div>';
      for (const kind of GROUP_KIND_ORDER) {
        const entries = indexed.filter((item) => item.group.kind === kind);
        if (!entries.length) continue;
        html += `<div class="ph-row kind">${esc(GROUP_KIND_LABEL[kind] || kind)}</div>`;
        for (const { group, index } of entries) {
          const label = esc(group.label);
          const cells =
            `<span title="${label}">${label}</span>` +
            `<span class="r d">${fmtInt(group.files)}</span>` +
            `<span class="r d">${fmtInt(group.media)}</span>` +
            `<span class="r">${esc(fmtBytes(group.bytes))}</span>`;
          if (checkable) {
            const checked = photos.selectedGroups.has(groupId(group))
              ? " checked"
              : "";
            html += `<label class="ph-row ph-group"><input type="checkbox" data-i="${index}"${checked}>${cells}</label>`;
          } else {
            html += `<div class="ph-row ph-group">${cells}</div>`;
          }
        }
      }
      return html;
    }

    function compareGroupRowsHtml(rows) {
      if (!rows || !rows.length) return "";
      return rows
        .map(
          (row) =>
            `<div class="ph-row ph-two"><span title="${esc(row.label)}">${esc(row.label)}</span><span class="r d">${fmtInt(row.files)}</span><span class="r">${esc(fmtBytes(row.bytes))}</span></div>`
        )
        .join("");
    }

    /* ───────────── paneles de contenido ───────────── */

    function detailDataHtml(photo) {
      const rows = [];
      rows.push(["creada", formatDate(photo.created) || "—", false]);
      rows.push([
        "actualizada",
        photo.updated ? formatDate(photo.updated) : "nunca",
        false,
      ]);
      const kind = photo.kind || "—";
      rows.push([
        "tipo",
        `${kind}${photo.is_reference ? " · referencia" : ""}`,
        false,
      ]);
      rows.push(["ficheros", fmtInt(photo.files), false]);
      let size = fmtBytes(photo.bytes);
      if (Number(photo.linked_bytes) > 0) {
        size += ` · ${fmtBytes(photo.linked_bytes)} compartidos con otras fotos`;
      }
      rows.push(["tamaño", size, true]);
      let cache = photo.cache_root || "—";
      if (photo.other_root) cache += " · no es la carpeta actual";
      rows.push(["caché", cache, true]);
      rows.push(["carpeta", photo.folder || "—", true]);
      if (photo.note) rows.push(["nota", photo.note, true]);
      return rows
        .map(
          ([label, value, wide]) =>
            `<dt>${esc(label)}</dt><dd${wide ? ' class="wide"' : ""} title="${esc(value)}">${esc(value)}</dd>`
        )
        .join("");
    }

    function renderDetailContent(summary) {
      const titleEl = $("detailTitle");
      const dataEl = $("detailData");
      const groupsEl = $("detailGroups");
      const staticHint = groupsEl.nextElementSibling;
      const whyEl = $("detailWhy");
      const errorMode = Boolean(summary && summary.error);
      if (errorMode) {
        titleEl.textContent = summary.title;
        titleEl.title = summary.title;
        dataEl.innerHTML = `<dt>carpeta</dt><dd class="wide" title="${esc(summary.folder || "")}">${esc(summary.folder || "")}</dd>`;
        groupsEl.innerHTML = "";
        staticHint.hidden = true;
        whyEl.textContent = summary.error;
        whyEl.title = summary.error;
        whyEl.classList.add("bad");
        return;
      }
      staticHint.hidden = false;
      whyEl.classList.remove("bad");
      const loaded = Boolean(
        photos.detail &&
          photos.detail.photo &&
          photos.detail.photo.title === photos.selected
      );
      const photo = summary || {};
      if (loaded) {
        const data = photos.detail.photo;
        titleEl.textContent = data.title;
        titleEl.title = data.title;
        dataEl.innerHTML = detailDataHtml(data);
        groupsEl.innerHTML = groupRowsHtml(photos.detail.groups || [], false);
      } else if (photos.detailLoading) {
        titleEl.textContent = photo.title || photos.selected || "";
        titleEl.title = titleEl.textContent;
        dataEl.innerHTML = "";
        groupsEl.innerHTML = '<p class="ph-hint">Leyendo la foto…</p>';
      } else {
        titleEl.textContent = photo.title || photos.selected || "";
        titleEl.title = titleEl.textContent;
        dataEl.innerHTML = "";
        groupsEl.innerHTML = "";
      }
    }

    function updateNewNameHelp(input) {
      const help = $("newNameHelp");
      const check = nameCheck(photos.newDraft.name);
      if (help) {
        help.textContent = check.message;
        help.classList.toggle(
          "bad",
          !check.ok && photos.newDraft.touched
        );
      }
      if (!check.ok && photos.newDraft.touched) {
        input.setAttribute("aria-invalid", "true");
      } else {
        input.removeAttribute("aria-invalid");
      }
    }

    function renderNewContent() {
      const input = $("newName");
      const note = $("newNote");
      if (!input) return;
      if (document.activeElement !== input) input.value = photos.newDraft.name;
      if (document.activeElement !== note) note.value = photos.newDraft.note;
      updateNewNameHelp(input);
    }

    function renderModeContent() {
      const titleEl = $("modeTitle");
      const groupsEl = $("modeGroups");
      const photo = selectedPhoto();
      const title = (photo && photo.title) || photos.selected || "";
      titleEl.textContent = `Recuperar «${title}»`;
      titleEl.title = titleEl.textContent;
      if (photos.mode !== "parcial") {
        groupsEl.innerHTML = "";
        return;
      }
      if (photos.detailLoading && !detailGroups().length) {
        groupsEl.innerHTML = '<p class="ph-hint">Leyendo la foto…</p>';
        return;
      }
      groupsEl.innerHTML = groupRowsHtml(detailGroups(), true);
    }

    function renderDiffContent() {
      const diff = photos.diff;
      const titleEl = $("diffTitle");
      if (!diff) {
        titleEl.textContent = "";
        return;
      }
      const title = diff.title || photos.selected || "";
      titleEl.textContent = `Recuperar «${title}»`;
      titleEl.title = titleEl.textContent;
      $("diffInfo").textContent =
        `Paso 2 de 2 · ${MODE_LABEL[diff.mode] || diff.mode} · ${fmtInt(diff.unchanged)} ficheros ya están igual y no se tocan.`;
      $("outVal").textContent = fmtBytes(diff.remove_bytes);
      $("inVal").textContent = fmtBytes(diff.copy_bytes);
      $("outSub").textContent =
        diff.remove > 0 ? `${fmtInt(diff.remove)} ficheros` : "no se quita nada";
      const copyFiles = (Number(diff.add) || 0) + (Number(diff.replace) || 0);
      let inSub = "no se trae nada";
      if (copyFiles > 0) {
        inSub = `${fmtInt(copyFiles)} ficheros`;
        if (Number(diff.replace) > 0) {
          inSub += ` · ${fmtInt(diff.replace)} sustituyen a otros`;
        }
      }
      $("inSub").textContent = inSub;
      $("outGroups").innerHTML = compareGroupRowsHtml(diff.remove_groups);
      $("inGroups").innerHTML = compareGroupRowsHtml(diff.copy_groups);
      let note = "";
      if (diff.same) {
        note =
          diff.mode === "parcial"
            ? "Lo elegido ya está en la caché: no hay nada que recuperar."
            : "La caché ya está igual que la foto: no hay nada que recuperar.";
      } else if (Number(diff.remove) > 0 || Number(diff.replace) > 0) {
        note =
          "Lo que se quita se guarda dentro de la caché y ocupa sitio hasta que lo liberes. Podrás deshacerlo.";
      }
      $("diffNote").textContent = note;
      const warns = [];
      if (diff.other_root) {
        warns.push("Esta foto es de otra carpeta de caché.");
      }
      if (photos.overview && photos.overview.undo && !diff.same) {
        warns.push("Al recuperar ya no podrás deshacer la recuperación anterior.");
      }
      $("diffWarn").textContent = warns.join(" ");
    }

    function renderMediaContent() {
      const media = photos.media;
      const titleEl = $("mediaTitle");
      const title = photos.mediaTitle || photos.selected || "";
      titleEl.textContent = `Medios desaparecidos de «${title}»`;
      titleEl.title = titleEl.textContent;
      const infoEl = $("mediaInfo");
      const otherEl = $("mediaOther");
      const foldersEl = $("mediaFolders");
      if (!media) {
        infoEl.textContent = "";
        otherEl.textContent = "";
        foldersEl.innerHTML = "";
        return;
      }
      const missing = Number(media.missing) || 0;
      const offline = Number(media.offline) || 0;
      if (missing > 0) {
        infoEl.textContent =
          missing === 1
            ? `1 medio ya no existe. Su caché ocupa ${fmtBytes(media.missing_bytes)} en la foto.`
            : `${fmtInt(missing)} medios ya no existen. Su caché ocupa ${fmtBytes(media.missing_bytes)} en la foto.`;
      } else if (offline > 0) {
        infoEl.textContent = "No falta ningún medio en las unidades conectadas.";
      } else {
        infoEl.textContent = "No falta ningún medio.";
      }
      const others = [];
      if (offline > 0) {
        const roots = Array.isArray(media.offline_roots)
          ? media.offline_roots.join(", ")
          : "";
        others.push(
          `<span title="${esc(roots)}">${fmtInt(offline)} medios están en unidades que no responden (${esc(roots)}): no se cuentan como desaparecidos.</span>`
        );
      }
      if (Number(media.unknown) > 0) {
        others.push(
          `${fmtInt(media.unknown)} medios no se han podido comprobar.`
        );
      }
      otherEl.innerHTML = others.join(" ");
      const folders = Array.isArray(media.folders) ? media.folders : [];
      let html =
        '<div class="ph-row ph-two head"><span>carpeta</span><span class="r">medios</span><span class="r">tamaño</span></div>';
      html += folders
        .map(
          (row) =>
            `<div class="ph-row ph-two"><span title="${esc(row.folder)}">${esc(row.folder)}</span><span class="r d">${fmtInt(row.count)}</span><span class="r">${esc(fmtBytes(row.bytes))}</span></div>`
        )
        .join("");
      foldersEl.innerHTML = html;
    }

    function renderUndoContent() {
      const ov = photos.overview;
      const textEl = $("undoText");
      if (!ov) {
        textEl.textContent = "No hay ninguna recuperación que deshacer.";
        textEl.title = "";
        return;
      }
      if (ov.undo_error) {
        textEl.textContent = ov.undo_error;
        textEl.title = ov.undo_error;
        return;
      }
      if (!ov.undo) {
        textEl.textContent = "No hay ninguna recuperación que deshacer.";
        textEl.title = "";
        return;
      }
      const undo = ov.undo;
      const text = `${undo.title} · ${formatDate(undo.created)} · ocupa ${fmtBytes(undo.bytes)}`;
      textEl.textContent = text;
      textEl.title = text;
    }

    /* ───────────── controles ───────────── */

    function renderControls() {
      // Premiere abierto solo impide recuperar; borrar y liberar siguen armados.
      if (state.apps.length && photos.armed && photos.armed.id === "restore") {
        clearArmed();
      }
      renderMeter();
      renderCleanButton();

      const ov = photos.overview;
      const busy = state.busy || Boolean(photos.task);

      const archivePath = $("archivePath");
      if (archivePath) {
        const path = ov ? ov.archive_dir : "—";
        archivePath.textContent = path;
        archivePath.title = path;
      }
      const archiveChange = $("archiveChangeBtn");
      if (archiveChange) archiveChange.disabled = busy;
      const archiveDefault = $("archiveDefaultBtn");
      if (archiveDefault) {
        archiveDefault.disabled = !ov || Boolean(ov.archive_is_default) || busy;
      }
      const limitInput = $("dirtLimit");
      if (limitInput && document.activeElement !== limitInput) {
        limitInput.value = ov ? String(ov.dirt_limit_gb) : "";
      }
      if (limitInput) limitInput.disabled = busy;

      renderUndoContent();
      const undoBtn = $("undoBtn");
      const discardBtn = $("discardBtn");
      const undoWhy = $("undoWhy");
      const hasUndo = Boolean(ov && ov.undo);
      const undoError = Boolean(ov && ov.undo_error);
      let undoBlock = "";
      if (state.busy || photos.task) undoBlock = "Hay una tarea en curso.";
      else if (hasUndo) undoBlock = blocker("undo");
      if (undoWhy) {
        undoWhy.textContent = undoBlock;
        undoWhy.title = undoBlock;
      }
      if (undoBtn) {
        undoBtn.disabled = !hasUndo || undoError || Boolean(undoBlock);
        undoBtn.title = undoError ? ov.undo_error : hasUndo ? undoBlock : "";
      }
      if (discardBtn) {
        let disabled;
        if (undoError) {
          disabled =
            Boolean(ov.pending) || state.busy || Boolean(photos.task);
        } else if (!hasUndo) {
          disabled = true;
        } else {
          disabled = state.busy || Boolean(photos.task);
        }
        discardBtn.disabled = disabled;
        discardBtn.title = "";
        discardBtn.textContent =
          photos.armed && photos.armed.id === "discard"
            ? photos.armed.label
            : "Liberar espacio";
      }

      renderNewControls();
      renderDetailControls();
      renderModeControls();
      renderDiffControls();
      renderTask();
    }

    function renderNewControls() {
      const plan = state.view && state.view.plan;
      const keepBytes = plan ? Number(plan.keep_bytes) || 0 : 0;
      const totalBytes = plan ? Number(plan.total_bytes) || 0 : 0;
      const hasKeep = keptRows().length > 0;
      if (!hasKeep && photos.newKind === "limpia") {
        photos.newKind = "completa";
      }
      const clean = $("newClean");
      const full = $("newFull");
      const cleanLabel = $("newCleanLabel");
      const fullLabel = $("newFullLabel");
      if (cleanLabel) {
        cleanLabel.textContent = `Limpia · unos ${fmtBytes(keepBytes)}`;
      }
      if (fullLabel) {
        fullLabel.textContent = `Completa · unos ${fmtBytes(totalBytes)}`;
      }
      if (clean) {
        clean.disabled = !hasKeep;
        clean.checked = photos.newKind === "limpia";
      }
      if (full) full.checked = photos.newKind !== "limpia";
      const refHint = $("newRefHint");
      if (refHint) {
        refHint.hidden = !(
          photos.newKind === "limpia" &&
          photos.overview &&
          !photos.overview.reference
        );
      }
      const check = nameCheck(photos.newDraft.name);
      const why = blocker("create", photos.newKind === "limpia");
      const whyEl = $("newWhy");
      if (whyEl) {
        whyEl.textContent = why;
        whyEl.title = why;
      }
      const createBtn = $("createBtn");
      if (createBtn) {
        createBtn.disabled = Boolean(why) || !check.ok;
        createBtn.title = why || (check.ok ? "" : check.message);
      }
    }

    function renderDetailControls() {
      const summary = selectedSummary();
      if (!summary) return;
      const errorMode = Boolean(summary.error);
      const recoverBtn = $("recoverBtn");
      const updateBtn = $("updateBtn");
      const referenceBtn = $("referenceBtn");
      const mediaBtn = $("mediaBtn");
      const deleteBtn = $("deleteBtn");
      const whyEl = $("detailWhy");

      const hiddenAction = errorMode;
      if (recoverBtn) recoverBtn.hidden = hiddenAction;
      if (updateBtn) updateBtn.hidden = hiddenAction;
      if (referenceBtn) referenceBtn.hidden = hiddenAction;
      if (mediaBtn) mediaBtn.hidden = hiddenAction;
      if (deleteBtn) deleteBtn.hidden = false;

      const modeBlock = blocker("mode");
      const updateBlock = blocker("update");
      const simpleBlock = simpleBlocker();

      if (recoverBtn) {
        recoverBtn.disabled = Boolean(modeBlock) || hiddenAction;
        recoverBtn.title = modeBlock;
      }
      if (updateBtn) {
        updateBtn.disabled = Boolean(updateBlock) || hiddenAction;
        updateBtn.title = updateBlock || UPDATE_TITLE;
      }
      if (referenceBtn) {
        const photo = selectedPhoto();
        const isRef = Boolean(photo && photo.is_reference);
        referenceBtn.textContent = isRef
          ? "Quitar como referencia"
          : "Marcar como referencia";
        referenceBtn.disabled =
          state.busy || Boolean(photos.task) || hiddenAction;
        referenceBtn.title = "";
      }
      if (mediaBtn) {
        mediaBtn.disabled = Boolean(simpleBlock) || hiddenAction;
        mediaBtn.title = simpleBlock;
      }
      if (deleteBtn) {
        deleteBtn.disabled = Boolean(simpleBlock);
        deleteBtn.title = simpleBlock;
        deleteBtn.textContent =
          photos.armed && photos.armed.id === "delete"
            ? photos.armed.label
            : "Borrar foto";
      }
      if (whyEl) {
        if (errorMode) {
          whyEl.textContent = summary.error;
          whyEl.title = summary.error;
          whyEl.classList.add("bad");
        } else {
          whyEl.textContent = updateBlock;
          whyEl.title = updateBlock;
          whyEl.classList.remove("bad");
        }
      }
    }

    function renderModeControls() {
      const keepRadio = $("modeKeep");
      const keepHelp = $("modeKeepHelp");
      const analysis = hasAnalysis();
      if (!analysis && photos.mode === "conservar") photos.mode = "exacta";
      if (keepRadio) keepRadio.disabled = !analysis;
      if (keepHelp) {
        keepHelp.textContent = analysis
          ? KEEP_HELP
          : "Necesita un análisis: pulsa Analizar en la pantalla principal.";
      }
      document.querySelectorAll('input[name="mode"]').forEach((radio) => {
        radio.checked = radio.value === photos.mode;
      });
      const groupsEl = $("modeGroups");
      if (groupsEl) groupsEl.hidden = photos.mode !== "parcial";
      const countEl = $("modeCount");
      if (countEl) {
        if (photos.mode !== "parcial") {
          countEl.textContent = "";
        } else {
          const n = selectedGroupCount();
          countEl.textContent =
            n === 0
              ? "Ninguno elegido"
              : n === 1
              ? "1 elegido"
              : `${n} elegidos`;
        }
      }
      const compareBlock = blocker("compare");
      const whyEl = $("modeWhy");
      if (whyEl) {
        whyEl.textContent = compareBlock;
        whyEl.title = compareBlock;
      }
      const compareBtn = $("compareBtn");
      if (compareBtn) {
        compareBtn.disabled = Boolean(compareBlock);
        compareBtn.title = compareBlock;
      }
    }

    function renderDiffControls() {
      const diff = photos.diff;
      const restoreBtn = $("restoreBtn");
      const whyEl = $("diffWhy");
      const block = blocker("restore");
      if (restoreBtn) {
        restoreBtn.disabled = !diff || Boolean(diff.same) || Boolean(block);
        restoreBtn.title = block;
        restoreBtn.textContent =
          photos.armed && photos.armed.id === "restore"
            ? photos.armed.label
            : "Recuperar";
      }
      if (whyEl) {
        whyEl.textContent = block;
        whyEl.title = block;
      }
    }

    function renderTask() {
      const bar = $("photosBar");
      const fill = $("photosFill");
      const msg = $("photosMsg");
      const cancelBtn = $("photosCancelBtn");
      const busy = state.busy;
      const task = photos.task;
      const progress = state.progress;
      let text = "";
      let pct = 0;
      let finalStretch = false;
      if (busy) {
        if (task && TASK_FALLBACK[task] && (!progress || !progress.phase)) {
          text = TASK_FALLBACK[task];
        } else if (progress && progress.phase) {
          const phase = progress.phase;
          const total = Number(progress.total) || 0;
          const done = Number(progress.done) || 0;
          if (
            task === "restore" &&
            phase === "recuperar" &&
            total > 0 &&
            done >= total
          ) {
            finalStretch = true;
            pct = 100;
            text = "colocando los ficheros · ya no se puede cancelar";
          } else {
            const name = PHASE_NAMES[phase] || phase;
            if (total > 0) {
              pct = Math.max(
                0,
                Math.min(100, Math.round((done / total) * 100))
              );
              text = `${name} · ${pct} %`;
            } else {
              text = `${name}…`;
            }
          }
        } else {
          text = "preparando…";
        }
      } else {
        text = photos.msg || "";
      }
      if (msg) {
        msg.textContent = text;
        msg.classList.toggle(
          "ok",
          !busy && Boolean(photos.msg) && photos.msgOk
        );
      }
      if (bar) {
        bar.hidden = !busy;
        bar.setAttribute("aria-valuenow", String(pct));
      }
      if (fill) fill.style.width = `${pct}%`;
      if (cancelBtn) {
        const visible = busy && !NO_CANCEL_TASKS.includes(task);
        cancelBtn.hidden = !visible;
        if (visible && finalStretch) {
          cancelBtn.setAttribute("aria-disabled", "true");
        } else {
          cancelBtn.removeAttribute("aria-disabled");
        }
      }
    }

    function renderPanel() {
      const panes = {
        detail: $("paneDetail"),
        new: $("paneNew"),
        mode: $("paneMode"),
        diff: $("paneDiff"),
        media: $("paneMedia"),
      };
      const emptyEl = $("paneEmpty");
      const heading = $("t9");
      const titles = {
        detail: "detalle",
        new: "nueva foto",
        mode: "recuperar",
        diff: "recuperar",
        media: "medios desaparecidos",
      };
      const summary = selectedSummary();
      let panel = photos.panel;
      if (panel !== "new" && !summary) panel = "detail";
      if (panel === "diff" && !photos.diff) panel = "mode";
      if (!summary && panel !== "new") {
        Object.values(panes).forEach((pane) => {
          if (pane) pane.hidden = true;
        });
        if (emptyEl) {
          emptyEl.hidden = false;
          emptyEl.textContent = "Elige una foto para ver qué contiene.";
        }
        if (heading) heading.textContent = titles.detail;
        return;
      }
      if (emptyEl) emptyEl.hidden = true;
      Object.entries(panes).forEach(([name, pane]) => {
        if (pane) pane.hidden = name !== panel;
      });
      if (heading) heading.textContent = titles[panel] || titles.detail;
      if (panel === "detail") renderDetailContent(summary);
      else if (panel === "new") renderNewContent();
      else if (panel === "mode") renderModeContent();
      else if (panel === "diff") renderDiffContent();
      else if (panel === "media") renderMediaContent();
    }

    function render() {
      renderControls();
      if (!photos.open) return;
      renderPhotoList();
      renderPanel();
      renderTask();
      renderControls();
    }

    /* ───────────── foco y teclado ───────────── */

    function visibleHeading() {
      const map = {
        detail: "paneDetail",
        new: "paneNew",
        mode: "paneMode",
        diff: "paneDiff",
        media: "paneMedia",
      };
      const pane = $(map[photos.panel] || "paneDetail");
      if (!pane || pane.hidden) return $("detailTitle");
      return pane.querySelector("h3");
    }

    function focusTaskStart() {
      if (!photos.open) return;
      const cancel = $("photosCancelBtn");
      if (cancel && !cancel.hidden && cancel.offsetParent !== null) {
        cancel.focus();
        return;
      }
      const heading = visibleHeading();
      if (heading) heading.focus();
    }

    function focusTaskEnd() {
      if (!photos.open) return;
      const active = document.activeElement;
      const cancel = $("photosCancelBtn");
      if (!active || active === document.body || active === cancel) {
        const heading = visibleHeading();
        if (heading) heading.focus();
      }
    }

    function focusableInView() {
      const view = $("photosView");
      if (!view) return [];
      const nodes = view.querySelectorAll(
        'button, input, select, textarea, [tabindex]:not([tabindex="-1"])'
      );
      return Array.from(nodes).filter((el) => {
        if (el.hidden) return false;
        if (el.disabled) return false;
        if (el.closest("[hidden]")) return false;
        if (el.type === "hidden") return false;
        return el.getClientRects().length > 0;
      });
    }

    function onViewKeyDown(ev) {
      const target = ev.target;
      const tag = (target && target.tagName ? target.tagName : "").toLowerCase();
      if (
        ev.repeat &&
        (ev.key === "Enter" || ev.key === " ") &&
        tag === "button"
      ) {
        ev.preventDefault();
        return;
      }
      if (ev.key === "Escape") {
        ev.preventDefault();
        if (photos.armed) {
          clearArmed();
          renderControls();
        } else {
          close();
        }
        return;
      }
      if (ev.key === "Tab") {
        const items = focusableInView();
        if (!items.length) return;
        const first = items[0];
        const last = items[items.length - 1];
        const active = document.activeElement;
        if (ev.shiftKey) {
          if (active === first || !items.includes(active)) {
            ev.preventDefault();
            last.focus();
          }
        } else if (active === last || !items.includes(active)) {
          ev.preventDefault();
          first.focus();
        }
        return;
      }
      if (
        target &&
        target.id === "photoList" &&
        ["ArrowDown", "ArrowUp", "Home", "End"].includes(ev.key)
      ) {
        ev.preventDefault();
        moveSelection(ev.key);
      }
    }

    function moveSelection(key) {
      const list = overviewPhotos();
      if (!list.length) return;
      let index = list.findIndex((p) => p.title === photos.selected);
      if (index < 0) index = 0;
      if (key === "ArrowDown") index = Math.min(list.length - 1, index + 1);
      else if (key === "ArrowUp") index = Math.max(0, index - 1);
      else if (key === "Home") index = 0;
      else if (key === "End") index = list.length - 1;
      const title = list[index].title;
      if (title !== photos.selected) selectPhoto(title);
      const listEl = $("photoList");
      if (listEl) {
        listEl.setAttribute("aria-activedescendant", `photo-${index}`);
        listEl.focus();
      }
      const row = $(`photo-${index}`);
      if (row && row.scrollIntoView) row.scrollIntoView({ block: "nearest" });
    }

    /* ───────────── carga de datos ───────────── */

    function applyOverview(ov) {
      if (!ov || typeof ov !== "object") return;
      photos.overview = ov;
      const list = overviewPhotos();
      const hadSelection = photos.selected;
      if (
        photos.selected &&
        !list.some((photo) => photo.title === photos.selected)
      ) {
        photos.selected = null;
      }
      if (!photos.selected && list.length) {
        photos.selected = list[0].title;
      }
      const changed = photos.selected !== hadSelection;
      if (changed) {
        clearArmed();
        invalidateDiff();
        photos.panel = "detail";
        photos.detail = null;
        photos.requestToken += 1;
        photos.selectedGroups = new Set();
        photos.media = null;
        photos.mediaTitle = "";
        photos.pendingDetail = null;
      }
      if (photos.open) {
        if (changed && photos.selected) requestDetail(photos.selected);
        render();
      } else {
        renderControls();
      }
    }

    async function loadOverview() {
      if (!window.pywebview || !window.pywebview.api) return;
      if (state.busy || photos.task) {
        photos.pendingOverview = true;
        return;
      }
      photos.pendingOverview = false;
      const res = await call(
        () => apiCall("photo_overview"),
        "Photos",
        "photos"
      );
      if (!res) return;
      applyOverview(res);
      if (photos.open) render();
    }

    function requestDetail(title) {
      clearTimeout(photos.detailTimer);
      photos.detailLoading = true;
      if (!title) return;
      const token = photos.requestToken;
      if (state.busy || photos.task) {
        photos.pendingDetail = title;
        return;
      }
      photos.pendingDetail = null;
      photos.detailTimer = setTimeout(() => {
        fetchDetail(title, token);
      }, DETAIL_DELAY_MS);
    }

    async function fetchDetail(title, token) {
      if (token !== photos.requestToken || photos.selected !== title) return;
      if (state.busy || photos.task) {
        photos.pendingDetail = title;
        return;
      }
      const res = await call(
        () => apiCall("photo_detail", title),
        "Photos",
        "photos"
      );
      if (token !== photos.requestToken || photos.selected !== title) return;
      photos.detailLoading = false;
      if (!res) {
        render();
        return;
      }
      photos.detail = res;
      render();
    }

    function invalidateDiff() {
      photos.diff = null;
      photos.diffToken += 1;
      if (photos.panel === "diff") photos.panel = "mode";
    }

    function selectPhoto(title) {
      if (!title) return;
      const changed = photos.selected !== title;
      photos.selected = title;
      clearArmed();
      if (changed) invalidateDiff();
      photos.panel = "detail";
      if (changed) {
        photos.detail = null;
        photos.requestToken += 1;
        photos.selectedGroups = new Set();
        photos.media = null;
        photos.mediaTitle = "";
      }
      const summary = selectedSummary();
      if (!summary || !summary.error) requestDetail(title);
      render();
    }

    /* ───────────── acciones de tareas ───────────── */

    function releaseBusy() {
      photos.task = null;
      state.busy = false;
      state.progress = null;
      renderTask();
      renderControls();
      if (photos.open) render();
      focusTaskEnd();
    }

    async function runPhotoTask(action, invoke) {
      if (state.busy) return false;
      clearArmed();
      clearPhotosError();
      photos.msg = "";
      state.busy = true;
      state.progress = null;
      photos.task = action;
      setLive("Tarea iniciada.");
      render();
      focusTaskStart();
      const res = await invoke();
      if (!res || !res.started) {
        releaseBusy();
        return false;
      }
      return true;
    }

    function setMessage(message) {
      photos.msg = message;
      photos.msgOk = true;
      addLog("ok", message);
      setLive(message);
      renderTask();
    }

    function startCompare() {
      if (blocker("compare")) return false;
      const title = photos.selected;
      if (!title) return false;
      const mode = photos.mode;
      let groups = null;
      if (mode === "parcial") {
        groups = detailGroups()
          .filter((group) => photos.selectedGroups.has(groupId(group)))
          .map((group) => ({ kind: group.kind, key: group.key }));
      }
      photos.compareToken = photos.diffToken;
      return runPhotoTask("compare", () =>
        call(
          () => apiCall("photo_compare", title, mode, groups),
          "Photos",
          "photos"
        )
      );
    }

    function handlePhotosEvent(event) {
      const action = event.action;
      const result = event.result || {};
      if (result.warning) addLog("warn", String(result.warning));
      photos.task = null;
      let fullRender = false;
      if (action === "create") {
        const photo = result.photo || {};
        invalidateDiff();
        if (result.overview) {
          photos.selected = photo.title || photos.selected;
          applyOverview(result.overview);
        }
        photos.panel = "detail";
        photos.newDraft = { name: "", note: "", touched: false };
        photos.detail = null;
        photos.requestToken += 1;
        requestDetail(photos.selected);
        setMessage(`Foto creada: ${photo.title} · ${fmtBytes(photo.bytes)}`);
      } else if (action === "update") {
        const photo = result.photo || {};
        invalidateDiff();
        if (result.overview) applyOverview(result.overview);
        if (
          state.view &&
          photos.overview &&
          photos.overview.reference === photo.title
        ) {
          state.view.dirt = null;
        }
        photos.panel = "detail";
        photos.detail = null;
        photos.requestToken += 1;
        requestDetail(photos.selected);
        setMessage(
          `Foto actualizada: ${photo.title} · ${fmtBytes(photo.bytes)}`
        );
      } else if (action === "delete") {
        const ctx = photos.deleteContext || {};
        invalidateDiff();
        photos.selected = ctx.nextTitle || null;
        applyOverview(result);
        photos.panel = "detail";
        photos.detail = null;
        photos.requestToken += 1;
        if (photos.selected) requestDetail(photos.selected);
        photos.deleteContext = null;
        setMessage(`Foto borrada: ${ctx.title || ""}`);
      } else if (action === "compare") {
        // Si durante la tarea cambió la foto, el modo o las casillas, no vale.
        if (photos.compareToken === photos.diffToken) {
          photos.diff = result;
          photos.panel = "diff";
          setMessage("Comparación terminada. Todavía no se ha cambiado nada.");
        } else {
          setMessage(
            "Comparación descartada: ha cambiado lo elegido. Vuelve a comparar."
          );
        }
      } else if (action === "restore") {
        invalidateDiff();
        if (result.overview) applyOverview(result.overview);
        const rr = result.result || {};
        photos.panel = "detail";
        photos.detail = null;
        photos.requestToken += 1;
        if (photos.selected) requestDetail(photos.selected);
        state.view = null;
        if (state.service) state.service.analyzed = false;
        state.simulated = false;
        state.fingerprint = null;
        fullRender = true;
        setMessage(
          `Recuperada: ${fmtInt(rr.removed)} ficheros quitados, ${fmtInt((Number(rr.added) || 0) + (Number(rr.replaced) || 0))} traídos · ${fmtBytes(rr.copied_bytes)}`
        );
      } else if (action === "undo") {
        invalidateDiff();
        applyOverview(result);
        photos.panel = "detail";
        photos.detail = null;
        photos.requestToken += 1;
        if (photos.selected) requestDetail(photos.selected);
        state.view = null;
        if (state.service) state.service.analyzed = false;
        state.simulated = false;
        state.fingerprint = null;
        fullRender = true;
        setMessage(
          "Recuperación deshecha: vuelve la caché que había antes."
        );
      } else if (action === "discard_undo") {
        applyOverview(result);
        setMessage(
          `Espacio liberado: ${fmtBytes(photos.undoBytesBefore)}`
        );
      } else if (action === "missing_media") {
        photos.media = result;
        photos.mediaTitle =
          (photos.mediaContext && photos.mediaContext.title) ||
          photos.selected ||
          "";
        photos.mediaContext = null;
        photos.panel = "media";
        setMessage("Búsqueda terminada.");
      }
      if (fullRender) renderAll();
      render();
    }

    /* ───────────── manejadores ───────────── */

    function armButton(ev, id, label, run) {
      if (!allowTwoStepPress(ev, photos.armed ? photos.armed.at : 0)) return;
      if (photos.armed && photos.armed.id === id) {
        clearArmed();
        renderControls();
        run();
        return;
      }
      clearArmed();
      photos.armed = {
        id,
        label,
        at: Date.now(),
        timer: setTimeout(() => {
          if (photos.armed && photos.armed.id === id) {
            photos.armed = null;
            renderControls();
          }
        }, ARMED_MS),
      };
      setLive(label);
      renderControls();
    }

    async function chooseArchive() {
      if (state.busy || photos.task) return;
      clearPhotosError();
      const res = await call(
        () => apiCall("photo_choose_archive_dir"),
        "Photos",
        "photos"
      );
      if (!res || res.cancelled) return;
      applyArchiveChanged(res);
    }

    async function useDefaultArchive() {
      if (state.busy || photos.task) return;
      clearPhotosError();
      const res = await call(
        () => apiCall("photo_set_archive_dir", ""),
        "Photos",
        "photos"
      );
      if (!res) return;
      applyArchiveChanged(res);
    }

    function applyArchiveChanged(ov) {
      invalidateDiff();
      applyOverview(ov);
      setMessage(
        "Carpeta de archivo cambiada. Las fotos que ya había siguen en la anterior."
      );
      render();
    }

    async function applyDirtLimit() {
      const input = $("dirtLimit");
      if (!input) return;
      const prev = photos.overview ? photos.overview.dirt_limit_gb : 0;
      if (state.busy || photos.task) {
        input.value = String(prev);
        return;
      }
      const raw = String(input.value).trim();
      const message = "El límite debe ser un número entero de GB, 0 o más.";
      let value = null;
      if (/^\d+$/.test(raw)) {
        const parsed = Number(raw);
        if (Number.isSafeInteger(parsed)) value = parsed;
      }
      if (value === null) {
        addLog("error", message);
        showPanelError("Photos", message);
        input.value = String(prev);
        return;
      }
      clearPhotosError();
      const res = await call(
        () => apiCall("photo_set_dirt_limit", value),
        "Photos",
        "photos"
      );
      if (!res) {
        input.value = String(prev);
        return;
      }
      input.value = String(res.dirt_limit_gb);
      applyOverview(res);
      renderAll();
    }

    async function applyReference() {
      if (state.busy || photos.task) return;
      const photo = selectedPhoto();
      if (!photo) return;
      const title = photo.is_reference ? "" : photo.title;
      clearPhotosError();
      const res = await call(
        () => apiCall("photo_set_reference", title),
        "Photos",
        "photos"
      );
      if (!res) return;
      if (state.view) state.view.dirt = null;
      applyOverview(res);
      photos.detail = null;
      photos.requestToken += 1;
      if (photos.selected) requestDetail(photos.selected);
      renderAll();
    }

    async function performUpdate() {
      if (blocker("update")) return;
      const title = photos.selected;
      if (!title) return;
      invalidateDiff();
      await runPhotoTask("update", () =>
        call(() => apiCall("photo_update", title), "Photos", "photos")
      );
    }

    function onDelete(ev) {
      const photo = selectedPhoto();
      if (!photo || simpleBlocker()) return;
      const label = photo.error
        ? "Confirmar borrado"
        : `Confirmar borrado de ${fmtBytes(photo.bytes)}`;
      armButton(ev, "delete", label, async () => {
        const list = overviewPhotos();
        const index = list.findIndex((p) => p.title === photos.selected);
        let next = null;
        if (index >= 0) {
          if (index + 1 < list.length) next = list[index + 1].title;
          else if (index - 1 >= 0) next = list[index - 1].title;
        }
        photos.deleteContext = { title: photos.selected, nextTitle: next };
        invalidateDiff();
        await runPhotoTask("delete", () =>
          call(
            () => apiCall("photo_delete", photos.deleteContext.title),
            "Photos",
            "photos"
          )
        );
      });
    }

    function onUndo() {
      if ($("undoBtn").disabled) return;
      const { title, created } = photos.overview.undo;
      invalidateDiff();
      runPhotoTask("undo", () =>
        call(() => apiCall("photo_undo", title, created), "Photos", "photos")
      );
    }

    function onDiscard(ev) {
      if ($("discardBtn").disabled) return;
      const undo = photos.overview && photos.overview.undo;
      // Un deshacer ilegible no tiene título ni fecha.
      const { title, created } = undo || { title: "", created: "" };
      photos.undoBytesBefore = undo ? Number(undo.bytes) || 0 : 0;
      armButton(ev, "discard", "Confirmar: ya no se podrá deshacer", () => {
        runPhotoTask("discard_undo", () =>
          call(() => apiCall("photo_discard_undo", title, created), "Photos", "photos")
        );
      });
    }

    function onMedia() {
      if (simpleBlocker()) return;
      const title = photos.selected;
      if (!title) return;
      photos.mediaContext = { title };
      photos.mediaTitle = title;
      runPhotoTask("missing_media", () =>
        call(
          () => apiCall("photo_missing_media", title),
          "Photos",
          "photos"
        )
      );
    }

    function onRestore(ev) {
      const diff = photos.diff;
      if (!diff || diff.same || blocker("restore")) return;
      const label =
        diff.mode === "parcial"
          ? `Confirmar: traer ${fmtBytes(diff.copy_bytes)}`
          : `Confirmar: quitar ${fmtBytes(diff.remove_bytes)} y traer ${fmtBytes(diff.copy_bytes)}`;
      armButton(ev, "restore", label, () => {
        const fingerprint = diff.fingerprint;
        runPhotoTask("restore", () =>
          call(
            () => apiCall("photo_restore", fingerprint),
            "Photos",
            "photos"
          )
        );
      });
    }

    function onCreate() {
      const check = nameCheck(photos.newDraft.name);
      const clean = photos.newKind === "limpia";
      if (!check.ok || blocker("create", clean)) return false;
      const name = photos.newDraft.name.trim();
      const note = photos.newDraft.note;
      runPhotoTask("create", () =>
        call(
          () => apiCall("photo_create", name, clean, note),
          "Photos",
          "photos"
        )
      );
      return true;
    }

    function openNew() {
      clearArmed();
      photos.panel = "new";
      photos.newKind = keptRows().length ? "limpia" : "completa";
      render();
      const input = $("newName");
      if (input) input.focus();
    }

    function backToDetail() {
      clearArmed();
      photos.panel = "detail";
      render();
      const heading = $("detailTitle");
      if (heading) heading.focus();
    }

    function onRecover() {
      if ($("recoverBtn").disabled) return;
      clearArmed();
      photos.mode = "exacta";
      photos.selectedGroups = new Set();
      invalidateDiff();
      photos.panel = "mode";
      render();
      const heading = $("modeTitle");
      if (heading) heading.focus();
    }

    /* ───────────── apertura y cierre ───────────── */

    function setInert(value) {
      document.querySelectorAll(".top, .source, .balance, .main").forEach((el) => {
        el.inert = value;
      });
    }

    function setKeyGroups(open) {
      const mainKeys = $("mainKeys");
      const photoKeys = $("photoKeys");
      if (mainKeys) mainKeys.hidden = open;
      if (photoKeys) photoKeys.hidden = !open;
    }

    function open() {
      if (photos.open) return;
      clearArmed();
      photos.lastFocus = document.activeElement;
      photos.open = true;
      const view = $("photosView");
      if (view) view.hidden = false;
      setInert(true);
      setKeyGroups(true);
      render();
      loadOverview();
      const list = overviewPhotos();
      const selected = selectedSummary();
      if (photos.selected && (!selected || !selected.error)) {
        requestDetail(photos.selected);
      }
      const focusTarget = list.length ? $("photoList") : $("newPhotoBtn");
      if (focusTarget) focusTarget.focus();
    }

    function openClean() {
      if ($("cleanBtn").disabled || cleanReason()) return;
      open();
      const ov = photos.overview;
      const reference = ov && ov.reference;
      if (!reference) return;
      const list = overviewPhotos();
      const match =
        list.find((photo) => photo.title === reference) ||
        list.find(
          (photo) =>
            photo.title.toLowerCase() === String(reference).toLowerCase()
        );
      const title = match ? match.title : reference;
      clearArmed();
      photos.selected = title;
      photos.detail = null;
      photos.requestToken += 1;
      photos.selectedGroups = new Set();
      photos.media = null;
      photos.mediaTitle = "";
      photos.mode = "exacta";
      photos.panel = "mode";
      invalidateDiff();
      requestDetail(title);
      render();
      const heading = $("modeTitle");
      if (heading) heading.focus();
      startCompare();
    }

    function close() {
      if (!photos.open) return;
      clearArmed();
      clearTimeout(photos.detailTimer);
      photos.open = false;
      const view = $("photosView");
      if (view) view.hidden = true;
      setInert(false);
      setKeyGroups(false);
      const saved = photos.lastFocus;
      photos.lastFocus = null;
      setLive("");
      renderControls();
      let target = null;
      if (
        saved &&
        saved !== document.body &&
        document.contains(saved) &&
        !saved.disabled &&
        saved.offsetParent !== null
      ) {
        target = saved;
      }
      if (!target) target = $("photosBtn");
      if (target) {
        target.focus();
        if (document.activeElement !== target) {
          const fallback = $("photosBtn");
          if (fallback && fallback !== target) fallback.focus();
        }
      }
    }

    /* ───────────── eventos de la vista ───────────── */

    function bindEvents() {
      const view = $("photosView");
      if (!view) return;
      $("photosCloseBtn").addEventListener("click", close);
      $("archiveChangeBtn").addEventListener("click", chooseArchive);
      $("archiveDefaultBtn").addEventListener("click", useDefaultArchive);
      $("dirtLimit").addEventListener("change", applyDirtLimit);
      $("undoBtn").addEventListener("click", onUndo);
      $("discardBtn").addEventListener("click", onDiscard);
      $("newPhotoBtn").addEventListener("click", openNew);
      $("newName").addEventListener("input", (ev) => {
        photos.newDraft.name = ev.target.value;
        photos.newDraft.touched = true;
        updateNewNameHelp(ev.target);
        renderControls();
      });
      $("newNote").addEventListener("input", (ev) => {
        photos.newDraft.note = ev.target.value;
      });
      $("newClean").addEventListener("change", () => {
        if (!$("newClean").disabled) {
          photos.newKind = "limpia";
          render();
        }
      });
      $("newFull").addEventListener("change", () => {
        photos.newKind = "completa";
        render();
      });
      $("paneNew").addEventListener("submit", (ev) => {
        ev.preventDefault();
        onCreate();
      });
      document.querySelectorAll("[data-back]").forEach((btn) => {
        btn.addEventListener("click", backToDetail);
      });
      document.querySelectorAll('input[name="mode"]').forEach((radio) => {
        radio.addEventListener("change", () => {
          if (!radio.checked) return;
          photos.mode = radio.value;
          clearArmed();
          invalidateDiff();
          render();
        });
      });
      $("modeGroups").addEventListener("change", (ev) => {
        const input = ev.target.closest('input[type="checkbox"][data-i]');
        if (!input) return;
        const groups = detailGroups();
        const group = groups[Number(input.dataset.i)];
        if (!group) return;
        const id = groupId(group);
        if (input.checked) photos.selectedGroups.add(id);
        else photos.selectedGroups.delete(id);
        invalidateDiff();
        renderControls();
      });
      $("compareBtn").addEventListener("click", (ev) => {
        if (ev.currentTarget.disabled) return;
        startCompare();
      });
      $("recoverBtn").addEventListener("click", onRecover);
      $("updateBtn").addEventListener("click", performUpdate);
      $("referenceBtn").addEventListener("click", applyReference);
      $("mediaBtn").addEventListener("click", onMedia);
      $("deleteBtn").addEventListener("click", onDelete);
      $("restoreBtn").addEventListener("click", onRestore);
      $("diffBackBtn").addEventListener("click", () => {
        clearArmed();
        invalidateDiff();
        photos.panel = "mode";
        render();
        const heading = $("modeTitle");
        if (heading) heading.focus();
      });
      $("photoList").addEventListener("click", (ev) => {
        const row = ev.target.closest(".ph-photo[data-i]");
        if (!row) return;
        const photo = overviewPhotos()[Number(row.dataset.i)];
        if (photo) selectPhoto(photo.title);
      });
      $("photosCancelBtn").addEventListener("click", () => {
        const btn = $("photosCancelBtn");
        if (btn.getAttribute("aria-disabled") === "true") return;
        requestCancel();
      });
    }

    /* ───────────── eventos del servicio ───────────── */

    function onEvent(event) {
      if (!event || typeof event !== "object") return;
      const type = event.type;
      if (type === "busy") {
        if (event.value) {
          clearArmed();
          renderTask();
          renderControls();
          if (photos.open) {
            render();
            focusTaskStart();
          }
        } else {
          photos.task = null;
          state.progress = null;
          renderTask();
          renderControls();
          if (photos.open) render();
          focusTaskEnd();
          if (photos.pendingOverview) loadOverview();
          if (photos.pendingDetail && photos.selected) {
            const title = photos.pendingDetail;
            photos.pendingDetail = null;
            requestDetail(title);
          }
          if (photos.open) render();
        }
        return;
      }
      if (type === "progress") {
        renderTask();
        return;
      }
      if (type === "analysis") {
        invalidateDiff();
        if (photos.open) render();
        renderControls();
        return;
      }
      if (type === "photos") {
        handlePhotosEvent(event);
        return;
      }
      if (type === "error") {
        const task = photos.task;
        if (task === "restore") invalidateDiff();
        photos.task = null;
        photos.deleteContext = null;
        const discard = task === "restore" || task === "undo";
        if (discard) {
          state.view = null;
          if (state.service) state.service.analyzed = false;
          state.simulated = false;
          state.fingerprint = null;
        }
        if (task) loadOverview();
        if (discard) {
          renderAll();
        } else {
          renderTask();
          renderControls();
          if (photos.open) render();
        }
        return;
      }
      if (type === "cancelled") {
        const task = photos.task;
        photos.task = null;
        const discard = task === "restore" || task === "undo";
        if (discard) {
          state.view = null;
          if (state.service) state.service.analyzed = false;
          state.simulated = false;
          state.fingerprint = null;
        }
        if (task) loadOverview();
        if (discard) {
          renderAll();
        } else {
          renderTask();
          renderControls();
          if (photos.open) render();
        }
      }
    }

    bindEvents();

    return {
      open,
      openClean,
      loadOverview,
      render,
      renderControls,
      renderTask,
      onEvent,
      onKeyDown: onViewKeyDown,
      invalidateDiff,
      isOpen: () => photos.open,
    };

  };
})();
