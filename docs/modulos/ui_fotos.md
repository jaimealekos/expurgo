# Módulo `ui` · vista Fotos

Responsabilidad: añadir a la interfaz el medidor de suciedad, el botón «Volver al estado limpio» y la vista «Fotos», sobre `Expurgo.photos` (contrato `servicio_fotos.md`). Amplía `ui.md`; lo que aquí no se dice, sigue como allí.

## Ficheros
- Código: `expurgo/ui/app.py`, `expurgo/ui/web/index.html`, `estilo.css` (bloque nuevo **antes** de `@media (max-height: 760px)`; sus ajustes, dentro de ese `@media`), `app.js` y `fotos.js` (la vista entera). `tema.css` no cambia: no falta ninguna variable.
- Pruebas: `tests/test_ui_api.py`, `tests/ui_demo.js`, `tests/make_ui_demo.py` (cambia también la ruta de `fotos.js`).
- `fotos.js` se carga antes que `app.js` y define `window.createPhotosView(deps)`, que devuelve `{open, openClean, loadOverview, render, renderControls, renderTask, onEvent, onKeyDown, invalidateDiff, isOpen}`. `deps` = `{state, $, esc, fmt, fmtInt, fmtBytes, call, addLog, showPanelError, requestCancel, renderAll, allowTwoStepPress}`. Su estado vive en `state.photos`.

## Disposición
Tamaño real: `WINDOW_SIZE` es el exterior de la ventana (pywebview fija `Form.Size`). Descontado el marco, la página mide unos 1264x761 (ventana 1280x800) y 1084x661 (1100x700). Se diseña y se prueba en las cuatro medidas.

- **Disposición actual**: el medidor y los botones están en la cabecera (`.top`) y los paneles van sin número; el HTML de abajo es orientativo y manda `index.html`.
- **Pantalla principal**: el medidor y los dos botones sustituyen a `.subtitle` (texto fijo) bajo el logotipo. Los 6 paneles conservan posición y tamaño. El texto del subtítulo pasa a `title` del `h1`.
- **Vista**: capa fija que cubre cabecera y paneles y deja visible la barra de estado. Paneles 7 a 10, que siguen la numeración. Orden de lectura y de tabulación: 7, 8, 10, 9, barra de tarea.
- El panel 9 cambia de contenido y de título: `detalle`, `nueva foto`, `recuperar` (pasos 1 y 2), `medios desaparecidos`.

```
Cabecera:  ▓▒░ EXPURGO
           ▬▬──── suciedad 1,20 GB · límite 5 GB
           [Fotos f] [Volver al estado limpio]

┤7 carpeta de archivo├────────────────────────────────────────────────────────────────────────┐
│ C:\…\Cache_Archivo [Cambiar…] [Usar la predeterminada] Avisar si… [5] GB (0 = nunca) [Cerrar Esc]
┤8 fotos├────────────────── 4 fotos ┐ ┤9 detalle├────────────────────────────────────────────┐
│ [Nueva foto…]                      │ │ 2026.12.20 - Ruta del Agua limpia                    │
│▌◆ 2026.12.20 - Ruta…    referencia │ │ creada 2026-12-20 19:04  actualizada 2026-12-22 23:10│
│   limpia · 11,54 GB · 9.812 fich.  │ │ tipo limpia · referencia   ficheros 9.812            │
│   2026.12.14 - Antes de purgar     │ │ tamaño, caché, carpeta, nota                         │
│   completa · 118,06 GB · …         │ │ grupo                    ficheros  medios     tamaño │
│   2026.10.05 - Prueba        error │ │ Proyectos                                            │
│   foto.json no se puede leer       │ │ NACIMIENTO                  1.204     148    2,41 GB │
┤10 última recuperación├─────────────┤ │ [Recuperar…] [Actualizar] [Quitar como referencia]   │
│ 2026.12.14 - … · ocupa 1,20 GB     │ │ [Buscar medios desaparecidos]          [Borrar foto] │
│ [Deshacer] [Liberar espacio]       │ │ Cierra Premiere Pro para actualizar: usa la caché.   │
└────────────────────────────────────┘ └──────────────────────────────────────────────────────┘
 ▬▬▬▬▬▬──────── copiando de la foto · 42 %                                          [Cancelar]

9 recuperar, paso 1                          9 recuperar, paso 2
 (•) Toda la foto                             SE QUITA DE LA CACHÉ     SE TRAE DE LA FOTO
 ( ) Toda la foto, respetando «conservar»     1,20 GB                  340,00 MB
 ( ) Solo algunos proyectos o carpetas        1.204 ficheros           312 ficheros · 12 sustituyen…
     [✓] NACIMIENTO   1.204  148  2,41 GB     SPOT TIENDA   620,10 MB  NACIMIENTO   240,00 MB
 1 elegido                                    Lo que se quita se guarda dentro de la caché…
 [Comparar] [Volver al detalle]               [Recuperar] [Cambiar modo]

9 nueva foto                                 8 sin fotos
 Nombre [Ruta del Agua limpia        ]        Todavía no hay fotos.
 Se guardará como «2026.12.23 - …».           Una foto es una copia de la caché a la que
 Nota (opcional) [                   ]        puedes volver cuando quieras. …
 (•) Limpia · unos 11,54 GB                  9 medios desaparecidos
 ( ) Completa · unos 12,57 GB                 312 medios ya no existen. Su caché ocupa 1,40 GB…
 [Crear foto] [Volver al detalle]             carpeta                       medios      tamaño
```

