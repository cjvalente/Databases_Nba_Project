"""Fetch per-game averages (PPG / RPG / APG) from the NBA API into player_season_stats.

Test:  python load_stats.py --dry-run     (prints matches, writes nothing)
Run:   python load_stats.py               (safe to re-run any time to refresh the numbers)

Uses the same DB_* environment variables as the other scripts.
Optional: set STATS_SEASON (default 2026-27); app.py reads the same variable.
"""
import os
import re
import argparse
import unicodedata

import mysql.connector
from nba_api.stats.endpoints import leaguedashplayerstats

from load_rosters import connect, call   # reuse the connection and retry helpers

SEASON = os.environ.get("STATS_SEASON", "2026-27")
SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}


def norm(name):
    """Lowercase, strip accents/punctuation/suffixes so 'Jaren Jackson Jr.' matches reliably."""
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z ]", "", s.replace("-", " "))
    return " ".join(p for p in s.split() if p not in SUFFIXES)


def fetch_league():
    df = call(
        leaguedashplayerstats.LeagueDashPlayerStats,
        season=SEASON, per_mode_detailed="PerGame",
    ).get_data_frames()[0]
    by_id, by_name = {}, {}
    for r in df.to_dict("records"):
        rec = {
            "id": int(r["PLAYER_ID"]),
            "team": r["TEAM_ABBREVIATION"],
            "gp": int(r["GP"]),
            "ppg": round(float(r["PTS"]), 1),
            "rpg": round(float(r["REB"]), 1),
            "apg": round(float(r["AST"]), 1),
        }
        by_id[rec["id"]] = rec
        by_name.setdefault(norm(r["PLAYER_NAME"]), []).append(rec)
    return by_id, by_name


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    by_id, by_name = fetch_league()
    print(f"League table for {SEASON}: {len(by_id)} players")

    conn = connect()
    cur = conn.cursor()
    cur.execute(
        "SELECT p.player_id, p.first_name, p.last_name, p.nba_player_id, t.abbreviation "
        "FROM player p LEFT JOIN team t ON t.team_id = p.team_id"
    )
    players = cur.fetchall()

    saved, no_stats, ambiguous, unmatched = 0, [], [], []
    for pid, first, last, nba_id, team in players:
        label = f"{first} {last}"
        rec = by_id.get(nba_id) if nba_id else None

        if rec is None and not nba_id:
            candidates = by_name.get(norm(label), [])
            if len(candidates) > 1:                      # same name: use the team to decide
                candidates = [c for c in candidates if c["team"] == team]
            if len(candidates) == 1:
                rec = candidates[0]
            elif len(candidates) > 1:
                ambiguous.append(label)
                continue
            else:
                unmatched.append(label)
                continue

        if rec is None:                                  # known NBA id, no games this season yet
            no_stats.append(label)
            continue

        print(f"  {label:28} {rec['gp']:>3} GP  {rec['ppg']:>5} ppg  {rec['rpg']:>5} rpg  {rec['apg']:>5} apg")
        if args.dry_run:
            continue

        if not nba_id:
            try:
                cur.execute("UPDATE player SET nba_player_id = %s WHERE player_id = %s", (rec["id"], pid))
            except mysql.connector.IntegrityError:
                print(f"  ! NBA id {rec['id']} already belongs to another player; skipped {label}")
                continue
        cur.execute(
            "INSERT INTO player_season_stats (player_id, season, games_played, ppg, rpg, apg) "
            "VALUES (%s, %s, %s, %s, %s, %s) AS new "
            "ON DUPLICATE KEY UPDATE games_played = new.games_played, "
            "ppg = new.ppg, rpg = new.rpg, apg = new.apg",
            (pid, SEASON, rec["gp"], rec["ppg"], rec["rpg"], rec["apg"]),
        )
        saved += 1

    if not args.dry_run:
        conn.commit()
    cur.close()
    conn.close()

    print(f"\nSaved stats for {saved} players." if not args.dry_run else "\nDry run: nothing written.")
    if no_stats:
        print(f"No games played yet this season ({len(no_stats)}): {', '.join(no_stats)}")
    if ambiguous:
        print(f"Ambiguous name, skipped ({len(ambiguous)}): {', '.join(ambiguous)}")
    if unmatched:
        print(f"Not found in the NBA table ({len(unmatched)}): {', '.join(unmatched)}")


if __name__ == "__main__":
    main()
