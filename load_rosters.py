"""One-time loader: top 12 players per team (by minutes this season) plus each
player's team history, pulled from the NBA stats API into your MySQL tables.

Setup:  pip install nba_api pandas mysql-connector-python
Test:   python load_rosters.py --team CHI --dry-run   (prints, writes nothing)
Run:    python load_rosters.py                         (writes to the database)

Uses the same DB_USER / DB_PASSWORD / DB_HOST / DB_PORT / DB_NAME env vars.
"""
import os
import sys
import time
import argparse
from datetime import date

import mysql.connector
from nba_api.stats.static import teams as nba_teams
from nba_api.stats.endpoints import (
    leaguedashplayerstats,
    commonplayerinfo,
    playercareerstats,
)

SEASON = "2026-27"
CURRENT_START_YEAR = 2026
PER_TEAM = 12
PAUSE = 0.8
ROSTER_TYPE = "ACTIVE"   # CHANGE to a value your chk_ta_roster constraint allows

ROLE_BY_POS = {"PG": 1, "SG": 2, "SF": 3, "PF": 4, "C": 5}
POS_MAP = {
    "Guard": "PG", "Guard-Forward": "SG", "Forward-Guard": "SF",
    "Forward": "PF", "Forward-Center": "PF", "Center-Forward": "C", "Center": "C",
}


def connect():
    conn = mysql.connector.connect(
        host=os.environ.get("DB_HOST", "localhost"),
        port=int(os.environ.get("DB_PORT", "3306")),
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        database=os.environ.get("DB_NAME", "NBA"),
    )
    conn.autocommit = False
    return conn


def call(cls, **kw):
    """Call an nba_api endpoint politely, retrying on failure."""
    for attempt in range(4):
        try:
            time.sleep(PAUSE)
            return cls(timeout=60, **kw)
        except Exception as e:
            print(f"  retry {attempt + 1}: {e}")
            time.sleep(3 * (attempt + 1))
    raise RuntimeError("NBA API kept failing. Try again later or from another network.")


def top_players(only_team=None):
    df = call(
        leaguedashplayerstats.LeagueDashPlayerStats,
        season=SEASON, per_mode_detailed="Totals",
    ).get_data_frames()[0]
    out = {}
    for abbr, grp in df.groupby("TEAM_ABBREVIATION"):
        if only_team and abbr != only_team:
            continue
        out[abbr] = grp.sort_values("MIN", ascending=False).head(PER_TEAM)["PLAYER_ID"].tolist()
    return out


def to_cm(h):
    try:
        ft, inch = h.split("-")
        return round((int(ft) * 12 + int(inch)) * 2.54, 2)
    except Exception:
        return None


def to_kg(w):
    try:
        return round(int(w) * 0.45359237, 2)
    except Exception:
        return None


def to_int(v):
    try:
        return int(v)
    except Exception:
        return None


def player_details(pid):
    r = call(commonplayerinfo.CommonPlayerInfo, player_id=pid).get_data_frames()[0].iloc[0]
    jersey = to_int(r["JERSEY"])
    if jersey is not None and not 0 <= jersey <= 99:
        jersey = None
    birth = str(r["BIRTHDATE"])[:10] if r["BIRTHDATE"] else None
    return {
        "first": r["FIRST_NAME"],
        "last": r["LAST_NAME"],
        "birth": birth,
        "height": to_cm(r["HEIGHT"]),
        "weight": to_kg(r["WEIGHT"]),
        "position": POS_MAP.get(r["POSITION"], "SF"),
        "jersey": jersey,
        "country": r["COUNTRY"] or None,
        "draft_year": to_int(r["DRAFT_YEAR"]),
        "draft_round": to_int(r["DRAFT_ROUND"]),
        "draft_pick": to_int(r["DRAFT_NUMBER"]),
        "team": r["TEAM_ABBREVIATION"],
    }


def build_stints(pid, current_abbr, id_to_abbr):
    """Merge consecutive seasons on one team into stints (season-level dates)."""
    df = call(playercareerstats.PlayerCareerStats, player_id=pid).get_data_frames()[0]
    stints = []
    for r in df.to_dict("records"):
        if r["TEAM_ID"] not in id_to_abbr:   # skips the 'TOT' rows for traded seasons
            continue
        abbr = id_to_abbr[r["TEAM_ID"]]
        y = int(r["SEASON_ID"][:4])
        if stints and stints[-1]["abbr"] == abbr and y - stints[-1]["end_year"] <= 1:
            stints[-1]["end_year"] = y
        else:
            stints.append({"abbr": abbr, "start_year": y, "end_year": y, "start": f"{y}-10-01"})

    # Make sure the last stint is the current team and left open.
    if stints and stints[-1]["abbr"] != current_abbr:
        stints[-1]["leaves"] = date.today().isoformat()
        stints.append({"abbr": current_abbr, "start_year": CURRENT_START_YEAR,
                       "end_year": CURRENT_START_YEAR, "start": date.today().isoformat()})
    if not stints:
        stints.append({"abbr": current_abbr, "start_year": CURRENT_START_YEAR,
                       "end_year": CURRENT_START_YEAR, "start": f"{CURRENT_START_YEAR}-10-01"})

    for i, s in enumerate(stints):
        nxt = stints[i + 1] if i + 1 < len(stints) else None
        if nxt is None:
            s["end"] = None                       # current team stays open
        elif "leaves" in s:
            s["end"] = s["leaves"]
        elif nxt["start_year"] == s["end_year"]:  # mid-season trade: placeholder date
            boundary = f"{s['end_year'] + 1}-01-15"
            s["end"] = boundary
            nxt["start"] = boundary
        else:
            s["end"] = f"{s['end_year'] + 1}-06-30"
    return stints