## HTML
En `.brand`, en lugar de `.subtitle`:
```html
<div class="dirt" id="dirt"><div class="pbar" id="dirtBar" aria-hidden="true" hidden><i id="dirtFill"></i></div><span id="dirtText">suciedad: sin medir</span></div>
<div class="brand-actions">
  <button class="btn mini" id="photosBtn">Fotos <kbd>f</kbd></button>
  <button class="btn mini" id="cleanBtn" disabled>Volver al estado limpio</button>
</div>
```
Tras el cierre de `.body` y antes de los `<script>`:
```html
<section class="photos" id="photosView" role="dialog" aria-modal="true" aria-label="Fotos de la caché" hidden>
  <section class="panel" aria-labelledby="t7"><header class="ptitle"><span class="num">7</span><h2 id="t7">carpeta de archivo</h2></header>
    <div class="ph-archive">
      <span class="path" id="archivePath">—</span>
      <button class="btn mini" id="archiveChangeBtn">Cambiar…</button>
      <button class="btn mini" id="archiveDefaultBtn">Usar la predeterminada</button>
      <label class="opt"><span>Avisar si la suciedad pasa de</span><input type="number" id="dirtLimit" min="0" step="1" inputmode="numeric"><span>GB (0 = nunca)</span></label>
      <button class="btn" id="photosCloseBtn">Cerrar <kbd>Esc</kbd></button>
    </div></section>
  <div class="ph-main">
    <div class="ph-left">
      <section class="panel active" aria-labelledby="t8"><header class="ptitle"><span class="num">8</span><h2 id="t8">fotos</h2></header><div class="pmeta" id="photosMeta"></div>
        <div class="tools"><button class="btn mini" id="newPhotoBtn">Nueva foto…</button></div>
        <div class="ph-scroll" id="photoList" role="listbox" tabindex="0" aria-labelledby="t8"></div>
        <p class="ph-empty" id="photosEmpty" hidden></p>
      </section>
      <section class="panel" aria-labelledby="t10"><header class="ptitle"><span class="num">10</span><h2 id="t10">última recuperación</h2></header>
        <div class="ph-undo">
          <p class="ph-hint" id="undoText"></p><p class="ph-hint why" id="undoWhy"></p>
          <div class="ph-acts"><button class="btn mini" id="undoBtn" aria-describedby="undoWhy">Deshacer</button><button class="btn mini" id="discardBtn">Liberar espacio</button></div>
        </div></section></div>
    <section class="panel" aria-labelledby="t9"><header class="ptitle"><span class="num">9</span><h2 id="t9">detalle</h2></header>
      <p class="ph-empty" id="paneEmpty" hidden></p>
      <div class="ph-pane" id="paneDetail" hidden><h3 id="detailTitle" tabindex="-1"></h3>
        <dl class="ph-data" id="detailData"></dl>
        <div class="ph-scroll" id="detailGroups" tabindex="0" role="region" aria-label="Contenido de la foto"></div>
        <p class="ph-hint">Los proyectos comparten medios: sus tamaños no se suman.</p>
        <div class="ph-acts"><button class="btn run" id="recoverBtn">Recuperar…</button><button class="btn" id="updateBtn" aria-describedby="detailWhy">Actualizar</button><button class="btn" id="referenceBtn">Marcar como referencia</button></div>
        <div class="ph-acts"><button class="btn mini" id="mediaBtn">Buscar medios desaparecidos</button><button class="btn mini end" id="deleteBtn">Borrar foto</button></div>
        <p class="ph-hint why" id="detailWhy"></p>
      </div>
      <form class="ph-pane" id="paneNew" hidden novalidate><h3 tabindex="-1">Nueva foto</h3>
        <label class="ph-field">Nombre<input id="newName" maxlength="80" autocomplete="off" aria-describedby="newNameHelp"></label>
        <p class="ph-hint" id="newNameHelp"></p>
        <label class="ph-field">Nota (opcional)<textarea id="newNote" rows="3"></textarea></label>
        <fieldset class="ph-modes"><legend>Qué se guarda</legend>
          <label><input type="radio" name="newKind" id="newClean" value="limpia"><span><span id="newCleanLabel">Limpia</span><small>Solo la caché de los proyectos y carpetas marcados «conservar».</small></span></label>
          <label><input type="radio" name="newKind" id="newFull" value="completa"><span><span id="newFullLabel">Completa</span><small>Toda la caché, tal como está ahora.</small></span></label>
        </fieldset>
        <p class="ph-hint" id="newRefHint">Será la foto de referencia: con ella se mide la suciedad.</p>
        <div class="ph-acts"><button class="btn run" id="createBtn" type="submit" aria-describedby="newWhy">Crear foto</button><button class="btn" type="button" data-back>Volver al detalle</button></div>
        <p class="ph-hint why" id="newWhy"></p>
      </form>
      <div class="ph-pane" id="paneMode" hidden><h3 id="modeTitle" tabindex="-1"></h3>
        <fieldset class="ph-modes"><legend>Paso 1 de 2 · qué se recupera</legend>
          <label><input type="radio" name="mode" value="exacta"><span>Toda la foto<small>La caché queda igual que la foto: se quita todo lo que no esté en ella.</small></span></label>
          <label><input type="radio" name="mode" value="conservar" id="modeKeep"><span>Toda la foto, respetando lo marcado «conservar»<small id="modeKeepHelp"></small></span></label>
          <label><input type="radio" name="mode" value="parcial"><span>Solo algunos proyectos o carpetas<small>Trae lo que elijas y no quita nada.</small></span></label>
        </fieldset>
        <div class="ph-scroll" id="modeGroups" role="group" aria-label="Qué se trae de la foto"></div>
        <p class="ph-hint" id="modeCount"></p>
        <div class="ph-acts"><button class="btn run" id="compareBtn" aria-describedby="modeWhy">Comparar</button><button class="btn" data-back>Volver al detalle</button></div>
        <p class="ph-hint why" id="modeWhy"></p>
      </div>
      <div class="ph-pane" id="paneDiff" hidden><h3 id="diffTitle" tabindex="-1"></h3>
        <p class="ph-hint" id="diffInfo"></p>
        <div class="ph-diff">
          <div class="out"><span class="lbl">se quita de la caché</span><span class="val" id="outVal"></span><span class="ph-hint" id="outSub"></span><div class="ph-scroll" id="outGroups" tabindex="0" role="region" aria-label="Lo que se quita"></div></div>
          <div class="in"><span class="lbl">se trae de la foto</span><span class="val" id="inVal"></span><span class="ph-hint" id="inSub"></span><div class="ph-scroll" id="inGroups" tabindex="0" role="region" aria-label="Lo que se trae"></div></div>
        </div>
        <p class="ph-hint" id="diffNote"></p><p class="ph-hint why" id="diffWarn"></p>
        <div class="ph-acts"><button class="btn purge" id="restoreBtn" aria-describedby="diffWhy">Recuperar</button><button class="btn" id="diffBackBtn">Cambiar modo</button></div>
        <p class="ph-hint why" id="diffWhy"></p>
      </div>
      <div class="ph-pane" id="paneMedia" hidden><h3 id="mediaTitle" tabindex="-1"></h3>
        <p class="ph-hint why" id="mediaInfo"></p><p class="ph-hint" id="mediaOther"></p>
        <div class="ph-scroll" id="mediaFolders" tabindex="0" role="region" aria-label="Carpetas con medios desaparecidos"></div>
        <div class="ph-acts"><button class="btn" data-back>Volver al detalle</button></div>
      </div></section></div>
  <div class="ph-foot">
    <div class="panel-error" id="errorPhotos" role="alert" hidden></div>
    <div class="ph-task">
      <div class="pbar" id="photosBar" role="progressbar" aria-label="Progreso de la tarea" aria-valuemin="0" aria-valuemax="100" hidden><i id="photosFill"></i></div>
      <span class="msg" id="photosMsg"></span>
      <button class="btn mini" id="photosCancelBtn" hidden>Cancelar</button>
    </div>
    <div class="sr-only" id="photosLive" role="status"></div>
  </div></section>
```
Filas (todo dato pasa por `esc()`; `title` con el texto entero en nombres y rutas):
- Foto: `<div class="ph-row ph-photo" role="option" id="photo-N" aria-selected="true|false" data-i="N"><span class="mark">◆</span><span><b>título</b><small>limpia · 11,54 GB · 9.812 ficheros</small></span><span class="st ref">referencia</span></div>`. `◆` solo en la referencia. Estado, el primero que valga: `st bad` «error», `st` «otra caché», `st ref` «referencia», vacío. Con error, `<small>` lleva el campo `error`.
- Grupo: cabecera `ph-row ph-group head` (grupo, ficheros, medios, tamaño), rótulo `ph-row kind` por tipo («Proyectos», «Carpetas de medios», «Especiales») y `<div class="ph-row ph-group"><span>etiqueta</span><span class="r d">1.204</span><span class="r d">148</span><span class="r">2,41 GB</span></div>`. En el paso 1 la fila es `<label>` y empieza por `<input type="checkbox" data-i="N">`; cabecera y rótulo no cambian.
- Comparación y medios: `<div class="ph-row ph-two"><span>nombre</span><span class="r d">310</span><span class="r">620,10 MB</span></div>`; en medios, con cabecera `head` (carpeta, medios, tamaño).

