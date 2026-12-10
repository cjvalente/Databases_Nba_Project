/* ============================ core helpers ============================ */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (v) =>
  String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };

async function api(path, method = "GET", body) {
  const res = await fetch(path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.error || "Request failed.");
    err.status = res.status;
    throw err;
  }
  return data;
}

const state = { user: null, season: "", teams: [], teamId: null, teamTab: "roster", chartStat: "ppg",
  view: "teams", compare: [], drawer: null };
const views = {};
const teamLabel = (t) => `${t.city} ${t.name} (${t.abbreviation})`;
const teamById = (id) => state.teams.find((t) => t.team_id === Number(id));
const teamItems = () => state.teams.map((t) => ({ id: t.team_id, label: teamLabel(t) }));
const isAdmin = () => state.user?.role === "admin";

const heightText = (cm) => {
  if (!cm) return "N/A";
  const inches = Math.round(cm / 2.54);
  return `${Math.round(cm)} cm (${Math.floor(inches / 12)}'${inches % 12}")`;
};
const year = (d) => (d ? String(d).slice(0, 4) : "");
const avg = (v) => (v == null ? "-" : Number(v).toFixed(1));
const fullName = (p) => `${p.first_name} ${p.last_name}`;

function setStatus(msg, isError = false, ok = false) {
  const el = $("#status");
  el.textContent = msg;
  el.classList.toggle("error", isError);
  el.classList.toggle("ok", ok);
}
async function run(fn) {
  try {
    setStatus("Loading...");
    await fn();
    setStatus("");
  } catch (err) {
    setStatus(err.message, true);
  }
}

/* ============================ searchable dropdown ============================ */
function createCombo(root, placeholder, onChange) {
  root.classList.add("combo");
  root.innerHTML = `<input type="text" placeholder="${esc(placeholder)}" autocomplete="off"><ul class="combo-list" hidden></ul>`;
  const input = root.querySelector("input");
  const list = root.querySelector("ul");
  const combo = { items: [], selected: null };

  function render(filter) {
    const f = filter.toLowerCase();
    const matches = combo.items.filter((i) => i.label.toLowerCase().includes(f));
    list.innerHTML = matches.length
      ? matches.map((i) => `<li data-id="${esc(i.id)}">${esc(i.label)}</li>`).join("")
      : `<li class="empty">No matches</li>`;
    list.hidden = false;
  }
  function select(item, silent) {
    combo.selected = item;
    input.value = item.label;
    list.hidden = true;
    if (!silent) onChange?.(item);
  }
  input.addEventListener("focus", () => render(combo.selected ? "" : input.value));
  input.addEventListener("input", () => {
    if (combo.selected) { combo.selected = null; onChange?.(null); }
    render(input.value);
  });
  input.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      const first = list.querySelector("li[data-id]");
      if (first) select(combo.items.find((i) => String(i.id) === first.dataset.id));
    } else if (ev.key === "Escape") list.hidden = true;
  });
  list.addEventListener("mousedown", (ev) => {
    const li = ev.target.closest("li[data-id]");
    if (li) { ev.preventDefault(); select(combo.items.find((i) => String(i.id) === li.dataset.id)); }
  });
  input.addEventListener("blur", () => { list.hidden = true; });

  combo.setItems = (items) => { combo.items = items; };
  combo.set = (item, silent) => select(item, silent);
  return combo;
}

/* ============================ sortable tables ============================ */
const tableStore = new Map();
let tableSeq = 0;
const isNum = (v) =>
  typeof v === "number" || (typeof v === "string" && v.trim() !== "" && Number.isFinite(Number(v)));

function gcTables() {
  for (const id of [...tableStore.keys()]) {
    if (!document.querySelector(`[data-tid="${id}"]`)) tableStore.delete(id);
  }
}
function setContent(html) {
  $("#content").innerHTML = html;
  gcTables();
}

