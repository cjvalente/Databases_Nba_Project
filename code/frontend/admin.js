/* Admin tools: trades, drafts, signings, releases, and edit/delete dialogs. Needs app.js loaded first. */
const Admin = {};
let adminTab = "trade";
const today = () => new Date().toISOString().slice(0, 10);
const val = (sel) => $(sel).value.trim();
const numVal = (sel) => { const v = val(sel); return v === "" ? null : Number(v); };
const posOptions = (sel) => ["PG", "SG", "SF", "PF", "C"].map((p) => `<option ${p === sel ? "selected" : ""}>${p}</option>`).join("");
const teamOptions = (sel) => state.teams.map((t) =>
  `<option value="${t.team_id}" ${t.team_id === sel ? "selected" : ""}>${esc(teamLabel(t))}</option>`).join("");

views.admin = {
  setup() {
    $("#side").innerHTML = `<h3>Admin tools</h3><div class="menu-list" id="adminMenu">
      ${[["trade", "Trade players"], ["draft", "Draft a player"], ["sign", "Sign a player"], ["release", "Release a player"]]
        .map(([k, l]) => `<button data-atab="${k}">${l}</button>`).join("")}</div>
      <p class="hint">To edit or delete a player or a team stint, open the player from any list and use the buttons in the profile panel.
      Every action here runs as one database transaction.</p>`;
    $("#adminMenu").onclick = (ev) => { const b = ev.target.closest("[data-atab]"); if (b) openAdminTab(b.dataset.atab); };
    openAdminTab(adminTab);
  },
};

async function openAdminTab(name) {
  adminTab = name;
  $$("#adminMenu button").forEach((b) => b.classList.toggle("active", b.dataset.atab === name));
  setStatus("");
  try { await { trade: buildTrade, draft: buildDraft, sign: buildSign, release: buildRelease }[name](); }
  catch (err) { setStatus(err.message, true); }
}

async function submitAdmin(path, body, after) {
  try {
    setStatus("Working...");
    const res = await api(path, "POST", body);
    setStatus(res.message, false, true);
    if (after) await after();
  } catch (err) {
    setStatus(err.message, true);
  }
}

async function loadChecklist(box, team, radioName) {
  const el = $(box);
  if (!team) { el.innerHTML = `<p class="hint">Pick a team.</p>`; return; }
  const players = await api(`/api/teams/${team.id}/players`);
  el.innerHTML = players.length
    ? players.map((p) => `<label class="check"><input type="${radioName ? "radio" : "checkbox"}" ${radioName ? `name="${radioName}"` : ""} value="${p.player_id}">
        <span>${esc(fullName(p))}</span><small>${esc(p.position ?? "")} #${esc(p.jersey_number ?? "-")}</small></label>`).join("")
    : `<p class="hint">No current players.</p>`;
}

/* ---------- trade ---------- */
function buildTrade() {
  setContent(`<div class="page-head"><h2>Trade players</h2></div>
    <div class="trade-grid">
      <div><h3>Team A sends</h3><div id="trA"></div><div id="trListA" class="checklist"><p class="hint">Pick a team.</p></div></div>
      <div><h3>Team B sends</h3><div id="trB"></div><div id="trListB" class="checklist"><p class="hint">Pick a team.</p></div></div>
    </div>
    <div class="row mt"><label>Trade date<input id="trDate" type="date" value="${today()}"></label>
      <button id="btnTrade">Submit trade</button></div>`);
  const sel = { A: null, B: null };
  for (const side of ["A", "B"]) {
    const c = createCombo($(`#tr${side}`), `Team ${side}`, async (item) => {
      sel[side] = item;
      try { await loadChecklist(`#trList${side}`, item); } catch (e) { setStatus(e.message, true); }
    });
    c.setItems(teamItems());
  }
  const checked = (side) => $$(`#trList${side} input:checked`).map((i) => Number(i.value));
  $("#btnTrade").onclick = () => {
    if (!sel.A || !sel.B) return setStatus("Pick both teams.", true);
    submitAdmin("/api/admin/trade",
      { team_a_id: sel.A.id, team_b_id: sel.B.id, players_a: checked("A"), players_b: checked("B"), date: val("#trDate") },
      async () => { await loadChecklist("#trListA", sel.A); await loadChecklist("#trListB", sel.B); });
  };
}