## CSS
```css
/* ───────────── Suciedad y acceso a Fotos ───────────── */
.dirt { display: flex; align-items: center; gap: 8px; margin-top: 4px; height: 16px; font-size: 11.5px; line-height: 16px; color: var(--dim); }
.dirt .pbar { width: 48px; flex: 0 0 auto; } .dirt span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.dirt.ok span { color: var(--text); } .dirt.over span, .dirt.error span { color: var(--purge); font-weight: 600; } .dirt.over .pbar i { background: var(--purge); }
.brand-actions { display: flex; gap: 6px; margin-top: 6px; }

/* ───────────── Vista Fotos ───────────── */
.photos { position: fixed; inset: 0 0 26px; z-index: 20; display: grid; grid-template-rows: 54px minmax(0, 1fr) auto; gap: var(--gap); padding: var(--pad) var(--pad) 10px; background: var(--win); }
.ph-archive { display: flex; align-items: center; gap: 8px; height: 28px; font-size: 12.5px; } .ph-archive .path { flex: 1 1 auto; }
.ph-archive .opt { font-size: 11.5px; color: var(--dim); }
.ph-archive .opt input[type="number"] { width: 48px; height: 24px; font-size: 11.5px; border-color: var(--dim); }
.ph-main { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.15fr); gap: var(--gap); min-height: 0; }
.ph-left { display: grid; grid-template-rows: minmax(0, 1fr) 82px; gap: var(--gap); min-height: 0; min-width: 0; }
.ph-scroll { flex: 1 1 auto; min-height: 0; overflow: auto; scrollbar-width: thin; scrollbar-color: var(--line) transparent; }
.ph-scroll:focus-visible, .ph-pane h3:focus-visible { outline: 2px solid var(--focus); outline-offset: -2px; border-radius: 3px; }
.ph-empty { margin: 0; padding: 14px 6px; font-size: 12.5px; line-height: 19px; color: var(--dim); }
.ph-empty b { display: block; margin-bottom: 4px; color: var(--text); font-weight: 600; }
.ph-row { display: grid; align-items: center; column-gap: 8px; height: 24px; padding: 0 6px; font-size: 12.5px; white-space: nowrap; border-radius: 3px; }
.ph-row > * { min-width: 0; overflow: hidden; text-overflow: ellipsis; } .ph-row .r { text-align: right; } .ph-row .d { color: var(--dim); }
.ph-row.kind { margin-top: 4px; font-weight: 600; }
.ph-photo { grid-template-columns: 12px minmax(0, 1fr) auto; height: 42px; cursor: pointer; } .ph-photo:hover { background: var(--raise); }
.ph-photo[aria-selected="true"] { background: var(--select); box-shadow: inset 2px 0 0 var(--focus); } .ph-photo .mark { color: var(--keep); }
.ph-photo b, .ph-photo small { display: block; line-height: 17px; overflow: hidden; text-overflow: ellipsis; } .ph-photo b { font-weight: 600; }
.ph-photo small { font-size: 11.5px; color: var(--dim); } .ph-photo .st { font-size: 11.5px; }
.st.ref { color: var(--keep); }
.st.bad { color: var(--purge); font-weight: 600; }
.ph-group { grid-template-columns: minmax(0, 1fr) 60px 60px 80px; }
label.ph-group { grid-template-columns: 14px minmax(0, 1fr) 60px 60px 80px; cursor: pointer; }
label.ph-group:hover, .ph-modes label:hover { background: var(--raise); }
.ph-two { grid-template-columns: minmax(0, 1fr) 46px 72px; column-gap: 6px; font-size: 12px; }
.ph-row.head { position: sticky; top: 0; z-index: 1; height: 20px; font-size: 11.5px; color: var(--dim); background: var(--win); border-bottom: 1px solid var(--line-soft); border-radius: 0; }
.ph-pane { display: flex; flex-direction: column; gap: 8px; height: 100%; min-height: 0; } .ph-pane > :not(.ph-scroll, .ph-diff) { flex: 0 0 auto; }
.ph-pane h3 { margin: 0; font-size: 14px; line-height: 20px; font-weight: 600; color: var(--text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ph-data { display: grid; grid-template-columns: 80px minmax(0, 1fr) 80px minmax(0, 1fr); gap: 2px 8px; margin: 0; font-size: 12px; line-height: 17px; }
.ph-data dt { color: var(--dim); } .ph-data dd { margin: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ph-data dd.wide { grid-column: 2 / -1; }
.ph-acts { display: flex; flex-wrap: wrap; gap: 6px; } .ph-acts .end { margin-left: auto; } .ph-acts .btn.purge { height: 28px; }
.ph-hint { margin: 0; font-size: 11.5px; line-height: 16px; color: var(--dim); } .ph-hint.why { color: var(--text); } .ph-hint.bad { color: var(--purge); }
.ph-hint:empty { display: none; }
.ph-modes { display: grid; gap: 2px; margin: 0; padding: 0; border: 0; font-size: 12.5px; }
.ph-modes legend { padding: 0; margin-bottom: 4px; font-size: 11.5px; color: var(--dim); }
.ph-modes label { display: grid; grid-template-columns: 14px minmax(0, 1fr); column-gap: 8px; padding: 4px 6px; line-height: 17px; border-radius: 3px; cursor: pointer; }
.ph-modes label:has(:disabled) { color: var(--dim); cursor: not-allowed; }
.ph-modes small { display: block; font-size: 11.5px; line-height: 16px; color: var(--dim); }
.photos input[type="radio"], .photos input[type="checkbox"] { width: 14px; height: 14px; margin: 1px 0 0; accent-color: var(--keep); }
.photos input:focus-visible, .photos textarea:focus-visible { outline: 2px solid var(--focus); outline-offset: 1px; }
.ph-field { display: grid; gap: 4px; font-size: 11.5px; line-height: 16px; color: var(--dim); }
.ph-field input, .ph-field textarea { width: 100%; padding: 5px 8px; font: 12.5px/16px var(--mono); color: var(--text); background: var(--titlebar); border: 1px solid var(--dim); border-radius: 4px; resize: none; }
.ph-field input[aria-invalid="true"] { border-color: var(--purge); }
.ph-diff { flex: 1 1 auto; min-height: 0; display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 16px; }
.ph-diff > div { display: flex; flex-direction: column; min-height: 0; min-width: 0; }
.ph-diff .lbl { font-size: 11px; line-height: 16px; letter-spacing: .08em; text-transform: uppercase; color: var(--dim); }
.ph-diff .val { font-size: 20px; line-height: 26px; font-weight: 700; } .ph-diff .out .val { color: var(--purge); } .ph-diff .in .val { color: var(--keep); }
.ph-undo { display: flex; flex-direction: column; justify-content: space-between; height: 100%; }
.ph-undo .ph-hint { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ph-task { display: flex; align-items: center; gap: 10px; height: 28px; font-size: 12px; color: var(--dim); } .ph-task .pbar { width: 160px; flex: 0 0 auto; }
.ph-task .msg { flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; } .ph-task .msg.ok { color: var(--keep); }
.photos .panel-error { position: static; max-height: 40px; margin-bottom: 6px; white-space: normal; overflow: auto; }
.btn[aria-disabled="true"] { opacity: .45; cursor: not-allowed; }
```
Dentro de `@media (max-height: 760px)`:
```css
  .dirt { margin-top: 2px; }
  .brand-actions { margin-top: 4px; }
  .photos { inset: 0 0 24px; padding-top: 12px; gap: 12px; }
  .ph-main, .ph-left { gap: 12px; }
  .ph-pane { gap: 6px; }
```
Estados de los botones: los de `.btn`, sin cambios. En carga, el botón se desactiva y lo cuenta la barra de tarea. Sin animaciones nuevas; `prefers-reduced-motion` ya lo cubre la regla general de `estilo.css`.

