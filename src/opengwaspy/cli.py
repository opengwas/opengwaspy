"""The ``opengwaspy`` command: sign in to OpenGWAS, and see how you are signed in.

::

    opengwaspy login            # open your OpenGWAS profile, paste a token, save it
    opengwaspy login --local    # save it to this project's .env instead
    opengwaspy auth             # the URL, the credential, where it came from, its expiry
    opengwaspy auth --check     # and who the API takes you to be
    opengwaspy logout           # remove the saved token

A token can also be piped in, for scripts: ``opengwaspy login < token.txt``.
"""

from __future__ import annotations

import argparse
import sys
import warnings
from collections.abc import Sequence

from opengwaspy import __version__
from opengwaspy.config import ConfigError
from opengwaspy.errors import OpenGWASError
from opengwaspy.signin import auth_status, login, logout

__all__ = ["main"]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opengwaspy", description="Sign in to OpenGWAS for opengwaspy."
    )
    parser.add_argument("--version", action="version", version=f"opengwaspy {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    sign_in = commands.add_parser(
        "login", help="get an OpenGWAS token from your profile, check it and save it"
    )
    sign_in.add_argument(
        "--local", action="store_true", help="save to ./.env instead of your user config file"
    )
    sign_in.add_argument(
        "--no-browser", action="store_true", help="print the profile page's address, don't open it"
    )
    sign_in.add_argument(
        "--no-check", action="store_true", help="save without asking the API who the token is"
    )
    sign_in.add_argument("--url", help="the API to check the token against (default: the Gateway)")

    sign_out = commands.add_parser("logout", help="remove a saved OpenGWAS token")
    sign_out.add_argument(
        "--local", action="store_true", help="remove it from ./.env instead of your config file"
    )

    status = commands.add_parser("auth", help="show how opengwaspy signs in")
    status.add_argument("--check", action="store_true", help="also ask the API who you are")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the ``opengwaspy`` command.

    Returns:
        The exit status: 0 on success, 1 when nothing was done.
    """
    args = _parser().parse_args(argv)
    warnings.simplefilter("default")
    warnings.formatwarning = lambda message, *_args, **_kw: f"warning: {message}\n"
    try:
        if args.command == "login":
            login(
                args.local,
                url=args.url,
                browser=not args.no_browser,
                check=not args.no_check,
            )
        elif args.command == "logout":
            where = "./.env" if args.local else "your user config file"
            if not logout(args.local):
                print(f"No OpenGWAS token is saved in {where}.")
                return 1
            print(f"Removed the OpenGWAS token from {where}.")
        else:
            print(auth_status(check=args.check).describe())
    except (OpenGWASError, ConfigError) as exc:
        print(f"opengwaspy {args.command}: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print(file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
