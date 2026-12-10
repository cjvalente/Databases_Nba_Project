import os
import re
import time
import secrets
from contextlib import contextmanager
from datetime import date
from functools import wraps

from flask import Flask, jsonify, request, send_from_directory, session, g
from werkzeug.exceptions import HTTPException
from werkzeug.security import generate_password_hash, check_password_hash
import mysql.connector

app = Flask(__name__, static_folder="static", static_url_path="")
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)   # set SECRET_KEY to keep logins across restarts
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=8 * 3600,
)

ROSTER_TYPE = os.environ.get("ROSTER_TYPE", "ACTIVE")
MAX_ROSTER = int(os.environ.get("MAX_ROSTER", "15"))
STATS_SEASON = os.environ.get("STATS_SEASON", "2026-27")
POSITIONS = {"PG": 1, "SG": 2, "SF": 3, "PF": 4, "C": 5}      # position -> role_id
PLAYER_ROLE = "a.role_id BETWEEN 1 AND 5"                       # role ids 1-5 are the player roles
NAME_RE = re.compile(r"^[\w'’.\- ]+$")
USER_RE = re.compile(r"^[A-Za-z0-9_.-]{3,30}$")
SEASON_RE = re.compile(r"^\d{4}-\d{2}$")
STAT_COLS = {"ppg": "s.ppg", "rpg": "s.rpg", "apg": "s.apg"}    # whitelist for the leaders query

DUMMY_HASH = generate_password_hash("not-a-real-password")      # makes unknown users cost the same time
FAILS = {}                                                       # (ip, username) -> failure timestamps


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
    return jsonify(error="That change breaks a database rule (duplicate, invalid value, or related records exist)."), 409


@app.errorhandler(Exception)
def handle_error(e):
    if isinstance(e, HTTPException):
        return jsonify(error=e.description), e.code
    app.logger.exception(e)
    return jsonify(error="Something went wrong on the server."), 500


