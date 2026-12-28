/* Interfaz de Expurgo: puente con pywebview, pintado de paneles y eventos. */
(() => {
  "use strict";

  const BAR_CHARS = 7;
  const LOG_LIMIT = 500;
  const PARTIAL = ["", "▏", "▎", "▍", "▌", "▋", "▊", "▉"];
  const ROWS = 6;
  const LEVELS = ROWS * 8;
  const VERT = ["", "▁", "▂", "▃", "▄", "▅", "▆", "▇"];
  const TWO_STEP_MIN_MS = 600;
  const STATUS_TEXT = {
    keep: "conserva",
    purge: "purga",
    shared: "compartida",
    missing: "falta",
    error: "error",
    always: "siempre",
  };

  const state = {
    popRows: [],
    service: null,
    locations: [],
    history: [],
    apps: [],
    view: null,
    busy: false,
    progress: null,
    logs: [],
    cursorKey: null,
    collapsed: new Set(),
    simulated: false,
    fingerprint: null,
    confirmArmed: false,
    confirmArmedAt: 0,
    confirmTimer: null,
    pendingStart: false,
    lastAction: "analyze",
    lastAppsError: "",
    writing: false,
    pollingApps: false,
    started: false,
    checkableRows: [],
    groupsData: [],
    sort: { column: null, dir: 1 },
  };

  const $ = (id) => document.getElementById(id);
  let photos = null;

  /** Ignora autorrepetición de tecla, doble clic y confirmaciones antes del mínimo. */
  function allowTwoStepPress(ev, armedAt) {
    if (ev && (ev.repeat || Number(ev.detail) > 1)) return false;
    if (armedAt && Date.now() - armedAt < TWO_STEP_MIN_MS) return false;
    return true;
  }

  function esc(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  const fmt = (n, d = 2) =>
    Number(n || 0).toLocaleString("es-ES", {
      minimumFractionDigits: d,
      maximumFractionDigits: d,
    });

  const fmtInt = (n) => {
    const value = Math.round(Number(n) || 0);
    const sign = value < 0 ? "-" : "";
    return sign + String(Math.abs(value)).replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  };

  function unitScale(bytes) {
    const value = Number(bytes) || 0;
    const sign = value < 0 ? "-" : "";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let n = Math.abs(value);
    let i = 0;
    while (n >= 1024 && i < units.length - 1) {
      n /= 1024;
      i += 1;
    }
    return { n, i, sign, units };
  }

  function fmtBytes(bytes) {
    const { n, i, sign, units } = unitScale(bytes);
    if (i === 0) return `${sign}${Math.round(n)} B`;
    return `${sign}${fmt(n, 2)} ${units[i]}`;
  }

  function splitBytes(bytes) {
    const { n, i, sign, units } = unitScale(bytes);
    const num = i === 0 ? `${sign}${Math.round(n)}` : `${sign}${fmt(n, 2)}`;
    return [num, units[i]];
  }

  function fmtBytesShort(bytes) {
    const value = Number(bytes) || 0;
    if (value === 0) return "0";
    const { n, i, sign, units } = unitScale(value);
    if (i === 0) return `${sign}${Math.round(n)} B`;
    const digits = n >= 100 ? 0 : n >= 10 ? 1 : 2;
    return `${sign}${fmt(n, digits)} ${units[i]}`;
  }

  function nowStamp() {
    const d = new Date();
    const pad = (n, len = 2) => String(n).padStart(len, "0");
    return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}.${pad(d.getMilliseconds(), 3)}`;
  }

  /** Segundos Unix → «yy.mm.dd hh:mm:ss» en hora local; «—» si no hay fecha. */
  function fmtStamp(seconds) {
    const value = Number(seconds);
    if (!value || !Number.isFinite(value)) return "—";
    const d = new Date(value * 1000);
    const pad = (n) => String(n).padStart(2, "0");
    return `${pad(d.getFullYear() % 100)}.${pad(d.getMonth() + 1)}.${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  }

  // En la lista, solo el día; la hora, al pasar el puntero.
  function whenCell(seconds) {
    const stamp = fmtStamp(seconds);
    return `<span class="when" title="${esc(stamp)}">${esc(stamp.split(" ")[0])}</span>`;
  }

  const LEVEL_TEXT = { info: "INFO", ok: "OK", warn: "WARN", error: "ERROR" };

  function addLog(level, text) {
    const lv = LEVEL_TEXT[level] ? level : "info";
    state.logs.push({ time: nowStamp(), level: lv, text: String(text ?? "") });
    if (state.logs.length > LOG_LIMIT) {
      state.logs.splice(0, state.logs.length - LOG_LIMIT);
    }
    renderLog();
  }

  function renderLog() {
    const el = $("log");
    if (!el) return;
    const html = state.logs
      .map(
        (entry) =>
          `<div><span class="ts">${esc(entry.time)}</span> <span class="lv ${entry.level}">${LEVEL_TEXT[entry.level]}</span> ${esc(entry.text)}</div>`
      )
      .join("");
    el.innerHTML =
      html +
      `<div><span class="prompt">❯</span> <span class="cursor-blink" aria-hidden="true"></span></div>`;
    el.scrollTop = el.scrollHeight;
  }

  function showPanelError(panel, message) {
    const el = $(`error${panel}`);
    if (!el) return;
    if (message) {
      el.textContent = message;
      el.hidden = false;
    } else {
      el.textContent = "";
      el.hidden = true;
    }
  }

  function errorPanelForAction() {
    if (state.lastAction === "photos") return "Photos";
    if (["purge", "simulate", "options"].includes(state.lastAction)) return 5;
    if (state.lastAction === "keep" || state.lastAction === "projects") return 2;
    return 1;
  }

  function reportError(message, panel) {
    const text = String(message || "Error desconocido");
    addLog("error", text);
    if (panel) showPanelError(panel, text);
  }

  async function call(fn, panel, action) {
    if (panel !== "Photos") showPanelError("Photos", "");
    if (action) state.lastAction = action;
    try {
      const result = await fn();
      if (
        result &&
        typeof result === "object" &&
        !Array.isArray(result) &&
        Object.prototype.hasOwnProperty.call(result, "error")
      ) {
        reportError(result.error, panel);
        return null;
      }
      return result;
    } catch (err) {
      reportError(err && err.message ? err.message : String(err), panel);
      return null;
    }
  }

  if (window.createPhotosView) {
    photos = window.createPhotosView({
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
    });
  }

  /* ───────────── Paneles ───────────── */

  /* ───────────── Ventanita con la ruta completa ───────────── */

  const POP_KIND = {
    project: "proyecto",
    media_folder: "carpeta de medios",
    orphans: "especial",
    unreferenced: "especial",
    project_dbs: "especial",
  };
  const POP_MARGIN = 8;

  function togglePathPopover(labelEl) {
    if (state.popAnchor === labelEl) {
      closePathPopover();
      return;
    }
    openPathPopover(labelEl);
  }

  function openPathPopover(labelEl) {
    closePathPopover();
    const row = state.popRows[Number(labelEl.dataset.pop)];
    if (!row) return;
    const path = row.kind === "project" || row.kind === "media_folder" ? row.key : row.label;
    const status = rowStatus(row);
    const used = Number(row.bytes) || 0;
    const freed = freedBytesOf(row);
    const sizeText =
      !isConservedRow(row) && freed < used
        ? `libera ${fmtBytes(freed)} de ${fmtBytes(used)}`
        : fmtBytes(shownBytes(row));
    const pop = document.createElement("div");
    pop.className = "pathpop";
    pop.setAttribute("role", "dialog");
    pop.setAttribute("aria-label", "Ruta completa");
    pop.innerHTML = `
      <div class="pp-head"><span class="pp-prompt" aria-hidden="true">❯</span>${esc(POP_KIND[row.kind] || "elemento")}</div>
      <div class="pp-path">${esc(path)}</div>
      ${row.note ? `<div class="pp-note">${esc(row.note)}</div>` : ""}
      <div class="pp-foot">
        <span>${esc(sizeText)}</span><span class="pp-sep">·</span>
        <span>${fmtInt(row.media_count)} ${row.kind === "project" || row.kind === "media_folder" ? "medios" : "elementos"}</span><span class="pp-sep">·</span>
        <span class="state ${statusClass(status)}">${esc(rowStatusText(row))}</span>
      </div>`;
    document.body.appendChild(pop);
    placePopover(pop, labelEl);
    labelEl.classList.add("open");
    state.popAnchor = labelEl;
    state.popEl = pop;
    state.popKey = popKeyOf(row);
  }

  function popKeyOf(row) {
    return `${row.kind}|${row.key}`;
  }

  /** Tras repintar la lista, vuelve a abrir la ventanita sobre la misma fila si sigue visible. */
  function reopenPathPopover(rowsEl, key) {
    const index = state.popRows.findIndex((row) => popKeyOf(row) === key);
    const labelEl = index >= 0 ? rowsEl.querySelector(`.label[data-pop="${index}"]`) : null;
    if (labelEl) openPathPopover(labelEl);
  }

  /** Debajo de la etiqueta y alineada con ella; arriba si no cabe; nunca fuera de la ventana. */
  function placePopover(pop, labelEl) {
    const anchor = labelEl.getBoundingClientRect();
    const box = pop.getBoundingClientRect();
    const maxLeft = window.innerWidth - box.width - POP_MARGIN;
    const left = Math.max(POP_MARGIN, Math.min(anchor.left - 10, maxLeft));
    const below = anchor.bottom + 6;
    const fitsBelow = below + box.height <= window.innerHeight - POP_MARGIN;
    const top = fitsBelow ? below : Math.max(POP_MARGIN, anchor.top - box.height - 6);
    pop.style.left = `${left}px`;
    pop.style.top = `${top}px`;
    pop.classList.toggle("above", !fitsBelow);
    pop.style.setProperty("--caret-x", `${Math.max(12, anchor.left - left + 14)}px`);
  }

  function closePathPopover() {
    if (state.popEl) state.popEl.remove();
    if (state.popAnchor) state.popAnchor.classList.remove("open");
    state.popEl = null;
    state.popAnchor = null;
    state.popKey = null;
  }

  const MONTHS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];

  /** «2026-12-16» → «16 dic»; otros nombres de carpeta, sin cambios. */
  function shortDay(name) {
    const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(name);
    if (!match) return name;
    return `${Number(match[3])} ${MONTHS[Number(match[2]) - 1] || match[2]}`;
  }

  /** Solo los proyectos añadidos a mano se pueden quitar de la lista. */
  function isExtraProject(path) {
    const extras = (state.service && state.service.extra_projects) || [];
    const key = String(path).toLowerCase();
    return extras.some((item) => String(item).toLowerCase() === key);
  }

  function renderPanel1() {
    const service = state.service || {};
    const path = service.cache_dir || "Sin carpeta de caché";
    const pathEl = $("cachePath");
    pathEl.textContent = path;
    pathEl.title = path;

    const chip = $("cacheSource");
    if (service.cache_source) {
      chip.textContent = `✓ ${service.cache_source}`;
      chip.title = `origen: ${service.cache_source}`;
      chip.hidden = false;
    } else {
      chip.textContent = "sin elegir";
      chip.hidden = false;
    }

    const select = $("locSelect");
    const locations = Array.isArray(state.locations) ? state.locations : [];
    if (!locations.length) {
      select.innerHTML = `<option value="">Sin ubicaciones detectadas</option>`;
      select.disabled = true;
    } else {
      select.innerHTML = locations
        .map((loc) => {
          const selected = loc.path === service.cache_dir ? " selected" : "";
          return `<option value="${esc(loc.path)}"${selected}>${esc(loc.path)} — ${esc(loc.source)}</option>`;
        })
        .join("");
      select.disabled = state.busy;
    }
    // Con varias ubicaciones, el selector sustituye a la ruta; con una, sobra.
    const several = locations.length > 1;
    select.hidden = !several;
    pathEl.hidden = several;

    const analyzeBtn = $("analyzeBtn");
    analyzeBtn.innerHTML = state.busy
      ? "■ Cancelar <kbd>a</kbd>"
      : "▶ Analizar <kbd>a</kbd>";
    $("changeBtn").disabled = state.busy;

    const bar = $("progressBar");
    const fill = $("progressFill");
    const text = $("progressText");
    let pct = 0;
    if (state.busy && state.progress) {
      const { done, total, phase } = state.progress;
      pct = total > 0 ? Math.max(0, Math.min(100, Math.round((done / total) * 100))) : 0;
      const phaseNames = {
        ficheros: "ficheros",
        fichas: "fichas",
        proyectos: "proyectos",
        purga: "purga",
        foto: "guardando la foto",
        comparar: "comparando",
        recuperar: "copiando de la foto",
        medios: "buscando medios",
      };
      text.textContent = `${phaseNames[phase] || phase} ${pct} %`;
    } else if (state.busy) {
      text.textContent = "preparando…";
    } else if (state.view) {
      pct = 100;
      text.textContent = "100 %";
    } else {
      text.textContent = "—";
    }
    fill.style.width = `${pct}%`;
    bar.setAttribute("aria-valuenow", String(pct));

    const stat = $("analyzeStat");
    const inv = state.view && state.view.inventory;
    if (inv) {
      const totalBytes =
        (state.view.plan && state.view.plan.total_bytes) || 0;
      stat.innerHTML =
        `análisis: <b>${fmtInt(inv.mcdb)}</b> fichas <span class="sep">·</span> ` +
        `<b>${fmtInt(inv.files)}</b> ficheros <span class="sep">·</span> ` +
        `<b>${esc(fmtBytes(totalBytes))}</b> <span class="sep">·</span> ` +
        `<b>${fmt(Number(inv.elapsed_s) || 0, 1)} s</b>`;
    } else if (service.cache_dir) {
      stat.textContent = "sin analizar";
    } else {
      stat.textContent = "elige una carpeta de caché";
    }
  }

  function renderOptions() {
    const options = (state.service && state.service.options) || {};
    const container = $("options");
    container.setAttribute("aria-disabled", state.busy ? "true" : "false");

    const recycle = $("optRecycle");
    const age = $("optAge");
    recycle.disabled = state.busy;
    age.disabled = state.busy;
    if (document.activeElement !== recycle) {
      recycle.checked = Boolean(options.use_recycle_bin);
    }
    if (document.activeElement !== age) {
      const days = options.unreferenced_min_age_days;
      age.value = Number.isInteger(days) ? String(days) : "30";
    }
  }

  function keyOf(row) {
    return `${row.kind}\u0000${row.key}`;
  }

  function blockColorClass(keep, index) {
    if (keep) {
      return `s${index % 3}`;
    }
    return `s${3 + (index % 3)}`;
  }

  function isConservedRow(row) {
    return Boolean(row.keep) && row.status !== "missing" && row.status !== "error";
  }

  function freedBytesOf(row) {
    return Number(row.freed_bytes ?? row.bytes) || 0;
  }

  function shownBytes(row) {
    return isConservedRow(row) ? Number(row.bytes) || 0 : freedBytesOf(row);
  }

  function sizeTitleAttr(row) {
    const used = Number(row.bytes) || 0;
    if (isConservedRow(row) || shownBytes(row) === used) return "";
    return ` title="de ${esc(fmtBytes(used))} que usa; el resto se conserva"`;
  }

  function statusClass(status) {
    if (status === "keep") return "keep";
    if (status === "always") return "always";
    if (status === "missing" || status === "error") return status;
    if (status === "shared") return "shared";
    return "purge";
  }

  function rowBlocks(row) {
    const blocks = [];
    const keep = Number(row.map_keep_bytes ?? 0) || 0;
    const purge = Number(row.map_purge_bytes ?? 0) || 0;
    if (keep > 0) blocks.push({ bytes: keep, keep: true });
    if (purge > 0) blocks.push({ bytes: purge, keep: false });
    return blocks;
  }

  function barHtml(bytes, maxBytes, cls) {
    const units =
      maxBytes > 0 ? ((Number(bytes) || 0) / maxBytes) * BAR_CHARS * 8 : 0;
    let full = Math.floor(units / 8);
    let rem = Math.round(units % 8);
    if (rem === 8) {
      full += 1;
      rem = 0;
    }
    const used = full + (rem ? 1 : 0);
    let fill = "█".repeat(full) + PARTIAL[rem];
    if (units > 0 && used === 0) fill += "▏";
    if (!fill) fill = "";
    const track = "·".repeat(Math.max(0, BAR_CHARS - Math.max(used, 1)));
    return `<span class="fill ${cls}">${fill}</span><span class="trk">${track}</span>`;
  }

  const SORT_LABELS = {
    keep: "cons.",
    label: "proyecto",
    bar: "caché",
    bytes: "tamaño",
    media: "medios",
    updated: "actualizado",
    status: "estado",
  };

  function compareText(a, b) {
    return String(a ?? "").localeCompare(String(b ?? ""), "es", {
      numeric: true,
      sensitivity: "base",
    });
  }

  function rowStatus(row) {
    return row.status || (row.keep ? "keep" : "purge");
  }

  function rowStatusText(row) {
    const status = rowStatus(row);
    return STATUS_TEXT[status] || status;
  }

  function compareRows(a, b) {
    const { column, dir } = state.sort;
    if (!column) return 0;
    if (column === "updated") {
      const ua = Number(a.updated) > 0 ? Number(a.updated) : 0;
      const ub = Number(b.updated) > 0 ? Number(b.updated) : 0;
      if (!ua || !ub) {
        if (!ua && !ub) return 0;
        return ua ? -1 : 1;
      }
      return (ua - ub) * dir;
    }
    let cmp = 0;
    if (column === "keep") {
      cmp = Number(Boolean(a.keep)) - Number(Boolean(b.keep));
    } else if (column === "label") {
      cmp = compareText(a.label, b.label);
    } else if (column === "bar" || column === "bytes") {
      cmp = shownBytes(a) - shownBytes(b);
    } else if (column === "media") {
      cmp = (Number(a.media_count) || 0) - (Number(b.media_count) || 0);
    } else if (column === "status") {
      cmp = compareText(rowStatusText(a), rowStatusText(b));
    }
    return cmp * dir;
  }

  function compareGroups(a, b) {
    const specialA = a.name === "Especiales";
    const specialB = b.name === "Especiales";
    if (specialA !== specialB) return specialA ? 1 : -1;
    const { column, dir } = state.sort;
    if (!column) return 0;
    if (column === "label") return compareText(a.name, b.name) * dir;
    if (column === "updated") {
      if (a.hasDate !== b.hasDate) return a.hasDate ? -1 : 1;
      if (!a.hasDate && !b.hasDate) return 0;
    }
    const rowA = a.rows[0];
    const rowB = b.rows[0];
    if (!rowA || !rowB) return 0;
    return compareRows(rowA, rowB);
  }

  function buildSortedGroups(rows) {
    const byGroup = new Map();
    for (const row of rows) {
      const name = row.group || "";
      if (!byGroup.has(name)) byGroup.set(name, []);
      byGroup.get(name).push(row);
    }
    const groups = [...byGroup.entries()].map(([name, groupRows]) => {
      const sortedRows = state.sort.column
        ? [...groupRows].sort(compareRows)
        : groupRows.slice();
      return {
        name,
        rows: sortedRows,
        hasDate: sortedRows.some((row) => Number(row.updated) > 0),
      };
    });
    groups.sort(compareGroups);
    return groups;
  }

  function renderSortHeaders() {
    document.querySelectorAll(".colhead .sort").forEach((button) => {
      const column = button.dataset.sort;
      const label = SORT_LABELS[column] || column;
      const active = state.sort.column === column;
      const order = active
        ? state.sort.dir > 0
          ? "ascendente"
          : "descendente"
        : "orden original";
      button.setAttribute("aria-label", `Ordenar por ${label} · ${order}`);
      button.classList.toggle("active", active);
      const arrow = button.querySelector(".arrow");
      if (arrow) {
        arrow.textContent = active ? (state.sort.dir > 0 ? "▲" : "▼") : "";
      }
    });
  }

  function cycleSort(column) {
    if (!column) return;
    if (state.sort.column !== column) {
      state.sort = { column, dir: 1 };
    } else if (state.sort.dir > 0) {
      state.sort = { column, dir: -1 };
    } else {
      state.sort = { column: null, dir: 1 };
    }
    renderSortHeaders();
    renderRows();
  }

  function renderRows() {
    const rowsEl = $("rows");
    const metaEl = $("projectsMeta");
    const plan = state.view && state.view.plan;
    const rows = (plan && plan.rows) || [];
    if (!rows.length) {
      state.checkableRows = [];
      state.groupsData = [];
      rowsEl.innerHTML = "";
      metaEl.textContent = state.view ? "sin filas en el plan" : "sin análisis";
      return;
    }

    const sortedGroups = buildSortedGroups(rows);
    state.checkableRows = sortedGroups
      .flatMap((group) => group.rows)
      .filter((r) => r.kind === "project" || r.kind === "media_folder");
    const checkableIndexByRow = new Map(
      state.checkableRows.map((row, index) => [row, index])
    );
    if (
      !state.cursorKey ||
      !state.checkableRows.some((r) => keyOf(r) === state.cursorKey)
    ) {
      state.cursorKey = state.checkableRows.length
        ? keyOf(state.checkableRows[0])
        : null;
    }

    const maxBytes = Math.max(1, ...rows.map(shownBytes));
    state.groupsData = [];
    let html = "";
    const reopenKey = state.popKey;
    closePathPopover();
    state.popRows = [];
    sortedGroups.forEach((group) => {
      const groupName = group.name;
      const groupRows = group.rows;
      const checkable = groupRows.filter(
        (r) => r.kind === "project" || r.kind === "media_folder"
      );
      const groupIndex = state.groupsData.length;
      const rowIndices = checkable.map((r) => checkableIndexByRow.get(r));
      state.groupsData.push({ name: groupName, rowIndices });
      const groupUpdated = Math.max(
        0,
        ...groupRows.map((r) => Number(r.updated) || 0)
      );

      const keepCount = checkable.filter((r) => r.keep).length;
      const allKeep = checkable.length > 0 && keepCount === checkable.length;
      const someKeep = keepCount > 0 && keepCount < checkable.length;
      const collapsed = state.collapsed.has(groupName);
      // Los proyectos comparten medios: su suma contaría dos veces la misma caché.
      const overlapping = groupRows.some((r) => r.kind === "project");
      const groupBytes = groupRows.reduce((s, r) => s + shownBytes(r), 0);
      const groupMedia = groupRows.reduce(
        (s, r) => s + (Number(r.media_count) || 0),
        0
      );
      const groupSizeText = overlapping ? "" : fmtBytes(groupBytes);
      const groupMediaText = overlapping ? "" : fmtInt(groupMedia);
      const allShared =
        checkable.length > 0 &&
        checkable.every((r) => rowStatus(r) === "shared");
      const stateClass = allKeep
        ? "keep"
        : keepCount === 0
        ? allShared
          ? "shared"
          : "purge"
        : "mixed";
      const stateText = allKeep
        ? "conserva"
        : keepCount === 0
        ? allShared
          ? "compartida"
          : "purga"
        : `${keepCount}/${checkable.length}`;
      const isProjectGroup =
        checkable.length > 0 && checkable.every((r) => r.kind === "project");
      const checkableUnit = isProjectGroup
        ? `proyecto${checkable.length === 1 ? "" : "s"}`
        : `elemento${checkable.length === 1 ? "" : "s"}`;
      const allUnit = `elemento${groupRows.length === 1 ? "" : "s"}`;

      const expanded = collapsed ? "false" : "true";
      if (checkable.length > 0) {
        html += `<div class="row group" role="option" aria-selected="false" aria-expanded="${expanded}" data-group-index="${groupIndex}">
          <input type="checkbox" tabindex="-1" data-indeterminate="${someKeep ? "1" : "0"}" ${allKeep ? "checked" : ""} aria-label="Conservar todo el grupo ${esc(groupName)}">
          <span class="box" aria-hidden="true"></span>
          <span class="dot dim" aria-hidden="true">${collapsed ? "▸" : "▾"}</span>
          <span class="name">${esc(groupName)} <span class="meta">· ${fmtInt(checkable.length)} ${checkableUnit}</span></span>
          <span></span>
          <span class="size">${esc(groupSizeText)}</span>
          <span class="num">${esc(groupMediaText)}</span>
          ${whenCell(groupUpdated)}
          <span class="state ${stateClass}">${stateText}</span>
        </div>`;
      } else {
        html += `<div class="row group" role="option" aria-selected="false" aria-expanded="${expanded}" data-group-index="${groupIndex}">
          <span class="box" aria-hidden="true"></span>
          <span class="dot dim" aria-hidden="true">${collapsed ? "▸" : "▾"}</span>
          <span class="name">${esc(groupName)} <span class="meta">· ${fmtInt(groupRows.length)} ${allUnit}</span></span>
          <span></span>
          <span class="size">${esc(groupSizeText)}</span>
          <span class="num">${esc(groupMediaText)}</span>
          ${whenCell(groupUpdated)}
          <span class="state">—</span>
        </div>`;
      }

      if (collapsed) return;

      for (const row of groupRows) {
        const key = keyOf(row);
        const checkableIndex = checkableIndexByRow.has(row)
          ? checkableIndexByRow.get(row)
          : -1;
        const status = rowStatus(row);
        const stateTextRow = STATUS_TEXT[status] || status;
        const stateClassRow = statusClass(status);
        const dotClass =
          status === "keep"
            ? "keep"
            : status === "purge" || status === "always"
            ? "purge"
            : "dim";
        const popIndex = state.popRows.push(row) - 1;
        const label = `<span class="label" data-pop="${popIndex}">${esc(row.label)}</span>`;
        const isItem = row.kind === "project" || row.kind === "media_folder";
        const cursor = isItem && key === state.cursorKey ? " cursor" : "";
        const specialClass = isItem ? "item" : "special";
        const keepClass = row.keep ? "keep" : "purge";

        if (isItem) {
          const remove =
            row.kind === "project" && isExtraProject(row.key)
              ? `<button class="remove" type="button" data-remove="${esc(row.key)}" title="Quitar proyecto de la lista">quitar</button>`
              : "";
          html += `<div class="row ${specialClass}${cursor}" role="option" aria-selected="${cursor ? "true" : "false"}" data-row-index="${checkableIndex}">
            <input type="checkbox" tabindex="-1" ${row.keep ? "checked" : ""} aria-label="Conservar ${esc(row.label)}">
            <span class="box" aria-hidden="true"></span>
            <span class="dot ${dotClass}" aria-hidden="true">●</span>
            <span class="name">${label}${remove}</span>
            <span class="bar" aria-hidden="true">${barHtml(shownBytes(row), maxBytes, keepClass)}</span>
            <span class="size"${sizeTitleAttr(row)}>${esc(fmtBytes(shownBytes(row)))}</span>
            <span class="num">${fmtInt(row.media_count)}</span>
            ${whenCell(row.updated)}
            <span class="state ${stateClassRow}">${esc(stateTextRow)}</span>
          </div>`;
        } else if (row.kind === "orphans" || status === "always") {
          html += `<div class="row ${specialClass} locked" role="option" aria-selected="false" aria-disabled="true">
            <span class="box" aria-hidden="true"></span>
            <span class="dot ${dotClass}" aria-hidden="true">●</span>
            <span class="name">${label}</span>
            <span class="bar" aria-hidden="true">${barHtml(shownBytes(row), maxBytes, "purge")}</span>
            <span class="size"${sizeTitleAttr(row)}>${esc(fmtBytes(shownBytes(row)))}</span>
            <span class="num">${fmtInt(row.media_count)}</span>
            ${whenCell(row.updated)}
            <span class="state always">siempre</span>
          </div>`;
        } else {
          html += `<div class="row ${specialClass}" role="option" aria-selected="false">
            <span class="box" aria-hidden="true"></span>
            <span class="dot ${dotClass}" aria-hidden="true">●</span>
            <span class="name">${label}</span>
            <span class="bar" aria-hidden="true">${barHtml(shownBytes(row), maxBytes, "purge")}</span>
            <span class="size"${sizeTitleAttr(row)}>${esc(fmtBytes(shownBytes(row)))}</span>
            <span class="num">${fmtInt(row.media_count)}</span>
            ${whenCell(row.updated)}
            <span class="state ${stateClassRow}">${esc(stateTextRow)}</span>
          </div>`;
        }
      }
    });

    rowsEl.innerHTML = html;
    if (reopenKey) reopenPathPopover(rowsEl, reopenKey);
    rowsEl.querySelectorAll('input[data-indeterminate="1"]').forEach((input) => {
      input.indeterminate = true;
    });

    const projectCount = rows.filter((r) => r.kind === "project").length;
    const groupCount = sortedGroups.filter((g) => g.name !== "Especiales").length;
    const keepCount = state.checkableRows.filter((r) => r.keep).length;
    metaEl.textContent = `${fmtInt(projectCount)} proyectos · ${fmtInt(groupCount)} grupos · ${fmtInt(keepCount)} conservados`;
  }

  function renderStack() {
    const plan = state.view && state.view.plan;
    const rows = (plan && plan.rows) || [];
    const blocks = [];
    rows.forEach((row, index) => {
      for (const block of rowBlocks(row)) {
        blocks.push({ row, index, bytes: block.bytes, keep: block.keep });
      }
    });

    const stackEl = $("stack");
    const zoomEl = $("zoom");
    if (!blocks.length) {
      stackEl.innerHTML = "";
      zoomEl.innerHTML = "";
      stackEl.setAttribute("aria-label", "Barra proporcional de la caché: sin datos");
      return;
    }

    const ordered = [...blocks].sort((a, b) => {
      const ka = a.keep ? 0 : 1;
      const kb = b.keep ? 0 : 1;
      return ka - kb;
    });
    stackEl.innerHTML = ordered
      .map(({ row, index, bytes, keep }) => {
        const cls = blockColorClass(keep, index);
        return `<i class="seg ${cls}${keep ? "" : " purge"}" title="${esc(row.label)} · ${esc(fmtBytes(bytes))}" style="flex:${Number(bytes) || 1} 0 0"></i>`;
      })
      .join("");

    const purgeBlocks = blocks.filter((block) => !block.keep);
    zoomEl.innerHTML = purgeBlocks
      .map(({ row, index, bytes }) => {
        const cls = blockColorClass(false, index);
        return `<i class="seg ${cls}" title="${esc(row.label)} · ${esc(fmtBytes(bytes))}" style="flex:${Number(bytes) || 1} 0 0"></i>`;
      })
      .join("");
  }

  function planBlockers() {
    const plan = state.view && state.view.plan;
    const blockers = plan && plan.blockers;
    return Array.isArray(blockers)
      ? blockers.map((item) => String(item ?? "")).filter(Boolean)
      : [];
  }

  function updateControls() {
    const analyzed = Boolean(state.service && state.service.analyzed);
    const appsOpen = state.apps.length > 0;
    const blockers = planBlockers();
    const simBtn = $("simBtn");
    const purgeBtn = $("purgeBtn");
    const addProject = $("addProjectBtn");
    const addFolder = $("addFolderBtn");

    simBtn.disabled = state.busy || !analyzed;
    addProject.disabled = state.busy;
    addFolder.disabled = state.busy;

    const canPurge =
      state.simulated &&
      Boolean(state.fingerprint) &&
      !state.busy &&
      !appsOpen &&
      blockers.length === 0;
    purgeBtn.disabled = !canPurge;
    const plan = state.view && state.view.plan;
    const purgeBytes = plan ? plan.purge_bytes || 0 : 0;
    if (state.confirmArmed) {
      purgeBtn.innerHTML = `✖ Confirmar purga de ${esc(fmtBytes(purgeBytes))} <kbd>p</kbd>`;
      purgeBtn.title = "Pulsa otra vez para confirmar la purga";
    } else {
      purgeBtn.innerHTML = "✖ Purgar <kbd>p</kbd>";
      purgeBtn.title = blockers.length
        ? blockers.join(" ")
        : appsOpen
        ? `Cierra ${state.apps.join(", ")} antes de purgar`
        : state.simulated
        ? "Purga los ficheros simulados"
        : "Simula la purga antes de purgar";
    }

    const hint = $("sumHint");
    hint.title = "";
    hint.classList.toggle("alert", blockers.length > 0);
    if (blockers.length) {
      hint.innerHTML = blockers.map((item) => esc(item)).join(" · ");
      hint.title = blockers.join(" ");
    } else if (appsOpen) {
      hint.textContent = `Abierto: ${state.apps.join(", ")} — no se puede purgar`;
    } else if (state.confirmArmed) {
      hint.textContent = "Pulsa otra vez para confirmar la purga (5 s)";
    } else {
      hint.textContent = "Purgar pide confirmación · la simulación no borra nada";
    }

    const options = $("options");
    options.setAttribute("aria-disabled", state.busy ? "true" : "false");
  }

  function renderSummary() {
    const plan = state.view && state.view.plan;
    const keep = plan ? Number(plan.keep_bytes) || 0 : 0;
    const purge = plan ? Number(plan.purge_bytes) || 0 : 0;
    const total = plan
      ? Number.isFinite(Number(plan.total_bytes))
        ? Number(plan.total_bytes)
        : keep + purge
      : 0;
    const orphanCount = plan ? Number(plan.orphan_mcdb) || 0 : 0;
    const rows = (plan && plan.rows) || [];
    const orphanRow = rows.find((r) => r.kind === "orphans");
    const orphanBytes = orphanRow ? Number(orphanRow.bytes) || 0 : 0;

    const [keepNum, keepUnit] = splitBytes(keep);
    $("keepVal").innerHTML = `${esc(keepNum)}<small>${esc(keepUnit)}</small>`;
    $("keepPct").textContent = `${fmt(total > 0 ? (keep / total) * 100 : 0, 1)} % de la caché`;

    const [purgeNum, purgeUnit] = splitBytes(purge);
    $("purgeVal").innerHTML = `${esc(purgeNum)}<small>${esc(purgeUnit)}</small>`;
    $("purgeSub").innerHTML =
      `+ <b>${fmtInt(orphanCount)}</b> fichas huérfanas` +
      (orphanBytes > 0 ? ` · ${esc(fmtBytes(orphanBytes))}` : "");

    $("zoomTot").textContent = fmtBytes(purge);
    renderStack();

    const sumMeta = $("sumMeta");
    if (state.busy) {
      sumMeta.textContent = "modo: tarea en curso";
    } else if (state.simulated) {
      sumMeta.textContent = "modo: purga simulada";
    } else if (state.service && state.service.analyzed) {
      sumMeta.textContent = "modo: simulación disponible";
    } else if (state.view) {
      sumMeta.textContent = "modo: análisis listo";
    } else {
      sumMeta.textContent = "modo: sin analizar";
    }

    updateControls();
  }

  function shortAppName(app) {
    return app.replace(/^Adobe /, "").replace(/\.exe$/i, "").replace(/^Premiere Pro$/, "Premiere");
  }

  function setLamp(id, on, text, title) {
    const lamp = $(id);
    lamp.classList.toggle("on", on);
    lamp.title = title;
    // Sin cambios no se reescribe: el lector de pantalla lo volvería a anunciar.
    if (lamp.textContent !== text) lamp.textContent = text;
  }

  function renderLamps() {
    const open = state.apps.length > 0;
    const writing = open && state.writing;
    const names = state.apps.map(shortAppName).join(" + ");
    setLamp(
      "appsLamp",
      open,
      open ? `${names} abierto` : "Premiere cerrado",
      open ? `Cierra ${names} para purgar o usar las fotos` : "Se puede purgar y usar las fotos"
    );
    setLamp(
      "writingLamp",
      writing,
      writing ? "escribiendo caché" : "sin escribir caché",
      "Se enciende si cambia algún fichero de la caché con Premiere o Media Encoder abiertos"
    );
  }

  function renderStatus() {
    renderLamps();
    const lastEl = $("lastPurge");
    const last =
      (state.service && state.service.last_purge) ||
      (state.history && state.history.length ? state.history[0] : null);
    if (last && last.fecha) {
      const dateText = String(last.fecha).replace("T", " ").slice(0, 19);
      lastEl.textContent = `última purga: ${dateText} · ${fmtBytes(last.bytes || 0)}${last.cancelada ? " · parcial" : ""}`;
    } else {
      lastEl.textContent = "última purga: nunca";
    }
    lastEl.title = lastEl.textContent;
  }

  function trimZeros(text) {
    return text.replace(/,0+$/, "");
  }

  function fmtTickMb(mb) {
    if (mb >= 1000) return `${trimZeros(fmt(mb / 1000, mb >= 10000 ? 0 : 2))} GB`;
    if (mb >= 1) return `${trimZeros(fmt(mb, mb >= 10 ? 0 : 1))} MB`;
    if (mb >= 0.001) return `${trimZeros(fmt(mb * 1000, mb * 1000 >= 10 ? 0 : 1))} KB`;
    return `${trimZeros(fmt(mb * 1000000, 0))} B`;
  }

  function renderHist() {
    const colsEl = $("hist");
    const axisEl = $("yaxis");
    const metaEl = $("peakMeta");
    const plan = state.view && state.view.plan;
    const peak = (plan && plan.peak_days) || [];
    if (!peak.length) {
      colsEl.style.gridTemplateColumns = "1fr";
      colsEl.innerHTML = `<div class="empty">sin carpetas de Peak Files</div>`;
      axisEl.innerHTML = "";
      metaEl.textContent = "sin datos · escala log";
      return;
    }

    const entries = peak.map(([name, bytes]) => ({
      name: String(name ?? ""),
      bytes: Number(bytes) || 0,
      mb: (Number(bytes) || 0) / (1024 * 1024),
    }));
    const maxBytes = Math.max(...entries.map((e) => e.bytes));
    const maxMb = Math.max(...entries.map((e) => e.mb), 0);
    const ceiling =
      maxMb > 0 ? Math.pow(10, Math.ceil(Math.log10(maxMb))) : 1;
    const logTop = Math.log10(1 + ceiling * 100);
    const logPct = (mb) =>
      mb > 0 ? Math.log10(1 + mb * 100) / logTop : 0;

    colsEl.style.gridTemplateColumns = `repeat(${entries.length}, minmax(0, 1fr))`;
    colsEl.innerHTML = entries
      .map((entry, idx) => {
        const lv = Math.max(
          0,
          Math.min(LEVELS, Math.round(logPct(entry.mb) * LEVELS))
        );
        const full = Math.floor(lv / 8);
        const rem = lv % 8;
        let rowsHtml = "";
        for (let r = 0; r < ROWS; r += 1) {
          const fromBottom = ROWS - 1 - r;
          let ch = "&nbsp;";
          if (fromBottom < full) ch = "████";
          else if (fromBottom === full && rem) ch = VERT[rem].repeat(4);
          else if (entry.bytes === 0 && fromBottom === 0) {
            ch = '<b class="zero">▁▁▁▁</b>';
          }
          rowsHtml += `<span>${ch}</span>`;
        }
        const isMax = entry.bytes === maxBytes && maxBytes > 0;
        const label = fmtBytesShort(entry.bytes);
        const isLast = idx === entries.length - 1;
        return `<div class="hcol" title="${esc(entry.name)} · ${esc(fmtBytes(entry.bytes))}">
          <div class="hval${isMax ? " max" : ""}">${esc(label)}</div>
          <div class="hbar" aria-hidden="true">${rowsHtml}</div>
          <div class="hday${isLast ? " today" : ""}">${esc(shortDay(entry.name))}</div>
        </div>`;
      })
      .join("");

    const ticks = [4, 3, 2, 1, 0].map((k) => ceiling / Math.pow(10, k));
    axisEl.innerHTML = ticks
      .map(
        (tick) =>
          `<span style="bottom:${(logPct(tick) * 100).toFixed(1)}%">${esc(fmtTickMb(tick))}</span>`
      )
      .join("");

    const totalBytes = entries.reduce((s, e) => s + e.bytes, 0);
    metaEl.textContent = `${fmtBytes(totalBytes)} · ${fmtInt(entries.length)} carpetas · escala log`;
  }

  /* Treemap cuadriculado (squarified) */
  function squarify(items, rect) {
    const out = [];
    const total = items.reduce((s, i) => s + i.bytes, 0);
    if (total <= 0 || rect.w <= 0 || rect.h <= 0) return out;
    const scale = (rect.w * rect.h) / total;
    const list = items
      .map((i) => ({ ...i, a: i.bytes * scale }))
      .sort((x, y) => y.a - x.a);
    const worst = (row, side) => {
      const s = row.reduce((t, r) => t + r.a, 0);
      const mx = Math.max(...row.map((r) => r.a));
      const mn = Math.min(...row.map((r) => r.a));
      return Math.max((side * side * mx) / (s * s), (s * s) / (side * side * mn));
    };
    const place = (row, r) => {
      const s = row.reduce((t, x) => t + x.a, 0);
      if (r.w >= r.h) {
        const cw = s / r.h;
        let y = r.y;
        row.forEach((it) => {
          const h = it.a / cw;
          out.push({ ...it, x: r.x, y, w: cw, h });
          y += h;
        });
        return { x: r.x + cw, y: r.y, w: r.w - cw, h: r.h };
      }
      const rh = s / r.w;
      let x = r.x;
      row.forEach((it) => {
        const w = it.a / rh;
        out.push({ ...it, x, y: r.y, w, h: rh });
        x += w;
      });
      return { x: r.x, y: r.y + rh, w: r.w, h: r.h - rh };
    };
    let r = { ...rect };
    let row = [];
    let i = 0;
    while (i < list.length) {
      const side = Math.min(r.w, r.h);
      const cand = row.concat([list[i]]);
      if (!row.length || worst(cand, side) <= worst(row, side)) {
        row = cand;
        i += 1;
      } else {
        r = place(row, r);
        row = [];
      }
    }
    if (row.length) place(row, r);
    return out;
  }

  function renderTreemap() {
    const el = $("tmap");
    if (!el) return;
    const plan = state.view && state.view.plan;
    const rows = (plan && plan.rows) || [];
    const items = [];
    rows.forEach((row, index) => {
      for (const block of rowBlocks(row)) {
        items.push({
          name: row.label || row.key || row.kind,
          bytes: block.bytes,
          keep: block.keep,
          cls: blockColorClass(block.keep, index),
        });
      }
    });
    const W = el.clientWidth;
    const H = el.clientHeight;
    if (!items.length || W <= 0 || H <= 0) {
      el.innerHTML = `<div class="empty">sin datos de caché</div>`;
      el.setAttribute("aria-label", "Mapa de bloques de la caché: sin datos");
      return;
    }

    const GAP = 2;
    const cells = squarify(items, { x: 0, y: 0, w: W, h: H });
    el.innerHTML = cells
      .map((c) => {
        const w = Math.max(1, c.w - GAP);
        const h = Math.max(1, c.h - GAP);
        let label = "";
        if (w > 64 && h > 30) {
          label = `${esc(c.name)}<small>${esc(fmtBytes(c.bytes))}</small>`;
        } else if (w > 44 && h > 16) {
          label = esc(c.name.slice(0, Math.max(1, Math.floor(w / 7.2) - 1)));
        }
        const tip = `${c.name} · ${fmtBytes(c.bytes)} · ${c.keep ? "se conserva" : "se purga"}`;
        return `<div class="cell ${c.cls}${c.keep ? "" : " purge"}" title="${esc(tip)}" style="left:${c.x.toFixed(1)}px;top:${c.y.toFixed(1)}px;width:${w.toFixed(1)}px;height:${h.toFixed(1)}px">${label}</div>`;
      })
      .join("");
    el.setAttribute(
      "aria-label",
      "Mapa de bloques de la caché por proyecto; los bloques rayados se purgan"
    );
  }

  function renderAll() {
    renderPanel1();
    renderOptions();
    renderSortHeaders();
    renderRows();
    renderSummary();
    renderStatus();
    renderHist();
    renderTreemap();
    if (photos) {
      photos.renderControls();
      if (photos.isOpen()) photos.render();
    }
  }

  /* ───────────── Datos y acciones ───────────── */

  async function refreshState() {
    const data = await call(() => window.pywebview.api.get_state(), 1, "state");
    if (!data || typeof data !== "object") return null;
    state.service = data.state || state.service || {};
    state.locations = Array.isArray(data.locations) ? data.locations : [];
    state.history = Array.isArray(data.history) ? data.history : [];
    state.apps = Array.isArray(data.apps) ? data.apps : [];
    renderAll();
    return data;
  }

  async function requestAnalyze(auto = false) {
    if (state.busy) {
      await requestCancel();
      return;
    }
    if (state.pendingStart) return;
    if (!state.service || !state.service.cache_dir) {
      reportError("Elige la carpeta de caché.", 1);
      return;
    }
    state.pendingStart = true;
    let res = null;
    try {
      res = await call(
        () => window.pywebview.api.analyze(),
        1,
        "analyze"
      );
    } finally {
      state.pendingStart = false;
    }
    if (res && res.started) {
      state.progress = null;
      if (!auto) addLog("info", "análisis iniciado");
      renderPanel1();
      renderSummary();
      renderOptions();
    }
  }

  async function requestCancel() {
    const res = await call(() => window.pywebview.api.cancel(), 1);
    if (res) addLog("info", "cancelación solicitada");
  }

  function applyAnalysis(view) {
    if (!view || typeof view !== "object") return;
    state.view = view;
    if (view.state) state.service = view.state;
    else if (state.service) state.service.analyzed = true;
    if (Array.isArray(view.apps)) state.apps = view.apps;
    state.simulated = false;
    state.fingerprint = null;
    disarmConfirm();
    if (photos) photos.invalidateDiff();
    showPanelError(1, "");
    showPanelError(5, "");
    if (Array.isArray(view.warnings)) {
      view.warnings.forEach((w) => addLog("warn", String(w)));
    }
    const inv = view.inventory || {};
    if (inv.unreadable) {
      addLog("warn", `${fmtInt(inv.unreadable)} fichas ilegibles`);
    }
    if (inv.mcdb !== undefined) {
      const totalBytes = (view.plan && view.plan.total_bytes) || 0;
      addLog(
        "ok",
        `análisis terminado: ${fmtInt(inv.mcdb)} fichas · ${fmtInt(inv.files)} ficheros · ${fmtBytes(totalBytes)} · ${fmt(Number(inv.elapsed_s) || 0, 1)} s`
      );
    }
    renderAll();
  }

  function handlePurgeResult(result) {
    const files = result.deleted_files || 0;
    const mcdb = result.deleted_mcdb || 0;
    addLog(
      result.cancelled ? "warn" : "ok",
      `${result.cancelled ? "purga parcial, cancelada a medias" : "purga completada"}: ${fmtInt(files)} ficheros · ${fmtInt(mcdb)} fichas · ${fmtBytes(result.deleted_bytes || 0)}${result.recycled ? " (a la papelera)" : ""}`
    );
    if (Array.isArray(result.skipped) && result.skipped.length) {
      addLog("warn", `${fmtInt(result.skipped.length)} elementos omitidos`);
    }
    if (result.warning) {
      addLog("warn", String(result.warning));
    }
    if (result.cancelled) {
      addLog("warn", "para purgar el resto, simula y purga otra vez");
    }
    state.simulated = false;
    state.fingerprint = null;
    disarmConfirm();
  }

  async function applyKeepChanges(changes) {
    if (!changes.length) return;
    if (state.busy) {
      addLog("warn", "espera a que termine la tarea en curso");
      return;
    }
    const res = await call(
      () => window.pywebview.api.set_keep(changes),
      2,
      "keep"
    );
    if (!res) {
      dropSimulation();
      return;
    }
    state.view = res;
    if (res.state) state.service = res.state;
    if (Array.isArray(res.warnings)) {
      res.warnings.forEach((w) => addLog("warn", String(w)));
    }
    state.simulated = false;
    state.fingerprint = null;
    disarmConfirm();
    if (photos) photos.invalidateDiff();
    showPanelError(2, "");
    renderAll();
  }

  function toggleRow(row, keep) {
    return applyKeepChanges([{ kind: row.kind, key: row.key, keep }]);
  }

  function toggleGroup(groupIndex) {
    const group = state.groupsData[groupIndex];
    if (!group) return;
    const rows = group.rowIndices
      .map((idx) => state.checkableRows[idx])
      .filter(Boolean);
    if (!rows.length) return;
    const target = !rows.every((r) => r.keep);
    const changes = rows
      .filter((r) => r.keep !== target)
      .map((r) => ({ kind: r.kind, key: r.key, keep: target }));
    return applyKeepChanges(changes);
  }

  function toggleCollapsed(groupName) {
    if (state.collapsed.has(groupName)) state.collapsed.delete(groupName);
    else state.collapsed.add(groupName);
    renderRows();
  }

  function invalidateSimulation() {
    state.simulated = false;
    state.fingerprint = null;
    disarmConfirm();
  }

  /** Tras un error el servicio puede haber anulado la huella: «Purgar» se apaga. */
  function dropSimulation() {
    invalidateSimulation();
    renderSummary();
  }

  async function requestRemoveProject(path) {
    if (state.busy || state.pendingStart) return;
    state.pendingStart = true;
    let res = null;
    try {
      res = await call(
        () => window.pywebview.api.remove_project(path),
        2,
        "projects"
      );
    } finally {
      state.pendingStart = false;
    }
    if (!res) {
      dropSimulation();
      return;
    }
    if (res.cancelled) return;
    if (res.started) {
      state.progress = null;
      invalidateSimulation();
      addLog("info", `proyecto quitado: ${path}`);
      renderPanel1();
      renderSummary();
      renderOptions();
    }
  }

  async function requestAddProject() {
    if (state.busy || state.pendingStart) return;
    state.pendingStart = true;
    let res = null;
    try {
      res = await call(
        () => window.pywebview.api.add_project(),
        2,
        "projects"
      );
    } finally {
      state.pendingStart = false;
    }
    if (!res) {
      dropSimulation();
      return;
    }
    if (res.cancelled) return;
    if (res.started) {
      state.progress = null;
      invalidateSimulation();
      addLog("info", "proyecto añadido; actualizando…");
      renderPanel1();
      renderSummary();
      renderOptions();
    }
  }

  async function requestAddProjectFolder() {
    if (state.busy || state.pendingStart) return;
    state.pendingStart = true;
    let res = null;
    try {
      res = await call(
        () => window.pywebview.api.add_project_folder(),
        2,
        "projects"
      );
    } finally {
      state.pendingStart = false;
    }
    if (!res) {
      dropSimulation();
      return;
    }
    if (res.cancelled) return;
    if (res.started) {
      state.progress = null;
      invalidateSimulation();
      addLog("info", "carpeta de proyectos añadida; actualizando…");
      renderPanel1();
      renderSummary();
      renderOptions();
    }
  }

  async function requestSimulate() {
    if (state.busy) return;
    if (!state.service || !state.service.analyzed) {
      reportError("Analiza la caché antes de simular.", 5);
      return;
    }
    dropSimulation();
    const res = await call(
      () => window.pywebview.api.simulate(),
      5,
      "simulate"
    );
    if (!res) return;
    if (!state.view) state.view = {};
    state.view.plan = res;
    state.simulated = true;
    state.fingerprint = res.fingerprint || null;
    state.service.simulated = true;
    showPanelError(5, "");
    addLog(
      "info",
      `simulación: ${fmtInt(res.delete_files_count || 0)} ficheros · ${fmtInt(res.delete_mcdb_count || 0)} fichas · se purgarían ${fmtBytes(res.purge_bytes || 0)}`
    );
    if (Array.isArray(res.sample) && res.sample.length) {
      const shown = res.sample.slice(0, 5);
      shown.forEach((p) => addLog("info", `muestra: ${p}`));
      if (res.sample.length > shown.length) {
        addLog(
          "info",
          `… y ${fmtInt(res.sample.length - shown.length)} rutas más en la muestra`
        );
      }
    }
    renderAll();
  }

  function disarmConfirm() {
    state.confirmArmed = false;
    state.confirmArmedAt = 0;
    if (state.confirmTimer) {
      clearTimeout(state.confirmTimer);
      state.confirmTimer = null;
    }
  }

  async function requestPurge(ev) {
    if (state.busy || state.pendingStart) return;
    if (state.apps.length > 0) {
      reportError(
        `Cierra ${state.apps.join(", ")} antes de purgar.`,
        5
      );
      return;
    }
    if (!state.simulated || !state.fingerprint) return;
    if (planBlockers().length) return;
    if (!allowTwoStepPress(ev, state.confirmArmed ? state.confirmArmedAt : 0)) {
      return;
    }
    if (!state.confirmArmed) {
      state.confirmArmed = true;
      state.confirmArmedAt = Date.now();
      if (state.confirmTimer) clearTimeout(state.confirmTimer);
      state.confirmTimer = setTimeout(() => {
        state.confirmArmed = false;
        state.confirmArmedAt = 0;
        state.confirmTimer = null;
        updateControls();
      }, 5000);
      updateControls();
      return;
    }
    const fingerprint = state.fingerprint;
    disarmConfirm();
    state.pendingStart = true;
    let res = null;
    try {
      res = await call(
        () => window.pywebview.api.purge(fingerprint),
        5,
        "purge"
      );
    } finally {
      state.pendingStart = false;
    }
    if (!res) return;
    if (res.started) {
      state.progress = null;
      state.simulated = false;
      state.fingerprint = null;
      renderPanel1();
      renderSummary();
      renderOptions();
    }
  }

  async function applyOptions() {
    if (!state.service || state.busy) return;
    const recycle = $("optRecycle").checked;
    const age = Number($("optAge").value);
    if (!Number.isInteger(age) || age < 0) {
      reportError("Los días deben ser un entero mayor o igual que 0.", 5);
      renderOptions();
      return;
    }
    const res = await call(
      () =>
        window.pywebview.api.set_options({
          use_recycle_bin: recycle,
          unreferenced_min_age_days: age,
        }),
      5,
      "options"
    );
    if (!res) {
      dropSimulation();
      renderOptions();
      return;
    }
    state.service = res;
    // Los motivos eran de las opciones de antes; la próxima simulación los rehace.
    if (state.view && state.view.plan) state.view.plan.blockers = [];
    state.simulated = false;
    state.fingerprint = null;
    disarmConfirm();
    showPanelError(5, "");
    addLog(
      "info",
      `opciones: papelera ${recycle ? "sí" : "no"} · caché sin ficha > ${age} días`
    );
    renderAll();
  }

  async function afterCacheChanged(newState) {
    state.view = null;
    state.simulated = false;
    state.fingerprint = null;
    disarmConfirm();
    if (photos) photos.invalidateDiff();
    if (newState && newState.cache_dir !== undefined) {
      state.service = newState;
    }
    const data = await refreshState();
    if (photos) photos.loadOverview();
    const shown =
      (data && data.state && data.state.cache_dir) ||
      (newState && newState.cache_dir) ||
      "—";
    addLog("info", `carpeta de caché: ${shown}`);
    showPanelError(1, "");
    renderAll();
  }

  async function chooseCacheDir() {
    if (state.busy) return;
    const res = await call(
      () => window.pywebview.api.choose_cache_dir(),
      1,
      "cache"
    );
    if (!res || res.cancelled) return;
    await afterCacheChanged(res);
  }

  async function setCacheDir(path) {
    if (state.busy || !path) return;
    const res = await call(
      () => window.pywebview.api.set_cache_dir(path),
      1,
      "cache"
    );
    if (!res) {
      renderPanel1();
      return;
    }
    await afterCacheChanged(res);
  }

  async function pollApps() {
    if (state.pollingApps) return;
    if (!window.pywebview || !window.pywebview.api) return;
    state.pollingApps = true;
    try {
      const res = await window.pywebview.api.adobe_apps();
      if (res && res.error) {
        if (res.error !== state.lastAppsError) {
          addLog("warn", res.error);
          state.lastAppsError = res.error;
        }
        return;
      }
      if (res && Array.isArray(res.apps)) {
        const warning = res.writing_error || "";
        if (warning && warning !== state.lastAppsError) addLog("warn", warning);
        state.lastAppsError = warning;
        state.writing = Boolean(res.writing);
        const changed =
          res.apps.length !== state.apps.length ||
          res.apps.some((app, i) => app !== state.apps[i]);
        state.apps = res.apps;
        if (changed) {
          updateControls();
          if (photos) photos.renderControls();
        }
        renderLamps();
      }
    } catch (err) {
      const message = err && err.message ? err.message : String(err);
      if (message !== state.lastAppsError) {
        addLog("warn", message);
        state.lastAppsError = message;
      }
    } finally {
      state.pollingApps = false;
    }
  }

  /* ───────────── Teclado y eventos ───────────── */

  function moveCursor(delta) {
    const rows = state.checkableRows;
    if (!rows.length) return;
    let idx = rows.findIndex((r) => keyOf(r) === state.cursorKey);
    if (idx < 0) idx = delta > 0 ? -1 : rows.length;
    idx = Math.max(0, Math.min(rows.length - 1, idx + delta));
    const row = rows[idx];
    state.cursorKey = keyOf(row);
    if (state.collapsed.has(row.group || "")) {
      state.collapsed.delete(row.group || "");
    }
    renderRows();
    const el = document.querySelector(".row.cursor");
    if (el && el.scrollIntoView) el.scrollIntoView({ block: "nearest" });
  }

  function toggleCursor() {
    const row = state.checkableRows.find(
      (r) => keyOf(r) === state.cursorKey
    );
    if (row) toggleRow(row, !row.keep);
  }

  function onKeyDown(ev) {
    if (ev.key === "Escape" && state.popAnchor) {
      closePathPopover();
      ev.preventDefault();
      return;
    }
    if (photos && photos.isOpen()) {
      photos.onKeyDown(ev);
      return;
    }
    if (ev.ctrlKey || ev.altKey || ev.metaKey) return;
    const target = ev.target;
    const tag = (target && target.tagName ? target.tagName : "").toLowerCase();
    if (tag === "input" || tag === "select" || tag === "textarea") return;
    if (
      (ev.key === " " || ev.key === "Enter") &&
      target &&
      target.tagName === "BUTTON"
    ) {
      // Mantener la tecla repetiría el clic y confirmaría lo recién armado.
      if (ev.repeat) ev.preventDefault();
      return;
    }
    if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
      ev.preventDefault();
      moveCursor(ev.key === "ArrowDown" ? 1 : -1);
      return;
    }
    if (ev.key === " ") {
      ev.preventDefault();
      toggleCursor();
      return;
    }
    const key = ev.key.toLowerCase();
    if (key === "a") {
      ev.preventDefault();
      requestAnalyze();
    } else if (key === "s") {
      ev.preventDefault();
      requestSimulate();
    } else if (key === "p") {
      ev.preventDefault();
      requestPurge(ev);
    } else if (key === "c") {
      ev.preventDefault();
      chooseCacheDir();
    } else if (key === "f") {
      ev.preventDefault();
      if (photos) {
        closePathPopover();
        photos.open();
      }
    }
  }

  function bindEvents() {
    $("photosBtn").addEventListener("click", () => {
      if (!photos) return;
      closePathPopover();
      photos.open();
    });
    $("cleanBtn").addEventListener("click", () => {
      if (!photos) return;
      closePathPopover();
      photos.openClean();
    });
    $("analyzeBtn").addEventListener("click", () => {
      if (state.busy) requestCancel();
      else requestAnalyze();
    });
    $("changeBtn").addEventListener("click", chooseCacheDir);
    $("locSelect").addEventListener("change", (ev) => {
      setCacheDir(ev.target.value);
    });
    $("addProjectBtn").addEventListener("click", requestAddProject);
    $("addFolderBtn").addEventListener("click", requestAddProjectFolder);
    $("simBtn").addEventListener("click", requestSimulate);
    $("purgeBtn").addEventListener("click", requestPurge);
    $("optRecycle").addEventListener("change", applyOptions);
    $("optAge").addEventListener("change", applyOptions);

    const colhead = document.querySelector(".colhead");
    if (colhead) {
      colhead.addEventListener("click", (ev) => {
        const button = ev.target.closest("button.sort");
        if (!button) return;
        cycleSort(button.dataset.sort);
        if (ev.detail > 0) button.blur();
      });
    }

    $("list").addEventListener("click", async (ev) => {
      const removeBtn = ev.target.closest(".remove");
      if (removeBtn) {
        ev.stopPropagation();
        await requestRemoveProject(removeBtn.dataset.remove);
        return;
      }
      const labelEl = ev.target.closest(".label[data-pop]");
      if (labelEl) {
        ev.stopPropagation();
        togglePathPopover(labelEl);
        return;
      }
      const rowEl = ev.target.closest(".row");
      if (!rowEl) return;
      if (rowEl.dataset.groupIndex !== undefined) {
        const gi = Number(rowEl.dataset.groupIndex);
        if (ev.target.closest(".box")) {
          await toggleGroup(gi);
        } else {
          const group = state.groupsData[gi];
          if (group) toggleCollapsed(group.name);
        }
        return;
      }
      if (rowEl.dataset.rowIndex !== undefined) {
        const row = state.checkableRows[Number(rowEl.dataset.rowIndex)];
        if (row) {
          state.cursorKey = keyOf(row);
          await toggleRow(row, !row.keep);
        }
      }
    });

    document.addEventListener("keydown", onKeyDown);
    // Con la ventanita abierta, un clic fuera solo la cierra: no llega a nada más.
    document.addEventListener(
      "mousedown",
      (ev) => {
        if (!state.popEl || ev.target.closest(".pathpop")) return;
        if (ev.target.closest(".label[data-pop]") === state.popAnchor) return;
        closePathPopover();
        if (ev.button === 0) state.swallowClick = true;
        ev.preventDefault();
        ev.stopPropagation();
      },
      true
    );
    document.addEventListener(
      "click",
      (ev) => {
        if (!state.swallowClick) return;
        state.swallowClick = false;
        ev.preventDefault();
        ev.stopPropagation();
      },
      true
    );
    $("list").addEventListener("scroll", closePathPopover, { passive: true });
    window.addEventListener("resize", () => {
      if (state.popEl && state.popAnchor) placePopover(state.popEl, state.popAnchor);
    });
    window.addEventListener("resize", renderTreemap);
    if (typeof ResizeObserver !== "undefined") {
      const tmap = $("tmap");
      if (tmap) {
        const observer = new ResizeObserver(() => renderTreemap());
        observer.observe(tmap);
      }
    }
  }

  function onEvent(event) {
    if (!event || typeof event !== "object") return;
    switch (event.type) {
      case "busy":
        state.busy = Boolean(event.value);
        state.progress = null;
        renderPanel1();
        renderOptions();
        renderSummary();
        break;
      case "progress":
        state.progress = {
          phase: event.phase,
          done: Number(event.done) || 0,
          total: Number(event.total) || 0,
        };
        renderPanel1();
        break;
      case "analysis":
        applyAnalysis(event.view);
        break;
      case "purge":
        handlePurgeResult(event.result || {});
        break;
      case "log":
        addLog(event.level || "info", event.text || "");
        // La vista Fotos tapa el registro.
        if (event.closing) showPanelError("Photos", event.text || "");
        break;
      case "error":
        reportError(event.message || "Error desconocido", errorPanelForAction());
        break;
      case "cancelled":
        addLog("warn", "tarea cancelada");
        break;
      default:
        break;
    }
    if (
      photos &&
      [
        "busy",
        "progress",
        "analysis",
        "photos",
        "error",
        "cancelled",
      ].includes(event.type)
    ) {
      photos.onEvent(event);
    }
  }

  window.expurgo = { onEvent };

  async function init() {
    if (state.started) return;
    if (!window.pywebview || !window.pywebview.api) return;
    state.started = true;
    bindEvents();
    addLog("info", "conectado con el servicio de Expurgo");
    const data = await refreshState();
    if (photos) photos.loadOverview();
    const hasCache = Boolean(data && data.state && data.state.cache_dir);
    if (hasCache) {
      await requestAnalyze(true);
    } else {
      addLog("warn", "no hay carpeta de caché elegida");
    }
    pollApps();
    setInterval(pollApps, 5000);
  }

  function boot() {
    if (window.pywebview && window.pywebview.api) init();
  }

  window.addEventListener("pywebviewready", boot);
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
