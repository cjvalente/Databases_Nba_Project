"""NBA Database Team Viewer (Python)

First set your connection details as environment variables in this terminal
(never type the password into this file):

    PowerShell:      $env:DB_USER="root"; $env:DB_PASSWORD="<your password>"
    macOS / Linux:   export DB_USER=root DB_PASSWORD='<your password>'

Optional overrides:
    DB_HOST (default: localhost)
    DB_PORT (default: 3306)
    DB_NAME (default: NBA)

Then run from this folder, with mysql-connector-python installed:

    python nba_team_viewer.py check                # confirm env vars and DB connection
    python nba_team_viewer.py show                 # print all 30 NBA teams
    python nba_team_viewer.py show CHI             # print a single team by abbreviation (e.g., CHI or MIL)
    python nba_team_viewer.py division Central     # print teams in a division
"""
import os
import sys

import mysql.connector


def require_env(name):
    """Credentials come only from the environment, so they never end up in your code or in Git."""
    value = os.environ.get(name)
    if not value:
        sys.exit(
            f"Missing environment variable {name}. Set DB_USER and DB_PASSWORD in this terminal first."
        )
    return value


def connect(autocommit=True):
    """Open a connection to the NBA database."""
    conn = mysql.connector.connect(
        host=os.environ.get("DB_HOST", "localhost"),
        port=int(os.environ.get("DB_PORT", "3306")),
        user=require_env("DB_USER"),
        password=require_env("DB_PASSWORD"),
        database=os.environ.get("DB_NAME", "NBA"),
    )
    conn.autocommit = autocommit
    return conn


def check():
    """Show what the program will read from the environment (never the password itself), then connect."""
    for name, default in (
        ("DB_HOST", "localhost"),
        ("DB_PORT", "3306"),
        ("DB_NAME", "NBA"),
    ):
        print(f"{name:12} = {os.environ.get(name, default)}" + ("" if name in os.environ else "   (default)"))
    print(f"{'DB_USER':12} = {require_env('DB_USER')}")
    print(f"{'DB_PASSWORD':12} = set ({len(require_env('DB_PASSWORD'))} characters, hidden)")

    conn = connect()
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM team")
    (team_count,) = cur.fetchone()
    cur.close()
    conn.close()
    print(f"connected OK; teams in database: {team_count}")


# ============================ YOUR CODE ============================
def _print_teams(where_clause="", params=()):
    """Query and print formatted team rows joined with franchise and division."""
    sql = f"""
        SELECT
            t.team_id,
            t.abbreviation,
            t.city,
            t.name AS team_name,
            f.name AS franchise_name,
            f.founded_year,
            d.name AS division_name,
            t.is_active
        FROM team t
        JOIN franchise f ON t.franchise_id = f.franchise_id
        JOIN division d ON t.division_id = d.division_id
        {where_clause}
        ORDER BY t.team_id
    """
    conn = connect()
    cur = conn.cursor()
    try:
        cur.execute(sql, params)
        rows = cur.fetchall()
    finally:
        cur.close()
        conn.close()

    if not rows:
        print("No matching teams found.")
        return

    print(f"{'ID':>2}  {'ABBR':<4}  {'TEAM':<26}  {'DIVISION':<10}  {'FOUNDED':<7}  {'ACTIVE'}")
    print("-" * 78)
    for team_id, abbr, city, team_name, founded_year, div_name, is_active in rows:
        full_name = f"{city} {team_name}"
        founded_str = str(founded_year) if founded_year is not None else "N/A"
        active_str = "Yes" if is_active else "No"
        print(f"{team_id:>2}  {abbr:<4}  {full_name:<26}  {div_name:<10}  {founded_str:<7}  {active_str}")


def show_teams(abbr=None):
    """Display all teams or a single team matching `abbr` (case-insensitive)."""
    if abbr:
        _print_teams("WHERE UPPER(t.abbreviation) = UPPER(%s)", (abbr.strip(),))
    else:
        _print_teams()


def show_by_division(division_name):
    """Display all teams in `division_name` (case-insensitive)."""
    _print_teams("WHERE LOWER(d.name) = LOWER(%s)", (division_name.strip(),))

def show_teams(query=None):
    """Display all teams or teams matching `query` (abbreviation, team/franchise name, or city + name)."""
    if query:
        term = query.strip()
        like_term = f"%{term}%"
        _print_teams(
            """
            WHERE UPPER(t.abbreviation) = UPPER(%s)
               OR LOWER(t.name) LIKE LOWER(%s)
               OR LOWER(f.name) LIKE LOWER(%s)
               OR LOWER(CONCAT(t.city, ' ', t.name)) LIKE LOWER(%s)
            """,
            (term, like_term, like_term, like_term),
        )
    else:
        _print_teams()


if __name__ == "__main__":
    cmd = sys.argv[1].lower() if len(sys.argv) > 1 else ""
    if cmd == "check":
        check()
    elif cmd == "show":
        abbr_arg = sys.argv[2] if len(sys.argv) > 2 else None
        show_teams(abbr_arg)
    elif cmd == "division":
        if len(sys.argv) < 3:
            sys.exit("Usage: python nba_team_viewer.py division <DivisionName>")
        show_by_division(sys.argv[2])
    else:
        print(__doc__)
