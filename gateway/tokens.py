"""Small helper CLI for generating and hashing gateway team tokens."""

from __future__ import annotations

import argparse
import json
import sys

from .auth import generate_token, hash_token


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m gateway.tokens",
        description="Generate a gateway bearer token, or hash an existing token for config.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="generate a new random team token")
    generate.add_argument("--label", default=None, help="optional label to include in the output JSON")

    hash_cmd = subparsers.add_parser("hash", help="print the SHA-256 hex digest of a token")
    hash_cmd.add_argument("--token", default=None, help="token to hash; if omitted, read one line from stdin")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "generate":
        token = generate_token()
        output: dict[str, str] = {"token": token, "token_sha256": hash_token(token)}
        if args.label:
            output["label"] = args.label
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return 0

    if args.command == "hash":
        token = args.token
        if token is None:
            token = sys.stdin.readline().rstrip("\r\n")
        if not token:
            parser.error("no token supplied (use --token or pipe one line on stdin)")
        print(hash_token(token))
        return 0

    parser.error("unknown command")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

