import { initWarehouseEditor } from "./warehouse-editor.js";

(() => {
  const $ = (s) => document.querySelector(s);
  const STATUS = { reserved: "Обеспечена", waiting: "Ожидает", cancelled: "Отменена" };
  const STATUS_RANK = { waiting: 0, reserved: 1, cancelled: 2 }; // ожидающие сверху
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const sum = (o) => Object.values(o).reduce((a, b) => a + b, 0);
  const natCmp = (a, b) => String(a).localeCompare(String(b), "ru", { numeric: true });
  const SORT_HINT = "Клик — сортировка, Shift + клик — добавить вторую колонку";
  const defaultSorts = () => [{ key: "status", dir: 1 }]; // дальше всегда по номеру заявки
  const MATERIALS_PER_COLUMN = 5;
  const positionPlural = new Intl.PluralRules("ru");
  const positionForms = { one: "позиция", few: "позиции", many: "позиций" };

  const COLS = [
    { key: "id", label: "Заявка", get: (r) => r.id, natural: true },
    { key: "priority", label: "Приоритет", sub: "1 — высший", get: (r) => r.priority,
      title: "Чем меньше число, тем раньше заявка получает материалы" },
    { key: "order", label: "Очередь", get: (r) => r.order,
      title: "Место заявки в очереди на материалы: сначала приоритет, затем номер заявки" },
    { key: "date", label: "Дата", get: (r) => r.scheduledDate || "~", optional: true },
    { key: "status", label: "Статус", get: (r) => STATUS_RANK[r.status] },
    { key: "items", label: "Состав", get: (r) => sum(r.items), title: "Что нужно заявке. Сортировка по общему количеству" },
    { key: "lack", label: "Дефицит", get: (r) => sum(r.shortages), title: "Чего не хватает. Сортировка по сумме" },
  ];
  const STOCK_COLS = [
    { key: "name", label: "Материал", get: (m) => m.name, natural: true },
    { key: "free", label: "Свободно", get: (m) => m.free, num: true },
    { key: "load", label: "Занято", get: (m) => (m.total ? (m.total - m.free) / m.total : 0), num: true },
  ];

  let state = null;
  let dlgAction = null;
  const ui = { sorts: defaultSorts(), stockSort: { key: "name", dir: 1 }, expanded: new Set(), materialPanels: new Map() };
  const multipleWarehouses = () => !state.read_only && Object.keys(state.warehouse_config.warehouses).length > 1;
  const itemText = (items) => Object.entries(items).map(([code, qty]) => `${esc(code)} × ${qty}`).join(", ");
  const paths = {
    all: "M3 4h7v7H3z M14 4h7v7h-7z M3 15h7v6H3z M14 15h7v6h-7z",
    reserved: "M3 7l9-5 9 5v10l-9 5-9-5z M3 7l9 5 9-5 M12 12v10 M8 4.5l9 5",
    waiting: "M5 3h14 M5 21h14 M7 3v3c0 3 3 4.5 5 6-2 1.5-5 3-5 6v3 M17 3v3c0 3-3 4.5-5 6 2 1.5 5 3 5 6v3",
    cancelled: "M5 5h14v16H5z M8 2h8v5H8z M9 11l6 6 M15 11l-6 6",
    sun: "M12 2v2 M12 20v2 M2 12h2 M20 12h2 M5 5l1.5 1.5 M17.5 17.5L19 19 M5 19l1.5-1.5 M17.5 6.5L19 5 M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0",
    moon: "M20.5 14.5A9 9 0 0 1 9.5 3.5a9 9 0 1 0 11 11z",
  };
  const icon = key => `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"
    stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[key]}"/></svg>`;

  // ---------- тема ----------
  function applyTheme(t) {
    document.documentElement.dataset.theme = t;
    $("#btn-theme").innerHTML = icon(t === "dark" ? "sun" : "moon");
    $("#btn-theme").title = t === "dark" ? "Переключить на светлую тему" : "Переключить на тёмную тему";
    $("#btn-theme").setAttribute("aria-label", $("#btn-theme").title);
  }
  function toggleTheme() {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    applyTheme(next);
    try { localStorage.setItem("theme", next); } catch (e) { /* хранилище недоступно - тема просто не запомнится */ }
  }

  // ---------- вспомогательное ----------
  function showError(msg) { const e = $("#error"); e.textContent = msg; e.hidden = !msg; }
  let noticeTimer;
  function showNotice(msg) {
    const n = $("#notice"); n.textContent = msg; n.hidden = !msg;
    clearTimeout(noticeTimer);
    if (msg) noticeTimer = setTimeout(() => { n.hidden = true; }, 4000);
  }
  async function api(url, opts) {
    const res = await fetch(url, opts);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `Ошибка запроса (${res.status})`);
    return data;
  }
  function resetView() {
    ui.expanded.clear(); ui.materialPanels.clear();
    $("#f-status").value = ""; $("#f-material").value = "";
    ui.sorts = defaultSorts();
    window.scrollTo(0, 0);
  }

  // ---------- действия ----------
  async function importText(text) {
    showError("");
    try {
      state = await api("/api/import", { method: "POST", headers: { "Content-Type": "application/json" }, body: text });
      resetView(); fillMaterials(); render(); showNotice(state.read_only ? "Результат открыт для просмотра" : "Набор загружен");
    } catch (e) {
      showError("Не удалось загрузить файл: " + e.message + (state ? ". Предыдущий набор сохранён." : ""));
    }
  }
  async function importFile(file) { if (file) importText(await file.text()); }

  async function loadDemo() {
    showError("");
    try { state = await api("/api/demo", { method: "POST" }); resetView(); fillMaterials(); render(); showNotice("Загружен demo.json"); }
    catch (e) { showError(e.message); }
  }

  async function doCancel(id, target) {
    showError("");
    const query = target ? "?" + new URLSearchParams({ for_request: target }) : "";
    try { state = await api(`/api/requests/${encodeURIComponent(id)}/cancel${query}`, { method: "POST" }); ui.expanded.clear(); render(); }
    catch (e) { showError(e.message); }
  }

  async function doUndo() {
    showError("");
    try { state = await api("/api/undo", { method: "POST" }); ui.expanded.clear(); render(); }
    catch (e) { showError(e.message); }
  }

  async function doReset() {
    showError("");
    try { await api("/api/reset", { method: "POST" }); state = null; resetView(); render(); }
    catch (e) { showError(e.message); }
  }

  // ---------- окно подтверждения (общее для отмены и закрытия набора) ----------
  function openDialog({ title, html, okText, danger = true, onOk }) {
    $("#dlg-title").textContent = title;
    $("#dlg-content").innerHTML = html;
    const ok = $("#dlg-ok");
    ok.textContent = okText;
    ok.className = "btn " + (danger ? "btn--danger-solid" : "btn--primary");
    dlgAction = onOk;
    $("#dlg").showModal();
  }

  const arrowChips = (before, after) => Object.keys(after).map((c) => {
    const d = after[c] - before[c];
    const cls = d > 0 ? "arrow-chip--up" : d < 0 ? "arrow-chip--down" : "";
    return `<span class="arrow-chip ${cls}">${esc(c)}: ${before[c]} → ${after[c]}</span>`;
  }).join("");

  async function openPreview(id, target) {
    showError("");
    try {
      const p = await api(`/api/requests/${encodeURIComponent(id)}/preview-cancel`);
      if (target && !p.newly_reserved.includes(target)) {
        showError("Расчёт изменился. Повторите поиск варианта для заявки.");
        return;
      }
      const released = multipleWarehouses()
        ? p.released_by_warehouse.map(s => `<div>${esc(s.from)} · ${itemText(s.items)}</div>`).join("")
        : Object.entries(p.released).map(([c, q]) => `<span class="chip">${esc(c)} × ${q}</span>`).join(" ");
      const waiting = p.still_waiting.length
        ? p.still_waiting.map((w) => `<div>${esc(w.id)}: не хватает ${Object.entries(w.shortages).map(([c, q]) => `${esc(c)} × ${q}`).join(", ")}</div>`).join("")
        : '<span class="muted">Ожидающих заявок не останется</span>';
      openDialog({
        title: `Отменить резерв ${id}?`,
        okText: "Отменить резерв",
        onOk: () => doCancel(id, target),
        html: `
          <div class="dlg__row"><b>Освободится на складе</b>${released}</div>
          <div class="dlg__row"><b>Получат резерв</b>${p.newly_reserved.length
            ? p.newly_reserved.map((i) => `<span class="chip chip--change">${esc(i)}</span>`).join(" ")
            : '<span class="muted">Новых резервов не появится</span>'}</div>
          <div class="dlg__row"><b>Останутся в ожидании</b>${waiting}</div>
          <div class="dlg__row"><b>Свободные остатки: сейчас → после отмены</b>${arrowChips(p.free_before, p.free_after)}</div>
          <p class="muted" style="font-size:13px;margin:0">Резервы остальных заявок не изменятся. Отмену можно откатить.</p>`,
      });
    } catch (e) { showError(e.message); }
  }

  function openReset() {
    openDialog({
      title: "Закрыть текущий набор?",
      okText: "Закрыть набор",
      danger: false,
      onOk: doReset,
      html: '<p style="margin:0">Заявки, резервы и история действий будут сброшены. Если результат нужен, сначала нажмите «Скачать JSON».</p>',
    });
  }

  // ---------- сортировка ----------
  function toggleSort(key, multi) {
    const i = ui.sorts.findIndex((s) => s.key === key);
    if (multi) {
      if (i < 0) ui.sorts.push({ key, dir: 1 }); else ui.sorts[i].dir *= -1;
    } else if (i === 0) {
      ui.sorts[0].dir *= -1;
    } else {
      ui.sorts = [{ key, dir: 1 }];
    }
    render();
  }
  function compareRequests(a, b) {
    for (const s of ui.sorts) {
      const col = COLS.find((c) => c.key === s.key);
      const va = col.get(a), vb = col.get(b);
      const r = col.natural ? natCmp(va, vb) : va < vb ? -1 : va > vb ? 1 : 0;
      if (r) return r * s.dir;
    }
    return natCmp(a.id, b.id);
  }

  // ---------- отрисовка ----------
  function fillMaterials() {
    const sel = $("#f-material"); const cur = sel.value;
    sel.innerHTML = '<option value="">Все материалы</option>' +
      Object.keys(state.free_stock).map((c) => `<option value="${esc(c)}">${esc(c)}</option>`).join("");
    sel.value = Object.hasOwn(state.free_stock, cur) ? cur : "";
  }

  function materialToggle(r, col, count, active) {
    if (!count) return '<span class="muted">—</span>';
    const label = `${count} ${positionForms[positionPlural.select(count)]}`;
    return `<button type="button" class="material-toggle" data-panel="${col.key}" data-request="${esc(r.id)}"
      aria-expanded="${active === col.key}" aria-label="${col.label}, ${esc(r.id)}, ${label}">${label}</button>`;
  }

  function materialPanel(r, active, span) {
    if (!active) return "";
    const lack = active === "lack";
    const entries = Object.entries(lack ? r.shortages : r.items);
    if (!entries.length) return "";
    const columns = [];
    for (let i = 0; i < entries.length; i += MATERIALS_PER_COLUMN) {
      const chips = entries.slice(i, i + MATERIALS_PER_COLUMN).map(([code, qty]) =>
        `<span class="chip${lack ? " chip--lack" : ""}">${esc(code)} × ${qty}</span>`).join("");
      columns.push(`<div class="material-column">${chips}</div>`);
    }
    const supply = !lack && multipleWarehouses() ? r.supply.map(s => {
      const route = s.from === s.to ? `На месте · ${esc(s.to)}` : `${esc(s.from)} → ${esc(s.to)} · ${s.minutes} мин`;
      return `<div class="supply-line"><b>${route}</b><span>${itemText(s.items)}</span></div>`;
    }).join("") : "";
    return `<tr class="material-panel"><td colspan="${span}"><b>${lack ? "Дефицит" : "Состав"} · ${esc(r.id)}</b>
      <div class="material-columns">${columns.join("")}</div>${supply}</td></tr>`;
  }

  function whyHtml(r) {
    const items = r.reasons.map((x) => {
      const never = x.reachable_stock < x.need
        ? `<div class="why__never">Всего на доступных складах ${x.reachable_stock} из ${x.need} шт.${state.stock[x.material] > x.reachable_stock ? " Часть запасов находится на складах без прямого маршрута." : ""}</div>` : "";
      return `<div class="why__item"><div class="why__heading"><b>${esc(x.material)}</b><strong class="why__lack">Не хватает ${x.lack} шт.</strong></div>
        <div>Нужно ${x.need} шт. · Сейчас свободно ${x.free} шт.</div>${never}</div>`;
    }).join("");
    return `<div class="option-search"><button class="btn btn--primary btn--small" data-find-option="${esc(r.id)}">Найти вариант</button>
      <div class="option-result" aria-live="polite"></div></div>
      ${items}<div class="why__note">Резерв создаётся только на всю заявку целиком. Заявка получит материалы, когда их освободят и до неё дойдёт очередь (приоритет, затем номер).</div>`;
  }

  async function findOption(button) {
    const target = button.dataset.findOption;
    const result = button.parentElement.querySelector(".option-result");
    result.textContent = "Проверяем отмену каждого резерва…";
    button.disabled = true;
    try {
      const { options } = await api(`/api/requests/${encodeURIComponent(target)}/fulfilment-options`);
      if (!button.isConnected) return;
      if (!options.length) {
        result.textContent = `Ни одна одиночная отмена не обеспечит ${target} полным комплектом.`;
        return;
      }
      result.innerHTML = (options.length > 1 ? `<label>Варианты отмены <select>${options.map((o, i) =>
        `<option value="${i}">${esc(o.request)} · приоритет ${o.priority}</option>`).join("")}</select></label>` : "") +
        '<div class="option-detail"></div>';
      const detail = result.querySelector(".option-detail");
      const select = result.querySelector("select");
      function show(option) {
        detail.innerHTML = `<strong>При отмене ${esc(option.request)} заявка ${esc(target)} получит резерв.</strong>
          <div>Освободится: ${itemText(option.released)}. Остальные действующие резервы сохранятся.</div>
          <button type="button" class="btn btn--small" data-cancel="${esc(option.request)}" data-for-request="${esc(target)}">Предпросмотр отмены</button>`;
      }
      show(options[0]);
      if (select) select.onchange = () => show(options[Number(select.value)]);
    } catch (e) { result.textContent = e.message; }
    finally { button.disabled = false; }
  }

  function renderStats() {
    const s = state.summary, cur = $("#f-status").value;
    const coverage = s.total ? Math.round(100 * s.reserved / s.total) : 0;
    $("#coverage-value").textContent = s.total ? `${coverage}%` : "—";
    $("#coverage-ring").style.setProperty("--coverage", coverage + "%");
    $("#overview-title").textContent = state.read_only ? "Сохранённый результат" : "Обзор резервов";
    $("#overview-meta").textContent = state.read_only
      ? "Просмотр выгрузки. Для изменения резервов загрузите исходный набор."
      : `Складов: ${Object.keys(state.warehouse_config.warehouses).length}　/　Видов материалов: ${Object.keys(state.stock).length}`;
    const defs = [["", "Всего заявок", s.total], ["reserved", "Обеспечены", s.reserved], ["waiting", "Ожидают", s.waiting], ["cancelled", "Отменены", s.cancelled]];
    $("#stats").innerHTML = defs.map(([k, t, v]) =>
      `<button type="button" class="stat ${k ? "stat--" + k : ""} ${cur === k ? "is-active" : ""}" data-filter="${k}" aria-pressed="${cur === k}"
        title="${k ? "Показать только: " + t.toLowerCase() : "Показать все заявки"}"><span class="stat-icon">${icon(k || "all")}</span>
        <span class="stat-name">${t}</span><b>${v}</b></button>`).join("");
  }

  function renderRequests() {
    const hasDates = state.requests.some((r) => r.scheduledDate);
    const cols = state.read_only ? COLS.filter(c => ["id", "status", "lack"].includes(c.key)) :
      COLS.filter((c) => !c.optional || hasDates);
    ui.sorts = ui.sorts.filter((s) => cols.some((c) => c.key === s.key));
    if (!ui.sorts.length) ui.sorts = defaultSorts();

    $("#requests thead").innerHTML = "<tr>" + cols.map((c) => {
      const i = ui.sorts.findIndex((s) => s.key === c.key);
      const arrow = i < 0 ? "" : ui.sorts[i].dir > 0 ? "▲" : "▼";
      const idx = i >= 0 && ui.sorts.length > 1 ? `<sup>${i + 1}</sup>` : "";
      const title = (c.title ? c.title + ". " : "") + SORT_HINT;
      return `<th scope="col"${i === 0 ? ` aria-sort="${ui.sorts[0].dir > 0 ? "ascending" : "descending"}"` : ""}><button class="th-btn" data-sort="${c.key}" title="${esc(title)}">${esc(c.label)}<span class="arr">${arrow}${idx}</span></button>${c.sub ? `<div class="th-sub">${esc(c.sub)}</div>` : ""}</th>`;
    }).join("") + (state.read_only ? "</tr>" : "<th></th></tr>");

    const lc = state.last_change;
    const changed = new Map((lc ? lc.changes : []).map((c) => [c.id, c]));
    const fs = $("#f-status").value, fm = $("#f-material").value;
    const rows = state.requests.filter((r) => (!fs || r.status === fs) &&
      (!fm || Object.hasOwn(state.read_only ? r.shortages : r.items, fm))).sort(compareRequests);
    const span = cols.length + (state.read_only ? 0 : 1);
    $("#row-count").textContent = rows.length === state.requests.length ? rows.length : `${rows.length} из ${state.requests.length}`;

    $("#requests tbody").innerHTML = rows.length ? rows.map((r) => {
      const ch = changed.get(r.id);
      const open = ui.expanded.has(r.id) && r.status === "waiting";
      const active = ui.materialPanels.get(r.id);
      const cells = cols.map((c) => {
        switch (c.key) {
          case "id": return `<td class="request-id"><b>${esc(r.id)}</b>${multipleWarehouses() ? `<div class="was" title="Склад выдачи">${esc(r.warehouse)}</div>` : ""}</td>`;
          case "priority": return `<td data-label="Приоритет">${r.priority}</td>`;
          case "order": return `<td data-label="Очередь" class="muted">${r.order}</td>`;
          case "date": return `<td data-label="Дата">${esc(r.scheduledDate || "—")}</td>`;
          case "status": return `<td class="request-status"><span class="badge badge--${r.status}">${STATUS[r.status]}</span>${ch ? `<div class="was">было: ${STATUS[ch.from]}</div>` : ""}</td>`;
          case "items": return `<td data-label="Состав">${materialToggle(r, c, Object.keys(r.items).length, active)}${r.supply.some(s => s.minutes) ? '<div class="delivery-note">Требуется доставка</div>' : ""}</td>`;
          case "lack": return `<td data-label="Дефицит">${materialToggle(r, c, Object.keys(r.shortages).length, active)}</td>`;
        }
      }).join("");
      const action = r.status === "reserved"
        ? `<button class="btn btn--quiet" data-cancel="${esc(r.id)}" title="Отменить резерв и освободить материалы">Отменить резерв</button>`
        : r.status === "waiting"
          ? `<button class="link" data-why="${esc(r.id)}" aria-expanded="${open}">${open ? "Скрыть причину" : "Почему ждёт?"}</button>` : "";
      const cls = [`row--${r.status}`, ch ? "row--changed" : ""].join(" ");
      return `<tr class="${cls}">${cells}${state.read_only ? "" : `<td>${action}</td>`}</tr>` + materialPanel(r, active, span) +
        (open ? `<tr class="why"><td colspan="${span}">${whyHtml(r)}</td></tr>` : "");
    }).join("") : `<tr><td colspan="${span}" class="empty-row">Нет заявок по выбранному фильтру</td></tr>`;
  }

  function renderStock() {
    const filter = $("#stock-warehouse");
    const selected = filter.value;
    const warehouses = state.warehouse_config?.warehouses ?? {};
    filter.innerHTML = '<option value="">Все склады</option>' + Object.keys(warehouses).map(name =>
      `<option value="${esc(name)}">${esc(name)}</option>`).join("");
    filter.hidden = !multipleWarehouses();
    filter.value = multipleWarehouses() && Object.hasOwn(warehouses, selected) ? selected : "";
    const current = filter.value;
    const free = current ? state.warehouse_free[current] : state.free_stock;
    const total = (current ? warehouses[current] : state.stock) ?? {};
    const availableUnits = sum(free), totalUnits = sum(total);
    $("#stock-available").textContent = state.read_only ? `${availableUnits} шт.` : `${availableUnits} из ${totalUnits} шт.`;
    $(".stock-meter").hidden = !!state.read_only;
    $(".stock-meter i").style.width = `${totalUnits ? availableUnits / totalUnits * 100 : 0}%`;
    const lc = current ? null : state.last_change;
    const mats = Object.keys(state.free_stock).map(name => ({ name, free: Object.hasOwn(free, name) ? free[name] : 0,
      total: Object.hasOwn(total, name) ? total[name] : 0 }));
    const stockCols = state.read_only ? STOCK_COLS.filter(c => c.key !== "load") : STOCK_COLS;
    const ss = state.read_only && ui.stockSort.key === "load" ? { key: "name", dir: 1 } : ui.stockSort;
    const col = stockCols.find((c) => c.key === ss.key);
    mats.sort((a, b) => {
      const va = col.get(a), vb = col.get(b);
      const r = col.natural ? natCmp(va, vb) : va - vb;
      return (r || natCmp(a.name, b.name)) * ss.dir;
    });
    $("#stock thead").innerHTML = "<tr>" + stockCols.map((c) => {
      const arrow = ss.key === c.key ? (ss.dir > 0 ? "▲" : "▼") : "";
      return `<th class="${c.num ? "num" : ""}"><button class="th-btn" data-ssort="${c.key}" title="Сортировать">${c.label}<span class="arr">${arrow}</span></button></th>`;
    }).join("") + "</tr>";

    $("#stock tbody").innerHTML = mats.map((m) => {
      if (state.read_only) return `<tr><td>${esc(m.name)}</td><td class="num"><b>${m.free}</b></td></tr>`;
      const used = m.total - m.free, pct = m.total ? Math.round((used / m.total) * 100) : 0;
      const d = lc && lc.free_before && lc.free_before[m.name] !== undefined ? m.free - lc.free_before[m.name] : 0;
      const delta = d ? `<span class="delta ${d > 0 ? "delta--up" : "delta--down"}">${d > 0 ? "+" : ""}${d}</span>` : "";
      return `<tr>
        <td>${esc(m.name)}<div class="bar ${pct === 100 ? "bar--full" : ""}" title="Занято ${used} из ${m.total} (${pct}%)"><i style="width:${pct}%"></i></div></td>
        <td class="num ${m.free === 0 ? "zero" : ""}"><b>${m.free}</b>${delta}</td>
        <td class="num muted" title="${pct}%">${used} из ${m.total}</td></tr>`;
    }).join("");
  }

  function renderDiff() {
    const el = $("#diff"), lc = state.last_change;
    if (!lc) { el.hidden = true; el.innerHTML = ""; return; }
    const changes = lc.changes.map((c) => `<span class="chip chip--change">${esc(c.id)}: ${STATUS[c.from]} → ${STATUS[c.to]}</span>`).join("");
    const undo = lc.type === "cancel" && state.can_undo ? `<button class="btn btn--small" data-undo>Откатить</button>` : "";
    el.hidden = false;
    el.innerHTML = `<div class="diff__head"><span class="diff__title">Что изменилось: ${esc(lc.text)}</span>${undo}</div>
      <div class="chips">${changes || '<span class="muted">Статусы заявок не изменились</span>'}</div>`;
  }

  function renderHistory() {
    $("#history").innerHTML = state.history.slice().reverse().map((h) =>
      `<li class="hist--${h.type}"><span class="hist__t">${esc(h.time)}</span><span class="hist__x">${esc(h.text)}</span></li>`).join("");
    const b = $("#btn-undo");
    b.disabled = !state.can_undo;
    b.textContent = state.can_undo ? `Откатить отмену ${state.undo_target}` : "Откатить последнюю отмену";
  }

  function render() {
    const has = !!state && state.loaded;
    $("#empty").hidden = has; $("#app").hidden = !has;
    $("#btn-export").disabled = !has; $("#btn-new").hidden = !has; $("#btn-demo").hidden = !has;
    $("#btn-export").hidden = !has; $("#dataset-menu").hidden = !has;
    if (!has) return;
    $("#btn-warehouses").hidden = !!state.read_only;
    $(".history-card").hidden = !!state.read_only;
    $(".request-card h2").textContent = state.read_only ? "Заявки" : "Очередь заявок";
    $("#f-material").options[0].textContent = state.read_only ? "Все дефициты" : "Все материалы";
    $("#f-material").setAttribute("aria-label", state.read_only ? "Фильтр по дефицитному материалу" : "Фильтр по материалу");
    renderStats(); renderDiff(); renderRequests(); renderStock();
    if (!state.read_only) renderHistory();
  }

  // ---------- события ----------
  document.querySelectorAll("[data-pick-file]").forEach(b => b.addEventListener("click", () => $("#file").click()));
  document.addEventListener("click", e => {
    if (!e.target.closest("#dataset-menu summary")) $("#dataset-menu").open = false;
  });
  $("#dataset-menu").addEventListener("keydown", e => {
    if (e.key === "Escape") { $("#dataset-menu").open = false; $("#dataset-menu summary").focus(); }
  });
  initWarehouseEditor({ $, esc, api, getState: () => state, onApply: updated => {
    state = updated;
    render();
    showNotice("Складские настройки применены");
  } });
  $("#stock-warehouse").addEventListener("change", renderStock);
  $("#file").addEventListener("change", (e) => { importFile(e.target.files[0]); e.target.value = ""; });
  $("#btn-demo").addEventListener("click", loadDemo);
  $("#btn-demo-2").addEventListener("click", loadDemo);
  $("#btn-new").addEventListener("click", openReset);
  $("#btn-theme").addEventListener("click", toggleTheme);
  $("#btn-export").addEventListener("click", () => { location.href = "/api/export"; });
  $("#btn-undo").addEventListener("click", doUndo);
  $("#btn-reset-sort").addEventListener("click", () => { ui.sorts = defaultSorts(); render(); });
  $("#f-status").addEventListener("change", render);
  $("#f-material").addEventListener("change", render);

  $("#stats").addEventListener("click", (e) => {
    const b = e.target.closest("[data-filter]"); if (!b) return;
    const k = b.dataset.filter;
    $("#f-status").value = (k && $("#f-status").value === k) ? "" : k; // повторный клик снимает фильтр
    render();
    $(`[data-filter="${k}"]`).focus({ preventScroll: true });
  });
  $("#diff").addEventListener("click", (e) => { if (e.target.closest("[data-undo]")) doUndo(); });
  $("#requests").addEventListener("click", (e) => {
    const panel = e.target.closest("[data-panel]");
    if (panel) {
      const { request, panel: key } = panel.dataset;
      if (ui.materialPanels.get(request) === key) ui.materialPanels.delete(request);
      else ui.materialPanels.set(request, key);
      renderRequests();
      $(`[data-request="${CSS.escape(request)}"][data-panel="${key}"]`).focus({ preventScroll: true });
      return;
    }
    const th = e.target.closest("[data-sort]"); if (th) return toggleSort(th.dataset.sort, e.shiftKey);
    const find = e.target.closest("[data-find-option]"); if (find) return findOption(find);
    const c = e.target.closest("[data-cancel]"); if (c) return openPreview(c.dataset.cancel, c.dataset.forRequest);
    const w = e.target.closest("[data-why]");
    if (w) {
      const id = w.dataset.why;
      ui.expanded.has(id) ? ui.expanded.delete(id) : ui.expanded.add(id);
      renderRequests();
      $(`[data-why="${CSS.escape(id)}"]`).focus({ preventScroll: true });
    }
  });
  $("#stock").addEventListener("click", (e) => {
    const b = e.target.closest("[data-ssort]"); if (!b) return;
    const k = b.dataset.ssort;
    ui.stockSort = ui.stockSort.key === k ? { key: k, dir: -ui.stockSort.dir } : { key: k, dir: 1 };
    render();
  });

  $("#dlg-back").addEventListener("click", () => { dlgAction = null; $("#dlg").close(); });
  $("#dlg-ok").addEventListener("click", () => { const act = dlgAction; dlgAction = null; $("#dlg").close(); if (act) act(); });
  $("#dlg").addEventListener("close", () => { dlgAction = null; });

  document.addEventListener("dragover", (e) => { e.preventDefault(); $("#empty").classList.add("is-over"); });
  document.addEventListener("dragleave", () => $("#empty").classList.remove("is-over"));
  document.addEventListener("drop", (e) => {
    e.preventDefault(); $("#empty").classList.remove("is-over");
    if ($("#warehouse-editor").open) return;
    importFile(e.dataTransfer.files[0]);
  });

  applyTheme(document.documentElement.dataset.theme || "light");
  // восстановить вид после перезагрузки страницы, если сервер ещё хранит сеанс
  api("/api/state").then((d) => { if (d.loaded) { state = d; fillMaterials(); } render(); }).catch(() => render());
})();
