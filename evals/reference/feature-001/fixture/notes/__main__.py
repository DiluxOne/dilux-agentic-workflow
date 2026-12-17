import argparse

from . import store


def main(argv=None):
    ap = argparse.ArgumentParser(prog="notes")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_add = sub.add_parser("add")
    p_add.add_argument("title")
    sub.add_parser("list")
    args = ap.parse_args(argv)
    if args.cmd == "add":
        note = store.add(args.title)
        print("added %d" % note["id"])
    elif args.cmd == "list":
        for note in store.load():
            print("%d  %s" % (note["id"], note["title"]))


if __name__ == "__main__":
    main()
