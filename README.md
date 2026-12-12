# NBA Explorer

A MySQL-backed web app for exploring NBA teams, players and careers. Its signature feature is the overlap finder: pick two to five teams and see every player who has played for all of them, which answers trivia questions like "who played for both the Bulls and the Bucks?"

Built for the CS3320 Final Term Project (Dr. Chibuzo Ukegbu).

## Layer	Technology
Database	MySQL 8.0.19 or newer  
Back end	Python 3.10+, Flask, mysql-connector-python (raw parameterized SQL, no ORM)  
Front end	HTML, CSS and vanilla JavaScript (no build step)  
Data loading	nba_api (one-time and refresh scripts)  
Tests	pytest  
Contents  
Features  
Architecture  
Project structure  
Data model  
Getting started   
Starting the app each time  
Using the app  
API reference  
Business rules  
Security  
Running the tests  
Configuration  
Troubleshooting  
Known limitations  
Features  

## For everyone (no login needed)

Teams: search or click any of the 30 teams. Tabs show the current roster with PPG, RPG and APG, team details and season record, recent games, a bar chart of the top scorers, and every player who has ever been on the team.  
Players: type-ahead search by name and position. Clicking a player opens a profile panel with an overview, a career stats chart, full team history, and teammates (everyone who overlapped with them on a team).  
Leaders: league leaders in points, rebounds or assists, with league rank and team rank computed in SQL.  
Standings: league and division standings computed from game results.  
Compare: up to three players side by side, including how long they were teammates.  
Overlap finder: players who played for every one of two to five selected teams.  
Sortable tables: click any column header to sort.  

## For logged-in users

Anyone can register a viewer account. Viewer and admin accounts share the same read-only features.  

## For admins

Trade players between two teams in one transaction.  
Draft a player (with draft slot validation).  
Sign an existing free agent or a new undrafted player.  
Release a player to free agency.  
Edit or delete a player, and add, edit or delete an individual team stint, from the player profile panel.  

Every admin action runs as a single database transaction, so a failure leaves the data unchanged.  

## Architecture
 Browser (HTML/CSS/JS)  ──fetch JSON──►  Flask API (app.py)  ──SQL──►  MySQL 8  
                                                                          ▲
 NBA stats API ──► load_rosters.py / load_stats.py / load_games.py ───────┘  
                   (run by hand, offline)  
The browser only talks to Flask. Flask is the only component that talks to MySQL.  
The web app never calls the NBA API. Rosters, stats and games are snapshots that you refresh by rerunning the loader scripts.  
## Project structure
.
|---backend/
├   |── app.py                 Flask app: API routes, auth, business rules, transactions  
├   |── create_admin.py        Creates or resets an admin account (hidden password prompt)  
|   |---nba_team_viewer.py     Original dataset creation of 5 players per team  
|---database/  
|   |---load_rosters.py        Loads the top 12 players per team plus team history (NBA API)  
├   |── load_stats.py          Loads PPG/RPG/APG (current season, or all seasons with --career)  
├   |── load_games.py          Loads regular-season game results (for standings)  
├── frontend/  
│   ├── index.html         Page shell  
│   ├── style.css          Styles (light and dark mode)  
│   ├── app.js             Views, sortable tables, player panel, compare, auth  
│   ├── admin.js           Admin tools: trade, draft, sign, release, edit/delete  
│   └── charts.js          Small dependency-free SVG chart helpers  
└── tests/  
    ├── conftest.py        Fixtures (test users, temporary players, cleanup)  
    └── test_app.py        24 automated tests  
├── requirements.txt       Python dependencies  


## Data model  

Ten tables:  