/* ---------- draft ---------- */
function buildDraft() {
  setContent(`<div class="page-head"><h2>Draft a player</h2></div><div id="drTeam"></div>
    <div class="form-grid">
      <label>First name<input id="dr_first" maxlength="50"></label>
      <label>Last name<input id="dr_last" maxlength="50"></label>
      <label>Birth date<input id="dr_birth" type="date"></label>
      <label>Position<select id="dr_pos">${posOptions("PG")}</select></label>
      <label>Height (cm)<input id="dr_height" type="number" step="0.1" min="150" max="250"></label>
      <label>Weight (kg)<input id="dr_weight" type="number" step="0.1" min="40" max="200"></label>
      <label>Country<input id="dr_country" maxlength="50"></label>
      <label>Draft year<input id="dr_year" type="number" value="${new Date().getFullYear()}"></label>
      <label>Round<select id="dr_round"><option>1</option><option>2</option></select></label>
      <label>Overall pick (1-60)<input id="dr_pick" type="number" min="1" max="60"></label>
      <label>Jersey # (optional)<input id="dr_jersey" type="number" min="0" max="99"></label>
      <label>Start date<input id="dr_start" type="date" value="${today()}"></label>
    </div><button id="btnDraft">Draft player</button>`);
  let team = null;
  createCombo($("#drTeam"), "Drafting team", (i) => { team = i; }).setItems(teamItems());
  $("#btnDraft").onclick = () => {
    if (!team) return setStatus("Pick the drafting team.", true);
    submitAdmin("/api/admin/draft", {
      team_id: team.id, first_name: val("#dr_first"), last_name: val("#dr_last"), birth_date: val("#dr_birth"),
      position: val("#dr_pos"), height_cm: numVal("#dr_height"), weight_kg: numVal("#dr_weight"),
      country: val("#dr_country"), draft_year: numVal("#dr_year"), draft_round: numVal("#dr_round"),
      draft_pick: numVal("#dr_pick"), jersey_number: numVal("#dr_jersey"), start_date: val("#dr_start"),
    });
  };
}

/* ---------- sign ---------- */
async function buildSign() {
  const fas = await api("/api/players/free-agents");
  setContent(`<div class="page-head"><h2>Sign a player</h2></div><div id="sgTeam"></div>
    <div class="row mt">
      <label class="inline"><input type="radio" name="sgMode" value="existing" checked> Existing free agent</label>
      <label class="inline"><input type="radio" name="sgMode" value="new"> New undrafted player</label></div>
    <div id="sgExisting"><div id="sgFa"></div></div>
    <div id="sgNew" class="form-grid" hidden>
      <label>First name<input id="sn_first" maxlength="50"></label>
      <label>Last name<input id="sn_last" maxlength="50"></label>
      <label>Birth date<input id="sn_birth" type="date"></label>
      <label>Position<select id="sn_pos">${posOptions("PG")}</select></label>
      <label>Height (cm)<input id="sn_height" type="number" step="0.1" min="150" max="250"></label>
      <label>Weight (kg)<input id="sn_weight" type="number" step="0.1" min="40" max="200"></label>
      <label>Country<input id="sn_country" maxlength="50"></label></div>
    <div class="form-grid">
      <label>Jersey # (optional)<input id="sn_jersey" type="number" min="0" max="99"></label>
      <label>Start date<input id="sn_start" type="date" value="${today()}"></label></div>
    <button id="btnSign">Sign player</button>`);
  let team = null, fa = null;
  createCombo($("#sgTeam"), "Signing team", (i) => { team = i; }).setItems(teamItems());
  const faCombo = createCombo($("#sgFa"), fas.length ? "Search free agents" : "No free agents (release a player first)", (i) => { fa = i; });
  faCombo.setItems(fas.map((p) => ({ id: p.player_id, label: `${fullName(p)} (${p.position ?? "?"})` })));
  $$('input[name="sgMode"]').forEach((r) => (r.onchange = () => {
    const isNew = $('input[name="sgMode"]:checked').value === "new";
    $("#sgNew").hidden = !isNew;
    $("#sgExisting").hidden = isNew;
  }));
  $("#btnSign").onclick = () => {
    if (!team) return setStatus("Pick the signing team.", true);
    const isNew = $('input[name="sgMode"]:checked').value === "new";
    const body = { team_id: team.id, jersey_number: numVal("#sn_jersey"), start_date: val("#sn_start") };
    if (isNew) Object.assign(body, { first_name: val("#sn_first"), last_name: val("#sn_last"), birth_date: val("#sn_birth"),
      position: val("#sn_pos"), height_cm: numVal("#sn_height"), weight_kg: numVal("#sn_weight"), country: val("#sn_country") });
    else { if (!fa) return setStatus("Pick a free agent.", true); body.player_id = fa.id; }
    submitAdmin("/api/admin/sign", body, buildSign);
  };
}

/* ---------- release ---------- */
function buildRelease() {
  setContent(`<div class="page-head"><h2>Release a player</h2></div><div id="rlTeam"></div>
    <div id="rlList" class="checklist"><p class="hint">Pick a team.</p></div>
    <div class="row mt"><label>Release date<input id="rlDate" type="date" value="${today()}"></label>
      <button id="btnRelease">Release player</button></div>`);
  let team = null;
  createCombo($("#rlTeam"), "Team", async (i) => {
    team = i;
    try { await loadChecklist("#rlList", i, "rlPlayer"); } catch (e) { setStatus(e.message, true); }
  }).setItems(teamItems());
  $("#btnRelease").onclick = () => {
    const picked = $("#rlList input:checked");
    if (!picked) return setStatus("Pick a player to release.", true);
    submitAdmin("/api/admin/release", { player_id: Number(picked.value), date: val("#rlDate") },
      () => loadChecklist("#rlList", team, "rlPlayer"));
  };
}

/* ---------- edit / delete dialogs (opened from the player drawer) ---------- */
async function afterEdit(msg) {
  setStatus(msg, false, true);
  if (state.drawer) await openPlayer(state.drawer.id, state.drawer.tab);
  refreshView();
}

