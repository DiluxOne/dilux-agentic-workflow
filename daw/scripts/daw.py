#!/usr/bin/env python3
"""The `daw` command: DAW's subcommands, one entry point.

    python3 .daw/scripts/daw.py config show [--json] [--repo .] [--workspace DIR]

`config show` prints the effective settings, one `key: value  (level)` line
each, where the level is `organization`, `repository`, `user` or `default` (the
schema's). `--json` prints `{"key": {"value": …, "level": …}}`. `--workspace`
names the workspace whose `.daw/config.yml` is the organization level; without
it the repository's own file is. The reading is `daw_config`'s, the one reader.

Exit: 0 = printed · 2 = the config cannot be read (the reason on stderr).
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import daw_config  # noqa: E402 — same directory, resolved above


def main(argv=None):
    ap = argparse.ArgumentParser(prog="daw", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    config = sub.add_parser("config", help="DAW's settings, .daw/config.yml at every level")
    what = config.add_subparsers(dest="action", required=True)
    show = what.add_parser("show", help="the effective settings and the level that set each")
    show.add_argument("--json", action="store_true", help="print them as JSON")
    show.add_argument("--repo", default=".", help="the repository (default: .)")
    show.add_argument("--workspace", default=None,
                      help="the workspace whose .daw/config.yml is the organization level")
    args = ap.parse_args(argv)
    return daw_config.show(args.repo, args.json, args.workspace)


if __name__ == "__main__":
    sys.exit(main())
