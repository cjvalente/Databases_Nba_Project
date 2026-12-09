/* Transactions UI. Reuses globals from app.js: $, esc, api, createCombo, teams, teamLabel. */
let adminKey = "";

const todayStr = () => new Date().toISOString().slice(0, 10);
const teamItems = () => teams.map((t) => ({ id: t.team_id, label: teamLabel(t) }));
const val = (sel) => $(sel).value.trim();
const num = (sel) => {
  const v = val(sel);
  return v === "" ? null : Number(v);
};

function setTx(msg, isError = false, ok = false) {
  const el = $("#txMsg");
  el.textContent = msg;
  el.classList.toggle("error", isError);
  el.classList.toggle("ok", ok);
}

async function ensureTeams() {
  if (!teams.length) teams = await api("/api/teams");
}

async function apiPost(path, body) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Admin-Key": adminKey },
    body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || "Request failed.");
  return data;
}

async function submit(path, body, after) {
  try {
    setTx("Working...");
    const res = await apiPost(path, body);
    setTx(res.message, false, true);
    if (after) await after();
  } catch (err) {
    setTx(err.message, true);
  }
}

function playerRow(p, inputHtml) {
  const num = p.jersey_number ?? "-";
  return `<label class="check">${inputHtml}<span>${esc(p.first_name)} ${esc(p.last_name)}</span>
    <small>${esc(p.position ?? "")} #${esc(num)}</small></label>`;
}

/* ---------- unlock + tabs ---------- */
/* ---------- unlock + tabs ---------- */
async function unlock() {
  adminKey = $("#adminKey").value.trim();
  if (!adminKey) return setTx("Enter the admin key first.", true);
  setTx("Checking key...");
  try {
    const res = await fetch("/api/admin/check", { headers: { "X-Admin-Key": adminKey } });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `Server answered ${res.status}.`);
    $("#txTabs").hidden = false;
    setTx("Unlocked.", false, true);
    await openTab("trade", true);
  } catch (err) {
    adminKey = "";
    $("#txTabs").hidden = true;
    $("#txPanel").innerHTML = "";
    setTx(err instanceof TypeError ? "Could not reach the server. Is Flask running?" : err.message, true);
  }
}

$("#btnUnlock").onclick = unlock;
$("#adminKey").addEventListener("keydown", (e) => {
  if (e.key === "Enter") unlock();
});

document.querySelectorAll("#txTabs .tab").forEach((b) => {
  b.onclick = () => openTab(b.dataset.tab);
});

