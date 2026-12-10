"""Create (or reset) an admin account. The password is typed at a hidden prompt:
it is never stored in a file, an environment variable, or your shell history.

    python create_admin.py
"""
import os
import getpass

import mysql.connector
from werkzeug.security import generate_password_hash


def main():
    username = input("Admin username (3-30 letters/digits/._-): ").strip()
    if not 3 <= len(username) <= 30:
        raise SystemExit("Username must be 3-30 characters.")
    pw = getpass.getpass("Password (min 8 characters): ")
    if len(pw) < 8:
        raise SystemExit("Password must be at least 8 characters.")
    if pw != getpass.getpass("Repeat password: "):
        raise SystemExit("Passwords did not match.")

    conn = mysql.connector.connect(
        host=os.environ.get("DB_HOST", "localhost"),
        port=int(os.environ.get("DB_PORT", "3306")),
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        database=os.environ.get("DB_NAME", "NBA"),
    )
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO users (username, password_hash, role) VALUES (%s, %s, 'admin') "
        "ON DUPLICATE KEY UPDATE password_hash = VALUES(password_hash), role = 'admin'",
        (username, generate_password_hash(pw)),
    )
    conn.commit()
    cur.close()
    conn.close()
    print(f"Admin '{username}' is ready.")


if __name__ == "__main__":
    main()