## Puente Python (`Api`)
| Método | Cómo | Llama a |
|---|---|---|
| `photo_overview()` | `_sync` | `photos.overview()` |
| `photo_detail(title)` | `_sync` | `photos.detail(title)` |
| `photo_choose_archive_dir()` | `_sync` | `dialogs.pick_folder()`; vacío → `{"cancelled": True}`; si no, `photos.set_archive_dir(ruta)` |
| `photo_set_archive_dir(path)` | `_sync` | `photos.set_archive_dir(path)` (la interfaz solo pasa `""`) |
| `photo_set_dirt_limit(gigabytes)` | `_sync` | `photos.set_dirt_limit(gigabytes)` |
| `photo_set_reference(title)` | `_sync` | `photos.set_reference(title)` |
| `photo_create(name, clean, note)` | tarea `create` | `photos.create(name, clean, note, progress, cancel)` |
| `photo_update(title)` | tarea `update` | `photos.update(title, progress, cancel)` |
| `photo_delete(title)` | tarea `delete` | `photos.delete(title)` |
| `photo_missing_media(title)` | tarea `missing_media` | `photos.missing_media(title, progress, cancel)` |
| `photo_compare(title, mode, groups)` | tarea `compare` | `photos.compare(title, mode, groups, progress, cancel)` |
| `photo_restore(fingerprint)` | tarea `restore` | `photos.restore(fingerprint, progress, cancel)` y después `analyze` |
| `photo_undo(title, created)` | tarea `undo` | `photos.undo(title, created)` y después `analyze` |
| `photo_discard_undo(title, created)` | tarea `discard_undo` | `photos.discard_undo(title, created)` |

