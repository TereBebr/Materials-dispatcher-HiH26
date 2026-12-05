export function initWarehouseEditor({ $, esc, api, getState, onApply }) {
  const dialog = $("#warehouse-editor");
  let draft;
  const names = () => Object.keys(draft.warehouses);
  const amount = (items, code) => Object.hasOwn(items, code) ? items[code] : 0;
  const options = (selected) => names().map(name =>
    `<option value="${esc(name)}"${name === selected ? " selected" : ""}>${esc(name)}</option>`).join("");

  function showError(message = "") {
    $("#wh-error").textContent = message;
    $("#wh-error").hidden = !message;
  }

  // Используем словари без прототипа: имена складов, материалов и заявок задаёт пользователь.
  function edit(config) {
    draft = {
      default_warehouse: config.default_warehouse,
      warehouses: Object.assign(Object.create(null), Object.fromEntries(
        Object.entries(config.warehouses).map(([name, items]) => [name, Object.assign(Object.create(null), items)]))),
      destinations: Object.assign(Object.create(null), config.destinations),
      routes: config.routes.map(route => ({ ...route })),
    };
    showError();
    render();
  }

  function render() {
    const main = draft.default_warehouse;
    $("#wh-default").innerHTML = options(main);
    const heads = names().map(name => `<th>${esc(name)} ${name === main ? "" :
      `<button class="link" data-remove-wh="${esc(name)}" aria-label="Удалить склад ${esc(name)}">Удалить</button>`}</th>`).join("");
    const rows = Object.entries(getState().stock).map(([code, total]) => {
      const cells = names().map(name => {
        const qty = amount(draft.warehouses[name], code);
        return name === main ? `<td data-remainder>${qty}</td>` :
          `<td><input data-wh="${esc(name)}" data-code="${esc(code)}" aria-label="${esc(code)}, ${esc(name)}"
            type="number" min="0" max="${total}" step="1" value="${qty}"></td>`;
      });
      return `<tr><th scope="row">${esc(code)}</th><td>${total}</td>${cells.join("")}</tr>`;
    });
    $("#wh-quantities").innerHTML = `<thead><tr><th>Материал</th><th>Всего</th>${heads}</tr></thead><tbody>${rows.join("")}</tbody>`;
    $("#wh-from").innerHTML = options(main);
    $("#wh-to").innerHTML = options(names().find(name => name !== main));
    $("#wh-add-route").disabled = names().length < 2;
    renderRoutes();
    $("#wh-destinations").innerHTML = "<thead><tr><th>Заявка</th><th>Склад выдачи</th></tr></thead><tbody>" +
      getState().requests.map(r => {
        const assigned = draft.destinations[r.id];
        return `<tr><td>${esc(r.id)}</td><td><select data-dest="${esc(r.id)}" aria-label="Склад выдачи ${esc(r.id)}">
          <option value="">По умолчанию · ${esc(main)}</option>${options(assigned)}</select></td></tr>`;
      }).join("") + "</tbody>";
  }

  function renderRoutes() {
    $("#wh-routes").innerHTML = draft.routes.length ? draft.routes.map((route, i) =>
      `<div class="wh-route"><span>${esc(route.from)} → ${esc(route.to)} · ${route.minutes} мин</span>
        <button class="link" data-remove-route="${i}">Удалить</button></div>`).join("") :
      '<p class="muted">Маршрутов пока нет. Для доставки нужен прямой маршрут до склада выдачи.</p>';
  }

  function rebalance(code) {
    const main = draft.default_warehouse;
    const rest = names().filter(name => name !== main)
      .reduce((left, name) => left - amount(draft.warehouses[name], code), getState().stock[code]);
    draft.warehouses[main][code] = rest;
    return rest;
  }

  $("#btn-warehouses").onclick = () => {
    edit(getState().warehouse_config);
    $("#wh-name").value = "";
    dialog.showModal();
  };
  $("#wh-close").onclick = () => dialog.close();
  $("#wh-add").onclick = () => {
    const name = $("#wh-name").value.trim();
    if (!name || Object.hasOwn(draft.warehouses, name)) return showError("Введите новое название склада");
    draft.warehouses[name] = Object.create(null);
    $("#wh-name").value = "";
    showError();
    render();
  };
  $("#wh-quantities").oninput = (e) => {
    const { wh, code } = e.target.dataset;
    if (!wh) return;
    const qty = e.target.valueAsNumber;
    draft.warehouses[wh][code] = qty;
    const left = rebalance(code);
    e.target.closest("tr").querySelector("[data-remainder]").textContent = Number.isFinite(left) ? left : "—";
    showError(left < 0 ? `${code}: распределено больше, чем есть в основном файле` : "");
  };
  $("#wh-quantities").onclick = (e) => {
    const name = e.target.closest("[data-remove-wh]")?.dataset.removeWh;
    if (!name) return;
    delete draft.warehouses[name];
    draft.routes = draft.routes.filter(route => route.from !== name && route.to !== name);
    for (const [id, dest] of Object.entries(draft.destinations)) {
      if (dest === name) delete draft.destinations[id];
    }
    Object.keys(getState().stock).forEach(rebalance);
    showError();
    render();
  };
  $("#wh-default").onchange = (e) => {
    draft.default_warehouse = e.target.value;
    render();
  };
  $("#wh-destinations").onchange = (e) => {
    const id = e.target.dataset.dest;
    if (e.target.value) draft.destinations[id] = e.target.value;
    else delete draft.destinations[id];
  };
  $("#wh-add-route").onclick = () => {
    const from = $("#wh-from").value, to = $("#wh-to").value, minutes = $("#wh-minutes").valueAsNumber;
    if (from === to) return showError("Выберите два разных склада");
    if (!Number.isInteger(minutes) || minutes < 1) return showError("Укажите целое положительное время доставки");
    if (draft.routes.some(r => r.from === from && r.to === to)) return showError("Такой маршрут уже есть");
    draft.routes.push({ from, to, minutes });
    showError();
    renderRoutes();
  };
  $("#wh-routes").onclick = (e) => {
    const button = e.target.closest("[data-remove-route]");
    if (button) { draft.routes.splice(Number(button.dataset.removeRoute), 1); renderRoutes(); }
  };

  const post = (url, body) => api(url, { method: "POST", headers: { "Content-Type": "application/json" }, body });
  async function run(action) {
    if (dialog.inert) return;
    dialog.inert = true;
    showError();
    try { await action(); } catch (e) { showError(e.message); }
    finally { dialog.inert = false; }
  }
  dialog.addEventListener("cancel", e => { if (dialog.inert) e.preventDefault(); });
  $("#wh-import").onclick = () => $("#wh-file").click();
  $("#wh-file").onchange = e => {
    const file = e.target.files[0];
    e.target.value = "";
    if (file) run(async () => edit(await post("/api/warehouses/validate", await file.text())));
  };
  $("#wh-download").onclick = () => run(async () => {
    const config = await post("/api/warehouses/validate", JSON.stringify(draft));
    const link = document.createElement("a");
    const url = URL.createObjectURL(new Blob([JSON.stringify(config, null, 2)], { type: "application/json" }));
    link.href = url;
    link.download = "warehouses.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  $("#wh-apply").onclick = () => run(async () => {
    const state = await post("/api/warehouses", JSON.stringify(draft));
    dialog.close();
    onApply(state);
  });
}