### Table	Purpose  
franchise	A franchise, so relocated teams stay linked    
division	A division    
team	The 30 teams (abbreviation, city, name, division, franchise)    
role	Lookup of roles: ids 1 to 5 are the five positions, 6 to 10 are coaches and staff  
person	A person (player, and later coaches or staff)  
player	Player bio: position, birth date, height, weight, draft info, NBA id  
team_assignment	Junction table: one row per dated stint linking a person to a team and role, with jersey number, roster type and end reason. A NULL end date means the current team  
player_season_stats	Per-season games played, PPG, RPG and APG  
games	Game results with home and away team foreign keys  
users	Login accounts with hashed passwords and a role (admin or viewer)  

### Design notes:

Careers live in team_assignment, not on player, so a player can have many teams over time. The overlap finder is a GROUP BY ... HAVING COUNT(DISTINCT team) over this table.  
Wins and losses are never stored. They are computed from games.  
player.team_id is kept as a redundant current-team shortcut and is updated in the same transaction as the stint.  
person and player share the same id value by convention (person_id = player_id).  
## Getting started
### Prerequisites
MySQL 8.0.19 or newer, running locally, plus MySQL Workbench or the mysql command-line client  
Python 3.10 or newer and git  
Internet access for the one-time data load (the NBA API). Some school or corporate networks block it; if the loaders time out, try another network  
### 1. Get the code and create a virtual environment  
bash   
git clone <https://github.com/cjvalente/Databases_Nba_Project>  
cd <repo-folder>  

python -m venv .venv  

Activate it:  

powershell  
# Windows PowerShell  
.venv\Scripts\activate  
bash  
# macOS / Linux  
source .venv/bin/activate  

If PowerShell says running scripts is disabled, run this once and activate again:  

powershell  
Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned  
## 2. Install dependencies  
bash  
python -m pip install -r requirements.txt  
## 3. Database setup  

Create the schema (database), then load the tables and reference data in this order:  

sql  
CREATE DATABASE IF NOT EXISTS NBA;  
USE NBA;  

Create database based on this ERD:    

!['Image']("image.png")


team_assignment has a CHECK constraint on roster_type. Check which values it allows and use one of them in the next step:  

sql  
SHOW CREATE TABLE team_assignment;  

## 4. Set environment variables

Credentials are read from environment variables only. Never put your password in a file or commit it.  

powershell  
# Windows PowerShell (set again in each new terminal)  
$env:DB_USER = "root"  
$env:DB_PASSWORD = "your-mysql-password"   
$env:DB_NAME = "NBA"  
$env:SECRET_KEY = "any-long-random-string"  
$env:ROSTER_TYPE = "ACTIVE"      # must be a value your roster_type CHECK accepts  
bash  
# macOS / Linux  
export DB_USER=root DB_PASSWORD='your-mysql-password' DB_NAME=NBA  
export SECRET_KEY='any-long-random-string' ROSTER_TYPE=ACTIVE  

See Configuration for every option.  

load_rosters.py has its own ROSTER_TYPE constant near the top of the file. Set it to the same value.  

## 5. Create an admin account  
bash  
python create_admin.py  

You are prompted for a username and a hidden password (8 or more characters). Run it again with the same username to reset that password.  

## 6. Load the data  

Test first, then write. Each script supports --dry-run, which prints what it would do and changes nothing.  

bash
python load_rosters.py --team CHI --dry-run   # try one team first  
python load_rosters.py                        # top 12 players per team plus team history  
python load_stats.py                          # current-season PPG / RPG / APG, links NBA ids  
python load_stats.py --career                 # past seasons, for the career charts  
python load_games.py                          # game results, for standings  

## Notes:  

load_rosters.py makes about 700 API calls with short pauses, so expect 10 to 15 minutes.  
Run load_stats.py (without --career) before load_stats.py --career. The first run links each player to an NBA id.  
All three loaders are safe to rerun to refresh the data. load_rosters.py rebuilds the team history of the players it processes, so run it before you record test trades you want to keep.  
## 7. Start the app
bash  
python app.py  

Open http://127.0.0.1:5000 in your browser.  

Starting the app each time  

After the first-time setup, each new terminal session needs only this:  

