"""Admin command line. Run from the backend folder with the virtualenv active.

    python -m app.cli sync-permissions
        Make identity.permissions match app/modules/identity/permissions-seed.json and give the
        Super Admin role every permission. Run after every deploy (after `alembic upgrade head`).

    python -m app.cli seed-services
        Add the starting service catalogue from app/modules/services/services-seed.json. Only services
        whose code does not exist yet are added, so it is safe to run again; admin edits are kept.

    python -m app.cli create-superadmin --email admin@example.com --first-name Abebe --last-name Kebede
        Create the first administrator. Prompts for the password (not echoed) unless --password is given.

See docs/setup.md ("First administrator") and docs/identity.md.
"""

import argparse
import asyncio
import getpass
import sys

from app.core.errors import AppError
from app.core.security import password_policy_errors
from app.db.session import SessionLocal, engine
from app.modules.identity import service
from app.modules.services import service as services_service


async def _sync() -> None:
    async with SessionLocal() as db:
        result = await service.sync_permissions(db)
    print(
        f"Permissions: {result['total']} active, {result['added']} added, {result['deprecated']} deprecated."
    )


async def _seed_services() -> None:
    async with SessionLocal() as db:
        result = await services_service.seed_services(db)
    print(f"Services: {result.created} added, {result.skipped} already existed.")


async def _create_superadmin(args: argparse.Namespace) -> None:
    password = args.password or getpass.getpass("Password: ")
    if not args.password and password != getpass.getpass("Repeat password: "):
        sys.exit("Passwords do not match.")
    errors = password_policy_errors(password, email=args.email, phone=args.phone)
    if errors:
        sys.exit("Password rejected: " + "; ".join(errors))
    async with SessionLocal() as db:
        try:
            user = await service.create_super_admin(
                db,
                email=args.email,
                password=password,
                first_name=args.first_name,
                last_name=args.last_name,
                phone=args.phone,
            )
        except AppError as exc:
            sys.exit(f"{exc.code}: {exc.message}")
    print(f"Super Admin created: {user.email} ({user.id})")


async def _main(args: argparse.Namespace) -> None:
    try:
        if args.command == "sync-permissions":
            await _sync()
        elif args.command == "seed-services":
            await _seed_services()
        elif args.command == "create-superadmin":
            await _create_superadmin(args)
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="Arki backend admin commands")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("sync-permissions", help="Sync the permission catalogue from permissions-seed.json")
    sub.add_parser("seed-services", help="Add the starting service catalogue (safe to re-run)")
    create = sub.add_parser("create-superadmin", help="Create the first Super Admin user")
    create.add_argument("--email", required=True)
    create.add_argument("--first-name", required=True)
    create.add_argument("--last-name", required=True)
    create.add_argument("--phone")
    create.add_argument("--password", help="Omit to be prompted (recommended; keeps it out of shell history)")
    asyncio.run(_main(parser.parse_args()))


if __name__ == "__main__":
    main()
