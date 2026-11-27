"""Manage website accounts from the command line.

python -m web.users add ana@empresa.pt "Ana Silva"     # asks for the password
python -m web.users list
python -m web.users password ana@empresa.pt
python -m web.users disable ana@empresa.pt
"""

from __future__ import annotations

import argparse
import getpass
import sys

from sqlalchemy import select

from db.models import User
from db.session import session_scope
from web.auth import create_user, find_user, hash_password, password_problem


def _ask_password() -> str:
    while True:
        password = getpass.getpass("Palavra-passe: ")
        problem = password_problem(password, getpass.getpass("Repetir: "))
        if problem is None:
            return password
        print(problem, file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m web.users", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add", help="create an account")
    add.add_argument("email")
    add.add_argument("name")
    sub.add_parser("list", help="list accounts")
    pw = sub.add_parser("password", help="set a new password")
    pw.add_argument("email")
    for name in ("disable", "enable"):
        p = sub.add_parser(name, help=f"{name} an account")
        p.add_argument("email")
    args = parser.parse_args(argv)

    with session_scope() as db:
        if args.command == "list":
            for account in db.scalars(select(User).order_by(User.id)):
                state = "" if account.is_active else "  (desativada)"
                print(f"{account.email:<40} {account.name}{state}")
            return 0
        if args.command == "add":
            if find_user(db, args.email) is not None:
                print(f"Já existe uma conta com {args.email}.", file=sys.stderr)
                return 1
            create_user(db, args.email, args.name, _ask_password())
            print(f"Conta criada: {args.email}")
            return 0
        user = find_user(db, args.email)
        if user is None:
            print(f"Não existe nenhuma conta com {args.email}.", file=sys.stderr)
            return 1
        if args.command == "password":
            user.password_hash = hash_password(_ask_password())
        else:
            user.is_active = args.command == "enable"
        print("Feito.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
