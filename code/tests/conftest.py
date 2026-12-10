import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("SECRET_KEY", "test-secret-key")
import app as appmod                     # noqa: E402
from werkzeug.security import generate_password_hash   # noqa: E402

PW = "TestPass123!"


def purge(ids):
    conn = appmod.get_conn()
    cur = conn.cursor()
    for pid in ids:
        cur.execute("DELETE FROM team_assignment WHERE person_id = %s", (pid,))
        cur.execute("DELETE FROM player_season_stats WHERE player_id = %s", (pid,))
        cur.execute("DELETE FROM player WHERE player_id = %s", (pid,))
        cur.execute("DELETE FROM person WHERE person_id = %s", (pid,))
    conn.commit()
    cur.close()
    conn.close()


def leftover_ids():
    return [r["player_id"] for r in appmod.query("SELECT player_id FROM player WHERE first_name = 'ZZTest'")]


@pytest.fixture(scope="session", autouse=True)
def clean_leftovers():
    purge(leftover_ids())
    yield
    purge(leftover_ids())


@pytest.fixture(scope="session")
def users():
    conn = appmod.get_conn()
    cur = conn.cursor()
    cur.execute("DELETE FROM users WHERE username IN ('zz_test_admin', 'zz_test_viewer')")
    h = generate_password_hash(PW)
    cur.execute("INSERT INTO users (username, password_hash, role) VALUES "
                "('zz_test_admin', %s, 'admin'), ('zz_test_viewer', %s, 'viewer')", (h, h))
    conn.commit()
    yield
    cur.execute("DELETE FROM users WHERE username LIKE 'zz_test_%'")
    conn.commit()
    cur.close()
    conn.close()


@pytest.fixture
def client():
    appmod.app.config["TESTING"] = True
    appmod.FAILS.clear()
    return appmod.app.test_client()


def _login(c, name):
    r = c.post("/api/login", json={"username": name, "password": PW})
    assert r.status_code == 200, r.get_json()
    return c


@pytest.fixture
def admin(client, users):
    return _login(client, "zz_test_admin")


@pytest.fixture
def viewer(client, users):
    return _login(client, "zz_test_viewer")


@pytest.fixture
def team_ids():
    return [r["team_id"] for r in appmod.query("SELECT team_id FROM team ORDER BY team_id LIMIT 2")]


@pytest.fixture
def track():
    made = []
    yield made
    purge(made)


@pytest.fixture
def mk_player(admin, track, monkeypatch):
    monkeypatch.setattr(appmod, "MAX_ROSTER", 99)

    def make(team_id, start="2020-01-01", pos="PG"):
        n = int(time.time() * 1000) % 1000000 + len(track)
        r = admin.post("/api/admin/sign", json={
            "team_id": team_id, "first_name": "ZZTest", "last_name": f"Player{n}", "birth_date": "2000-01-01",
            "position": pos, "height_cm": 190, "weight_kg": 85, "country": "Testland", "start_date": start})
        assert r.status_code == 201, r.get_json()
        pid = r.get_json()["player_id"]
        track.append(pid)
        return pid

    return make
