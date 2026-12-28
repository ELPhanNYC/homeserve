"""Manages who can log in to HomeServe. Run it on the server, as the app's user:

    python manage_users.py add <name>
    python manage_users.py password <name>
    python manage_users.py remove <name>
    python manage_users.py list
"""
import argparse
import getpass
import os
import sys
from dotenv import load_dotenv
import services.auth as auth

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))


def ask_password():
    # typed in, never an argument: those end up in the shell history
    password = getpass.getpass(f"Password (at least {auth.MIN_PASSWORD} characters): ")
    if password != getpass.getpass("Again: "):
        raise auth.AuthError("Those didn't match.")
    return password


def main():
    parser = argparse.ArgumentParser(description="Manage who can log in to HomeServe.")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, text in (("add", "create an account"),
                       ("password", "change a password and log that account out everywhere"),
                       ("remove", "delete an account")):
        commands.add_parser(name, help=text).add_argument("username")
    commands.add_parser("list", help="show all accounts")
    args = parser.parse_args()

    if args.command == "add":
        auth.addUser(args.username, ask_password())
        print(f"{args.username} can log in now.")
    elif args.command == "password":
        auth.setPassword(args.username, ask_password())
        print(f"Password changed. {args.username} has been logged out everywhere.")
    elif args.command == "remove":
        auth.removeUser(args.username)
        print(f"{args.username} can't log in any more.")
    else:
        print("\n".join(auth.listUsers()) or "No accounts yet.")


if __name__ == "__main__":
    try:
        main()
    except auth.AuthError as e:
        sys.exit(str(e))
