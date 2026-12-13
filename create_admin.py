"""One-time setup: create the administrator account.

Run on the EC2 app host, from the project folder:

    cd /home/ubuntu/handoff-app
    set -a; source .env; set +a      # load DB_PATH etc., if you use a .env file
    ~/venv/bin/python create_admin.py

It prompts for a username and password, stores the account with the 'admin'
role and a bcrypt-hashed password, and refuses to run if an admin already exists.
"""
import getpass
import re
import sys

import db

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")


def main() -> int:
    db.init_db()
    with db.get_conn() as conn:
        existing = conn.execute("SELECT username FROM users WHERE role = 'admin' LIMIT 1").fetchone()
        if existing:
            print(f"An admin account already exists ('{existing['username']}'). Nothing to do.")
            return 1

        username = input("Admin username: ").strip()
        if not USERNAME_RE.match(username):
            print("Username must be 3-32 characters: letters, digits, '_', '.', '-'.")
            return 2
        if conn.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
            print(f"A user named '{username}' already exists.")
            return 2

        password = getpass.getpass("Admin password: ")
        if len(password) < 8:
            print("Password must be at least 8 characters.")
            return 2
        if getpass.getpass("Confirm password: ") != password:
            print("Passwords do not match.")
            return 2

        conn.execute(
            "INSERT INTO users (username, password_hash, role) VALUES (?, ?, 'admin')",
            (username, db.hash_password(password)),
        )
    print(f"Admin account '{username}' created.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