- Tarea = `_start_task`; al acabar emite `{"type": "photos", "action": <acción>, "result": <respuesta del servicio>}`. Errores y cancelación: eventos `error` y `cancelled` actuales.
- `restore` y `undo` siguen el patrón de `purge`: emiten `photos`, llaman a `cancel.clear()` (un «Cancelar» tardío no debe cortar el análisis), analizan y emiten `analysis`.
- Borrar, deshacer y liberar van como tarea aunque no den progreso ni se cancelen: mueven o borran miles de ficheros, quizá por red.

## Comportamiento
**Reglas comunes**
- `state.busy = true` y `state.photos.task = <acción>` se ponen **antes** de llamar a la Api; si no vuelve `started`, se deshacen. Así una tarea muy corta no deja la interfaz ocupada para siempre. `task` se vacía al recibir `photos`, `error`, `cancelled` o `busy false`.
- Con `state.busy` no se llama a ningún método `photo_*`: esperaría al cerrojo del servicio. Lo pendiente (`overview`, detalle de la foto elegida) se pide al llegar `busy false`.
- Llamadas con `call(fn, "Photos", "photos")`; `errorPanelForAction()` devuelve `"Photos"` si `lastAction === "photos"`. El error queda en `#errorPhotos` hasta la siguiente acción, y también en el registro; las cargas automáticas (`loadOverview`, `fetchDetail`) no lo borran. `cancel` no cambia `lastAction`.
- `loadOverview()`: en `init` (tras `refreshState`, sin esperarla), al abrir la vista y tras cambiar la carpeta de caché. También al recibir `error` o `cancelled` de una tarea de fotos; si la tarea era `restore` o `undo`, además se descartan `state.view`, `analyzed`, `simulated` y `fingerprint`.
- `invalidateDiff()` (borra la comparación; si se veía el paso 2, vuelve al 1): en `analysis`, `set_keep`, cambio de carpeta de caché, `create`, `update`, `delete`, `error` durante `restore`, y al cambiar modo, casillas o foto. Si `applyOverview` cambia `photos.selected`, desarma el botón, invalida la comparación, vacía `selectedGroups`, `detail` y `media`, y vuelve al panel `detail`. `runPhotoTask` vacía el mensaje anterior.
- `app.js` pasa a la vista `busy`, `progress`, `analysis`, `photos`, `error` y `cancelled` después de su trabajo actual. `pollApps` llama también a `renderControls()` si cambian las apps. `phaseNames` del panel 1 gana `foto`, `comparar`, `recuperar` y `medios`.

**Medidor**: vale la primera fila que se cumpla. «Pasado» se calcula en JS con `overview.dirt_limit_gb` (`límite > 0` y `extra_bytes > límite · 1024³`), para que cambiar el límite se note al momento.
| Caso | Clase | Barra | Texto |
|---|---|---|---|
| `overview` sin cargar | — | no | suciedad: sin medir |
| sin referencia | — | no | sin foto de referencia |
| `reference_missing` o `dirt.error` | `error` | no | la referencia no se puede leer |
| sin `view.dirt`, o `dirt.reference` ≠ `overview.reference` | — | no | suciedad: analiza para medirla |
| límite 0 | `ok` | no | suciedad 1,20 GB · sin límite |
| pasado | `over` | 100 % | suciedad 6,10 GB · pasa de 5 GB |
| dentro | `ok` | `extra_bytes / límite` | suciedad 1,20 GB · límite 5 GB |

`title` de `#dirt`: «1.204 ficheros no están en «<referencia>» (1,20 GB). Faltan 12 ficheros de la foto (3,00 MB).», o `dirt.error`. Actualizar la foto de referencia pone `state.view.dirt = null`.

