import datetime

import app as appmod

TODAY = datetime.date.today().isoformat()


def abbr(team_id):
    return appmod.query("SELECT abbreviation FROM team WHERE team_id = %s", (team_id,), one=True)["abbreviation"]


def team_of(client, pid):
    return client.get(f"/api/players/{pid}").get_json()["team_abbr"]


# ---------- public reads ----------
def test_teams_load(client):
    r = client.get("/api/teams")
    assert r.status_code == 200 and len(r.get_json()) >= 2


def test_search_sql_injection_is_plain_text(client):
    r = client.get("/api/players", query_string={"q": "' OR 1=1 --"})
    assert r.status_code == 200 and r.get_json() == []


def test_overlap_validation(client, team_ids):
    assert client.get(f"/api/overlap?teams={team_ids[0]},{team_ids[0]}").status_code == 400   # same team twice
    assert client.get(f"/api/overlap?teams={team_ids[0]}").status_code == 400                 # only one team
    assert client.get("/api/overlap?teams=1,2,3,4,5,6").status_code == 400                    # too many
    assert client.get("/api/overlap?teams=1,abc").status_code == 400                          # not numbers


def test_leaders_validation(client):
    assert client.get("/api/leaders?stat=ppg").status_code == 200
    assert client.get("/api/leaders?stat=salary").status_code == 400
    assert client.get("/api/leaders?stat=ppg;DROP TABLE player").status_code == 400


def test_standings_and_games_endpoints(client, team_ids):
    assert client.get("/api/standings").status_code == 200
    assert client.get("/api/standings?season=bad").status_code == 400
    assert client.get(f"/api/teams/{team_ids[0]}/games").status_code == 200


def test_compare_validation(client):
    assert client.get("/api/compare?ids=1").status_code == 400
    assert client.get("/api/compare?ids=1,1").status_code == 400
    ids = [r["player_id"] for r in appmod.query("SELECT player_id FROM player LIMIT 2")]
    assert client.get(f"/api/compare?ids={ids[0]},{ids[1]}").status_code == 200


# ---------- authentication and authorization ----------
def test_login_wrong_password(client, users):
    r = client.post("/api/login", json={"username": "zz_test_admin", "password": "nope"})
    assert r.status_code == 401


def test_login_sql_injection(client, users):
    r = client.post("/api/login", json={"username": "x' OR '1'='1", "password": "x' OR '1'='1"})
    assert r.status_code == 401


def test_login_lockout_after_repeated_failures(client, users):
    for _ in range(5):
        client.post("/api/login", json={"username": "zz_test_admin", "password": "bad"})
    assert client.post("/api/login", json={"username": "zz_test_admin", "password": PW_OK()}).status_code == 429


def PW_OK():
    from conftest import PW
    return PW


def test_admin_route_requires_login(client):
    assert client.post("/api/admin/trade", json={}).status_code == 401


def test_viewer_cannot_use_admin_routes(viewer):
    assert viewer.post("/api/admin/trade", json={}).status_code == 403
    assert viewer.delete("/api/admin/players/1").status_code == 403


def test_register_creates_viewer_only(client):
    name = f"zz_test_reg{datetime.datetime.now().microsecond}"
    r = client.post("/api/register", json={"username": name, "password": "longenough1"})
    assert r.status_code == 201 and r.get_json()["user"]["role"] == "viewer"
    assert client.post("/api/admin/trade", json={}).status_code == 403
    appmod.query("SELECT 1")
    conn = appmod.get_conn(); cur = conn.cursor()
    cur.execute("DELETE FROM users WHERE username = %s", (name,)); conn.commit(); conn.close()


# ---------- trades ----------
def test_trade_same_team_rejected(admin, team_ids):
    r = admin.post("/api/admin/trade", json={"team_a_id": team_ids[0], "team_b_id": team_ids[0],
                                             "players_a": [1], "players_b": [], "date": TODAY})
    assert r.status_code == 400


def test_trade_wrong_team_rejected(admin, mk_player, team_ids):
    a = mk_player(team_ids[0])
    r = admin.post("/api/admin/trade", json={"team_a_id": team_ids[1], "team_b_id": team_ids[0],
                                             "players_a": [a], "players_b": [], "date": TODAY})
    assert r.status_code == 409


def test_trade_swaps_players(admin, mk_player, team_ids):
    a, b = mk_player(team_ids[0]), mk_player(team_ids[1])
    r = admin.post("/api/admin/trade", json={"team_a_id": team_ids[0], "team_b_id": team_ids[1],
                                             "players_a": [a], "players_b": [b], "date": TODAY})
    assert r.status_code == 200, r.get_json()
    assert team_of(admin, a) == abbr(team_ids[1])
    assert team_of(admin, b) == abbr(team_ids[0])


