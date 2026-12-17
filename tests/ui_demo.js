/* Servicio simulado para la página de demostración (sin pywebview real). */
(() => {
  "use strict";

  const gb = (n) => Math.round(n * 1024 * 1024 * 1024);
  const mb = (n) => Math.round(n * 1024 * 1024);
  const extraProject = "C:\\Proyectos\\Sueltos\\2026.12.10 - Reportaje feria.prproj";

  const demoRows = [
    { kind: "project", key: "C:\\Proyectos\\RutaDelAgua\\NACIMIENTO.prproj", label: "NACIMIENTO", group: "DOCUMENTALES / RUTA DEL AGUA", keep: true, bytes: gb(2.41), media_count: 148, status: "keep", note: "" },
    { kind: "project", key: "C:\\Proyectos\\RutaDelAgua\\CABECERA.prproj", label: "CABECERA", group: "DOCUMENTALES / RUTA DEL AGUA", keep: true, bytes: gb(1.96), media_count: 131, status: "keep", note: "" },
    { kind: "project", key: "C:\\Proyectos\\RutaDelAgua\\RIBERA.prproj", label: "RIBERA", group: "DOCUMENTALES / RUTA DEL AGUA", keep: true, bytes: gb(1.88), media_count: 117, status: "keep", note: "" },
    { kind: "project", key: "C:\\Proyectos\\RutaDelAgua\\VALLE.prproj", label: "VALLE", group: "DOCUMENTALES / RUTA DEL AGUA", keep: true, bytes: gb(1.52), media_count: 96, status: "keep", note: "" },
    { kind: "project", key: "C:\\Proyectos\\RutaDelAgua\\EMBALSE.prproj", label: "EMBALSE", group: "DOCUMENTALES / RUTA DEL AGUA", keep: true, bytes: gb(2.10), media_count: 139, status: "keep", note: "" },
    { kind: "project", key: "C:\\Proyectos\\RutaDelAgua\\DELTA.prproj", label: "DELTA", group: "DOCUMENTALES / RUTA DEL AGUA", keep: true, bytes: gb(1.37), media_count: 88, status: "keep", note: "" },
    { kind: "project", key: "C:\\Proyectos\\RutaDelAgua\\DESCARTES.prproj", label: "DESCARTES", group: "DOCUMENTALES / RUTA DEL AGUA", keep: false, bytes: gb(0.21), media_count: 24, status: "purge", note: "" },
    { kind: "project", key: "C:\\Proyectos\\RutaDelAgua\\_MONTAJE.prproj", label: "_MONTAJE", group: "DOCUMENTALES / RUTA DEL AGUA", keep: false, bytes: gb(0.33), media_count: 41, status: "purge", note: "" },
    { kind: "project", key: "C:\\Proyectos\\RutaDelAgua\\_VARIAS.prproj", label: "_VARIAS", group: "DOCUMENTALES / RUTA DEL AGUA", keep: true, bytes: gb(0.26), media_count: 57, status: "keep", note: "" },
    { kind: "project", key: "C:\\Proyectos\\RutaDelAgua\\__RECURSOS.prproj", label: "__RECURSOS", group: "DOCUMENTALES / RUTA DEL AGUA", keep: true, bytes: gb(0.04), media_count: 19, status: "keep", note: "" },
    { kind: "project", key: "C:\\Proyectos\\Anuncios\\SPOT 2024.prproj", label: "SPOT 2024", group: "ANUNCIOS", keep: false, bytes: gb(0.09), media_count: 14, status: "purge", note: "" },
    { kind: "project", key: "C:\\Proyectos\\Anuncios\\spot version larga.prproj", label: "spot version larga", group: "ANUNCIOS", keep: false, bytes: gb(0.06), media_count: 9, status: "purge", note: "" },
    { kind: "project", key: "C:\\Proyectos\\Anuncios\\SPOT TIENDA.prproj", label: "SPOT TIENDA", group: "ANUNCIOS", keep: false, bytes: gb(0.07), media_count: 11, status: "purge", note: "" },
    { kind: "project", key: "C:\\Proyectos\\Antiguos\\SPOT ANTIGUO.prproj", label: "SPOT ANTIGUO", group: "ANUNCIOS", keep: false, bytes: 0, media_count: 0, status: "missing", note: "Proyecto no encontrado en disco" },
    { kind: "project", key: "C:\\Proyectos\\Sueltos\\2026.12.09 - Concierto instituto.prproj", label: "2026.12.09 - Concierto instituto", group: "Sueltos", keep: false, bytes: gb(0.03), media_count: 6, status: "purge", note: "" },
    { kind: "project", key: "C:\\Proyectos\\Sueltos\\2026.12.12 - Partido benéfico.prproj", label: "2026.12.12 - Partido benéfico", group: "Sueltos", keep: false, bytes: gb(0.02), media_count: 4, status: "purge", note: "" },
    { kind: "project", key: extraProject, label: "2026.12.10 - Reportaje feria", group: "Sueltos", keep: false, bytes: gb(0.01), media_count: 2, status: "purge", note: "" },
    { kind: "media_folder", key: "D:\\RAW\\2024", label: "D:\\RAW\\2024", group: "Medios sin proyecto", keep: false, bytes: gb(0.12), media_count: 3, status: "purge", note: "" },
    { kind: "orphans", key: "orphans", label: "Fichas huérfanas (su caché ya no existe)", group: "Especiales", keep: false, bytes: mb(35), media_count: 16443, status: "always", note: "Las fichas huérfanas siempre se purgan" },
    { kind: "unreferenced", key: "unreferenced", label: "Caché sin ficha", group: "Especiales", keep: false, bytes: mb(20), media_count: 3, status: "purge", note: "3 de menos de 30 días se conservan" },
    { kind: "project_dbs", key: "project_dbs", label: "Bases de proyectos no listados", group: "Especiales", keep: false, bytes: mb(40), media_count: 12, status: "purge", note: "" },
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

  function buildPlan() {
    const rows = demoRows.map((row) => ({ ...row }));
    let keepBytes = 0;
    let purgeBytes = 0;
    for (const row of rows) {
      if (isValidKeep(row)) keepBytes += row.bytes;
      else purgeBytes += row.bytes;
    }
    const fingerprint = "demo-" + rows.map((r) => (r.keep ? "1" : "0")).join("");
    return {
      keep_bytes: keepBytes,
      purge_bytes: purgeBytes,
      total_bytes: keepBytes + purgeBytes,
      orphan_mcdb: 16443,
      delete_files_count: rows.filter((r) => !isValidKeep(r) && r.bytes > 0).length,
      delete_mcdb_count: 16443 + rows.filter((r) => r.kind === "project" && !r.keep).length,
      fingerprint,
      peak_days: peakDays.map(([name, bytes]) => [name, bytes]),
      rows,
    };
  }

  function makeView() {
    demoState.analyzed = true;
    demoState.simulated = false;
    return {
      inventory: {
        mcdb: 33878,
        unreadable: 2,
        files: 11370,
        project_dbs: 12,
        elapsed_s: 4.2,
      },
      plan: buildPlan(),
      warnings: [],
      apps: [],
      state: snapshotState(),
    };
  }

  function emit(event) {
    if (window.expurgo && window.expurgo.onEvent) window.expurgo.onEvent(event);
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
        apps: [],
      });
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
    purge() {
      setTimeout(() => {
        emit({ type: "busy", value: true });
        emit({ type: "progress", phase: "purga", done: 1, total: 1 });
        emit({
          type: "purge",
          result: {
            deleted_files: 113,
            deleted_mcdb: 16443,
            deleted_bytes: gb(0.29),
            removed_dirs: 4,
            skipped: [],
            recycled: false,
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
      return Promise.resolve({ apps: [] });
    },
  };

  window.pywebview = { api };
  window.dispatchEvent(new Event("pywebviewready"));
})();
