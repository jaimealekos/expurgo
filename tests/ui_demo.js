/* Servicio simulado para la página de demostración (sin pywebview real). */
(() => {
  "use strict";

  const gb = (n) => Math.round(n * 1024 * 1024 * 1024);
  const mb = (n) => Math.round(n * 1024 * 1024);
  const stamp = (y, mo, d, h, mi, s) =>
    Math.floor(new Date(y, mo - 1, d, h, mi, s).getTime() / 1000);
  const extraProject = "C:\\Proyectos\\Sueltos\\2026.12.10 - Reportaje feria.prproj";
  const nacimientoKey = "C:\\Proyectos\\RutaDelAgua\\NACIMIENTO.prproj";
  const riberaKey = "C:\\Proyectos\\RutaDelAgua\\RIBERA.prproj";
  const duplicateKey = "C:\\Proyectos\\Duplicados\\NACIMIENTO copia.prproj";
  const partialKey = "C:\\Proyectos\\Duplicados\\RIBERA montaje.prproj";
  const params = new URLSearchParams(window.location.search);
  const scenario = params.get("fotos") || "normal";
  const BLOCKER =
    "Premiere guarda las fichas de esta caché en otra carpeta (E:\\Cache\\Otra): no se puede saber qué conservar.";
  window.demoCalls = [];
  window.demoCancelCalls = 0;
  window.demoScenario = scenario;

  const demoRows = [
    { kind: "project", key: nacimientoKey, label: "NACIMIENTO", group: "DOCUMENTALES / RUTA DEL AGUA", keep: true, bytes: gb(2.41), media_count: 148, status: "keep", updated: stamp(2026, 12, 23, 13, 55, 7), note: "" },
    { kind: "project", key: "C:\\Proyectos\\RutaDelAgua\\CABECERA.prproj", label: "CABECERA", group: "DOCUMENTALES / RUTA DEL AGUA", keep: true, bytes: gb(1.96), media_count: 131, status: "keep", updated: stamp(2026, 12, 22, 9, 14, 32), note: "" },
    { kind: "project", key: riberaKey, label: "RIBERA", group: "DOCUMENTALES / RUTA DEL AGUA", keep: true, bytes: gb(1.88), media_count: 117, status: "keep", updated: stamp(2026, 12, 21, 18, 3, 45), note: "" },
    { kind: "project", key: "C:\\Proyectos\\RutaDelAgua\\VALLE.prproj", label: "VALLE", group: "DOCUMENTALES / RUTA DEL AGUA", keep: true, bytes: gb(1.52), media_count: 96, status: "keep", updated: stamp(2026, 12, 20, 11, 27, 8), note: "" },
    { kind: "project", key: "C:\\Proyectos\\RutaDelAgua\\EMBALSE.prproj", label: "EMBALSE", group: "DOCUMENTALES / RUTA DEL AGUA", keep: true, bytes: gb(2.10), media_count: 139, status: "keep", updated: stamp(2026, 12, 19, 22, 41, 16), note: "" },
    { kind: "project", key: "C:\\Proyectos\\RutaDelAgua\\DELTA.prproj", label: "DELTA", group: "DOCUMENTALES / RUTA DEL AGUA", keep: true, bytes: gb(1.37), media_count: 88, status: "keep", updated: stamp(2026, 12, 18, 7, 52, 39), note: "" },
    { kind: "project", key: "C:\\Proyectos\\RutaDelAgua\\DESCARTES.prproj", label: "DESCARTES", group: "DOCUMENTALES / RUTA DEL AGUA", keep: false, bytes: gb(0.21), media_count: 24, status: "purge", updated: stamp(2026, 12, 17, 15, 36, 21), note: "" },
    { kind: "project", key: "C:\\Proyectos\\RutaDelAgua\\_MONTAJE.prproj", label: "_MONTAJE", group: "DOCUMENTALES / RUTA DEL AGUA", keep: false, bytes: gb(0.33), media_count: 41, status: "purge", updated: stamp(2026, 12, 16, 10, 9, 54), note: "" },
    { kind: "project", key: "C:\\Proyectos\\RutaDelAgua\\_VARIAS.prproj", label: "_VARIAS", group: "DOCUMENTALES / RUTA DEL AGUA", keep: true, bytes: gb(0.26), media_count: 57, status: "keep", updated: stamp(2026, 12, 15, 20, 18, 3), note: "" },
    { kind: "project", key: "C:\\Proyectos\\RutaDelAgua\\__RECURSOS.prproj", label: "__RECURSOS", group: "DOCUMENTALES / RUTA DEL AGUA", keep: true, bytes: gb(0.04), media_count: 19, status: "keep", updated: stamp(2026, 12, 14, 8, 44, 27), note: "" },
    { kind: "project", key: duplicateKey, label: "NACIMIENTO copia", group: "DUPLICADOS", keep: false, bytes: gb(0.45), media_count: 28, status: "purge", updated: stamp(2026, 12, 8, 10, 12, 5), note: "" },
    { kind: "project", key: partialKey, label: "RIBERA montaje", group: "DUPLICADOS", keep: false, bytes: gb(0.80), media_count: 52, status: "purge", updated: stamp(2026, 12, 8, 18, 30, 0), note: "" },
    { kind: "project", key: "C:\\Proyectos\\Anuncios\\SPOT 2024.prproj", label: "SPOT 2024", group: "ANUNCIOS", keep: false, bytes: gb(0.09), media_count: 14, status: "purge", updated: stamp(2026, 12, 12, 17, 5, 49), note: "" },
    { kind: "project", key: "C:\\Proyectos\\Anuncios\\spot version larga.prproj", label: "spot version larga", group: "ANUNCIOS", keep: false, bytes: gb(0.06), media_count: 9, status: "purge", updated: stamp(2026, 12, 11, 12, 31, 15), note: "" },
    { kind: "project", key: "C:\\Proyectos\\Anuncios\\SPOT TIENDA.prproj", label: "SPOT TIENDA", group: "ANUNCIOS", keep: false, bytes: gb(0.07), media_count: 11, status: "purge", updated: stamp(2026, 12, 10, 9, 58, 33), note: "" },
    { kind: "project", key: "C:\\Proyectos\\Antiguos\\SPOT ANTIGUO.prproj", label: "SPOT ANTIGUO", group: "ANUNCIOS", keep: false, bytes: 0, media_count: 0, status: "missing", updated: 0, note: "Proyecto no encontrado en disco" },
    { kind: "project", key: "C:\\Proyectos\\Sueltos\\2026.12.09 - Concierto instituto.prproj", label: "2026.12.09 - Concierto instituto", group: "Sueltos", keep: false, bytes: gb(0.03), media_count: 6, status: "purge", updated: stamp(2026, 12, 9, 14, 22, 6), note: "" },
    { kind: "project", key: "C:\\Proyectos\\Sueltos\\2026.12.12 - Partido benéfico.prproj", label: "2026.12.12 - Partido benéfico", group: "Sueltos", keep: false, bytes: gb(0.02), media_count: 4, status: "purge", updated: stamp(2026, 12, 8, 19, 47, 51), note: "" },
    { kind: "project", key: extraProject, label: "2026.12.10 - Reportaje feria", group: "Sueltos", keep: false, bytes: gb(0.01), media_count: 2, status: "purge", updated: stamp(2026, 12, 7, 11, 13, 28), note: "" },
    { kind: "media_folder", key: "D:\\RAW\\2024", label: "D:\\RAW\\2024", group: "Medios sin proyecto", keep: false, bytes: gb(0.12), media_count: 3, status: "purge", updated: stamp(2026, 12, 6, 16, 2, 44), note: "" },
    { kind: "orphans", key: "orphans", label: "Fichas huérfanas (su caché ya no existe)", group: "Especiales", keep: false, bytes: mb(35), media_count: 12000, status: "always", updated: stamp(2026, 10, 28, 23, 19, 57), note: "Las fichas huérfanas siempre se purgan" },
    { kind: "unreferenced", key: "unreferenced", label: "Caché sin ficha", group: "Especiales", keep: false, bytes: mb(20), media_count: 3, status: "purge", updated: stamp(2026, 11, 30, 8, 7, 12), note: "3 de menos de 30 días se conservan" },
    { kind: "project_dbs", key: "project_dbs", label: "Bases de proyectos no listados", group: "Especiales", keep: false, bytes: mb(40), media_count: 12, status: "purge", updated: stamp(2026, 12, 5, 10, 40, 19), note: "" },
  ];

  const peakDays = [
    ["07 dic", 0],
    ["08 dic", mb(0.02)],
    ["09 dic", mb(2.9)],
    ["10 dic", mb(0.01)],
    ["11 dic", mb(0.01)],
    ["12 dic", mb(7.4)],
    ["13 dic", 0],
    ["14 dic", mb(16)],
    ["15 dic", 0],
    ["16 dic", mb(660)],
  ];

  const demoState = {
    cache_dir: "D:\\Cache\\Premiere",
    cache_source: "detectada en el registro · Premiere Pro 24.0",
    analyzed: false,
    simulated: false,
    options: { use_recycle_bin: false, unreferenced_min_age_days: 30 },
    last_purge: { fecha: "2026-12-14T18:20:05+01:00", bytes: gb(0.29) },
    data_dir: "datos",
    extra_projects: [extraProject],
  };

  const demoLocations = [
    { path: "D:\\Cache\\Premiere", source: "detectada en el registro · Premiere Pro 24.0" },
    { path: "E:\\Cache\\Media Cache", source: "detectada en el registro · Premiere Pro 25.1" },
  ];
  const demoHistory = [demoState.last_purge];

  function snapshotState() {
    return {
      ...demoState,
      options: { ...demoState.options },
      last_purge: demoState.last_purge ? { ...demoState.last_purge } : null,
      extra_projects: [...demoState.extra_projects],
    };
  }

  function isValidKeep(row) {
    return Boolean(row.keep) && row.status !== "missing" && row.status !== "error";
  }

  const SHARE_LINKS = [
    { a: nacimientoKey, b: duplicateKey, bytes: gb(0.45) },
    { a: riberaKey, b: partialKey, bytes: gb(0.30) },
  ];

  function sharedRowName(row) {
    return row.kind === "project" ? `${row.label} (${row.group})` : row.label;
  }

  function sharedNote(commonRows) {
    if (!commonRows.length) {
      return "La retiene una carpeta de medios conservada";
    }
    const names = commonRows.map(sharedRowName);
    if (names.length > 3) {
      return `La usan también: ${names.slice(0, 3).join(", ")} y ${names.length - 3} más`;
    }
    return `La usan también: ${names.join(", ")}`;
  }

  function computePlanRows(sourceRows) {
    const rows = sourceRows.map((row) => ({ ...row }));
    const isNormal = (row) =>
      row.kind === "project" || row.kind === "media_folder";

    for (const row of rows) {
      if (!isNormal(row)) continue;
      if (row.status === "missing" || row.status === "error") continue;
      row.status = row.keep ? "keep" : "purge";
      row.note = "";
    }

    const byKey = new Map(rows.map((row) => [row.key, row]));
    const shareTotals = new Map();
    for (const link of SHARE_LINKS) {
      shareTotals.set(link.a, (shareTotals.get(link.a) || 0) + link.bytes);
      shareTotals.set(link.b, (shareTotals.get(link.b) || 0) + link.bytes);
    }

    const rowChunks = new Map();
    for (const row of rows) rowChunks.set(row, []);
    const addChunk = (owners, bytes) => {
      if (bytes <= 0) return;
      const chunk = { owners, bytes };
      for (const owner of owners) rowChunks.get(owner).push(chunk);
    };
    for (const row of rows) {
      if (!isNormal(row)) continue;
      const own = (Number(row.bytes) || 0) - (shareTotals.get(row.key) || 0);
      addChunk([row], own);
    }
    for (const link of SHARE_LINKS) {
      const a = byKey.get(link.a);
      const b = byKey.get(link.b);
      if (a && b) addChunk([a, b], link.bytes);
    }

    const chunkDeleted = (chunk) =>
      !chunk.owners.some((row) => isValidKeep(row));

    for (const row of rows) {
      if (!isNormal(row)) {
        row.freed_bytes = Number(row.bytes) || 0;
        row.map_keep_bytes = 0;
        row.map_purge_bytes = Number(row.bytes) || 0;
        continue;
      }
      row.freed_bytes = rowChunks
        .get(row)
        .filter(chunkDeleted)
        .reduce((sum, chunk) => sum + chunk.bytes, 0);
      row.map_keep_bytes = 0;
      row.map_purge_bytes = 0;
    }

    for (const row of rows) {
      if (!isNormal(row)) continue;
      if (row.status === "purge" && row.bytes > 0 && row.freed_bytes === 0) {
        row.status = "shared";
      }
    }

    const normalRows = rows.filter(isNormal);
    const ordered = [
      ...normalRows.filter((row) => row.status === "keep"),
      ...normalRows.filter((row) => row.status !== "keep"),
    ];
    const assigned = new Set();
    for (const row of ordered) {
      for (const chunk of rowChunks.get(row)) {
        if (assigned.has(chunk)) continue;
        assigned.add(chunk);
        if (chunkDeleted(chunk)) row.map_purge_bytes += chunk.bytes;
        else row.map_keep_bytes += chunk.bytes;
      }
    }

    const keepRows = normalRows.filter((row) => row.status === "keep");
    for (const row of normalRows) {
      if (
        row.status !== "shared" &&
        !(row.status === "purge" && row.freed_bytes < row.bytes)
      ) {
        continue;
      }
      const chunks = rowChunks.get(row);
      const common = keepRows.filter((keepRow) =>
        chunks.some((chunk) => chunk.owners.includes(keepRow))
      );
      row.note = sharedNote(common);
    }

    rows.forEach((computed, index) => {
      Object.assign(sourceRows[index], computed);
    });
    return rows;
  }

  computePlanRows(demoRows);

  function buildPlan() {
    const rows = computePlanRows(demoRows);
    let keepBytes = 0;
    let purgeBytes = 0;
    for (const row of rows) {
      keepBytes += Number(row.map_keep_bytes) || 0;
      purgeBytes += Number(row.map_purge_bytes) || 0;
    }
    const fingerprint = "demo-" + rows.map((r) => (r.keep ? "1" : "0")).join("");
    return {
      keep_bytes: keepBytes,
      purge_bytes: purgeBytes,
      total_bytes: keepBytes + purgeBytes,
      orphan_mcdb: 12000,
      delete_files_count: rows.filter((r) => !isValidKeep(r) && r.bytes > 0).length,
      delete_mcdb_count: 12000 + rows.filter((r) => r.kind === "project" && !r.keep).length,
      fingerprint,
      peak_days: peakDays.map(([name, bytes]) => [name, bytes]),
      rows,
      blockers: scenario === "bloqueo" ? [BLOCKER] : [],
    };
  }

  function makeView() {
    demoState.analyzed = true;
    demoState.simulated = false;
    return {
      inventory: {
        mcdb: 24000,
        unreadable: 2,
        files: 8000,
        project_dbs: 12,
        elapsed_s: 4.2,
      },
      plan: buildPlan(),
      warnings: [],
      apps: scenarioApps(),
      dirt: currentDirt(),
      state: snapshotState(),
    };
  }

  const REF_TITLE = "2026.12.20 - Ruta del Agua limpia";
  const SECOND_TITLE = "2026.12.14 - Antes de purgar";
  const ERROR_TITLE = "2026.10.05 - Prueba";
  const LONG_TITLE =
    "2026.11.02 - Caché del portátil con un nombre larguísimo para ver el corte";
  const DEFAULT_ARCHIVE = "C:\\Archivo\\Cache_Archivo";

  function scenarioApps() {
    return ["premiere", "escribiendo"].includes(scenario) ? ["Premiere Pro"] : [];
  }

  function makePhoto(title, opts) {
    return {
      title,
      folder: `${DEFAULT_ARCHIVE}\\${title}`,
      created: opts.created || "2026-12-20T19:04:00",
      updated: opts.updated || "2026-12-22T23:10:00",
      kind: opts.kind || "limpia",
      note: opts.note || "",
      cache_root: opts.cache_root || "D:\\Cache\\Premiere",
      files: opts.files || 0,
      bytes: opts.bytes || 0,
      linked_bytes: opts.linked_bytes || 0,
      error: opts.error || "",
      other_root: Boolean(opts.other_root),
    };
  }

  function createPhotoData() {
    if (scenario === "vacia") return [];
    return [
      makePhoto(REF_TITLE, {
        kind: "limpia",
        note: "Copia limpia de la caché.",
        files: 9812,
        bytes: gb(11.54),
      }),
      makePhoto(SECOND_TITLE, {
        kind: "completa",
        created: "2026-12-14T18:20:00",
        updated: "2026-12-14T19:05:00",
        files: 45230,
        bytes: gb(118.06),
      }),
      makePhoto(ERROR_TITLE, {
        kind: "",
        created: "",
        updated: "",
        cache_root: "",
        error: "foto.json no se puede leer",
      }),
      makePhoto(LONG_TITLE, {
        kind: "completa",
        note: "Copia del portátil.",
        cache_root: "E:\\Cache\\Portatil",
        files: 18310,
        bytes: gb(34.2),
        other_root: true,
      }),
    ];
  }

  let photosData = createPhotoData();
  let archiveDir = DEFAULT_ARCHIVE;
  let archiveIsDefault = true;
  let referenceTitle = scenario === "vacia" ? "" : REF_TITLE;
  let referenceMissing = scenario === "error";
  let dirtLimit = 5;
  let undoInfo =
    scenario === "vacia"
      ? null
      : {
          title: SECOND_TITLE,
          mode: "exacta",
          created: "2026-12-21T10:12:00",
          files: 1204,
          bytes: gb(1.2),
        };
  const baseDirt = {
    extra_files: scenario === "pasado" ? 6100 : scenario === "vacia" ? 0 : 1204,
    extra_bytes:
      scenario === "pasado" ? gb(6.1) : scenario === "vacia" ? 0 : gb(1.2),
    missing_files: scenario === "vacia" ? 0 : 12,
    missing_bytes: scenario === "vacia" ? 0 : mb(3),
  };
  let dirtValues = { ...baseDirt };
  let compareState = null;
  let slowTask = null;

  function currentDirt() {
    if (scenario === "vacia") return null;
    if (scenario === "error") {
      return {
        reference: referenceTitle,
        error: "No se pudo leer la foto de referencia.",
      };
    }
    return {
      reference: referenceTitle,
      extra_files: dirtValues.extra_files,
      extra_bytes: dirtValues.extra_bytes,
      missing_files: dirtValues.missing_files,
      missing_bytes: dirtValues.missing_bytes,
      over_limit: dirtLimit > 0 && dirtValues.extra_bytes > dirtLimit * 1024 ** 3,
    };
  }

  function photoOut(photo) {
    return {
      title: photo.title,
      folder: photo.folder,
      created: photo.created,
      updated: photo.updated,
      kind: photo.kind,
      note: photo.note,
      cache_root: photo.cache_root,
      files: photo.files,
      bytes: photo.bytes,
      linked_bytes: photo.linked_bytes,
      error: photo.error,
      is_reference: photo.title === referenceTitle,
      other_root: Boolean(photo.other_root),
    };
  }

  function overviewData() {
    return {
      archive_dir: archiveDir,
      archive_is_default: archiveIsDefault,
      reference: referenceTitle,
      reference_missing: referenceMissing,
      dirt_limit_gb: dirtLimit,
      undo: undoInfo ? { ...undoInfo } : null,
      undo_error: "",
      pending: false,
      photos: photosData.map(photoOut),
    };
  }

  function detailGroupsFor(photo) {
    if (!photo || photo.error) return [];
    return demoRows
      .filter(
        (r) => r.keep || r.key === "D:\\RAW\\2024" || r.kind === "orphans"
      )
      .map((r) => {
        const kind =
          r.kind === "project"
            ? "project"
            : r.kind === "media_folder"
            ? "media_folder"
            : "special";
        const label =
          r.kind === "orphans" ? "Fichas huérfanas" : r.label;
        const files =
          r.kind === "project"
            ? r.label === "NACIMIENTO"
              ? 1204
              : Math.max(1, Math.round(r.media_count * 8.13))
            : r.kind === "media_folder"
            ? 310
            : 1204;
        return {
          kind,
          key: r.key,
          label,
          files,
          media: r.media_count,
          bytes: r.bytes,
        };
      });
  }

  function compareResult(title, mode, groups) {
    const removeFirst = mb(620.1);
    const removeSecond = mb(400);
    const removeBytes = gb(1.2);
    const copyBytes = mb(340);
    return {
      title,
      mode,
      fingerprint: "demo-fp",
      remove: 1204,
      add: 300,
      replace: 12,
      remove_bytes: removeBytes,
      copy_bytes: copyBytes,
      unchanged: 9500,
      same: false,
      other_root: false,
      groups: groups || null,
      remove_groups: [
        { label: "SPOT TIENDA", files: 310, bytes: removeFirst },
        { label: "Varios proyectos", files: 510, bytes: removeSecond },
        {
          label: "Fichas huérfanas",
          files: 384,
          bytes: removeBytes - removeFirst - removeSecond,
        },
      ],
      copy_groups: [
        { label: "NACIMIENTO", files: 200, bytes: mb(240) },
        { label: "DELTA", files: 112, bytes: copyBytes - mb(240) },
      ],
    };
  }

  function missingMediaResult() {
    const first = mb(540);
    const second = mb(460);
    const total = gb(1.4);
    return {
      missing: 312,
      missing_bytes: total,
      offline: 48,
      offline_roots: ["E:\\", "\\\\nas\\raw"],
      unknown: 3,
      folders: [
        { folder: "D:\\RAW\\2024", count: 120, bytes: first },
        { folder: "D:\\RAW\\2025", count: 100, bytes: second },
        {
          folder: "E:\\Proyectos\\Antiguo",
          count: 92,
          bytes: total - first - second,
        },
      ],
    };
  }

  function recordCall(name, args) {
    window.demoCalls.push([name, ...args]);
  }

  function nowIso() {
    const d = new Date();
    const pad = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  }

  function todayStamp() {
    const d = new Date();
    const pad = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}.${pad(d.getMonth() + 1)}.${pad(d.getDate())}`;
  }

  function emit(event) {
    if (window.expurgo && window.expurgo.onEvent) window.expurgo.onEvent(event);
  }

  const LENTA_ACTIONS = ["create", "update", "compare", "missing_media", "restore"];
  const ACTION_PHASE = {
    create: "foto",
    update: "foto",
    compare: "comparar",
    missing_media: "medios",
    restore: "recuperar",
  };

  function runDemoTask(action, body) {
    if (scenario === "lenta" && LENTA_ACTIONS.includes(action)) {
      setTimeout(() => {
        emit({ type: "busy", value: true });
        emit({
          type: "progress",
          phase: ACTION_PHASE[action],
          done: 42,
          total: 100,
        });
        slowTask = { action };
      }, 20);
      return Promise.resolve({ started: true });
    }
    setTimeout(() => {
      emit({ type: "busy", value: true });
      body();
    }, 20);
    return Promise.resolve({ started: true });
  }

  function finishTask(action, result, withAnalysis) {
    emit({ type: "photos", action, result });
    if (withAnalysis) emit({ type: "analysis", view: makeView() });
    emit({ type: "busy", value: false });
  }

  function emitAnalysisSoon(delay = 120) {
    setTimeout(() => emit({ type: "busy", value: true }), delay);
    setTimeout(
      () => emit({ type: "progress", phase: "fichas", done: 600, total: 1000 }),
      delay + 20
    );
    setTimeout(
      () => emit({ type: "progress", phase: "proyectos", done: 18, total: 18 }),
      delay + 50
    );
    setTimeout(() => {
      emit({ type: "analysis", view: makeView() });
      emit({ type: "busy", value: false });
    }, delay + 90);
  }

  const api = {
    get_state() {
      return Promise.resolve({
        state: snapshotState(),
        locations: demoLocations,
        history: demoHistory,
        apps: scenarioApps(),
      });
    },
    about() {
      return Promise.resolve(window.demoAbout);
    },
    choose_cache_dir() {
      return Promise.resolve({ cancelled: true });
    },
    set_cache_dir(path) {
      demoState.cache_dir = path;
      demoState.analyzed = false;
      return Promise.resolve(snapshotState());
    },
    analyze() {
      setTimeout(() => {
        emit({ type: "busy", value: true });
        emit({ type: "progress", phase: "fichas", done: 400, total: 1000 });
      }, 10);
      setTimeout(
        () => emit({ type: "progress", phase: "fichas", done: 1000, total: 1000 }),
        40
      );
      setTimeout(
        () => emit({ type: "progress", phase: "proyectos", done: 12, total: 18 }),
        70
      );
      setTimeout(() => {
        emit({ type: "progress", phase: "proyectos", done: 18, total: 18 });
        emit({ type: "analysis", view: makeView() });
        emit({ type: "busy", value: false });
      }, 110);
      return Promise.resolve({ started: true });
    },
    cancel() {
      window.demoCancelCalls += 1;
      if (slowTask) {
        slowTask = null;
        setTimeout(() => {
          emit({ type: "cancelled" });
          emit({ type: "busy", value: false });
        }, 10);
      }
      return Promise.resolve({ ok: true });
    },
    set_keep(changes) {
      for (const change of changes || []) {
        const row = demoRows.find(
          (r) => r.kind === change.kind && r.key === change.key
        );
        if (!row) continue;
        row.keep = Boolean(change.keep);
        if (row.kind === "project" || row.kind === "media_folder") {
          if (row.status !== "missing" && row.status !== "error") {
            row.status = row.keep ? "keep" : "purge";
          }
        }
      }
      return Promise.resolve(makeView());
    },
    add_project() {
      return Promise.resolve({ cancelled: true });
    },
    add_project_folder() {
      return Promise.resolve({ cancelled: true });
    },
    remove_project(path) {
      const index = demoRows.findIndex((r) => r.key === path);
      if (index >= 0) demoRows.splice(index, 1);
      emitAnalysisSoon(10);
      return Promise.resolve({ started: true });
    },
    set_options(options) {
      if (options && "use_recycle_bin" in options) {
        demoState.options.use_recycle_bin = Boolean(options.use_recycle_bin);
      }
      if (options && "unreferenced_min_age_days" in options) {
        demoState.options.unreferenced_min_age_days = Number(
          options.unreferenced_min_age_days
        );
      }
      demoState.simulated = false;
      return Promise.resolve(snapshotState());
    },
    simulate() {
      const plan = buildPlan();
      demoState.simulated = true;
      return Promise.resolve({
        ...plan,
        simulated: true,
        sample: [
          "D:\\Cache\\Premiere\\Media Cache Files\\DESCARTES\\clip-001.mcdb",
          "D:\\Cache\\Premiere\\Media Cache Files\\SPOT 2024\\clip-014.mcdb",
          "D:\\Cache\\Premiere\\Media Cache\\a1b2c3d4.mcdb",
          "D:\\Cache\\Premiere\\Peak Files\\16 dic\\audio.peaks",
        ],
      });
    },
    purge(fingerprint) {
      recordCall("purge", [fingerprint]);
      setTimeout(() => {
        emit({ type: "busy", value: true });
        emit({ type: "progress", phase: "purga", done: 1, total: 1 });
        emit({
          type: "purge",
          result: {
            deleted_files: 113,
            deleted_mcdb: 12000,
            deleted_bytes: gb(0.29),
            removed_dirs: 4,
            skipped: [],
            recycled: false,
            cancelled: false,
            elapsed_s: 0.4,
          },
        });
        emit({ type: "busy", value: false });
      }, 20);
      return Promise.resolve({ started: true });
    },
    history() {
      return Promise.resolve(demoHistory);
    },
    adobe_apps() {
      return Promise.resolve({ apps: scenarioApps(), writing: scenario === "escribiendo", writing_error: "" });
    },
    photo_overview() {
      recordCall("photo_overview", []);
      return Promise.resolve(overviewData());
    },
    photo_detail(title) {
      recordCall("photo_detail", [title]);
      const photo = photosData.find((p) => p.title === title);
      return Promise.resolve({
        photo: photo ? photoOut(photo) : null,
        groups: detailGroupsFor(photo),
      });
    },
    photo_choose_archive_dir() {
      recordCall("photo_choose_archive_dir", []);
      archiveDir = "D:\\ArchivoDemo";
      archiveIsDefault = false;
      return Promise.resolve(overviewData());
    },
    photo_set_archive_dir(path) {
      recordCall("photo_set_archive_dir", [path]);
      archiveDir = path || DEFAULT_ARCHIVE;
      archiveIsDefault = !path;
      return Promise.resolve(overviewData());
    },
    photo_set_dirt_limit(gigabytes) {
      recordCall("photo_set_dirt_limit", [gigabytes]);
      dirtLimit = Number(gigabytes);
      return Promise.resolve(overviewData());
    },
    photo_set_reference(title) {
      recordCall("photo_set_reference", [title]);
      if (!title) {
        referenceTitle = "";
        referenceMissing = false;
      } else {
        referenceTitle = title;
        referenceMissing = false;
      }
      return Promise.resolve(overviewData());
    },
    photo_create(name, clean, note) {
      recordCall("photo_create", [name, clean, note]);
      return runDemoTask("create", () => {
        const plan = buildPlan();
        const title = `${todayStamp()} - ${String(name).trim()}`;
        const bytes = clean ? plan.keep_bytes : plan.total_bytes;
        const photo = makePhoto(title, {
          kind: clean ? "limpia" : "completa",
          note: note || "",
          created: nowIso(),
          updated: nowIso(),
          cache_root: demoState.cache_dir,
          files: Math.max(1, Math.round(bytes / (1024 * 1024))),
          bytes,
        });
        photosData.unshift(photo);
        if (clean && !referenceTitle) referenceTitle = title;
        emit({
          type: "progress",
          phase: "foto",
          done: 1,
          total: 2,
        });
        finishTask("create", {
          photo: photoOut(photo),
          overview: overviewData(),
        });
      });
    },
    photo_update(title) {
      recordCall("photo_update", [title]);
      return runDemoTask("update", () => {
        const plan = buildPlan();
        const photo = photosData.find((p) => p.title === title);
        if (photo) {
          photo.updated = nowIso();
          photo.bytes = plan.keep_bytes;
          photo.files = Math.max(1, Math.round(photo.bytes / (1024 * 1024)));
        }
        emit({ type: "progress", phase: "foto", done: 1, total: 2 });
        finishTask("update", {
          photo: photo ? photoOut(photo) : null,
          overview: overviewData(),
        });
      });
    },
    photo_delete(title) {
      recordCall("photo_delete", [title]);
      return runDemoTask("delete", () => {
        photosData = photosData.filter((p) => p.title !== title);
        if (referenceTitle === title) referenceTitle = "";
        finishTask("delete", overviewData());
      });
    },
    photo_missing_media(title) {
      recordCall("photo_missing_media", [title]);
      return runDemoTask("missing_media", () => {
        emit({ type: "progress", phase: "medios", done: 1, total: 4 });
        finishTask("missing_media", missingMediaResult());
      });
    },
    photo_compare(title, mode, groups) {
      recordCall("photo_compare", [title, mode, groups]);
      return runDemoTask("compare", () => {
        emit({ type: "progress", phase: "comparar", done: 1, total: 2 });
        compareState = { title, mode };
        finishTask("compare", compareResult(title, mode, groups));
      });
    },
    photo_restore(fingerprint) {
      recordCall("photo_restore", [fingerprint]);
      if (scenario === "final") {
        setTimeout(() => {
          emit({ type: "busy", value: true });
          emit({
            type: "progress",
            phase: "recuperar",
            done: 100,
            total: 100,
          });
          slowTask = { action: "restore" };
        }, 20);
        return Promise.resolve({ started: true });
      }
      return runDemoTask("restore", () => {
        const title = (compareState && compareState.title) || REF_TITLE;
        const mode = (compareState && compareState.mode) || "exacta";
        emit({ type: "progress", phase: "recuperar", done: 1, total: 2 });
        dirtValues = {
          extra_files: 0,
          extra_bytes: 0,
          missing_files: 0,
          missing_bytes: 0,
        };
        undoInfo = {
          title,
          mode,
          created: nowIso(),
          files: 1204,
          bytes: gb(1.2),
        };
        finishTask(
          "restore",
          {
            result: {
              removed: 1204,
              added: 300,
              replaced: 12,
              copied_bytes: mb(340),
              elapsed_s: 0.1,
            },
            overview: overviewData(),
          },
          true
        );
      });
    },
    photo_undo(title, created) {
      recordCall("photo_undo", [title, created]);
      return runDemoTask("undo", () => {
        undoInfo = null;
        dirtValues = { ...baseDirt };
        finishTask("undo", overviewData(), true);
      });
    },
    photo_discard_undo(title, created) {
      recordCall("photo_discard_undo", [title, created]);
      return runDemoTask("discard_undo", () => {
        undoInfo = null;
        finishTask("discard_undo", overviewData());
      });
    },
  };

  window.pywebview = { api };
  window.dispatchEvent(new Event("pywebviewready"));
})();
