import argparse
from pathlib import Path

from .service import reserve


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Reserve stock in an initialized database."
    )
    parser.add_argument("database", type=Path)
    parser.add_argument("reference")
    parser.add_argument("quantity", type=int)
    args = parser.parse_args()
    if not args.database.is_file():
        parser.error("Choose an initialized database.")
    try:
        print(reserve(args.database, args.reference, args.quantity))
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