**«Volver al estado limpio»**: activo con referencia legible, carpeta de caché y sin tarea; si no, `title` con el motivo («Marca antes una foto como referencia.», «La foto de referencia no se puede leer.» o el de la lista de bloqueos). Abre la vista con la referencia elegida, paso 1 en modo `exacta`, y lanza la comparación; al acabar se ve el paso 2. No recupera nada sin confirmar.

**Abrir y cerrar**: `#photosBtn` o `f` (con las guardas actuales: ni en campos ni con Ctrl, Alt o Meta). Al abrir: cierra la ventanita de ruta, guarda el elemento con foco, pone `inert` en `.head` y `.main`, y enfoca `#photoList` (sin fotos, `#newPhotoBtn`). Al cerrar: desarma, quita `inert` y devuelve el foco al elemento guardado (si no se puede, a `#photosBtn`). Se puede cerrar con una tarea en marcha: sigue, y el panel 1 la muestra. El borrador de «Nueva foto» se conserva hasta crearla.

**Teclado**: en `onKeyDown`, tras el `Escape` de la ventanita, `if (photos.isOpen()) { photos.onKeyDown(ev); return; }`. Así `a`, `s`, `p`, `c`, `f`, Espacio y flechas no llegan a la pantalla principal.
- `Esc`: si hay un botón armado, lo desarma; si no, cierra.
- `Tab` y `Mayús+Tab`: del último elemento visible y activo al primero, y al revés.
- En `#photoList`: `↑ ↓ Inicio Fin` eligen foto (`aria-activedescendant`, `scrollIntoView({block: "nearest"})`).
- `Enter` o Espacio con `ev.repeat` sobre un botón: `preventDefault()`. Mantener la tecla no puede armar y confirmar.
- Barra de estado: con la vista abierta, los atajos pasan a `↑↓ elegir foto` y `Esc cerrar` (dos grupos que alternan `hidden`).

**Foco en tareas**: al empezar, a `#photosCancelBtn` si se ve; si no, al `h3` del panel 9. Al acabar, al `h3` visible, solo si el foco está en `body` o en Cancelar.

**Lista y detalle**: elegir foto vuelve a `detalle`. `photo_detail` se pide 150 ms después del último cambio y se descarta si ya hay otra elegida; mientras, `#detailGroups` dice «Leyendo la foto…». Foto con `error`: no se pide detalle; se ven título, carpeta, el error en `ph-hint bad` y solo «Borrar foto». `#detailData`: creada, actualizada («nunca» si vacía), tipo (+ « · referencia»), ficheros y, con `dd.wide`, tamaño (+ « · 8,90 GB compartidos con otras fotos» si `linked_bytes`), caché (+ « · no es la carpeta actual» si `other_root`), carpeta y nota (si hay). Fechas `AAAA-MM-DD HH:MM`.

**Nueva foto**: «Limpia» elegida si alguna fila del plan tiene `keep`; si no, desactivada y «Completa» elegida. Rótulos con « · unos <tamaño>» (`keep_bytes` y `total_bytes` del plan, que no cuentan exactamente lo mismo que la foto). `#newRefHint` solo con limpia y sin referencia. Nombre validado al escribir, con las reglas de `photo_title`.

**Recuperar**: `#modeGroups` y `#modeCount`, solo con `parcial`; marcar una casilla no repinta la lista (perdería el foco). `groups` = `[{kind, key}]` de lo marcado; en otros modos, `null`. Paso 2: `outVal` = `remove_bytes`, `inVal` = `copy_bytes`, ficheros traídos = `add + replace`. Con `same`, «Recuperar» desactivado.

**Doble pulsación** (un solo botón armado a la vez, 5 s, como «Purgar»): la primera cambia el texto y lo anuncia en `#photosLive`; la segunda ejecuta. Usa la función compartida `allowTwoStepPress` (constante `TWO_STEP_MIN_MS = 600`): ignora `ev.repeat`, `ev.detail > 1` y confirmaciones antes de 600 ms desde que se armó. Desarman: 5 s, `Esc`, cerrar, cambiar de foto o de panel, empezar una tarea y, solo «Recuperar», abrirse Premiere (borrar y liberar no usan la caché viva).
| Botón | Armado |
|---|---|
| Recuperar | Confirmar: quitar 1,20 GB y traer 340,00 MB (parcial: Confirmar: traer 340,00 MB) |
| Borrar foto | Confirmar borrado de 11,54 GB (con error: Confirmar borrado) |
| Liberar espacio | Confirmar: ya no se podrá deshacer |

**Tarea**: barra y texto «<fase> · 42 %» con `done / total`; sin total, «<fase>…» y barra a 0. Nunca se escriben `done` ni `total`. Con la vista abierta también se ven así las tareas de la pantalla principal.
- Fases: `foto` «guardando la foto», `comparar` «comparando», `recuperar` «copiando de la foto», `medios` «buscando medios»; las demás, su nombre actual. Sin progreso: «borrando la foto…», «deshaciendo la recuperación…», «liberando espacio…».
- «Cancelar» no se ve en `delete`, `undo` ni `discard_undo`. En `recuperar` con `done >= total` empieza el tramo final: `aria-disabled="true"` (conserva el foco), no llama a la Api, y el texto pasa a «colocando los ficheros · ya no se puede cancelar». Vuelve a servir cuando llega otra fase.