async function openTab(name, keepMsg = false) {
  document.querySelectorAll("#txTabs .tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  if (!keepMsg) setTx("");
  try {
    await ensureTeams();
    await { trade: buildTrade, draft: buildDraft, sign: buildSign, release: buildRelease }[name]();
  } catch (err) {
    setTx(err.message, true);
  }
}

/* ---------- trade ---------- */
async function loadChecklist(box, item, name) {
  const el = $(box);
  if (!item) {
    el.innerHTML = `<p class="hint">Pick a team.</p>`;
    return;
  }
  const players = await api(`/api/teams/${item.id}/players`);
  el.innerHTML = players.length
    ? players.map((p) => playerRow(p, `<input type="${name ? "radio" : "checkbox"}" ${name ? `name="${name}"` : ""} value="${p.player_id}">`)).join("")
    : `<p class="hint">No current players.</p>`;
}

function buildTrade() {
  $("#txPanel").innerHTML = `
    <div class="trade-grid">
      <div><h3>Team A sends</h3><div id="tradeA"></div>
        <div id="tradeListA" class="checklist"><p class="hint">Pick a team.</p></div></div>
      <div><h3>Team B sends</h3><div id="tradeB"></div>
        <div id="tradeListB" class="checklist"><p class="hint">Pick a team.</p></div></div>
    </div>
    <div class="row mt">
      <label>Trade date <input id="tradeDate" type="date" value="${todayStr()}"></label>
      <button id="btnTrade">Submit trade</button>
    </div>`;
  const state = { A: null, B: null };
  for (const side of ["A", "B"]) {
    const combo = createCombo($(`#trade${side}`), `Team ${side}`, async (item) => {
      state[side] = item;
      try { await loadChecklist(`#tradeList${side}`, item); } catch (e) { setTx(e.message, true); }
    });
    combo.setItems(teamItems());
  }
  const checked = (side) =>
    [...document.querySelectorAll(`#tradeList${side} input:checked`)].map((i) => Number(i.value));
  $("#btnTrade").onclick = () => {
    if (!state.A || !state.B) return setTx("Pick both teams.", true);
    submit(
      "/api/admin/trade",
      { team_a_id: state.A.id, team_b_id: state.B.id, players_a: checked("A"), players_b: checked("B"), date: val("#tradeDate") },
      async () => {
        await loadChecklist("#tradeListA", state.A);
        await loadChecklist("#tradeListB", state.B);
      }
    );
  };
}

/* ---------- draft ---------- */
function buildDraft() {
  $("#txPanel").innerHTML = `
    <div id="drTeam"></div>
    <div class="form-grid">
      <label>First name <input id="dr_first" type="text" maxlength="50"></label>
      <label>Last name <input id="dr_last" type="text" maxlength="50"></label>
      <label>Birth date <input id="dr_birth" type="date"></label>
      <label>Position <select id="dr_pos"><option>PG</option><option>SG</option><option>SF</option><option>PF</option><option>C</option></select></label>
      <label>Height (cm) <input id="dr_height" type="number" step="0.1" min="150" max="250"></label>
      <label>Weight (kg) <input id="dr_weight" type="number" step="0.1" min="40" max="200"></label>
      <label>Country <input id="dr_country" type="text" maxlength="50"></label>
      <label>Draft year <input id="dr_year" type="number" value="${new Date().getFullYear()}"></label>
      <label>Round <select id="dr_round"><option>1</option><option>2</option></select></label>
      <label>Overall pick (1-60) <input id="dr_pick" type="number" min="1" max="60"></label>
      <label>Jersey # (optional) <input id="dr_jersey" type="number" min="0" max="99"></label>
      <label>Start date <input id="dr_start" type="date" value="${todayStr()}"></label>
    </div>
    <div class="btn-row"><button id="btnDraft">Draft player</button></div>`;
  let team = null;
  createCombo($("#drTeam"), "Drafting team", (item) => { team = item; }).setItems(teamItems());
  $("#btnDraft").onclick = () => {
    if (!team) return setTx("Pick the drafting team.", true);
    submit("/api/admin/draft", {
      team_id: team.id, first_name: val("#dr_first"), last_name: val("#dr_last"),
      birth_date: val("#dr_birth"), position: val("#dr_pos"),
      height_cm: num("#dr_height"), weight_kg: num("#dr_weight"), country: val("#dr_country"),
      draft_year: num("#dr_year"), draft_round: num("#dr_round"), draft_pick: num("#dr_pick"),
      jersey_number: num("#dr_jersey"), start_date: val("#dr_start"),
    });
  };
}

/* ---------- sign ---------- */
async function buildSign() {
  const fas = await api("/api/players/free-agents");
  $("#txPanel").innerHTML = `
    <div id="signTeam"></div>
    <div class="row mt">
      <label class="inline"><input type="radio" name="signMode" value="existing" checked> Existing free agent</label>
      <label class="inline"><input type="radio" name="signMode" value="new"> New undrafted player</label>
    </div>
    <div id="signExisting" class="mt"><div id="faCombo"></div></div>
    <div id="signNew" class="form-grid" hidden>
      <label>First name <input id="sn_first" type="text" maxlength="50"></label>
      <label>Last name <input id="sn_last" type="text" maxlength="50"></label>
      <label>Birth date <input id="sn_birth" type="date"></label>
      <label>Position <select id="sn_pos"><option>PG</option><option>SG</option><option>SF</option><option>PF</option><option>C</option></select></label>
      <label>Height (cm) <input id="sn_height" type="number" step="0.1" min="150" max="250"></label>
      <label>Weight (kg) <input id="sn_weight" type="number" step="0.1" min="40" max="200"></label>
      <label>Country <input id="sn_country" type="text" maxlength="50"></label>
    </div>
    <div class="form-grid">
      <label>Jersey # (optional) <input id="sn_jersey" type="number" min="0" max="99"></label>
      <label>Start date <input id="sn_start" type="date" value="${todayStr()}"></label>
    </div>
    <div class="btn-row"><button id="btnSign">Sign player</button></div>`;
  let team = null;
  let fa = null;
  createCombo($("#signTeam"), "Signing team", (item) => { team = item; }).setItems(teamItems());
  const faCombo = createCombo($("#faCombo"), fas.length ? "Search free agents" : "No free agents (release a player first)", (item) => { fa = item; });
  faCombo.setItems(fas.map((p) => ({ id: p.player_id, label: `${p.first_name} ${p.last_name} (${p.position ?? "?"})` })));

  document.querySelectorAll('input[name="signMode"]').forEach((r) => {
    r.onchange = () => {
      const isNew = document.querySelector('input[name="signMode"]:checked').value === "new";
      $("#signNew").hidden = !isNew;
      $("#signExisting").hidden = isNew;
    };
  });
  $("#btnSign").onclick = () => {
    if (!team) return setTx("Pick the signing team.", true);
    const isNew = document.querySelector('input[name="signMode"]:checked').value === "new";
    const body = { team_id: team.id, jersey_number: num("#sn_jersey"), start_date: val("#sn_start") };
    if (isNew) {
      Object.assign(body, {
        first_name: val("#sn_first"), last_name: val("#sn_last"), birth_date: val("#sn_birth"),
        position: val("#sn_pos"), height_cm: num("#sn_height"), weight_kg: num("#sn_weight"),
        country: val("#sn_country"),
      });
    } else {
      if (!fa) return setTx("Pick a free agent.", true);
      body.player_id = fa.id;
    }
    submit("/api/admin/sign", body, buildSign);
  };
}

/* ---------- release ---------- */
function buildRelease() {
  $("#txPanel").innerHTML = `
    <div id="relTeam"></div>
    <div id="relList" class="checklist"><p class="hint">Pick a team.</p></div>
    <div class="row mt">
      <label>Release date <input id="relDate" type="date" value="${todayStr()}"></label>
      <button id="btnRelease">Release player</button>
    </div>`;
  let team = null;
  createCombo($("#relTeam"), "Team", async (item) => {
    team = item;
    try { await loadChecklist("#relList", item, "relPlayer"); } catch (e) { setTx(e.message, true); }
  }).setItems(teamItems());
  $("#btnRelease").onclick = () => {
    const picked = document.querySelector('#relList input:checked');
    if (!picked) return setTx("Pick a player to release.", true);
    submit("/api/admin/release", { player_id: Number(picked.value), date: val("#relDate") },
      () => loadChecklist("#relList", team, "relPlayer"));
  };
}