Admin.editPlayer = (p) => modal(`Edit ${fullName(p)}`, `<div class="form-grid">
  <label>First name<input name="first_name" value="${esc(p.first_name)}" required maxlength="50"></label>
  <label>Last name<input name="last_name" value="${esc(p.last_name)}" required maxlength="50"></label>
  <label>Birth date<input name="birth_date" type="date" value="${esc(p.birth_date ?? "")}"></label>
  <label>Position<select name="position">${posOptions(p.position)}</select></label>
  <label>Height (cm)<input name="height_cm" type="number" step="0.1" min="150" max="250" value="${esc(p.height_cm ?? "")}"></label>
  <label>Weight (kg)<input name="weight_kg" type="number" step="0.1" min="40" max="200" value="${esc(p.weight_kg ?? "")}"></label>
  <label>Country<input name="country" maxlength="50" value="${esc(p.country ?? "")}"></label>
  <label>Draft year<input name="draft_year" type="number" value="${esc(p.draft_year ?? "")}"></label>
  <label>Draft round<input name="draft_round" type="number" min="1" max="2" value="${esc(p.draft_round ?? "")}"></label>
  <label>Overall pick<input name="draft_pick" type="number" min="1" max="60" value="${esc(p.draft_pick ?? "")}"></label>
  <label class="inline"><input name="is_active" type="checkbox" ${p.is_active ? "checked" : ""}> Active</label></div>`,
  async (f) => {
    const n = (k) => (f[k].value === "" ? null : Number(f[k].value));
    const res = await api(`/api/admin/players/${p.player_id}`, "PUT", {
      first_name: f.first_name.value.trim(), last_name: f.last_name.value.trim(), birth_date: f.birth_date.value,
      position: f.position.value, height_cm: n("height_cm"), weight_kg: n("weight_kg"), country: f.country.value.trim(),
      draft_year: n("draft_year"), draft_round: n("draft_round"), draft_pick: n("draft_pick"), is_active: f.is_active.checked,
    });
    await afterEdit(res.message);
  });

Admin.deletePlayer = async (p) => {
  try {
    const res = await api(`/api/admin/players/${p.player_id}`, "DELETE");
    closeDrawer();
    setStatus(res.message, false, true);
    refreshView();
  } catch (err) {
    if (err.status === 409 && /stint/.test(err.message)) {
      if (confirm(`${err.message}\n\nDelete the player AND all of their stints? This cannot be undone.`)) {
        try {
          const res = await api(`/api/admin/players/${p.player_id}?force=1`, "DELETE");
          closeDrawer();
          setStatus(res.message, false, true);
          refreshView();
        } catch (e2) { setStatus(e2.message, true); }
      }
    } else setStatus(err.message, true);
  }
};

const stintForm = (h) => `<div class="form-grid">
  <label>Team<select name="team_id">${teamOptions(h?.team_id)}</select></label>
  <label>Start date<input name="start_date" type="date" required value="${esc(h?.start_date ?? "")}"></label>
  <label>End date (blank = current)<input name="end_date" type="date" value="${esc(h?.end_date ?? "")}"></label>
  <label>Jersey #<input name="jersey_number" type="number" min="0" max="99" value="${esc(h?.jersey_number ?? "")}"></label>
  <label>How it ended<input name="end_reason" maxlength="40" value="${esc(h?.end_reason ?? "")}"></label></div>`;
const stintBody = (f) => ({
  team_id: Number(f.team_id.value), start_date: f.start_date.value, end_date: f.end_date.value,
  jersey_number: f.jersey_number.value === "" ? null : Number(f.jersey_number.value), end_reason: f.end_reason.value.trim(),
});

Admin.addStint = (p) => modal("Add a team stint", stintForm(null), async (f) => {
  const res = await api(`/api/admin/players/${p.player_id}/stints`, "POST", stintBody(f));
  await afterEdit(res.message);
});
Admin.editStint = (h) => modal("Edit team stint", stintForm(h), async (f) => {
  const res = await api(`/api/admin/stints/${h.assignment_id}`, "PUT", stintBody(f));
  await afterEdit(res.message);
});
Admin.deleteStint = async (h) => {
  if (!confirm(`Delete the ${h.abbreviation} stint (${h.start_date} to ${h.end_date ?? "present"})?`)) return;
  try {
    const res = await api(`/api/admin/stints/${h.assignment_id}`, "DELETE");
    await afterEdit(res.message);
  } catch (err) { setStatus(err.message, true); }
};

Admin.handle = (action, aid) => {
  const d = state.drawer;
  if (!d || !isAdmin()) return;
  const stint = d.history?.find((h) => String(h.assignment_id) === String(aid));
  if (action === "edit-player") Admin.editPlayer(d.p);
  else if (action === "delete-player") Admin.deletePlayer(d.p);
  else if (action === "add-stint") Admin.addStint(d.p);
  else if (action === "edit-stint" && stint) Admin.editStint(stint);
  else if (action === "delete-stint" && stint) Admin.deleteStint(stint);
};
