const $ = (sel) => document.querySelector(sel);
const esc = (v) =>
  String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function api(path) {
  const res = await fetch(path);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || "Request failed.");
  return data;
}

/* ---------- searchable dropdown ---------- */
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
  function select(item) {
    combo.selected = item;
    input.value = item.label;
    list.hidden = true;
    onChange?.(item);
  }

  input.addEventListener("focus", () => render(combo.selected ? "" : input.value));
  input.addEventListener("input", () => {
    if (combo.selected) { combo.selected = null; onChange?.(null); }
    render(input.value);
  });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      const first = list.querySelector("li[data-id]");
      if (first) select(combo.items.find((i) => String(i.id) === first.dataset.id));
    } else if (e.key === "Escape") {
      list.hidden = true;
    }
  });
  list.addEventListener("mousedown", (e) => {
    const li = e.target.closest("li[data-id]");
    if (li) { e.preventDefault(); select(combo.items.find((i) => String(i.id) === li.dataset.id)); }
  });
  input.addEventListener("blur", () => { list.hidden = true; });

  combo.setItems = (items) => { combo.items = items; };
  return combo;
}

/* ---------- rendering helpers ---------- */
function setStatus(msg, isError = false) {
  const el = $("#status");
  el.textContent = msg;
  el.classList.toggle("error", isError);
}

const tableStore = new Map();   // table id -> { columns, rows, rowIdKey, sortCol, sortDir }
let tableSeq = 0;

function setResults(title, html) {
  $("#resultsTitle").textContent = title;
  $("#results").innerHTML = html;
  // Forget tables that are no longer on the page.
  for (const id of [...tableStore.keys()]) {
    if (!document.querySelector(`[data-tid="${id}"]`)) tableStore.delete(id);
  }
}

const isNum = (v) =>
  typeof v === "number" || (typeof v === "string" && v.trim() !== "" && Number.isFinite(Number(v)));

/* The value a column is sorted by. Blank values and "-" count as missing. */
function sortValue(col, row) {
  let v;
  if (col.sort) v = col.sort(row);
  else if ((col.label === "Name" || col.label === "Player") && row.last_name) {
    v = `${row.last_name} ${row.first_name}`;           // sort people by last name
  } else {
    v = col.key ? row[col.key] : col.get(row);
  }
  return v === undefined || v === null || v === "" || v === "-" ? null : v;
}

function compareValues(a, b) {
  if (isNum(a) && isNum(b)) return Number(a) - Number(b);
  return String(a).localeCompare(String(b), undefined, { numeric: true, sensitivity: "base" });
}

function sortedRows(cfg) {
  if (cfg.sortCol === null) return cfg.rows;            // original (server) order
  const col = cfg.columns[cfg.sortCol];
  const dir = cfg.sortDir === "desc" ? -1 : 1;
  return cfg.rows
    .map((row, i) => ({ row, i, v: sortValue(col, row) }))
    .sort((x, y) => {
      if (x.v === null || y.v === null) {               // missing values always last
        return x.v === y.v ? x.i - y.i : x.v === null ? 1 : -1;
      }
      return compareValues(x.v, y.v) * dir || x.i - y.i;
    })
    .map((o) => o.row);
}

