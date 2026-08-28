#!/usr/bin/env python3
"""Crea el primer SuperAdmin (CORE sistema.nodo_admin). No es el admin de Guerrero."""

from __future__ import annotations

import argparse
import getpass
import os
import sys

from auth.passwords import hash_password
from amigo.nodo_auth import get_nodo_admin_by_username, insert_nodo_admin


def main() -> int:
    parser = argparse.ArgumentParser(description="Alta SuperAdmin del nodo GroSIG")
    parser.add_argument("--username", "-u", required=True)
    parser.add_argument("--display-name", "-d", default="")
    parser.add_argument("--email", "-e", default="")
    parser.add_argument(
        "--password",
        "-p",
        default="",
        help="Solo automatización; si se omite, se pide en consola",
    )
    args = parser.parse_args()

    try:
        if get_nodo_admin_by_username(args.username):
            print(f"Error: el SuperAdmin '{args.username}' ya existe.", file=sys.stderr)
            return 1
    except Exception as exc:
        print(
            "Error: no se pudo leer sistema.nodo_admin.\n"
            "En pgAdmin, sobre AMIGO-00-CORE, ejecute sql/amigo/04_nodo_superadmin_core.sql\n"
            f"Detalle: {exc}",
            file=sys.stderr,
        )
        return 1

    pwd = (args.password or os.getenv("NODO_ADMIN_PASSWORD") or "").strip()
    if not pwd:
        pwd1 = getpass.getpass("Contraseña: ")
        pwd2 = getpass.getpass("Repetir contraseña: ")
        if not pwd1 or pwd1 != pwd2:
            print("Error: las contraseñas no coinciden o están vacías.", file=sys.stderr)
            return 1
        pwd = pwd1
    if len(pwd) < 8:
        print("Error: use al menos 8 caracteres.", file=sys.stderr)
        return 1

    user_id = insert_nodo_admin(
        username=args.username.strip(),
        password_hash=hash_password(pwd),
        display_name=args.display_name.strip() or args.username.strip(),
        email=args.email.strip(),
    )
    print(f"SuperAdmin creado: id={user_id} username={args.username}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