powershell  
cd path\to\repo  
.venv\Scripts\activate  
$env:DB_USER = "root"; $env:DB_PASSWORD = "your-mysql-password"; $env:DB_NAME = "NBA"  
$env:SECRET_KEY = "any-long-random-string"; $env:ROSTER_TYPE = "ACTIVE"  
python app.py  

Leave the terminal open while you use the app. Flask prints each request and any error there. Stop the server with Ctrl+C.  

Environment variables last only for that terminal window. If you reuse the same SECRET_KEY, logins survive a server restart; a new random key logs everyone out.  

## Using the app

The page has a top navigation bar, a controls panel on the left, and results on the right. Results appear as soon as you choose something. There is no separate search button to find.  

### View: What to do  
Teams	Type a team name, abbreviation or city, or click an abbreviation chip. Switch between Roster, Details, Games, Chart and All-time tabs  
Players	Type part of a name. Click a row to open the player panel; click + to add the player to the compare tray  
Leaders	Choose a stat, minimum games played and list size  
Standings	Enter a season such as 2026-27 and click Load  
Compare	Search and add two or three players, or use the + buttons anywhere in the app  
Overlap	Pick two teams (results appear immediately); add up to five  
Admin (admin only)	Trade, Draft, Sign and Release forms  

Player panel tabs: Overview, Career chart, History, Teammates. Admins also see Edit and Delete buttons and can add, edit or delete individual stints on the History tab.  

Click Log in (top right) to sign in or create a viewer account. Admin accounts are created only with create_admin.py.  

## API reference

All endpoints return JSON. Errors look like {"error": "message"}.  

Public  

Endpoint	Description  
GET /api/me	Current user and the active stats season  
GET /api/teams	All teams  
GET /api/teams/<id>	Team details with season record  
GET /api/teams/<id>/players	Current roster with PPG, RPG, APG  
GET /api/teams/<id>/alumni	Everyone who has been on the team  
GET /api/teams/<id>/games?limit=	Recent games  
GET /api/players?q=&position=	Player search (up to 100 rows)  
GET /api/players/<id>	Player profile  
GET /api/players/<id>/history	Team stints  
GET /api/players/<id>/seasons	Per-season stats (career chart)  
GET /api/players/<id>/teammates	Overlapping teammates  
GET /api/players/free-agents	Players with no current team  
GET /api/leaders?stat=&min_gp=&limit=	League and team ranks  
GET /api/standings?season=	Standings  
GET /api/compare?ids=1,2,3	Side-by-side comparison  
GET /api/overlap?teams=1,2,3	Players on all listed teams  
GET /api/divisions, GET /api/divisions/<id>/teams	Divisions  

## Authentication

Endpoint	Description  
POST /api/register	Create a viewer account  
POST /api/login	Log in (rate limited)  
POST /api/logout	Log out  

## Admin only (login with the admin role required)  

Endpoint	Description  
POST /api/admin/trade	Swap players between two teams  
POST /api/admin/draft	Draft a new player  
POST /api/admin/sign	Sign a free agent or a new undrafted player  
POST /api/admin/release	Release a player  
PUT / DELETE /api/admin/players/<id>	Edit or delete a player (?force=1 also deletes their stints)  
POST /api/admin/players/<id>/stints	Add a team stint   
PUT / DELETE /api/admin/stints/<id>	Edit or delete a stint  
## Business rules

Enforced on the server inside transactions (with row locks), not only in the interface:  

