"""Operator commands: `python -m app.operator seed | verify | reset --confirm`."""

import argparse
import sys
from pathlib import Path

from app.database import create_database_engine
from app.errors import ApiError
from app.seed import reset_curated, seed_curated, verify_fixtures
from app.settings import load_settings
from app.storage import build_object_store


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.operator")
    parser.add_argument("command", choices=("seed", "verify", "reset"))
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="required for reset: deletes all curated data",
    )
    args = parser.parse_args(argv)
    if args.command == "reset" and not args.confirm:
        parser.error("reset requires --confirm")
    settings = load_settings()
    engine, store = create_database_engine(settings), build_object_store(settings)
    try:
        if args.command == "reset":
            print(f"removed {reset_curated(engine, store, settings, True)} documents")
        if args.command != "verify":
            seed_curated(engine, store, settings, Path(settings.fixtures_path))
        problems = verify_fixtures(engine, settings, store)
    except (ApiError, ValueError, OSError) as error:
        problems = [getattr(error, "message", None) or str(error)]
    for problem in problems:
        print(problem, file=sys.stderr)
    print("fixtures ok" if not problems else "fixtures NOT ready")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