**Al recibir `photos`**: `result.overview` (en `delete`, `undo` y `discard_undo`, el propio `result`) sustituye a `overview`. Mensaje en `#photosMsg` (clase `ok`), en `#photosLive` y en el registro:
| Acción | Mensaje | Después |
|---|---|---|
| `create` | Foto creada: <título> · 11,54 GB | la elige, `detalle`, vacía el borrador |
| `update` | Foto actualizada: <título> · 11,60 GB | recarga el detalle |
| `delete` | Foto borrada: <título> | elige la siguiente o, si no hay, la anterior |
| `compare` | Comparación terminada. Todavía no se ha cambiado nada. | paso 2 |
| `restore` | Recuperada: 1.204 ficheros quitados, 312 traídos · 340,00 MB | `detalle`; `state.view = null`, `analyzed` y `simulated` a `false`, `renderAll()` |
| `undo` | Recuperación deshecha: vuelve la caché que había antes. | igual que `restore` |
| `discard_undo` | Espacio liberado: 1,20 GB | — |
| `missing_media` | Búsqueda terminada. | `medios desaparecidos` |

## Textos
- Bloqueos (en el `…Why` del panel y en el `title` del botón; el primero que valga):
  - tarea en curso: «Hay una tarea en curso.»
  - sin carpeta de caché: «Elige antes la carpeta de caché en la pantalla principal.»
  - `pending` con apps abiertas (bloquea también comparar): «Hay una recuperación a medias. Cierra <apps> para terminarla.»
  - crear, actualizar, recuperar, deshacer con apps abiertas: «Cierra <apps> para <crear la foto | actualizar | recuperar | deshacer>: usa la caché.»
  - crear, actualizar sin análisis: «Analiza la caché en la pantalla principal para <crear la foto | actualizar>.»
  - actualizar o crear limpia sin nada marcado: «Marca antes qué proyectos o carpetas se conservan.»
  - comparar parcial sin casillas: «Elige al menos un proyecto o carpeta.»
- `title` de «Actualizar»: «Añade a la foto la caché actual de lo marcado «conservar». No quita nada.» «Marcar como referencia» pasa a «Quitar como referencia» en la que lo es (`photo_set_reference("")`).
- `#modeKeepHelp`: «Igual, pero no toca la caché de lo que tienes marcado ahora.»; sin análisis, radio desactivado y «Necesita un análisis: pulsa Analizar en la pantalla principal.»
- `#modeCount`: «Ninguno elegido», «1 elegido», «3 elegidos».
- Sin fotos: `<b>Todavía no hay fotos.</b>` «Una foto es una copia de la caché a la que puedes volver cuando quieras. Marca en la pantalla principal lo que se conserva y crea una foto limpia: servirá de referencia para medir la suciedad.» Panel 9: «Elige una foto para ver qué contiene.»
- Vista abierta sin `overview` y con tarea: «La lista se cargará al terminar la tarea en curso.»
- `#photosMeta`: «0 fotos», «1 foto», «4 fotos».
- `#newNameHelp`: «Se guardará como «2026.12.23 - <nombre>».»; vacío: «Escribe un nombre.» (`aria-invalid` solo si ya se ha tocado); no válido, en `ph-hint bad`: «El nombre no puede llevar < > : " / \ | ? * ni acabar en punto.»
- Títulos: `Recuperar «<título>»` (pasos 1 y 2), `Medios desaparecidos de «<título>»`.
- `#diffInfo`: «Paso 2 de 2 · <rótulo del modo> · 9.500 ficheros ya están igual y no se tocan.» `#outSub`: «1.204 ficheros» o «no se quita nada». `#inSub`: «312 ficheros · 12 sustituyen a otros» o «no se trae nada».
- `#diffNote`: con `same`, «La caché ya está igual que la foto: no hay nada que recuperar.» (parcial: «Lo elegido ya está en la caché: no hay nada que recuperar.»); si quita o sustituye algo, «Lo que se quita se guarda dentro de la caché y ocupa sitio hasta que lo liberes. Podrás deshacerlo.»
- `#diffWarn`, las que valgan: «Esta foto es de otra carpeta de caché.»; con `undo` y sin `same`, «Al recuperar ya no podrás deshacer la recuperación anterior.»
- `#undoText`: «<título> · 2026-12-21 10:12 · ocupa 1,20 GB»; sin `undo`, «No hay ninguna recuperación que deshacer.» y los dos botones desactivados. Con `overview.undo_error`, `#undoText` muestra ese mensaje (completo también en `title`), «Deshacer» desactivado y «Liberar espacio» activo si `pending` es falso.
- `#mediaInfo`: «312 medios ya no existen. Su caché ocupa 1,40 GB en la foto.»; con 0, «No falta ningún medio.» (si hay `offline`: «No falta ningún medio en las unidades conectadas.»). `#mediaOther`: «48 medios están en unidades que no responden (E:\, \\nas\raw): no se cuentan como desaparecidos.» y «3 medios no se han podido comprobar.»
- Carpeta de archivo cambiada: «Carpeta de archivo cambiada. Las fotos que ya había siguen en la anterior.» «Usar la predeterminada», desactivado si `archive_is_default`. Límite no válido: «El límite debe ser un número entero de GB, 0 o más.», y se repone el anterior.

## Accesibilidad
- Contraste calculado: `--text` sobre `--win` 14,36:1; `--dim` 6,56 (sobre `--select` 5,79); `--keep` y foco 8,32; `--purge` 6,33 (sobre `--select` 5,58); `--purge-ink` sobre `--purge-bg` 6,23 y sobre `--purge-bg-hover` 5,29. Borde de los campos, `--dim` 6,56 (`--btn-line` daría 1,38).
- Nada depende solo del color: referencia, error y otra caché llevan texto; el límite pasado dice «pasa de».
- Zona de acierto: 28 px de alto en acciones y 24 px en `.mini` y filas de grupo. Cumple el mínimo AA (24 px), no los 44 px: la aplicación entera es densa y de ratón.
- `#photosLive` anuncia inicio, fin y armado, no cada porcentaje.