Trade: every player must currently be on the sending team, and the trade date cannot be before the player joined that team.  
Roster limit: at most 15 players per team (MAX_ROSTER).  
Jersey numbers: unique among a team's current players. A conflicting number is dropped in a trade, and rejected when signing or drafting.  
Draft: round 1 is picks 1 to 30, round 2 is picks 31 to 60, each pick can be used only once per year, and the player must be at least 18 in the draft year.  
Stints: the end date cannot be before the start date, and one player's stints cannot overlap.  
Deletes: a player with team history needs explicit confirmation to delete.  
Signing: a player who is already on a team cannot be signed until released or traded.  
## Security
Parameterized SQL everywhere; the one dynamic column in the leaders query comes from a whitelist.  
Passwords are hashed (werkzeug). Sessions use HttpOnly, SameSite cookies.  
Admin routes check the user's role on the server for every request.  
Login lockout: five failed attempts blocks further tries for five minutes.   
Inputs (types, ranges, dates, names) are validated before any SQL runs.   
Errors shown to the browser are generic; details go to the server log.   
Credentials and the session secret come from environment variables.  
## Running the tests

The tests call the Flask app through its test client against your real MySQL database. They create temporary users (zz_test_*) and players (first name ZZTest) and delete them afterward. Use your development database, not one with data you cannot recreate.  

bash
# same environment variables as the app (DB_*, SECRET_KEY, ROSTER_TYPE)  
python -m pytest tests -v  

Coverage includes SQL-injection strings, input validation, authentication and lockout, role checks, trade validation, a forced mid-trade failure that must roll back completely, draft slot rules, roster limits, stint overlap checks, and delete rules.  

## Configuration
Variable	Required	Default	Purpose  
DB_USER	yes	none	MySQL user  
DB_PASSWORD	yes	none	MySQL password  
DB_NAME	no	NBA	Database name  
DB_HOST	no	localhost	MySQL host  
DB_PORT	no	3306	MySQL port  
SECRET_KEY	recommended	random per start	Signs session cookies; set it to stay logged in across restarts  
ROSTER_TYPE	yes in practice	ACTIVE	Value written to team_assignment.roster_type; must satisfy the table's CHECK  
MAX_ROSTER	no	15	Roster size limit  
STATS_SEASON	no	2026-27	Season shown in the app and loaded by the stats and games loaders. Use the same value in every terminal  
## Troubleshooting
Symptom	Fix  
ModuleNotFoundError: No module named 'flask'	The virtual environment is not active, or dependencies were not installed. Activate it and rerun pip install -r requirements.txt  
Access denied for user	DB_USER or DB_PASSWORD is wrong in this terminal  
Unknown database	DB_NAME does not match the schema name in MySQL  
KeyError: 'DB_USER' or "Something went wrong on the server"	An environment variable is missing in this terminal; the real error is printed where Flask is running  
Error 3819, chk_ta_roster violated	ROSTER_TYPE is not an allowed value. Check SHOW CREATE TABLE team_assignment  
Error 1452 about fk_ta_person	A player has no matching person row. The loaders create both; for manual inserts, insert the person row first with the same id  
Error 1364, no default for player_id	player_id must be AUTO_INCREMENT  
Loaders time out	The NBA API is blocked on your network. Try a different network or hotspot  
Page loads but tables are empty	The loaders have not run, or they ran against a different database  
A button does nothing	Press F12, open the Console, and read the red error. Hard-refresh with Ctrl+F5  
Standings or career chart is empty	Run python load_games.py, or python load_stats.py --career  
Logged out after every restart	Set a fixed SECRET_KEY  
## Known limitations
Stint dates are season-level approximations (the API gives team by season, not transaction dates).  
Data is a snapshot: rosters, stats and games go stale until you rerun a loader.  
Only the top 12 players per team (by minutes played) are loaded. Positions are mapped from the API's Guard, Forward and Center categories.  
person and player are linked by a shared id, not a foreign key.  
The app uses one MySQL account, has no CSRF tokens, and keeps the login lockout in memory (it resets when the server restarts).  
Trades move players only. Contracts, draft picks and salary-cap rules are not modeled.  
The built-in Flask server (python app.py) is for development, not production use.  
## Data source and credits

Player, team and game data is retrieved from the NBA stats API through the nba_api package. Check the NBA's terms of use before redistributing the data. Course project for CSC3320, Dr. Chibuzo Ukegbu.  
