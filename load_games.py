"""Load the regular-season game results (for standings) from the NBA API.

    python load_games.py --dry-run
    python load_games.py          (safe to rerun; updates existing games)
"""
import os
import argparse

from nba_api.stats.endpoints import leaguegamelog

from load_rosters import connect, call

SEASON = os.environ.get("STATS_SEASON", "2026-27")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    df = call(
        leaguegamelog.LeagueGameLog,
        season=SEASON, player_or_team_abbreviation="T", season_type_all_star="Regular Season",
    ).get_data_frames()[0]

    games = {}
    for r in df.to_dict("records"):
        side = "home" if " vs. " in r["MATCHUP"] else "away"
        games.setdefault(r["GAME_ID"], {})[side] = r

    conn = connect()
    cur = conn.cursor()
    cur.execute("SELECT abbreviation, team_id FROM team")
    team_ids = dict(cur.fetchall())

    saved = skipped = 0
    for gid, g in games.items():
        if "home" not in g or "away" not in g:
            skipped += 1
            continue
        h, a = g["home"], g["away"]
        if h["TEAM_ABBREVIATION"] not in team_ids or a["TEAM_ABBREVIATION"] not in team_ids:
            skipped += 1
            continue
        if args.dry_run:
            if saved < 5:
                print(f"{h['GAME_DATE']}  {a['TEAM_ABBREVIATION']} {a['PTS']} @ {h['TEAM_ABBREVIATION']} {h['PTS']}")
            saved += 1
            continue
        cur.execute(
            "INSERT INTO games (nba_game_id, season, game_date, home_team_id, away_team_id, home_score, away_score) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s) AS new "
            "ON DUPLICATE KEY UPDATE home_score = new.home_score, away_score = new.away_score",
            (gid, SEASON, str(h["GAME_DATE"])[:10], team_ids[h["TEAM_ABBREVIATION"]],
             team_ids[a["TEAM_ABBREVIATION"]], int(h["PTS"]), int(a["PTS"])),
        )
        saved += 1

    if not args.dry_run:
        conn.commit()
    cur.close()
    conn.close()
    print(f"{'Would save' if args.dry_run else 'Saved'} {saved} games; skipped {skipped}.")


if __name__ == "__main__":
    main()
