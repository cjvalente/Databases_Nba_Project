import os
import re
import hmac
from contextlib import contextmanager
from datetime import date
from functools import wraps

from flask import Flask, jsonify, request, send_from_directory
from werkzeug.exceptions import HTTPException
import mysql.connector

app = Flask(__name__, static_folder="static", static_url_path="")

ROSTER_TYPE = os.environ.get("ROSTER_TYPE", "ACTIVE")
MAX_ROSTER = int(os.environ.get("MAX_ROSTER", "15"))
STATS_SEASON = os.environ.get("STATS_SEASON", "2026-27")
POSITIONS = {"PG": 1, "SG": 2, "SF": 3, "PF": 4, "C": 5}   # position -> role_id
PLAYER_ROLE = "a.role_id BETWEEN 1 AND 5"                    # role ids 1-5 are the player roles
NAME_RE = re.compile(r"^[\w'’.\- ]+$")


# ------------------------------------------------------------------ plumbing
class ApiError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status


def get_conn():
    return mysql.connector.connect(
        host=os.environ.get("DB_HOST", "localhost"),
        port=int(os.environ.get("DB_PORT", "3306")),
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        database=os.environ.get("DB_NAME", "NBA"),
    )


def query(sql, params=(), one=False):
    conn = get_conn()
    cur = conn.cursor(dictionary=True)
    try:
        cur.execute(sql, params)
        rows = cur.fetchall()
    finally:
        cur.close()
        conn.close()
    if one:
        return rows[0] if rows else None
    return rows


@contextmanager
def transaction():
    """One connection, one transaction: commits on success, rolls back on any error."""
    conn = get_conn()
    cur = conn.cursor(dictionary=True)
    try:
        conn.start_transaction()
        yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


@app.errorhandler(ApiError)
def handle_api_error(e):
    return jsonify(error=e.message), e.status


@app.errorhandler(mysql.connector.IntegrityError)
def handle_integrity_error(e):
    app.logger.warning("Integrity error: %s", e)
    return jsonify(error="That change breaks a database rule (duplicate or invalid value)."), 409


@app.errorhandler(Exception)
def handle_error(e):
    if isinstance(e, HTTPException):
        return jsonify(error=e.description), e.code
    app.logger.exception(e)
    return jsonify(error="Something went wrong on the server."), 500