function sortValue(col, row) {
  let v;
  if (col.sort) v = col.sort(row);
  else if ((col.label === "Name" || col.label === "Player") && row.last_name) v = `${row.last_name} ${row.first_name}`;
  else v = col.key ? row[col.key] : col.get(row);
  return v === undefined || v === null || v === "" || v === "-" ? null : v;
}
function compareValues(a, b) {
  if (isNum(a) && isNum(b)) return Number(a) - Number(b);
  return String(a).localeCompare(String(b), undefined, { numeric: true, sensitivity: "base" });
}
function sortedRows(cfg) {
  if (cfg.sortCol === null) return cfg.rows;
  const col = cfg.columns[cfg.sortCol];
  const dir = cfg.sortDir === "desc" ? -1 : 1;
  return cfg.rows
    .map((row, i) => ({ row, i, v: sortValue(col, row) }))
    .sort((x, y) => {
      if (x.v === null || y.v === null) return x.v === y.v ? x.i - y.i : x.v === null ? 1 : -1;
      return compareValues(x.v, y.v) * dir || x.i - y.i;
    })
    .map((o) => o.row);
}
function tableInner(cfg) {
  const head = cfg.columns.map((c, i) => {
    if (c.nosort) return `<th></th>`;
    const active = cfg.sortCol === i;
    const arrow = active ? (cfg.sortDir === "asc" ? " ▲" : " ▼") : "";
    const aria = active ? (cfg.sortDir === "asc" ? "ascending" : "descending") : "none";
    return `<th class="sortable${active ? " sorted" : ""}" data-col="${i}" tabindex="0" aria-sort="${aria}" ` +
      `title="Sort by ${esc(c.label)}">${esc(c.label)}<span class="arrow">${arrow}</span></th>`;
  }).join("");
  const body = sortedRows(cfg).map((r) =>
    `<tr${cfg.rowAttr ? cfg.rowAttr(r) : ""}>${cfg.columns.map((c) =>
      `<td>${c.html ? c.get(r) : esc(c.get ? c.get(r) : r[c.key])}</td>`).join("")}</tr>`).join("");
  return `<table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
}
function table(columns, rows, rowAttr) {
  if (!rows.length) return `<p class="hint">No results.</p>`;
  const id = `t${++tableSeq}`;
  tableStore.set(id, { columns, rows, rowAttr, sortCol: null, sortDir: "asc" });
  return `<div class="table-wrap" data-tid="${id}">${tableInner(tableStore.get(id))}</div>`;
}
function sortBy(th) {
  const wrap = th.closest(".table-wrap");
  const cfg = tableStore.get(wrap?.dataset.tid);
  if (!cfg) return;
  const col = Number(th.dataset.col);
  if (cfg.sortCol === col) cfg.sortDir = cfg.sortDir === "asc" ? "desc" : "asc";
  else {
    cfg.sortCol = col;
    const first = cfg.rows.map((r) => sortValue(cfg.columns[col], r)).find((v) => v !== null);
    cfg.sortDir = first !== undefined && isNum(first) ? "desc" : "asc";
  }
  wrap.innerHTML = tableInner(cfg);
  wrap.querySelector(`th[data-col="${col}"]`)?.focus();
}

const playerAttr = (r) => ` class="clickable" data-player="${esc(r.player_id)}"`;
const teamAttr = (r) => ` class="clickable" data-team="${esc(r.team_id)}"`;
const cmpBtn = (p) =>
  `<button class="mini secondary" data-compare="${esc(p.player_id)}" data-name="${esc(fullName(p))}" title="Add to compare">+</button>`;
const cmpCol = { label: "", html: true, nosort: true, get: cmpBtn };
const detailGrid = (pairs) =>
  `<div class="detail-grid">${pairs.map(([k, v]) => `<div><small>${esc(k)}</small>${esc(v ?? "N/A")}</div>`).join("")}</div>`;

const playerCols = () => [
  { label: "#", get: (p) => p.jersey_number ?? "-" },
  { label: "Name", get: fullName },
  { label: "Pos", key: "position" },
  { label: "GP", get: (p) => p.games_played ?? "-" },
  { label: "PPG", get: (p) => avg(p.ppg) },
  { label: "RPG", get: (p) => avg(p.rpg) },
  { label: "APG", get: (p) => avg(p.apg) },
  { label: "Height", get: (p) => heightText(p.height_cm) },
  { label: "Country", key: "country" },
  { label: "Since", get: (p) => year(p.since) },
  cmpCol,
];

/* ============================ modal ============================ */
function modal(title, bodyHtml, onSubmit, submitLabel = "Save") {
  const dlg = $("#modal");
  dlg.innerHTML = `<form id="modalForm"><h3>${esc(title)}</h3>${bodyHtml}
    <div class="btn-row"><button type="submit">${esc(submitLabel)}</button>
    <button type="button" class="secondary" id="modalCancel">Cancel</button></div>
    <div id="modalMsg" class="status"></div></form>`;
  $("#modalCancel").onclick = () => dlg.close();
  $("#modalForm").onsubmit = async (ev) => {
    ev.preventDefault();
    try {
      await onSubmit(ev.target);
      dlg.close();
    } catch (err) {
      $("#modalMsg").textContent = err.message;
      $("#modalMsg").className = "status error";
    }
  };
  dlg.showModal();
}

/* ============================ auth ============================ */
function renderAuth() {
  $("#auth").innerHTML = state.user
    ? `<span class="who">${esc(state.user.username)}<em>${esc(state.user.role)}</em></span><button id="btnLogout" class="secondary">Log out</button>`
    : `<button id="btnLogin">Log in</button>`;
  $("#navAdmin").hidden = !isAdmin();
}
function openLogin() {
  const dlg = $("#modal");
  dlg.innerHTML = `<form id="loginForm"><h3>Log in</h3>
    <label>Username<input name="username" autocomplete="username" required maxlength="30"></label>
    <label>Password<input name="password" type="password" autocomplete="current-password" required maxlength="128"></label>
    <div class="btn-row"><button type="submit">Log in</button>
    <button type="button" class="secondary" id="btnRegister">Create viewer account</button>
    <button type="button" class="secondary" id="loginCancel">Cancel</button></div>
    <div id="modalMsg" class="status"></div></form>`;
  const form = $("#loginForm");
  const go = async (path) => {
    try {
      const r = await api(path, "POST", { username: form.username.value.trim(), password: form.password.value });
      state.user = r.user;
      dlg.close();
      renderAuth();
      afterAuthChange();
    } catch (err) {
      $("#modalMsg").textContent = err.message;
      $("#modalMsg").className = "status error";
    }
  };
  form.onsubmit = (ev) => { ev.preventDefault(); go("/api/login"); };
  $("#btnRegister").onclick = () => go("/api/register");
  $("#loginCancel").onclick = () => dlg.close();
  dlg.showModal();
}
function afterAuthChange() {
  if (state.view === "admin" && !isAdmin()) showView("teams");
  else showView(state.view);
  if (state.drawer) openPlayer(state.drawer.id, state.drawer.tab);
}

/* ============================ navigation ============================ */
function showView(name) {
  if (name === "admin" && !isAdmin()) name = "teams";
  state.view = name;
  $$("#nav button").forEach((b) => b.classList.toggle("active", b.dataset.view === name));
  setStatus("");
  views[name].setup();
}
function refreshView() {
  if (state.view === "teams" && state.teamId) renderTeam();
  else if (state.view === "players") loadPlayers();
  else if (state.view === "leaders") loadLeaders();
  else if (state.view === "standings") loadStandings();
}
function goTeam(id) {
  state.teamId = Number(id);
  state.teamTab = "roster";
  closeDrawer();
  showView("teams");
}

/* ============================ TEAMS view ============================ */
let teamToken = 0;
views.teams = {
  setup() {
    $("#side").innerHTML = `<h3>Find a team</h3><div id="teamCombo"></div>
      <p class="hint">Or click one:</p><div id="teamGrid" class="chip-grid"></div>`;
    const combo = createCombo($("#teamCombo"), "Search: Bulls, CHI, Chicago...", (item) => item && selectTeam(item.id));
    combo.setItems(teamItems());
    state.teamCombo = combo;
    $("#teamGrid").innerHTML = [...state.teams]
      .sort((a, b) => a.abbreviation.localeCompare(b.abbreviation))
      .map((t) => `<button class="chip" data-team="${t.team_id}" title="${esc(t.city + " " + t.name)}">${esc(t.abbreviation)}</button>`)
      .join("");
    $("#teamGrid").onclick = (ev) => {
      const b = ev.target.closest("[data-team]");
      if (b) selectTeam(b.dataset.team);
    };
    if (state.teamId) selectTeam(state.teamId);
    else showAllTeams();
  },
};
function showAllTeams() {
  setContent(`<div class="page-head"><h2>All teams</h2><span class="count">Pick one on the left or click a row</span></div>` +
    table([
      { label: "Abbr", key: "abbreviation" },
      { label: "Team", get: (t) => `${t.city} ${t.name}` },
      { label: "Division", key: "division_name" },
    ], state.teams, teamAttr));
}
function selectTeam(id) {
  state.teamId = Number(id);
  $$("#teamGrid .chip").forEach((c) => c.classList.toggle("active", c.dataset.team === String(id)));
  const t = teamById(id);
  if (t && state.teamCombo) state.teamCombo.set({ id: t.team_id, label: teamLabel(t) }, true);
  renderTeam();
}
async function renderTeam() {
  const token = ++teamToken;
  const id = state.teamId, tab = state.teamTab, t = teamById(id);
  if (!t) return;
  await run(async () => {
    const detail = await api(`/api/teams/${id}`);
    let body = "";
    if (tab === "roster") {
      const rows = await api(`/api/teams/${id}/players`);
      body = table(playerCols(), rows, playerAttr);
    } else if (tab === "details") {
      body = detailGrid([
        ["Abbreviation", detail.abbreviation], ["Division", detail.division_name],
        ["Franchise", detail.franchise_name], ["Founded", detail.founded_year],
        ["Current players", detail.player_count], ["All-time players in database", detail.alltime_count],
        ["Record this season", detail.games ? `${detail.wins}-${detail.losses}` : "No games loaded"],
        ["Status", detail.is_active ? "Active" : "Inactive"],
      ]);
    } else if (tab === "games") {
      const rows = await api(`/api/teams/${id}/games?limit=20`);
      body = rows.length
        ? table([
            { label: "Date", key: "game_date" },
            { label: "Opponent", get: (g) => `${g.side === "home" ? "vs" : "@"} ${g.opp}` },
            { label: "Result", html: true, sort: (g) => g.pts_for - g.pts_against,
              get: (g) => { const win = g.pts_for > g.pts_against;
                return `<span class="${win ? "w" : "l"}">${win ? "W" : "L"}</span> ${esc(g.pts_for)}-${esc(g.pts_against)}`; } },
            { label: "Margin", get: (g) => g.pts_for - g.pts_against },
          ], rows)
        : `<p class="hint">No games loaded yet. Run <code>python load_games.py</code>.</p>`;
    } else if (tab === "chart") {
      const rows = await api(`/api/teams/${id}/players`);
      const stat = state.chartStat;
      const items = rows.filter((r) => r[stat] != null).sort((a, b) => b[stat] - a[stat]).slice(0, 12)
        .map((r) => ({ label: fullName(r), value: Number(r[stat]), text: avg(r[stat]) }));
      body = `<div class="seg">${["ppg", "rpg", "apg"].map((s) =>
        `<button data-stat="${s}" class="${s === stat ? "active" : ""}">${s.toUpperCase()}</button>`).join("")}</div>` +
        Charts.bar(items, { title: `${t.name} ${stat.toUpperCase()}` });
    } else {
      const rows = await api(`/api/teams/${id}/alumni`);
      body = table([
        { label: "Name", get: fullName }, { label: "Pos", key: "position" }, { label: "Country", key: "country" },
        { label: "From", get: (p) => year(p.first_start) },
        { label: "To", get: (p) => (Number(p.is_current) ? "Present" : year(p.last_end)) },
      ], rows, playerAttr);
    }
    if (token !== teamToken) return;
    const tabs = [["roster", "Roster"], ["details", "Details"], ["games", "Games"], ["chart", "Chart"], ["alumni", "All-time"]];
    setContent(
      `<div class="page-head"><h2>${esc(t.city)} ${esc(t.name)}</h2>` +
      (detail.games ? `<span class="record">${detail.wins}-${detail.losses}</span>` : "") + `</div>` +
      `<div class="tabs">${tabs.map(([k, l]) => `<button data-teamtab="${k}" class="${k === tab ? "active" : ""}">${l}</button>`).join("")}</div>` +
      body);
  });
}

/* ============================ PLAYERS view ============================ */
let playerToken = 0;
views.players = {
  setup() {
    $("#side").innerHTML = `<h3>Find players</h3>
      <input id="pq" type="search" placeholder="Type a name..." maxlength="60" autocomplete="off">
      <select id="ppos"><option value="">Any position</option>
        <option>PG</option><option>SG</option><option>SF</option><option>PF</option><option>C</option></select>
      <p class="hint">Results update as you type. Click a row for the full profile, or + to compare.</p>`;
    $("#pq").oninput = debounce(loadPlayers, 250);
    $("#ppos").onchange = loadPlayers;
    loadPlayers();
    $("#pq").focus();
  },
};
async function loadPlayers() {
  const token = ++playerToken;
  await run(async () => {
    const q = encodeURIComponent($("#pq").value.trim());
    const pos = encodeURIComponent($("#ppos").value);
    const rows = await api(`/api/players?q=${q}&position=${pos}`);
    if (token !== playerToken) return;
    setContent(`<div class="page-head"><h2>Players</h2><span class="count">${rows.length}${rows.length === 100 ? "+" : ""} found</span></div>` +
      table([
        { label: "Name", get: fullName },
        { label: "Team", get: (p) => p.team_abbr ?? "-" },
        { label: "Pos", key: "position" },
        { label: "#", get: (p) => p.jersey_number ?? "-" },
        { label: "PPG", get: (p) => avg(p.ppg) }, { label: "RPG", get: (p) => avg(p.rpg) },
        { label: "APG", get: (p) => avg(p.apg) }, { label: "Country", key: "country" }, cmpCol,
      ], rows, playerAttr));
  });
}

/* ============================ LEADERS view ============================ */
views.leaders = {
  setup() {
    $("#side").innerHTML = `<h3>League leaders</h3>
      <label>Stat<select id="lStat"><option value="ppg">Points per game</option>
        <option value="rpg">Rebounds per game</option><option value="apg">Assists per game</option></select></label>
      <label>Minimum games played<input id="lGp" type="number" min="0" max="82" value="5"></label>
      <label>Show top<select id="lN"><option>10</option><option selected>25</option><option>50</option></select></label>
      <p class="hint">Rank is computed in SQL with <code>RANK() OVER</code>, league-wide and within each team.</p>`;
    ["lStat", "lGp", "lN"].forEach((id) => ($("#" + id).onchange = loadLeaders));
    loadLeaders();
  },
};
async function loadLeaders() {
  await run(async () => {
    const stat = $("#lStat").value, gp = $("#lGp").value || 0, n = $("#lN").value;
    const rows = await api(`/api/leaders?stat=${stat}&min_gp=${gp}&limit=${n}`);
    const items = rows.slice(0, 10).map((r) => ({ label: fullName(r), value: Number(r[stat]), text: avg(r[stat]) }));
    setContent(`<div class="page-head"><h2>${stat.toUpperCase()} leaders</h2><span class="count">${state.season}</span></div>` +
      (rows.length ? Charts.bar(items, { title: `${stat} leaders` }) : "") +
      (rows.length ? table([
        { label: "Rk", get: (r) => r.league_rank },
        { label: "Player", get: fullName },
        { label: "Team", key: "team_abbr" },
        { label: "Team rk", get: (r) => r.team_rank },
        { label: "GP", get: (r) => r.games_played },
        { label: "PPG", get: (r) => avg(r.ppg) }, { label: "RPG", get: (r) => avg(r.rpg) }, { label: "APG", get: (r) => avg(r.apg) },
        cmpCol,
      ], rows, playerAttr) : `<p class="hint">No stats found. Run <code>python load_stats.py</code>, or lower the minimum games.</p>`));
  });
}

/* ============================ STANDINGS view ============================ */
views.standings = {
  setup() {
    $("#side").innerHTML = `<h3>Standings</h3>
      <label>Season<input id="sSeason" type="text" value="${esc(state.season)}" maxlength="7" pattern="\\d{4}-\\d{2}"></label>
      <button id="sGo">Load</button>
      <p class="hint">Computed in SQL from the games table: wins, losses, point differential, league rank, and division rank.</p>`;
    $("#sGo").onclick = loadStandings;
    $("#sSeason").onkeydown = (ev) => { if (ev.key === "Enter") loadStandings(); };
    loadStandings();
  },
};
async function loadStandings() {
  await run(async () => {
    const season = $("#sSeason").value.trim() || state.season;
    const rows = await api(`/api/standings?season=${encodeURIComponent(season)}`);
    if (!rows.length) {
      setContent(`<div class="page-head"><h2>Standings</h2></div><p class="hint">No games for ${esc(season)}. Run <code>python load_games.py</code>.</p>`);
      return;
    }
    const items = rows.slice(0, 15).map((r) => ({ label: r.team_name, value: Number(r.pct), text: Number(r.pct).toFixed(3).replace(/^0/, "") }));
    setContent(`<div class="page-head"><h2>Standings</h2><span class="count">${esc(season)}</span></div>` +
      Charts.bar(items, { title: "Win percentage" }) +
      table([
        { label: "Rk", get: (r) => r.league_rank },
        { label: "Team", key: "team_name" },
        { label: "W", get: (r) => r.wins }, { label: "L", get: (r) => r.losses },
        { label: "PCT", get: (r) => Number(r.pct).toFixed(3).replace(/^0/, "") },
        { label: "Diff", get: (r) => (Number(r.diff) > 0 ? "+" : "") + r.diff },
        { label: "Division", key: "division_name" }, { label: "Div rk", get: (r) => r.div_rank },
      ], rows, teamAttr));
  });
}

/* ============================ COMPARE view + tray ============================ */
function addCompare(id, name) {
  id = Number(id);
  if (state.compare.some((c) => c.id === id)) return setStatus(`${name} is already in the compare tray.`, false);
  if (state.compare.length >= 3) return setStatus("You can compare up to 3 players. Remove one first.", true);
  state.compare.push({ id, name });
  renderTray();
  setStatus(`${name} added to compare.`, false, true);
  if (state.view === "compare") { renderCompareSide(); loadCompare(); }
}
function removeCompare(id) {
  state.compare = state.compare.filter((c) => c.id !== Number(id));
  renderTray();
  if (state.view === "compare") { renderCompareSide(); loadCompare(); }
}
function renderTray() {
  const tray = $("#tray");
  tray.hidden = !state.compare.length;
  tray.innerHTML = state.compare.map((c) =>
    `<span class="pill">${esc(c.name)}<button data-rm="${c.id}" aria-label="Remove">✕</button></span>`).join("") +
    `<button id="trayGo" ${state.compare.length < 2 ? "disabled" : ""}>Compare (${state.compare.length})</button>`;
}
function renderCompareSide() {
  $("#cmpPills").innerHTML = state.compare.length
    ? state.compare.map((c) => `<span class="pill">${esc(c.name)}<button data-rm="${c.id}" aria-label="Remove">✕</button></span>`).join("")
    : `<p class="hint">No players yet.</p>`;
}
views.compare = {
  setup() {
    $("#side").innerHTML = `<h3>Compare players</h3>
      <input id="cq" type="search" placeholder="Search a player to add..." autocomplete="off" maxlength="60">
      <ul id="cSuggest" class="suggest"></ul><div id="cmpPills" class="pills"></div>
      <p class="hint">Pick 2 or 3 players. You can also use the + buttons anywhere in the app.</p>`;
    renderCompareSide();
    $("#cq").oninput = debounce(async () => {
      const q = $("#cq").value.trim();
      if (q.length < 2) { $("#cSuggest").innerHTML = ""; return; }
      try {
        const rows = (await api(`/api/players?q=${encodeURIComponent(q)}`)).slice(0, 6);
        $("#cSuggest").innerHTML = rows.map((p) =>
          `<li data-id="${p.player_id}" data-name="${esc(fullName(p))}">${esc(fullName(p))} <small>${esc(p.team_abbr ?? "FA")} ${esc(p.position ?? "")}</small></li>`).join("");
      } catch (err) { setStatus(err.message, true); }
    }, 250);
    $("#cSuggest").onclick = (ev) => {
      const li = ev.target.closest("li[data-id]");
      if (li) { addCompare(li.dataset.id, li.dataset.name); $("#cq").value = ""; $("#cSuggest").innerHTML = ""; }
    };
    $("#cmpPills").onclick = (ev) => { const b = ev.target.closest("[data-rm]"); if (b) removeCompare(b.dataset.rm); };
    loadCompare();
  },
};
async function loadCompare() {
  if (state.compare.length < 2) {
    setContent(`<div class="page-head"><h2>Compare</h2></div><p class="hint">Add at least two players to see them side by side.</p>`);
    return;
  }
  await run(async () => {
    const data = await api(`/api/compare?ids=${state.compare.map((c) => c.id).join(",")}`);
    const P = data.players;
    const path = (h) => h.history.map((s) => s.abbreviation).filter((a, i, arr) => a !== arr[i - 1]).join(" → ") || "-";
    const best = (key) => {
      const vals = P.map((x) => (x.player[key] == null ? null : Number(x.player[key])));
      const max = Math.max(...vals.filter((v) => v !== null));
      return vals.map((v) => v !== null && v === max && vals.filter((u) => u === max).length === 1);
    };
    const rows = [
      ["Team", (x) => x.player.team_abbr ?? "Free agent"],
      ["Position", (x) => x.player.position ?? "-"],
      ["Height", (x) => heightText(x.player.height_cm)],
      ["Born", (x) => x.player.birth_date ?? "-"],
      ["Country", (x) => x.player.country ?? "-"],
      ["Draft", (x) => (x.player.draft_year ? `${x.player.draft_year} R${x.player.draft_round} #${x.player.draft_pick}` : "Undrafted")],
      ["Games played", (x) => x.player.games_played ?? "-"],
      ["PPG", (x) => avg(x.player.ppg), "ppg"], ["RPG", (x) => avg(x.player.rpg), "rpg"], ["APG", (x) => avg(x.player.apg), "apg"],
      ["Teams", path],
    ];
    const head = `<tr><th></th>${P.map((x) => `<th><span class="team-link" data-player="${x.player.player_id}">${esc(fullName(x.player))}</span></th>`).join("")}</tr>`;
    const body = rows.map(([label, fn, key]) => {
      const flags = key ? best(key) : [];
      return `<tr><td>${esc(label)}</td>${P.map((x, i) => `<td class="${flags[i] ? "best" : ""}">${esc(fn(x))}</td>`).join("")}</tr>`;
    }).join("");
    const name = (id) => state.compare.find((c) => c.id === id)?.name ?? id;
    const together = data.together.map((t) => t.days > 0
      ? `<li>${esc(name(t.a))} and ${esc(name(t.b))} were teammates for about ${(t.days / 365).toFixed(1)} years (${esc(t.teams)}).</li>`
      : `<li>${esc(name(t.a))} and ${esc(name(t.b))} were never teammates in this database.</li>`).join("");
    setContent(`<div class="page-head"><h2>Comparison</h2></div>
      <div class="table-wrap"><table class="compare-table"><thead>${head}</thead><tbody>${body}</tbody></table></div>
      <h3 class="mt">Teammate history</h3><ul>${together}</ul>`);
  });
}

