"""Manage sign-in users (F5). Passwords are typed at a hidden prompt, never passed on the
command line (which would leave them in the shell history).

    uv run python tools/users.py add alice --name "Alice Editor" --role editor
    uv run python tools/users.py add bob --name "Bob Officer"            # role officer
    uv run python tools/users.py list
    uv run python tools/users.py password bob
    uv run python tools/users.py role bob editor
    uv run python tools/users.py disable bob | enable bob

Local users table: runs/users.sqlite (git-ignored), or USERS_DB.
"""
import argparse
import getpass
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import config  # noqa: E402
from app.users import ROLES, UserError, UserStore  # noqa: E402


def ask_password() -> str:
    first = getpass.getpass("Password (at least 12 characters, hidden): ")
    if getpass.getpass("Again: ") != first:
        sys.exit("The two passwords differ: nothing changed.")
    return first


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    add = sub.add_parser("add")
    add.add_argument("username")
    add.add_argument("--name", default="")
    add.add_argument("--role", choices=ROLES, default="officer")
    sub.add_parser("list")
    for name in ("password", "disable", "enable"):
        sub.add_parser(name).add_argument("username")
    role = sub.add_parser("role")
    role.add_argument("username")
    role.add_argument("role", choices=ROLES)
    args = ap.parse_args()

    users = UserStore(ROOT / config.USERS_DB)
    try:
        if args.cmd == "add":
            u = users.add(args.username, args.name, args.role, ask_password())
            print(f"Added {u.username} ({u.display_name}), role {u.role}.")
        elif args.cmd == "list":
            for u in users.list():
                print(f"{u.username:20} {u.role:8} {'DISABLED' if u.disabled else 'active':8} {u.display_name}")
        elif args.cmd == "password":
            users.set_password(args.username, ask_password())
            print("Password changed; any lock was cleared.")
        elif args.cmd == "role":
            users.set_role(args.username, args.role)
            print(f"{args.username} is now {args.role}.")
        else:
            users.set_disabled(args.username, args.cmd == "disable")
            print(f"{args.username} {args.cmd}d.")
    except UserError as exc:
        sys.exit(f"Not done: {exc}")


if __name__ == "__main__":
    main()