def test_trade_failure_rolls_back_everything(admin, mk_player, team_ids, monkeypatch):
    a, b = mk_player(team_ids[0]), mk_player(team_ids[1])
    real, calls = appmod.add_assignment, {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("forced failure")
        return real(*args, **kwargs)

    monkeypatch.setattr(appmod, "add_assignment", flaky)
    r = admin.post("/api/admin/trade", json={"team_a_id": team_ids[0], "team_b_id": team_ids[1],
                                             "players_a": [a], "players_b": [b], "date": TODAY})
    assert r.status_code == 500
    assert team_of(admin, a) == abbr(team_ids[0])          # nobody moved
    assert team_of(admin, b) == abbr(team_ids[1])
    open_rows = appmod.query("SELECT COUNT(*) AS n FROM team_assignment WHERE person_id = %s AND end_date IS NULL", (a,), one=True)
    assert open_rows["n"] == 1                              # still exactly one open stint


# ---------- draft / sign / release ----------
BASE_DRAFT = {"first_name": "ZZTest", "birth_date": "1930-05-05", "position": "C", "height_cm": 200,
              "weight_kg": 95, "country": "Testland", "draft_year": 1950, "draft_round": 1, "draft_pick": 7}


def test_draft_round_pick_mismatch(admin, team_ids):
    r = admin.post("/api/admin/draft", json={**BASE_DRAFT, "last_name": "Bad", "team_id": team_ids[0], "draft_pick": 31})
    assert r.status_code == 400


def test_draft_duplicate_slot_rejected(admin, team_ids, track, monkeypatch):
    monkeypatch.setattr(appmod, "MAX_ROSTER", 99)
    r1 = admin.post("/api/admin/draft", json={**BASE_DRAFT, "last_name": "One", "team_id": team_ids[0]})
    assert r1.status_code == 201, r1.get_json()
    track.append(r1.get_json()["player_id"])
    r2 = admin.post("/api/admin/draft", json={**BASE_DRAFT, "last_name": "Two", "team_id": team_ids[1]})
    assert r2.status_code == 409


def test_sign_blocked_when_roster_full(admin, team_ids, monkeypatch):
    monkeypatch.setattr(appmod, "MAX_ROSTER", 0)
    r = admin.post("/api/admin/sign", json={"team_id": team_ids[0], "first_name": "ZZTest", "last_name": "Full",
                                            "birth_date": "2000-01-01", "position": "PG"})
    assert r.status_code == 409


def test_release_then_sign_again(admin, mk_player, team_ids):
    pid = mk_player(team_ids[0])
    assert admin.post("/api/admin/release", json={"player_id": pid, "date": TODAY}).status_code == 200
    assert team_of(admin, pid) is None
    r = admin.post("/api/admin/sign", json={"team_id": team_ids[1], "player_id": pid, "start_date": TODAY})
    assert r.status_code == 201, r.get_json()


# ---------- edit / delete ----------
def test_edit_player_validation(admin, mk_player, team_ids):
    pid = mk_player(team_ids[0])
    bad = {"first_name": "ZZTest", "last_name": "Edited", "position": "XX"}
    assert admin.put(f"/api/admin/players/{pid}", json=bad).status_code == 400
    good = {"first_name": "ZZTest", "last_name": "Edited", "position": "SG", "height_cm": 195}
    assert admin.put(f"/api/admin/players/{pid}", json=good).status_code == 200


def test_stint_bad_range_and_overlap(admin, mk_player, team_ids):
    pid = mk_player(team_ids[0], start="2020-01-01")
    base = {"team_id": team_ids[1], "jersey_number": None}
    assert admin.post(f"/api/admin/players/{pid}/stints",
                      json={**base, "start_date": "2019-01-01", "end_date": "2018-01-01"}).status_code == 400
    assert admin.post(f"/api/admin/players/{pid}/stints",
                      json={**base, "start_date": "2019-01-01", "end_date": "2021-01-01"}).status_code == 409   # overlaps open stint
    assert admin.post(f"/api/admin/players/{pid}/stints",
                      json={**base, "start_date": "2015-01-01", "end_date": "2019-12-31", "end_reason": "Traded"}).status_code == 201


def test_delete_player_needs_force_when_history_exists(admin, mk_player, team_ids):
    pid = mk_player(team_ids[0])
    r = admin.delete(f"/api/admin/players/{pid}")
    assert r.status_code == 409                              # has a stint on record
    assert admin.delete(f"/api/admin/players/{pid}?force=1").status_code == 200
    assert admin.get(f"/api/players/{pid}").status_code == 404


def test_teammates_endpoint(admin, mk_player, team_ids):
    a, b = mk_player(team_ids[0]), mk_player(team_ids[0])
    rows = admin.get(f"/api/players/{a}/teammates").get_json()
    assert any(r["player_id"] == b for r in rows)