/* ============================ OVERLAP view ============================ */
let overlapCombos = [];
views.overlap = {
  setup() {
    $("#side").innerHTML = `<h3>Team overlap finder</h3>
      <p class="hint">Players who played for every selected team. Results appear as soon as two teams are chosen.</p>
      <div id="ovCombos"></div>
      <div class="btn-row"><button id="ovAdd" class="secondary">+ Add team</button></div>`;
    overlapCombos = [];
    addOverlapCombo(); addOverlapCombo();
    $("#ovAdd").onclick = addOverlapCombo;
    setContent(`<div class="page-head"><h2>Team overlap</h2></div><p class="hint">Choose two or more teams on the left.</p>`);
  },
};
function addOverlapCombo() {
  if (overlapCombos.length >= 5) return;
  const wrap = document.createElement("div");
  wrap.className = "combo-row";
  const holder = document.createElement("div");
  wrap.appendChild(holder);
  const combo = createCombo(holder, `Team ${overlapCombos.length + 1}`, findOverlap);
  combo.setItems(teamItems());
  if (overlapCombos.length >= 2) {
    const rm = document.createElement("button");
    rm.className = "secondary mini";
    rm.textContent = "✕";
    rm.onclick = () => { overlapCombos.splice(overlapCombos.indexOf(combo), 1); wrap.remove(); $("#ovAdd").disabled = false; findOverlap(); };
    wrap.appendChild(rm);
  }
  overlapCombos.push(combo);
  $("#ovCombos").appendChild(wrap);
  $("#ovAdd").disabled = overlapCombos.length >= 5;
}
async function findOverlap() {
  const chosen = overlapCombos.map((c) => c.selected).filter(Boolean);
  const ids = [...new Set(chosen.map((c) => c.id))];
  if (ids.length < 2) return;
  await run(async () => {
    const rows = await api(`/api/overlap?teams=${ids.join(",")}`);
    const names = chosen.map((c) => c.label.match(/\((.*)\)/)?.[1] ?? c.label).join(" + ");
    setContent(`<div class="page-head"><h2>${esc(names)}</h2><span class="count">${rows.length} player(s)</span></div>` +
      (rows.length ? table([{ label: "Player", get: fullName }, { label: "Teams", key: "teams" }, cmpCol], rows, playerAttr)
        : `<p class="hint">No players in the database played for all of those teams.</p>`));
  });
}