function tableInner(cfg) {
  const head = cfg.columns
    .map((c, i) => {
      const active = cfg.sortCol === i;
      const arrow = active ? (cfg.sortDir === "asc" ? " ▲" : " ▼") : "";
      const aria = active ? (cfg.sortDir === "asc" ? "ascending" : "descending") : "none";
      return `<th class="sortable${active ? " sorted" : ""}" data-col="${i}" tabindex="0" ` +
        `aria-sort="${aria}" title="Sort by ${esc(c.label)}">${esc(c.label)}<span class="arrow">${arrow}</span></th>`;
    })
    .join("");
  const body = sortedRows(cfg)
    .map((r) => {
      const attr = cfg.rowIdKey ? ` class="clickable" data-player="${esc(r[cfg.rowIdKey])}"` : "";
      return `<tr${attr}>${cfg.columns.map((c) => `<td>${esc(c.get ? c.get(r) : r[c.key])}</td>`).join("")}</tr>`;
    })
    .join("");
  return `<table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
}

function table(columns, rows, rowIdKey) {
  if (!rows.length) return `<p class="hint">No results.</p>`;
  const id = `t${++tableSeq}`;
  const cfg = { columns, rows, rowIdKey, sortCol: null, sortDir: "asc" };
  tableStore.set(id, cfg);
  return `<div class="table-wrap" data-tid="${id}">${tableInner(cfg)}</div>`;
}

function sortBy(th) {
  const wrap = th.closest(".table-wrap");
  const cfg = tableStore.get(wrap?.dataset.tid);
  if (!cfg) return;
  const col = Number(th.dataset.col);
  if (cfg.sortCol === col) {
    cfg.sortDir = cfg.sortDir === "asc" ? "desc" : "asc";
  } else {
    cfg.sortCol = col;
    const first = cfg.rows.map((r) => sortValue(cfg.columns[col], r)).find((v) => v !== null);
    cfg.sortDir = first !== undefined && isNum(first) ? "desc" : "asc";
  }
  wrap.innerHTML = tableInner(cfg);
  wrap.querySelector(`th[data-col="${col}"]`)?.focus();   // keep keyboard focus on the header
}

function detailGrid(pairs) {
  return `<div class="detail-grid">${pairs
    .map(([k, v]) => `<div><small>${esc(k)}</small>${esc(v ?? "N/A")}</div>`)
    .join("")}</div>`;
}
function heightText(cm) {
  if (!cm) return "N/A";
  const inches = Math.round(cm / 2.54);
  return `${cm} cm (${Math.floor(inches / 12)}'${inches % 12}")`;
}
const year = (d) => (d ? String(d).slice(0, 4) : "");
const avg = (v) => (v == null ? "-" : Number(v).toFixed(1));
const playerCols = [
  { label: "#", get: (p) => p.jersey_number ?? "-" },
  { label: "Name", get: (p) => `${p.first_name} ${p.last_name}` },
  { label: "Pos", key: "position" },
  { label: "GP", get: (p) => p.games_played ?? "-" },
  { label: "PPG", get: (p) => avg(p.ppg) },
  { label: "RPG", get: (p) => avg(p.rpg) },
  { label: "APG", get: (p) => avg(p.apg) },
  { label: "Height", get: (p) => heightText(p.height_cm) },
  { label: "Country", key: "country" },
  { label: "With team since", get: (p) => year(p.since) },
];

/* ---------- state ---------- */
let teams = [];
let selectedTeam = null;
const teamLabel = (t) => `${t.city} ${t.name} (${t.abbreviation})`;

const teamCombo = createCombo($("#teamCombo"), "Search teams, e.g. Bulls, CHI, Chicago...", (item) => {
  selectedTeam = item;
  ["#btnDetails", "#btnRoster", "#btnAlumni", "#btnDivision"].forEach((s) => ($(s).disabled = !item));
});

/* ---------- actions ---------- */
async function run(fn) {
  try {
    setStatus("Loading...");
    await fn();
    setStatus("");
  } catch (err) {
    setStatus(err.message, true);
  }
}

function showTeamDetails() {
  return run(async () => {
    const t = await api(`/api/teams/${selectedTeam.id}`);
    setResults(
      `${t.city} ${t.name}`,
      detailGrid([
        ["Abbreviation", t.abbreviation],
        ["Division", t.division_name],
        ["Franchise", t.franchise_name],
        ["Founded", t.founded_year],
        ["Current players in database", t.player_count],
        ["All-time players in database", t.alltime_count],
        ["Status", t.is_active ? "Active" : "Inactive"],
      ])
    );
  });
}

function showRoster() {
  return run(async () => {
    const players = await api(`/api/teams/${selectedTeam.id}/players`);
    setResults(`${selectedTeam.label} current roster (${players.length})`, table(playerCols, players, "player_id"));
  });
}

function showAlumni() {
  return run(async () => {
    const rows = await api(`/api/teams/${selectedTeam.id}/alumni`);
    setResults(
      `${selectedTeam.label} all-time players (${rows.length})`,
      table(
        [
          { label: "Name", get: (p) => `${p.first_name} ${p.last_name}` },
          { label: "Pos", key: "position" },
          { label: "Country", key: "country" },
          { label: "From", get: (p) => year(p.first_start) },
          { label: "To", get: (p) => (Number(p.is_current) ? "Present" : year(p.last_end)) },
        ],
        rows,
        "player_id"
      )
    );
  });
}

function showDivision() {
  return run(async () => {
    const t = teams.find((x) => x.team_id === selectedTeam.id);
    const divs = await api("/api/divisions");
    const div = divs.find((d) => d.name === t.division_name);
    const rows = await api(`/api/divisions/${div.division_id}/teams`);
    setResults(
      `${div.name} division`,
      table(
        [
          { label: "Abbr", key: "abbreviation" },
          { label: "Team", get: (r) => `${r.city} ${r.name}` },
          { label: "Active", get: (r) => (r.is_active ? "Yes" : "No") },
        ],
        rows
      )
    );
  });
}

function showAllTeams() {
  setResults(
    `All teams (${teams.length})`,
    table(
      [
        { label: "Abbr", key: "abbreviation" },
        { label: "Team", get: (r) => `${r.city} ${r.name}` },
        { label: "Division", key: "division_name" },
        { label: "Active", get: (r) => (r.is_active ? "Yes" : "No") },
      ],
      teams
    )
  );
}

function searchPlayers() {
  return run(async () => {
    const q = encodeURIComponent($("#playerQuery").value.trim());
    const pos = encodeURIComponent($("#playerPos").value);
    const rows = await api(`/api/players?q=${q}&position=${pos}`);
    setResults(
      `Players (${rows.length}${rows.length === 100 ? "+" : ""})`,
      table(
        [
          { label: "Name", get: (p) => `${p.first_name} ${p.last_name}` },
          { label: "Team", get: (p) => p.team_abbr ?? "-" },
          { label: "Pos", key: "position" },
          { label: "#", get: (p) => p.jersey_number ?? "-" },
          { label: "PPG", get: (p) => avg(p.ppg) },
          { label: "RPG", get: (p) => avg(p.rpg) },
          { label: "APG", get: (p) => avg(p.apg) },
          { label: "Country", key: "country" },
        ],
        rows,
        "player_id"
      )
    );
  });
}

function showPlayer(id) {
  return run(async () => {
    const [p, history] = await Promise.all([
      api(`/api/players/${id}`),
      api(`/api/players/${id}/history`),
    ]);
    const historyHtml = history.length
      ? table(
          [
            { label: "Team", get: (h) => `${h.team_name} (${h.abbreviation})` },
            { label: "From", key: "start_date" },
            { label: "To", get: (h) => h.end_date ?? "Present" },
            { label: "#", get: (h) => h.jersey_number ?? "-" },
            { label: "Type", key: "roster_type" },
            { label: "How it ended", get: (h) => h.end_reason ?? "-" },
          ],
          history
        )
      : `<p class="hint">No team history recorded.</p>`;

    const season = p.stats_season ? ` (${p.stats_season})` : "";
    setResults(
      `${p.first_name} ${p.last_name}`,
      detailGrid([
        [`PPG${season}`, p.ppg == null ? "No games yet" : avg(p.ppg)],
        ["RPG", avg(p.rpg)],
        ["APG", avg(p.apg)],
        ["Games played", p.games_played ?? "-"],
        ["Current team", p.team_name ?? "Free agent"],
        ["Position", p.position],
        ["Jersey", p.jersey_number],
        ["Height", heightText(p.height_cm)],
        ["Weight", p.weight_kg ? `${p.weight_kg} kg` : null],
        ["Born", p.birth_date],
        ["Country", p.country],
        ["Draft", p.draft_year ? `${p.draft_year}, round ${p.draft_round}, pick ${p.draft_pick}` : "Undrafted"],
        ["Status", p.is_active ? "Active" : "Inactive"],
      ]) + `<h3 style="margin:18px 0 8px;font-size:1rem">Career history</h3>` + historyHtml
    );
  });
}

/* ---------- overlap finder ---------- */
const overlapCombos = [];
function addOverlapCombo() {
  if (overlapCombos.length >= 5) return;
  const wrap = document.createElement("div");
  wrap.className = "combo-row";
  const holder = document.createElement("div");
  wrap.appendChild(holder);
  const combo = createCombo(holder, `Team ${overlapCombos.length + 1}`);
  combo.setItems(teams.map((t) => ({ id: t.team_id, label: teamLabel(t) })));
  combo.row = wrap;
  if (overlapCombos.length >= 2) {
    const rm = document.createElement("button");
    rm.className = "secondary";
    rm.textContent = "Remove";
    rm.onclick = () => {
      overlapCombos.splice(overlapCombos.indexOf(combo), 1);
      wrap.remove();
      $("#btnAddTeam").disabled = false;
    };
    wrap.appendChild(rm);
  }
  overlapCombos.push(combo);
  $("#overlapCombos").appendChild(wrap);
  $("#btnAddTeam").disabled = overlapCombos.length >= 5;
}

function findOverlap() {
  return run(async () => {
    const chosen = overlapCombos.map((c) => c.selected).filter(Boolean);
    const ids = [...new Set(chosen.map((c) => c.id))];
    if (ids.length < 2) throw new Error("Pick at least 2 different teams.");
    const rows = await api(`/api/overlap?teams=${ids.join(",")}`);
    const names = chosen.map((c) => c.label.match(/\((.*)\)/)?.[1] ?? c.label).join(" + ");
    setResults(
      `${names}: ${rows.length} player(s)`,
      rows.length
        ? table(
            [
              { label: "Player", get: (p) => `${p.first_name} ${p.last_name}` },
              { label: "Teams", key: "teams" },
            ],
            rows,
            "player_id"
          )
        : `<p class="hint">No players in the database played for all of those teams.</p>`
    );
  });
}

/* ---------- wire up ---------- */
$("#btnDetails").onclick = showTeamDetails;
$("#btnRoster").onclick = showRoster;
$("#btnAlumni").onclick = showAlumni;
$("#btnDivision").onclick = showDivision;
$("#btnAllTeams").onclick = showAllTeams;
$("#btnPlayers").onclick = searchPlayers;
$("#playerQuery").addEventListener("keydown", (e) => { if (e.key === "Enter") searchPlayers(); });
$("#btnAddTeam").onclick = addOverlapCombo;
$("#btnOverlap").onclick = findOverlap;
$("#results").addEventListener("click", (e) => {
  const th = e.target.closest("th.sortable");
  if (th) { sortBy(th); return; }
  const tr = e.target.closest("tr[data-player]");
  if (tr) showPlayer(tr.dataset.player);
});
$("#results").addEventListener("keydown", (e) => {
  if ((e.key === "Enter" || e.key === " ") && e.target.matches("th.sortable")) {
    e.preventDefault();
    sortBy(e.target);
  }
});

(async function init() {
  try {
    teams = await api("/api/teams");
    teamCombo.setItems(teams.map((t) => ({ id: t.team_id, label: teamLabel(t) })));
    addOverlapCombo();
    addOverlapCombo();
  } catch (err) {
    setStatus("Could not load teams: " + err.message, true);
  }
})();