def require_admin(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        token = os.environ.get("ADMIN_TOKEN")
        if not token:
            raise ApiError("Admin actions are disabled. Set ADMIN_TOKEN and restart the server.", 503)
        supplied = request.headers.get("X-Admin-Key", "")
        if not hmac.compare_digest(supplied.encode(), token.encode()):
            raise ApiError("Wrong or missing admin key.", 403)
        return fn(*args, **kwargs)
    return wrapper


# ------------------------------------------------------------ input checking
def body_json():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError("Send a JSON body.")
    return data


def need_int(d, key, label, lo=None, hi=None, required=True):
    v = d.get(key)
    if v is None or v == "":
        if required:
            raise ApiError(f"{label} is required.")
        return None
    try:
        if isinstance(v, bool) or float(v) != int(float(v)):
            raise ValueError
        n = int(float(v))
    except (TypeError, ValueError):
        raise ApiError(f"{label} must be a whole number.")
    if (lo is not None and n < lo) or (hi is not None and n > hi):
        raise ApiError(f"{label} must be between {lo} and {hi}.")
    return n


def need_num(d, key, label, lo, hi):
    v = d.get(key)
    if v is None or v == "":
        return None
    try:
        n = float(v)
    except (TypeError, ValueError):
        raise ApiError(f"{label} must be a number.")
    if not lo <= n <= hi:
        raise ApiError(f"{label} must be between {lo} and {hi}.")
    return round(n, 2)


def need_text(d, key, label, max_len=50, required=True, pattern=None):
    v = d.get(key)
    v = v.strip() if isinstance(v, str) else ""
    if not v:
        if required:
            raise ApiError(f"{label} is required.")
        return None
    if len(v) > max_len:
        raise ApiError(f"{label} is too long (max {max_len} characters).")
    if pattern and not pattern.match(v):
        raise ApiError(f"{label} contains invalid characters.")
    return v


def need_date(d, key, label, required=True, allow_future=False):
    v = d.get(key)
    if not v:
        if required:
            raise ApiError(f"{label} is required.")
        return None
    try:
        out = date.fromisoformat(str(v))
    except ValueError:
        raise ApiError(f"{label} must be a valid date (YYYY-MM-DD).")
    if not allow_future and out > date.today():
        raise ApiError(f"{label} cannot be in the future.")
    return out


def id_list(d, key):
    v = d.get(key, [])
    if not isinstance(v, list) or len(v) > 8:
        raise ApiError("Each side of a trade can include at most 8 players.")
    out = []
    for x in v:
        try:
            out.append(int(x))
        except (TypeError, ValueError):
            raise ApiError("Player ids must be whole numbers.")
    if len(set(out)) != len(out):
        raise ApiError("A player is listed twice.")
    return out


def read_new_player(d):
    pos = (need_text(d, "position", "Position", 2) or "").upper()
    if pos not in POSITIONS:
        raise ApiError("Position must be PG, SG, SF, PF or C.")
    return {
        "first": need_text(d, "first_name", "First name", pattern=NAME_RE),
        "last": need_text(d, "last_name", "Last name", pattern=NAME_RE),
        "birth": need_date(d, "birth_date", "Birth date"),
        "height": need_num(d, "height_cm", "Height (cm)", 150, 250),
        "weight": need_num(d, "weight_kg", "Weight (kg)", 40, 200),
        "position": pos,
        "country": need_text(d, "country", "Country", required=False),
    }


# ------------------------------------------------------ transaction helpers
def team_row(cur, team_id):
    cur.execute("SELECT team_id, abbreviation FROM team WHERE team_id = %s", (team_id,))
    row = cur.fetchone()
    if row is None:
        raise ApiError("Team not found.", 404)
    return row


def roster_count(cur, team_id):
    cur.execute(
        f"SELECT COUNT(*) AS n FROM team_assignment a "
        f"WHERE a.team_id = %s AND a.end_date IS NULL AND {PLAYER_ROLE}", (team_id,))
    return cur.fetchone()["n"]


def check_roster_space(cur, team_id, abbr, incoming, outgoing=0):
    before = roster_count(cur, team_id)
    after = before + incoming - outgoing
    if after > MAX_ROSTER and after > before:
        raise ApiError(f"{abbr} would have {after} players, over the {MAX_ROSTER}-player limit.", 409)


def check_jersey_free(cur, team_id, abbr, jersey):
    if jersey is None:
        return
    cur.execute(
        f"SELECT p.first_name, p.last_name FROM team_assignment a "
        f"JOIN player p ON p.player_id = a.person_id "
        f"WHERE a.team_id = %s AND a.end_date IS NULL AND a.jersey_number = %s AND {PLAYER_ROLE}",
        (team_id, jersey))
    row = cur.fetchone()
    if row:
        raise ApiError(f"#{jersey} is already worn by {row['first_name']} {row['last_name']} on {abbr}.", 409)


def ensure_new_player(cur, p):
    cur.execute(
        "SELECT player_id FROM player WHERE first_name = %s AND last_name = %s AND birth_date <=> %s",
        (p["first"], p["last"], p["birth"]))
    if cur.fetchone():
        raise ApiError(f"{p['first']} {p['last']} already exists. Use Sign player for existing players.", 409)


def create_player(cur, p, team_id, jersey, draft_year=None, draft_round=None, draft_pick=None):
    cur.execute(
        "INSERT INTO player (first_name, last_name, birth_date, height_cm, weight_kg, position, "
        "jersey_number, country, draft_year, draft_round, draft_pick, team_id, is_active) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,1)",
        (p["first"], p["last"], p["birth"], p["height"], p["weight"], p["position"], jersey,
         p["country"], draft_year, draft_round, draft_pick, team_id))
    pid = cur.lastrowid
    cur.execute("INSERT INTO person (person_id, first_name, last_name) VALUES (%s,%s,%s)",
                (pid, p["first"], p["last"]))
    return pid


def add_assignment(cur, pid, team_id, role_id, start, jersey):
    cur.execute(
        "INSERT INTO team_assignment (person_id, team_id, role_id, start_date, end_date, "
        "jersey_number, roster_type, end_reason) VALUES (%s,%s,%s,%s,NULL,%s,%s,NULL)",
        (pid, team_id, role_id, start, jersey, ROSTER_TYPE))


def lock_current_assignment(cur, pid):
    cur.execute(
        "SELECT a.assignment_id, a.team_id, a.role_id, a.start_date, a.jersey_number, "
        "p.first_name, p.last_name, t.abbreviation "
        "FROM team_assignment a "
        "JOIN player p ON p.player_id = a.person_id "
        "JOIN team t ON t.team_id = a.team_id "
        f"WHERE a.person_id = %s AND a.end_date IS NULL AND {PLAYER_ROLE} FOR UPDATE", (pid,))
    rows = cur.fetchall()
    if len(rows) != 1:
        raise ApiError(f"Player id {pid} is not on exactly one current roster.", 409)
    return rows[0]


# ------------------------------------------------------------------- pages
@app.route("/")
def index():
    return send_from_directory("static", "index.html")


# -------------------------------------------------------- read endpoints
@app.route("/api/teams")
def teams():
    rows = query("""
        SELECT t.team_id, t.abbreviation, t.city, t.name, t.is_active,
               d.name AS division_name
        FROM team t
        JOIN division d ON d.division_id = t.division_id
        ORDER BY t.city, t.name
    """)
    return jsonify(rows)


@app.route("/api/teams/<int:team_id>")
def team_detail(team_id):
    row = query("""
        SELECT t.team_id, t.abbreviation, t.city, t.name, t.is_active,
               f.name AS franchise_name, f.founded_year,
               d.name AS division_name,
               (SELECT COUNT(*) FROM team_assignment a
                 WHERE a.team_id = t.team_id AND a.end_date IS NULL) AS player_count,
               (SELECT COUNT(DISTINCT a.person_id) FROM team_assignment a
                 WHERE a.team_id = t.team_id) AS alltime_count
        FROM team t
        JOIN franchise f ON f.franchise_id = t.franchise_id
        JOIN division d ON d.division_id = t.division_id
        WHERE t.team_id = %s
    """, (team_id,), one=True)
    if row is None:
        return jsonify(error="Team not found."), 404
    return jsonify(row)


@app.route("/api/teams/<int:team_id>/players")
def team_players(team_id):
    """Current roster with season averages, best scorers first."""
    rows = query("""
        SELECT p.player_id, p.first_name, p.last_name, p.position,
               a.jersey_number, p.height_cm, p.weight_kg, p.country,
               CAST(a.start_date AS CHAR) AS since,
               s.games_played, s.ppg, s.rpg, s.apg
        FROM team_assignment a
        JOIN player p ON p.player_id = a.person_id
        LEFT JOIN player_season_stats s
               ON s.player_id = p.player_id AND s.season = %s
        WHERE a.team_id = %s AND a.end_date IS NULL
        ORDER BY s.ppg IS NULL, s.ppg DESC, p.last_name, p.first_name
    """, (STATS_SEASON, team_id))
    return jsonify(rows)


@app.route("/api/teams/<int:team_id>/alumni")
def team_alumni(team_id):
    """Everyone who has ever been assigned to this team."""
    rows = query("""
        SELECT p.player_id, p.first_name, p.last_name, p.position, p.country,
               CAST(MIN(a.start_date) AS CHAR) AS first_start,
               CAST(MAX(a.end_date) AS CHAR) AS last_end,
               MAX(a.end_date IS NULL) AS is_current
        FROM team_assignment a
        JOIN player p ON p.player_id = a.person_id
        WHERE a.team_id = %s
        GROUP BY p.player_id, p.first_name, p.last_name, p.position, p.country
        ORDER BY first_start, p.last_name
    """, (team_id,))
    return jsonify(rows)


@app.route("/api/divisions")
def divisions():
    rows = query("SELECT division_id, name FROM division ORDER BY name")
    return jsonify(rows)


@app.route("/api/divisions/<int:division_id>/teams")
def division_teams(division_id):
    rows = query("""
        SELECT t.team_id, t.abbreviation, t.city, t.name, t.is_active
        FROM team t
        WHERE t.division_id = %s
        ORDER BY t.city
    """, (division_id,))
    return jsonify(rows)


@app.route("/api/players")
def player_search():
    q = request.args.get("q", "").strip()
    position = request.args.get("position", "").strip().upper()
    if len(q) > 60 or len(position) > 3:
        return jsonify(error="Search text is too long."), 400
    rows = query("""
        SELECT p.player_id, p.first_name, p.last_name, p.position,
               a.jersey_number, p.country, t.abbreviation AS team_abbr,
               s.games_played, s.ppg, s.rpg, s.apg
        FROM player p
        LEFT JOIN team_assignment a
               ON a.person_id = p.player_id AND a.end_date IS NULL
        LEFT JOIN team t ON t.team_id = a.team_id
        LEFT JOIN player_season_stats s
               ON s.player_id = p.player_id AND s.season = %s
        WHERE CONCAT(p.first_name, ' ', p.last_name) LIKE %s
          AND (%s = '' OR p.position = %s)
        ORDER BY p.last_name, p.first_name
        LIMIT 100
    """, (STATS_SEASON, f"%{q}%", position, position))
    return jsonify(rows)


@app.route("/api/players/free-agents")
def free_agents():
    """Players with no current team assignment."""
    rows = query(f"""
        SELECT p.player_id, p.first_name, p.last_name, p.position, p.country
        FROM player p
        WHERE NOT EXISTS (
            SELECT 1 FROM team_assignment a
            WHERE a.person_id = p.player_id AND a.end_date IS NULL AND {PLAYER_ROLE})
        ORDER BY p.last_name, p.first_name
        LIMIT 200
    """)
    return jsonify(rows)


@app.route("/api/players/<int:player_id>")
def player_detail(player_id):
    row = query("""
        SELECT p.player_id, p.first_name, p.last_name,
               CAST(p.birth_date AS CHAR) AS birth_date,
               p.height_cm, p.weight_kg, p.position,
               a.jersey_number,
               p.country, p.draft_year, p.draft_round, p.draft_pick,
               p.is_active,
               CONCAT(t.city, ' ', t.name) AS team_name, t.abbreviation AS team_abbr,
               s.season AS stats_season, s.games_played, s.ppg, s.rpg, s.apg
        FROM player p
        LEFT JOIN team_assignment a
               ON a.person_id = p.player_id AND a.end_date IS NULL
        LEFT JOIN team t ON t.team_id = a.team_id
        LEFT JOIN player_season_stats s
               ON s.player_id = p.player_id AND s.season = %s
        WHERE p.player_id = %s
    """, (STATS_SEASON, player_id), one=True)
    if row is None:
        return jsonify(error="Player not found."), 404
    return jsonify(row)


@app.route("/api/players/<int:player_id>/history")
def player_history(player_id):
    rows = query("""
        SELECT a.assignment_id, t.abbreviation,
               CONCAT(t.city, ' ', t.name) AS team_name,
               CAST(a.start_date AS CHAR) AS start_date,
               CAST(a.end_date AS CHAR) AS end_date,
               a.jersey_number, a.roster_type, a.end_reason
        FROM team_assignment a
        JOIN team t ON t.team_id = a.team_id
        WHERE a.person_id = %s
        ORDER BY a.start_date, a.assignment_id
    """, (player_id,))
    return jsonify(rows)


@app.route("/api/overlap")
def overlap():
    raw = request.args.get("teams", "")
    try:
        ids = sorted({int(x) for x in raw.split(",") if x.strip()})
    except ValueError:
        return jsonify(error="Invalid team list."), 400
    if not 2 <= len(ids) <= 5:
        return jsonify(error="Pick between 2 and 5 different teams."), 400

    marks = ", ".join(["%s"] * len(ids))
    sql = f"""
        SELECT p.player_id, p.first_name, p.last_name,
               GROUP_CONCAT(DISTINCT t.abbreviation ORDER BY t.abbreviation) AS teams
        FROM player p
        JOIN team_assignment a ON a.person_id = p.player_id
        JOIN team t ON t.team_id = a.team_id
        WHERE a.team_id IN ({marks})
        GROUP BY p.player_id, p.first_name, p.last_name
        HAVING COUNT(DISTINCT a.team_id) = %s
        ORDER BY p.last_name, p.first_name
    """
    rows = query(sql, tuple(ids) + (len(ids),))
    return jsonify(rows)


# ------------------------------------------------------ admin transactions
@app.route("/api/admin/check")
@require_admin
def admin_check():
    return jsonify(ok=True)


@app.route("/api/admin/trade", methods=["POST"])
@require_admin
def trade():
    """Swap players between two teams. players_a leave team A for B; players_b leave B for A."""
    d = body_json()
    team_a = need_int(d, "team_a_id", "Team A", lo=1)
    team_b = need_int(d, "team_b_id", "Team B", lo=1)
    if team_a == team_b:
        raise ApiError("A trade needs two different teams.")
    out_a, out_b = id_list(d, "players_a"), id_list(d, "players_b")
    if not out_a and not out_b:
        raise ApiError("Pick at least one player to trade.")
    if set(out_a) & set(out_b):
        raise ApiError("A player cannot be on both sides of the trade.")
    when = need_date(d, "date", "Trade date")

    with transaction() as cur:
        info = {team_a: team_row(cur, team_a), team_b: team_row(cur, team_b)}
        moves = [(pid, team_a, team_b) for pid in out_a] + [(pid, team_b, team_a) for pid in out_b]

        # Lock and validate every player before changing anything.
        current = {}
        for pid, src, dst in moves:
            row = lock_current_assignment(cur, pid)
            name = f"{row['first_name']} {row['last_name']}"
            if row["team_id"] != src:
                raise ApiError(f"{name} is not on {info[src]['abbreviation']}'s roster "
                               f"(currently {row['abbreviation']}).", 409)
            if row["start_date"] > when:
                raise ApiError(f"{name} joined {row['abbreviation']} on {row['start_date']}, "
                               f"after the trade date.", 409)
            current[pid] = row

        # Roster limits.
        check_roster_space(cur, team_a, info[team_a]["abbreviation"], len(out_b), len(out_a))
        check_roster_space(cur, team_b, info[team_b]["abbreviation"], len(out_a), len(out_b))

        # Jersey numbers already taken on each destination team (minus players leaving it).
        used = {}
        for tid in (team_a, team_b):
            leaving = {pid for pid, src, _ in moves if src == tid}
            cur.execute(
                f"SELECT a.person_id, a.jersey_number FROM team_assignment a "
                f"WHERE a.team_id = %s AND a.end_date IS NULL AND a.jersey_number IS NOT NULL "
                f"AND {PLAYER_ROLE}", (tid,))
            used[tid] = {r["jersey_number"] for r in cur.fetchall() if r["person_id"] not in leaving}

        results = []
        for pid, src, dst in moves:
            row = current[pid]
            jersey = row["jersey_number"]
            if jersey is not None and jersey in used[dst]:
                jersey = None                      # number taken: arrive without one
            elif jersey is not None:
                used[dst].add(jersey)
            cur.execute("UPDATE team_assignment SET end_date = %s, end_reason = 'Traded' "
                        "WHERE assignment_id = %s", (when, row["assignment_id"]))
            add_assignment(cur, pid, dst, row["role_id"], when, jersey)
            cur.execute("UPDATE player SET team_id = %s, jersey_number = %s WHERE player_id = %s",
                        (dst, jersey, pid))
            results.append({"player": f"{row['first_name']} {row['last_name']}",
                            "from": info[src]["abbreviation"], "to": info[dst]["abbreviation"],
                            "jersey": jersey})

    summary = "; ".join(f"{r['player']} {r['from']} → {r['to']}" for r in results)
    return jsonify(message=f"Trade recorded: {summary}.", moves=results)


@app.route("/api/admin/draft", methods=["POST"])
@require_admin
def draft_player():
    """A team drafts a new player: creates the player, person and first assignment."""
    d = body_json()
    team_id = need_int(d, "team_id", "Team", lo=1)
    p = read_new_player(d)
    year = need_int(d, "draft_year", "Draft year", lo=1947, hi=2028)
    rnd = need_int(d, "draft_round", "Draft round", lo=1, hi=2)
    pick = need_int(d, "draft_pick", "Overall pick", lo=1, hi=60)
    if rnd == 1 and pick > 30:
        raise ApiError("Round 1 picks are numbered 1-30.")
    if rnd == 2 and pick < 31:
        raise ApiError("Round 2 picks are numbered 31-60.")
    if year - p["birth"].year < 18:
        raise ApiError("A drafted player must be at least 18 in the draft year.")
    jersey = need_int(d, "jersey_number", "Jersey number", lo=0, hi=99, required=False)
    start = need_date(d, "start_date", "Start date", required=False, allow_future=True) or date.today()

    with transaction() as cur:
        team = team_row(cur, team_id)
        cur.execute("SELECT first_name, last_name FROM player "
                    "WHERE draft_year = %s AND draft_pick = %s FOR UPDATE", (year, pick))
        taken = cur.fetchone()
        if taken:
            raise ApiError(f"Pick {pick} of {year} was already used on "
                           f"{taken['first_name']} {taken['last_name']}.", 409)
        ensure_new_player(cur, p)
        check_roster_space(cur, team_id, team["abbreviation"], 1)
        check_jersey_free(cur, team_id, team["abbreviation"], jersey)
        pid = create_player(cur, p, team_id, jersey, year, rnd, pick)
        add_assignment(cur, pid, team_id, POSITIONS[p["position"]], start, jersey)

    return jsonify(message=f"{p['first']} {p['last']} drafted by {team['abbreviation']} "
                           f"(#{pick}, round {rnd}, {year}).", player_id=pid), 201


@app.route("/api/admin/sign", methods=["POST"])
@require_admin
def sign_player():
    """Add a player to a team: either an existing free agent or a brand-new undrafted player."""
    d = body_json()
    team_id = need_int(d, "team_id", "Team", lo=1)
    jersey = need_int(d, "jersey_number", "Jersey number", lo=0, hi=99, required=False)
    start = need_date(d, "start_date", "Start date", required=False) or date.today()
    existing_id = need_int(d, "player_id", "Player", lo=1, required=False)
    new_player = None if existing_id else read_new_player(d)

    with transaction() as cur:
        team = team_row(cur, team_id)
        if existing_id:
            cur.execute("SELECT player_id, first_name, last_name, position FROM player "
                        "WHERE player_id = %s FOR UPDATE", (existing_id,))
            pl = cur.fetchone()
            if pl is None:
                raise ApiError("Player not found.", 404)
            if pl["position"] not in POSITIONS:
                raise ApiError("That player has no valid position on file; edit the player first.")
            cur.execute(
                f"SELECT t.abbreviation FROM team_assignment a JOIN team t ON t.team_id = a.team_id "
                f"WHERE a.person_id = %s AND a.end_date IS NULL AND {PLAYER_ROLE}", (existing_id,))
            current = cur.fetchone()
            if current:
                raise ApiError(f"{pl['first_name']} {pl['last_name']} is already on "
                               f"{current['abbreviation']}. Use a trade or release first.", 409)
            cur.execute("SELECT MAX(end_date) AS last_end FROM team_assignment WHERE person_id = %s",
                        (existing_id,))
            last_end = cur.fetchone()["last_end"]
            if last_end and start < last_end:
                raise ApiError(f"Cannot sign before the previous stint ended on {last_end}.", 409)
            check_roster_space(cur, team_id, team["abbreviation"], 1)
            check_jersey_free(cur, team_id, team["abbreviation"], jersey)
            pid, role_id = existing_id, POSITIONS[pl["position"]]
            name = f"{pl['first_name']} {pl['last_name']}"
            cur.execute("UPDATE player SET team_id = %s, jersey_number = %s, is_active = 1 "
                        "WHERE player_id = %s", (team_id, jersey, pid))
        else:
            ensure_new_player(cur, new_player)
            check_roster_space(cur, team_id, team["abbreviation"], 1)
            check_jersey_free(cur, team_id, team["abbreviation"], jersey)
            pid = create_player(cur, new_player, team_id, jersey)
            role_id = POSITIONS[new_player["position"]]
            name = f"{new_player['first']} {new_player['last']}"
        add_assignment(cur, pid, team_id, role_id, start, jersey)

    return jsonify(message=f"{name} signed by {team['abbreviation']}.", player_id=pid), 201


@app.route("/api/admin/release", methods=["POST"])
@require_admin
def release_player():
    """End a player's current assignment, making them a free agent."""
    d = body_json()
    pid = need_int(d, "player_id", "Player", lo=1)
    when = need_date(d, "date", "Release date", required=False, allow_future=True) or date.today()

    with transaction() as cur:
        row = lock_current_assignment(cur, pid)
        if row["start_date"] > when:
            raise ApiError(f"The player joined on {row['start_date']}, after the release date.", 409)
        cur.execute("UPDATE team_assignment SET end_date = %s, end_reason = 'Released' "
                    "WHERE assignment_id = %s", (when, row["assignment_id"]))
        cur.execute("UPDATE player SET team_id = NULL WHERE player_id = %s", (pid,))

    return jsonify(message=f"{row['first_name']} {row['last_name']} released by {row['abbreviation']}.")


if __name__ == "__main__":
    app.run(debug=True)