## Medidas de referencia
Edge headless con este HTML y CSS; `x y ancho alto` en px.
| Elemento | 1264x761 | 1084x661 |
|---|---|---|
| `#dirt` | 20 59 314 16 | 20 51 296 16 |
| `#photosBtn` / `#cleanBtn` | 20 81 75 24 / 101 81 178 24 | 20 71 75 24 / 101 71 178 24 |
| paneles 1 / 2 / 6 (iguales que hoy) | 348 16 900 92 / 16 122 710 449 / 16 585 710 136 | 330 12 738 88 / 16 112 607 379 / 16 503 607 122 |
| paneles 3 / 4 / 5 (iguales que hoy) | 740 122 508 149 / 740 285 508 160 / 740 459 508 262 | 635 112 433 117 / 635 241 433 136 / 635 389 433 236 |
| `.photos` | 0 0 1264 735 | 0 0 1084 637 |
| paneles 7 / 8 | 16 16 1232 54 / 16 84 567 503 | 16 12 1052 54 / 16 78 484 415 |
| paneles 10 / 9 | 16 601 567 82 / 597 84 651 599 | 16 505 484 82 / 512 78 556 509 |
| zona con desplazamiento: detalle / paso 1 / paso 2 con error | 311 / 310 / 264 de alto | 233 / 230 / 186 de alto |

Un error de dos líneas quita 45 px a los paneles 8 y 9, sin tapar nada. A 1084 de ancho se recortan con «…» la ruta de la foto y los nombres largos; el texto entero va en `title`.

## Demostración (`tests/ui_demo.js`)
Escenario por `?fotos=`: `normal` (por defecto), `vacia` (sin fotos ni referencia), `pasado` (6,10 GB), `error` (referencia ilegible), `premiere` (`apps: ["Premiere Pro"]`), `lenta` (las tareas se quedan al 42 % hasta `cancel`), `final` (la recuperación se queda en `done = total`), `bloqueo` (el plan trae `blockers` y «Purgar» queda inactivo con los motivos en `#sumHint`).
- Fotos: tres de ejemplo y «2026.11.02 - Caché del portátil con un nombre larguísimo para ver el corte» (completa, 34,20 GB, 18.310 ficheros, `other_root`). Referencia, la primera; límite 5; `undo` de «2026.12.14 - Antes de purgar» con 1,20 GB; `pending: false`. `makeView()` gana `dirt`: sobran 1.204 ficheros y 1,20 GB; faltan 12 y 3,00 MB.
- Detalle: los proyectos con `keep` de `demoRows`, `D:\RAW\2024` y «Fichas huérfanas». Comparación: quita 1.204 ficheros (SPOT TIENDA, Varios proyectos, Fichas huérfanas) y trae 312 (NACIMIENTO, DELTA); los grupos suman los totales. Medios: 312 desaparecidos en 3 carpetas, 48 sin conexión, 3 sin comprobar.
- Las 14 funciones `photo_*` responden como el contrato, cambian los datos simulados y apuntan sus llamadas en `window.demoCalls`.

## Criterio de aceptación
1. `Api`, tareas: cada una emite `busy true`, `photos` con su `action` y el resultado del servicio, y `busy false`, en ese orden; el servicio recibe los argumentos dados.
2. `photo_restore` y `photo_undo`: `photos` y después `analysis`, también si se activa `cancel` durante la recuperación.
3. `ServiceError` en una tarea → evento `error`; en una llamada corta → `{"error"}`. Segunda tarea en marcha → «Ya hay una tarea en curso.»
4. `photo_choose_archive_dir` cancelado → `{"cancelled": True}` sin llamar al servicio; con ruta → `set_archive_dir(ruta)`.
5. Demo en 1280x800, 1264x761, 1100x700 y 1084x661, en principal, detalle, nueva foto, pasos 1 y 2, medios y sin fotos: sin errores de consola, sin solapes, ningún control fuera de su panel, y los 6 paneles principales con el mismo rectángulo que antes del cambio.
6. Medidor: los siete casos de la tabla, con texto y clase exactos.
7. «Volver al estado limpio» → `demoCalls` tiene `photo_compare(<referencia>, "exacta", null)`, se ve el paso 2 y no hay `photo_restore`.
8. Recuperar: una pulsación no llama; dos separadas al menos 600 ms y en menos de 5 s llaman una vez con la huella; pasados 5 s vuelve a «Recuperar». Lo mismo en borrar y liberar. `Enter` mantenido, doble clic y confirmaciones antes de 600 ms no confirman.
9. Vista abierta: `a`, `s`, `p`, `c`, Espacio y flechas no llaman a la Api principal; 40 `Tab` seguidos no sacan el foco; `Esc` cierra y el foco vuelve a `#photosBtn`.
10. `premiere`: crear, actualizar, recuperar y deshacer desactivados con el motivo visible; comparar, buscar medios y borrar, activos. Sin análisis: crear, actualizar y el modo `conservar` desactivados con su motivo.
11. `lenta`: se ve «42 %», sin cifras de ficheros, y «Cancelar» llama a `cancel`. `final`: «Cancelar» no llama a la Api y se lee «ya no se puede cancelar».
12. Una tarea simulada que emite `busy false` antes de resolver la promesa deja la interfaz libre.
13. `estilo.css` sigue sin colores literales y la suite completa está en verde.

Los puntos 5 a 12, con Playwright headless sobre el Edge del sistema; capturas en `tmp/`, borradas al terminar.

## Comando de pruebas
`.venv/Scripts/python -m pytest -q tests/test_ui_api.py`