# ----------------------------------------------------------------- auth
def require_role(*roles):
    def deco(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            uid = session.get("uid")
            if not uid:
                raise ApiError("Please log in.", 401)
            user = query("SELECT user_id, username, role FROM users WHERE user_id = %s", (uid,), one=True)
            if user is None:
                session.clear()
                raise ApiError("Please log in.", 401)
            if user["role"] not in roles:
                raise ApiError("You do not have permission to do that.", 403)
            g.user = user
            return fn(*args, **kwargs)
        return wrapper
    return deco


def too_many_failures(key):
    now = time.time()
    recent = [t for t in FAILS.get(key, []) if now - t < 300]
    FAILS[key] = recent
    return len(recent) >= 5


def start_session(user_id):
    session.clear()                      # new session on login (prevents session fixation)
    session["uid"] = user_id
    session.permanent = True


@app.route("/api/me")
def me():
    user = None
    if session.get("uid"):
        user = query("SELECT user_id, username, role FROM users WHERE user_id = %s", (session["uid"],), one=True)
    return jsonify(user=user, season=STATS_SEASON)


@app.route("/api/register", methods=["POST"])
def register():
    d = body_json()
    username = need_text(d, "username", "Username", 30, pattern=USER_RE)
    password = d.get("password")
    if not isinstance(password, str) or not 8 <= len(password) <= 128:
        raise ApiError("Password must be 8 to 128 characters.")
    try:
        with transaction() as cur:
            cur.execute("INSERT INTO users (username, password_hash, role) VALUES (%s, %s, 'viewer')",
                        (username, generate_password_hash(password)))
            uid = cur.lastrowid
    except mysql.connector.IntegrityError:
        raise ApiError("That username is already taken.", 409)
    start_session(uid)
    return jsonify(user={"user_id": uid, "username": username, "role": "viewer"}), 201


@app.route("/api/login", methods=["POST"])
def login():
    d = body_json()
    username = need_text(d, "username", "Username", 30)
    password = d.get("password")
    if not isinstance(password, str) or not password or len(password) > 128:
        raise ApiError("Enter your password.")
    key = (request.remote_addr, username.lower())
    if too_many_failures(key):
        raise ApiError("Too many failed attempts. Wait a few minutes and try again.", 429)
    row = query("SELECT user_id, username, password_hash, role FROM users WHERE username = %s",
                (username,), one=True)
    ok = check_password_hash(row["password_hash"] if row else DUMMY_HASH, password)
    if not row or not ok:
        FAILS.setdefault(key, []).append(time.time())
        raise ApiError("Wrong username or password.", 401)
    FAILS.pop(key, None)
    start_session(row["user_id"])
    return jsonify(user={"user_id": row["user_id"], "username": row["username"], "role": row["role"]})


@app.route("/api/logout", methods=["POST"])
def logout():
    session.clear()
    return jsonify(ok=True)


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


def read_new_player(d, birth_required=True):
    pos = (need_text(d, "position", "Position", 2) or "").upper()
    if pos not in POSITIONS:
        raise ApiError("Position must be PG, SG, SF, PF or C.")
    return {
        "first": need_text(d, "first_name", "First name", pattern=NAME_RE),
        "last": need_text(d, "last_name", "Last name", pattern=NAME_RE),
        "birth": need_date(d, "birth_date", "Birth date", required=birth_required),
        "height": need_num(d, "height_cm", "Height (cm)", 150, 250),
        "weight": need_num(d, "weight_kg", "Weight (kg)", 40, 200),
        "position": pos,
        "country": need_text(d, "country", "Country", required=False),
    }


def read_draft_info(d, birth):
    """Optional draft year/round/pick; all three or none."""
    year = need_int(d, "draft_year", "Draft year", lo=1947, hi=date.today().year, required=False)
    rnd = need_int(d, "draft_round", "Draft round", lo=1, hi=2, required=False)
    pick = need_int(d, "draft_pick", "Overall pick", lo=1, hi=60, required=False)
    if year is None and rnd is None and pick is None:
        return None, None, None
    if year is None or rnd is None or pick is None:
        raise ApiError("Enter the draft year, round and pick together (or leave all three empty).")
    if rnd == 1 and pick > 30:
        raise ApiError("Round 1 picks are numbered 1-30.")
    if rnd == 2 and pick < 31:
        raise ApiError("Round 2 picks are numbered 31-60.")
    if birth and year - birth.year < 18:
        raise ApiError("A drafted player must be at least 18 in the draft year.")
    return year, rnd, pick


def season_arg():
    s = request.args.get("season", STATS_SEASON).strip()
    if not SEASON_RE.match(s):
        raise ApiError("Season must look like 2026-27.")
    return s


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


def check_jersey_free(cur, team_id, abbr, jersey, exclude_person=0):
    if jersey is None:
        return
    cur.execute(
        f"SELECT p.first_name, p.last_name FROM team_assignment a "
        f"JOIN player p ON p.player_id = a.person_id "
        f"WHERE a.team_id = %s AND a.end_date IS NULL AND a.jersey_number = %s "
        f"AND a.person_id <> %s AND {PLAYER_ROLE}",
        (team_id, jersey, exclude_person))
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


def sync_player_team(cur, pid):
    """Keep the redundant player.team_id / jersey_number in step with the open assignment."""
    cur.execute(
        f"SELECT a.team_id, a.jersey_number FROM team_assignment a "
        f"WHERE a.person_id = %s AND a.end_date IS NULL AND {PLAYER_ROLE}", (pid,))
    row = cur.fetchone()
    cur.execute("UPDATE player SET team_id = %s, jersey_number = %s WHERE player_id = %s",
                (row["team_id"], row["jersey_number"], pid) if row else (None, None, pid))


def read_stint(d):
    team_id = need_int(d, "team_id", "Team", lo=1)
    start = need_date(d, "start_date", "Start date")
    end = need_date(d, "end_date", "End date", required=False)
    if end and end < start:
        raise ApiError("The end date cannot be before the start date.")
    jersey = need_int(d, "jersey_number", "Jersey number", lo=0, hi=99, required=False)
    reason = need_text(d, "end_reason", "End reason", 40, required=False) if end else None
    return team_id, start, end, jersey, reason


def check_no_overlap(cur, pid, start, end, exclude_id):
    cur.execute(
        "SELECT t.abbreviation, CAST(a.start_date AS CHAR) AS s, CAST(a.end_date AS CHAR) AS e "
        "FROM team_assignment a JOIN team t ON t.team_id = a.team_id "
        "WHERE a.person_id = %s AND a.assignment_id <> %s "
        "AND a.start_date < COALESCE(%s, '9999-12-31') "
        "AND COALESCE(a.end_date, '9999-12-31') > %s LIMIT 1",
        (pid, exclude_id, end, start))
    row = cur.fetchone()
    if row:
        raise ApiError(f"That overlaps the {row['abbreviation']} stint ({row['s']} to {row['e'] or 'present'}).", 409)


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
    rec = query("""
        SELECT COUNT(*) AS gp,
               COALESCE(SUM((home_team_id = %s AND home_score > away_score)
                         OR (away_team_id = %s AND away_score > home_score)), 0) AS w
        FROM games WHERE season = %s AND (home_team_id = %s OR away_team_id = %s)
    """, (team_id, team_id, STATS_SEASON, team_id, team_id), one=True)
    row["games"] = int(rec["gp"])
    row["wins"] = int(rec["w"])
    row["losses"] = row["games"] - row["wins"]
    return jsonify(row)


@app.route("/api/teams/<int:team_id>/players")
def team_players(team_id):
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


@app.route("/api/teams/<int:team_id>/games")
def team_games(team_id):
    season = season_arg()
    limit = need_int(request.args, "limit", "Limit", 1, 100, required=False) or 15
    rows = query("""
        SELECT g.game_id, CAST(g.game_date AS CHAR) AS game_date,
               IF(g.home_team_id = %s, 'home', 'away') AS side,
               opp.abbreviation AS opp,
               IF(g.home_team_id = %s, g.home_score, g.away_score) AS pts_for,
               IF(g.home_team_id = %s, g.away_score, g.home_score) AS pts_against
        FROM games g
        JOIN team opp ON opp.team_id = IF(g.home_team_id = %s, g.away_team_id, g.home_team_id)
        WHERE g.season = %s AND (g.home_team_id = %s OR g.away_team_id = %s)
        ORDER BY g.game_date DESC, g.game_id DESC
        LIMIT %s
    """, (team_id, team_id, team_id, team_id, season, team_id, team_id, limit))
    return jsonify(rows)


@app.route("/api/standings")
def standings():
    season = season_arg()
    rows = query("""
        WITH results AS (
            SELECT home_team_id AS team_id, (home_score > away_score) AS win,
                   home_score AS pf, away_score AS pa FROM games WHERE season = %s
            UNION ALL
            SELECT away_team_id, (away_score > home_score), away_score, home_score
            FROM games WHERE season = %s
        ),
        agg AS (
            SELECT team_id, SUM(win) AS w, COUNT(*) - SUM(win) AS l,
                   SUM(pf) AS pf, SUM(pa) AS pa, SUM(win) / COUNT(*) AS pct
            FROM results GROUP BY team_id
        )
        SELECT t.team_id, t.abbreviation, CONCAT(t.city, ' ', t.name) AS team_name,
               d.name AS division_name,
               CAST(agg.w AS SIGNED) AS wins, CAST(agg.l AS SIGNED) AS losses,
               ROUND(agg.pct, 3) AS pct,
               ROUND((agg.pf - agg.pa) / (agg.w + agg.l), 1) AS diff,
               RANK() OVER (ORDER BY agg.pct DESC, agg.pf - agg.pa DESC) AS league_rank,
               RANK() OVER (PARTITION BY t.division_id ORDER BY agg.pct DESC, agg.pf - agg.pa DESC) AS div_rank
        FROM agg
        JOIN team t ON t.team_id = agg.team_id
        JOIN division d ON d.division_id = t.division_id
        ORDER BY league_rank, t.city
    """, (season, season))
    return jsonify(rows)


@app.route("/api/divisions")
def divisions():
    return jsonify(query("SELECT division_id, name FROM division ORDER BY name"))


@app.route("/api/divisions/<int:division_id>/teams")
def division_teams(division_id):
    rows = query("""
        SELECT t.team_id, t.abbreviation, t.city, t.name, t.is_active
        FROM team t WHERE t.division_id = %s ORDER BY t.city
    """, (division_id,))
    return jsonify(rows)


@app.route("/api/leaders")
def leaders():
    season = season_arg()
    col = STAT_COLS.get(request.args.get("stat", "ppg"))
    if col is None:
        raise ApiError("Stat must be ppg, rpg or apg.")
    min_gp = need_int(request.args, "min_gp", "Minimum games", 0, 82, required=False)
    min_gp = 5 if min_gp is None else min_gp
    limit = need_int(request.args, "limit", "Limit", 1, 100, required=False) or 25
    rows = query(f"""
        WITH ranked AS (
            SELECT s.player_id, s.games_played, s.ppg, s.rpg, s.apg, a.team_id,
                   RANK() OVER (ORDER BY {col} DESC) AS league_rank,
                   RANK() OVER (PARTITION BY a.team_id ORDER BY {col} DESC) AS team_rank
            FROM player_season_stats s
            JOIN team_assignment a
              ON a.person_id = s.player_id AND a.end_date IS NULL AND {PLAYER_ROLE}
            WHERE s.season = %s AND s.games_played >= %s
        )
        SELECT r.league_rank, r.team_rank, p.player_id, p.first_name, p.last_name, p.position,
               t.abbreviation AS team_abbr, r.games_played, r.ppg, r.rpg, r.apg
        FROM ranked r
        JOIN player p ON p.player_id = r.player_id
        JOIN team t ON t.team_id = r.team_id
        ORDER BY r.league_rank, p.last_name
        LIMIT %s
    """, (season, min_gp, limit))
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


def get_player(pid):
    return query("""
        SELECT p.player_id, p.first_name, p.last_name,
               CAST(p.birth_date AS CHAR) AS birth_date,
               p.height_cm, p.weight_kg, p.position,
               a.jersey_number,
               p.country, p.draft_year, p.draft_round, p.draft_pick,
               p.is_active,
               t.team_id, CONCAT(t.city, ' ', t.name) AS team_name, t.abbreviation AS team_abbr,
               s.season AS stats_season, s.games_played, s.ppg, s.rpg, s.apg
        FROM player p
        LEFT JOIN team_assignment a
               ON a.person_id = p.player_id AND a.end_date IS NULL
        LEFT JOIN team t ON t.team_id = a.team_id
        LEFT JOIN player_season_stats s
               ON s.player_id = p.player_id AND s.season = %s
        WHERE p.player_id = %s
    """, (STATS_SEASON, pid), one=True)


def get_history(pid):
    return query("""
        SELECT a.assignment_id, a.team_id, t.abbreviation,
               CONCAT(t.city, ' ', t.name) AS team_name,
               CAST(a.start_date AS CHAR) AS start_date,
               CAST(a.end_date AS CHAR) AS end_date,
               a.jersey_number, a.roster_type, a.end_reason
        FROM team_assignment a
        JOIN team t ON t.team_id = a.team_id
        WHERE a.person_id = %s
        ORDER BY a.start_date, a.assignment_id
    """, (pid,))


@app.route("/api/players/<int:player_id>")
def player_detail(player_id):
    row = get_player(player_id)
    if row is None:
        return jsonify(error="Player not found."), 404
    return jsonify(row)


@app.route("/api/players/<int:player_id>/history")
def player_history(player_id):
    return jsonify(get_history(player_id))


@app.route("/api/players/<int:player_id>/seasons")
def player_seasons(player_id):
    rows = query("""
        SELECT season, games_played, ppg, rpg, apg
        FROM player_season_stats WHERE player_id = %s ORDER BY season
    """, (player_id,))
    return jsonify(rows)


@app.route("/api/players/<int:player_id>/teammates")
def player_teammates(player_id):
    """Everyone who was on the same team at the same time (self-join on overlapping date ranges)."""
    rows = query("""
        SELECT p.player_id, p.first_name, p.last_name, p.position,
               GROUP_CONCAT(DISTINCT t.abbreviation ORDER BY t.abbreviation SEPARATOR ', ') AS teams,
               CAST(SUM(GREATEST(0, DATEDIFF(
                   LEAST(COALESCE(a1.end_date, CURDATE()), COALESCE(a2.end_date, CURDATE())),
                   GREATEST(a1.start_date, a2.start_date)))) AS SIGNED) AS days_together
        FROM team_assignment a1
        JOIN team_assignment a2
          ON a2.team_id = a1.team_id AND a2.person_id <> a1.person_id
         AND a2.start_date < COALESCE(a1.end_date, '9999-12-31')
         AND COALESCE(a2.end_date, '9999-12-31') > a1.start_date
        JOIN player p ON p.player_id = a2.person_id
        JOIN team t ON t.team_id = a1.team_id
        WHERE a1.person_id = %s AND a1.role_id BETWEEN 1 AND 5 AND a2.role_id BETWEEN 1 AND 5
        GROUP BY p.player_id, p.first_name, p.last_name, p.position
        ORDER BY days_together DESC, p.last_name
        LIMIT 200
    """, (player_id,))
    return jsonify(rows)


@app.route("/api/compare")
def compare():
    try:
        ids = list(dict.fromkeys(int(x) for x in request.args.get("ids", "").split(",") if x.strip()))
    except ValueError:
        raise ApiError("Invalid player list.")
    if not 2 <= len(ids) <= 3:
        raise ApiError("Pick 2 or 3 players to compare.")
    players = []
    for pid in ids:
        p = get_player(pid)
        if p is None:
            raise ApiError(f"Player {pid} not found.", 404)
        players.append({"player": p, "history": get_history(pid)})
    together = []
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            r = query("""
                SELECT CAST(COALESCE(SUM(GREATEST(0, DATEDIFF(
                           LEAST(COALESCE(x.end_date, CURDATE()), COALESCE(y.end_date, CURDATE())),
                           GREATEST(x.start_date, y.start_date)))), 0) AS SIGNED) AS days,
                       GROUP_CONCAT(DISTINCT t.abbreviation SEPARATOR ', ') AS teams
                FROM team_assignment x
                JOIN team_assignment y ON y.team_id = x.team_id AND y.person_id = %s
                JOIN team t ON t.team_id = x.team_id
                WHERE x.person_id = %s
                  AND x.start_date < COALESCE(y.end_date, '9999-12-31')
                  AND COALESCE(x.end_date, '9999-12-31') > y.start_date
                  AND x.role_id BETWEEN 1 AND 5 AND y.role_id BETWEEN 1 AND 5
            """, (ids[j], ids[i]), one=True)
            together.append({"a": ids[i], "b": ids[j], "days": r["days"], "teams": r["teams"]})
    return jsonify(players=players, together=together)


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
    rows = query(f"""
        SELECT p.player_id, p.first_name, p.last_name,
               GROUP_CONCAT(DISTINCT t.abbreviation ORDER BY t.abbreviation) AS teams
        FROM player p
        JOIN team_assignment a ON a.person_id = p.player_id
        JOIN team t ON t.team_id = a.team_id
        WHERE a.team_id IN ({marks})
        GROUP BY p.player_id, p.first_name, p.last_name
        HAVING COUNT(DISTINCT a.team_id) = %s
        ORDER BY p.last_name, p.first_name
    """, tuple(ids) + (len(ids),))
    return jsonify(rows)


# ------------------------------------------------------ admin transactions
@app.route("/api/admin/trade", methods=["POST"])
@require_role("admin")
def trade():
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

        check_roster_space(cur, team_a, info[team_a]["abbreviation"], len(out_b), len(out_a))
        check_roster_space(cur, team_b, info[team_b]["abbreviation"], len(out_a), len(out_b))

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
                jersey = None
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
@require_role("admin")
def draft_player():
    d = body_json()
    team_id = need_int(d, "team_id", "Team", lo=1)
    p = read_new_player(d)
    year = need_int(d, "draft_year", "Draft year", lo=1947, hi=date.today().year)
    rnd = need_int(d, "draft_round", "Draft round", lo=1, hi=2)
    pick = need_int(d, "draft_pick", "Overall pick", lo=1, hi=60)
    read_draft_info({"draft_year": year, "draft_round": rnd, "draft_pick": pick}, p["birth"])
    jersey = need_int(d, "jersey_number", "Jersey number", lo=0, hi=99, required=False)
    start = need_date(d, "start_date", "Start date", required=False) or date.today()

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
@require_role("admin")
def sign_player():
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
@require_role("admin")
def release_player():
    d = body_json()
    pid = need_int(d, "player_id", "Player", lo=1)
    when = need_date(d, "date", "Release date", required=False) or date.today()
    with transaction() as cur:
        row = lock_current_assignment(cur, pid)
        if row["start_date"] > when:
            raise ApiError(f"The player joined on {row['start_date']}, after the release date.", 409)
        cur.execute("UPDATE team_assignment SET end_date = %s, end_reason = 'Released' "
                    "WHERE assignment_id = %s", (when, row["assignment_id"]))
        cur.execute("UPDATE player SET team_id = NULL WHERE player_id = %s", (pid,))
    return jsonify(message=f"{row['first_name']} {row['last_name']} released by {row['abbreviation']}.")


# ---------------------------------------------- admin: edit / delete records
@app.route("/api/admin/players/<int:pid>", methods=["PUT"])
@require_role("admin")
def edit_player(pid):
    d = body_json()
    p = read_new_player(d, birth_required=False)
    year, rnd, pick = read_draft_info(d, p["birth"])
    active = 1 if d.get("is_active", True) else 0
    with transaction() as cur:
        cur.execute("SELECT player_id FROM player WHERE player_id = %s FOR UPDATE", (pid,))
        if cur.fetchone() is None:
            raise ApiError("Player not found.", 404)
        cur.execute("SELECT player_id FROM player WHERE first_name = %s AND last_name = %s "
                    "AND birth_date <=> %s AND player_id <> %s", (p["first"], p["last"], p["birth"], pid))
        if cur.fetchone():
            raise ApiError("Another player already has that name and birth date.", 409)
        if year is not None:
            cur.execute("SELECT first_name, last_name FROM player WHERE draft_year = %s "
                        "AND draft_pick = %s AND player_id <> %s", (year, pick, pid))
            taken = cur.fetchone()
            if taken:
                raise ApiError(f"Pick {pick} of {year} belongs to {taken['first_name']} {taken['last_name']}.", 409)
        cur.execute(
            "UPDATE player SET first_name=%s, last_name=%s, birth_date=%s, height_cm=%s, weight_kg=%s, "
            "position=%s, country=%s, draft_year=%s, draft_round=%s, draft_pick=%s, is_active=%s "
            "WHERE player_id=%s",
            (p["first"], p["last"], p["birth"], p["height"], p["weight"], p["position"], p["country"],
             year, rnd, pick, active, pid))
        cur.execute("UPDATE person SET first_name = %s, last_name = %s WHERE person_id = %s",
                    (p["first"], p["last"], pid))
        cur.execute("UPDATE team_assignment SET role_id = %s WHERE person_id = %s "
                    "AND role_id BETWEEN 1 AND 5", (POSITIONS[p["position"]], pid))
    return jsonify(message=f"{p['first']} {p['last']} updated.")


@app.route("/api/admin/players/<int:pid>", methods=["DELETE"])
@require_role("admin")
def delete_player(pid):
    force = request.args.get("force") == "1"
    with transaction() as cur:
        cur.execute("SELECT first_name, last_name FROM player WHERE player_id = %s FOR UPDATE", (pid,))
        pl = cur.fetchone()
        if pl is None:
            raise ApiError("Player not found.", 404)
        cur.execute("SELECT COUNT(*) AS n FROM team_assignment WHERE person_id = %s", (pid,))
        n = cur.fetchone()["n"]
        if n and not force:
            raise ApiError(f"{pl['first_name']} {pl['last_name']} has {n} team stint(s) on record.", 409)
        cur.execute("DELETE FROM team_assignment WHERE person_id = %s", (pid,))
        cur.execute("DELETE FROM player_season_stats WHERE player_id = %s", (pid,))
        cur.execute("DELETE FROM player WHERE player_id = %s", (pid,))
        cur.execute("DELETE FROM person WHERE person_id = %s", (pid,))
    return jsonify(message=f"{pl['first_name']} {pl['last_name']} deleted.")


@app.route("/api/admin/players/<int:pid>/stints", methods=["POST"])
@require_role("admin")
def add_stint(pid):
    team_id, start, end, jersey, reason = read_stint(body_json())
    with transaction() as cur:
        cur.execute("SELECT position FROM player WHERE player_id = %s FOR UPDATE", (pid,))
        pl = cur.fetchone()
        if pl is None:
            raise ApiError("Player not found.", 404)
        role_id = POSITIONS.get(pl["position"])
        if role_id is None:
            raise ApiError("Give the player a valid position before adding stints.")
        team = team_row(cur, team_id)
        check_no_overlap(cur, pid, start, end, 0)
        if end is None:
            check_jersey_free(cur, team_id, team["abbreviation"], jersey, pid)
        cur.execute(
            "INSERT INTO team_assignment (person_id, team_id, role_id, start_date, end_date, "
            "jersey_number, roster_type, end_reason) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (pid, team_id, role_id, start, end, jersey, ROSTER_TYPE, reason))
        sync_player_team(cur, pid)
    return jsonify(message=f"Stint with {team['abbreviation']} added."), 201


@app.route("/api/admin/stints/<int:aid>", methods=["PUT"])
@require_role("admin")
def edit_stint(aid):
    team_id, start, end, jersey, reason = read_stint(body_json())
    with transaction() as cur:
        cur.execute("SELECT person_id FROM team_assignment WHERE assignment_id = %s FOR UPDATE", (aid,))
        row = cur.fetchone()
        if row is None:
            raise ApiError("Stint not found.", 404)
        pid = row["person_id"]
        team = team_row(cur, team_id)
        check_no_overlap(cur, pid, start, end, aid)
        if end is None:
            check_jersey_free(cur, team_id, team["abbreviation"], jersey, pid)
        cur.execute(
            "UPDATE team_assignment SET team_id=%s, start_date=%s, end_date=%s, jersey_number=%s, "
            "end_reason=%s WHERE assignment_id=%s", (team_id, start, end, jersey, reason, aid))
        sync_player_team(cur, pid)
    return jsonify(message="Stint updated.")


@app.route("/api/admin/stints/<int:aid>", methods=["DELETE"])
@require_role("admin")
def delete_stint(aid):
    with transaction() as cur:
        cur.execute("SELECT person_id FROM team_assignment WHERE assignment_id = %s FOR UPDATE", (aid,))
        row = cur.fetchone()
        if row is None:
            raise ApiError("Stint not found.", 404)
        cur.execute("DELETE FROM team_assignment WHERE assignment_id = %s", (aid,))
        sync_player_team(cur, row["person_id"])
    return jsonify(message="Stint deleted.")


if __name__ == "__main__":
    app.run(debug=True)