/* ============================ PLAYER drawer ============================ */
function closeDrawer() {
  $("#drawer").hidden = true;
  $("#scrim").hidden = true;
  state.drawer = null;
}
async function openPlayer(id, tab = "overview") {
  state.drawer = { id: Number(id), tab };
  $("#drawer").hidden = false;
  $("#scrim").hidden = false;
  $("#drawerBody").innerHTML = `<p class="hint">Loading...</p>`;
  try {
    const [p, history] = await Promise.all([api(`/api/players/${id}`), api(`/api/players/${id}/history`)]);
    if (!state.drawer || state.drawer.id !== Number(id)) return;
    Object.assign(state.drawer, { p, history });
    await renderDrawer();
  } catch (err) {
    $("#drawerBody").innerHTML = `<p class="status error">${esc(err.message)}</p>`;
  }
}
async function renderDrawer() {
  const { p, history, tab } = state.drawer;
  $("#drawerHead").innerHTML = `<h2>${esc(fullName(p))}</h2>
    <div class="hint">${p.team_id ? `<span class="team-link" data-goteam="${p.team_id}">${esc(p.team_name)}</span>` : "Free agent"}
    ${p.jersey_number != null ? ` · #${esc(p.jersey_number)}` : ""} · ${esc(p.position ?? "")}</div>
    <div class="btn-row">
      <button class="secondary mini" data-compare="${p.player_id}" data-name="${esc(fullName(p))}">+ Compare</button>
      ${isAdmin() ? `<button class="secondary mini" data-act="edit-player">Edit</button>
        <button class="secondary mini" data-act="delete-player">Delete</button>` : ""}
    </div>`;
  const tabs = [["overview", "Overview"], ["career", "Career chart"], ["history", "History"], ["teammates", "Teammates"]];
  let body = "";
  if (tab === "overview") {
    const season = p.stats_season ? ` (${p.stats_season})` : "";
    body = detailGrid([
      [`PPG${season}`, p.ppg == null ? "No games yet" : avg(p.ppg)], ["RPG", avg(p.rpg)], ["APG", avg(p.apg)],
      ["Games played", p.games_played ?? "-"], ["Height", heightText(p.height_cm)],
      ["Weight", p.weight_kg ? `${Math.round(p.weight_kg)} kg` : null], ["Born", p.birth_date], ["Country", p.country],
      ["Draft", p.draft_year ? `${p.draft_year}, round ${p.draft_round}, pick ${p.draft_pick}` : "Undrafted"],
      ["Status", p.is_active ? "Active" : "Inactive"],
    ]);
  } else if (tab === "career") {
    const rows = await api(`/api/players/${p.player_id}/seasons`);
    body = rows.length > 1
      ? Charts.line([
          { name: "PPG", values: rows.map((r) => Number(r.ppg)) },
          { name: "RPG", values: rows.map((r) => Number(r.rpg)) },
          { name: "APG", values: rows.map((r) => Number(r.apg)) },
        ], rows.map((r) => r.season), { title: "Career per-game averages" }) +
        table([{ label: "Season", key: "season" }, { label: "GP", key: "games_played" },
          { label: "PPG", get: (r) => avg(r.ppg) }, { label: "RPG", get: (r) => avg(r.rpg) }, { label: "APG", get: (r) => avg(r.apg) }], rows)
      : `<p class="hint">Only ${rows.length} season on file. Run <code>python load_stats.py --career</code> to load past seasons.</p>`;
  } else if (tab === "history") {
    const cols = [
      { label: "Team", get: (h) => `${h.team_name} (${h.abbreviation})` },
      { label: "From", key: "start_date" }, { label: "To", get: (h) => h.end_date ?? "Present" },
      { label: "#", get: (h) => h.jersey_number ?? "-" }, { label: "How it ended", get: (h) => h.end_reason ?? "-" },
    ];
    if (isAdmin()) cols.push({ label: "", html: true, nosort: true, get: (h) =>
      `<button class="mini secondary" data-act="edit-stint" data-aid="${h.assignment_id}">Edit</button> ` +
      `<button class="mini secondary" data-act="delete-stint" data-aid="${h.assignment_id}">✕</button>` });
    body = (isAdmin() ? `<div class="btn-row" style="margin:0 0 10px"><button class="mini" data-act="add-stint">+ Add stint</button></div>` : "") +
      (history.length ? table(cols, history) : `<p class="hint">No team history recorded.</p>`);
  } else {
    const rows = await api(`/api/players/${p.player_id}/teammates`);
    body = `<p class="hint">Players who were on the same team at the same time.</p>` + (rows.length
      ? table([{ label: "Name", get: fullName }, { label: "Pos", key: "position" }, { label: "Teams", key: "teams" },
          { label: "Years together", get: (r) => (r.days_together / 365).toFixed(1) }], rows, playerAttr)
      : `<p class="hint">No teammates found.</p>`);
  }
  if (!state.drawer || state.drawer.p !== p) return;
  $("#drawerBody").innerHTML = `<div class="tabs">${tabs.map(([k, l]) =>
    `<button data-dtab="${k}" class="${k === tab ? "active" : ""}">${l}</button>`).join("")}</div>${body}`;
  gcTables();
}

/* ============================ event wiring ============================ */
$("#nav").addEventListener("click", (ev) => { const b = ev.target.closest("button[data-view]"); if (b) showView(b.dataset.view); });
$("#auth").addEventListener("click", async (ev) => {
  if (ev.target.id === "btnLogin") openLogin();
  if (ev.target.id === "btnLogout") {
    await api("/api/logout", "POST").catch(() => {});
    state.user = null;
    renderAuth();
    afterAuthChange();
  }
});

function handleClicks(ev) {
  const th = ev.target.closest("th.sortable");
  if (th) return sortBy(th);
  const cmp = ev.target.closest("[data-compare]");
  if (cmp) return addCompare(cmp.dataset.compare, cmp.dataset.name);
  const rm = ev.target.closest("[data-rm]");
  if (rm) return removeCompare(rm.dataset.rm);
  const tt = ev.target.closest("[data-teamtab]");
  if (tt) { state.teamTab = tt.dataset.teamtab; return renderTeam(); }
  const st = ev.target.closest("[data-stat]");
  if (st) { state.chartStat = st.dataset.stat; return renderTeam(); }
  const dt = ev.target.closest("[data-dtab]");
  if (dt && state.drawer) { state.drawer.tab = dt.dataset.dtab; return renderDrawer(); }
  const gt = ev.target.closest("[data-goteam]");
  if (gt) return goTeam(gt.dataset.goteam);
  const act = ev.target.closest("[data-act]");
  if (act && window.Admin) return Admin.handle(act.dataset.act, act.dataset.aid);
  const pr = ev.target.closest("[data-player]");
  if (pr) return openPlayer(pr.dataset.player);
  const tr = ev.target.closest("tr[data-team]");
  if (tr) return goTeam(tr.dataset.team);
}
$("#content").addEventListener("click", handleClicks);
$("#drawer").addEventListener("click", handleClicks);
$("#tray").addEventListener("click", (ev) => {
  if (ev.target.id === "trayGo") showView("compare");
  else handleClicks(ev);
});
$("#drawerClose").onclick = closeDrawer;
$("#scrim").onclick = closeDrawer;
document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape" && state.drawer && !$("#modal").open) closeDrawer();
  if ((ev.key === "Enter" || ev.key === " ") && ev.target.matches?.("th.sortable")) { ev.preventDefault(); sortBy(ev.target); }
});

(async function init() {
  try {
    const me = await api("/api/me");
    state.user = me.user;
    state.season = me.season;
    renderAuth();
    state.teams = await api("/api/teams");
    showView("teams");
  } catch (err) {
    setStatus("Could not load the app: " + err.message, true);
  }
})();