def save_player(cur, d, stints, team_ids):
    cur.execute(
        "SELECT player_id FROM player WHERE first_name = %s AND last_name = %s "
        "AND (birth_date IS NULL OR birth_date = %s) LIMIT 1",
        (d["first"], d["last"], d["birth"]),
    )
    row = cur.fetchone()
    values = (d["birth"], d["height"], d["weight"], d["position"], d["jersey"], d["country"],
              d["draft_year"], d["draft_round"], d["draft_pick"], team_ids[d["team"]])
    if row:
        pid = row[0]
        cur.execute(
            "UPDATE player SET birth_date=%s, height_cm=%s, weight_kg=%s, position=%s, "
            "jersey_number=%s, country=%s, draft_year=%s, draft_round=%s, draft_pick=%s, "
            "team_id=%s, is_active=1 WHERE player_id=%s",
            values + (pid,),
        )
    else:
        cur.execute(
            "INSERT INTO player (first_name, last_name, birth_date, height_cm, weight_kg, "
            "position, jersey_number, country, draft_year, draft_round, draft_pick, team_id, is_active) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1)",
            (d["first"], d["last"]) + values,
        )
        pid = cur.lastrowid
    cur.execute(
        "INSERT IGNORE INTO person (person_id, first_name, last_name) VALUES (%s, %s, %s)",
        (pid, d["first"], d["last"]),
    )
    cur.execute("DELETE FROM team_assignment WHERE person_id = %s", (pid,))
    role_id = ROLE_BY_POS[d["position"]]
    for s in stints:
        jersey = d["jersey"] if s["end"] is None else None
        cur.execute(
            "INSERT INTO team_assignment (person_id, team_id, role_id, start_date, end_date, "
            "jersey_number, roster_type, end_reason) VALUES (%s,%s,%s,%s,%s,%s,%s,NULL)",
            (pid, team_ids[s["abbr"]], role_id, s["start"], s["end"], jersey, ROSTER_TYPE),
        )
    return pid


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--team", help="only this team abbreviation, e.g. CHI")
    args = ap.parse_args()

    id_to_abbr = {t["id"]: t["abbreviation"] for t in nba_teams.get_teams()}
    conn = connect()
    cur = conn.cursor()
    cur.execute("SELECT abbreviation, team_id FROM team")
    team_ids = dict(cur.fetchall())

    missing = set(id_to_abbr.values()) - set(team_ids)
    if missing:
        sys.exit(f"These abbreviations are not in your team table: {sorted(missing)}")

    if not args.dry_run:
        # Keep new player ids from colliding with existing person ids.
        cur.execute("SELECT COALESCE(MAX(person_id), 0) FROM person")
        max_person = cur.fetchone()[0]
        cur.execute("SELECT COALESCE(MAX(player_id), 0) FROM player")
        if max_person > cur.fetchone()[0]:
            cur.execute(f"ALTER TABLE player AUTO_INCREMENT = {int(max_person) + 1}")

    touched = []
    rosters = top_players(args.team)
    for abbr, pids in sorted(rosters.items()):
        print(f"\n{abbr}: {len(pids)} players")
        for pid in pids:
            try:
                d = player_details(pid)
                stints = build_stints(pid, d["team"], id_to_abbr)
                path = " > ".join(f"{s['abbr']} {s['start'][:4]}" for s in stints)
                print(f"  {d['first']} {d['last']}: {path}")
                if args.dry_run:
                    continue
                touched.append(save_player(cur, d, stints, team_ids))
                conn.commit()
            except Exception as e:
                conn.rollback()
                print(f"  SKIPPED player {pid}: {e}")

    if not args.dry_run and touched and not args.team:
        marks = ",".join(["%s"] * len(touched))
        cur.execute(
            f"SELECT player_id, first_name, last_name FROM player WHERE player_id NOT IN ({marks})",
            tuple(touched),
        )
        left = cur.fetchall()
        print(f"\n{len(left)} existing players were not in any top-12 list (left unchanged):")
        for r in left:
            print("  ", r)

    cur.close()
    conn.close()


if __name__ == "__main__":
    main()
