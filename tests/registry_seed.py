"""Seed ticket records on a test repository's registry (#106).

`seed(repo, "FEAT-007", ...)` pushes a record for each ID to the branch
`daw/tickets` of `repo`'s origin (a local bare repository) and fetches it, so a
test that leaves CLASSIFY with a made-up ID has it born in the registry, as
`daw new` would. It goes through `daw_tickets`' own writer and push.
"""
import os
import sys

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "daw", "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

TIERS = {"FEAT": "FEATURE", "FIX": "FIX", "DISC": "DISCOVERY", "DOC": "DOC", "TASK": "TASK"}


def seed(repo, *tickets):
    import daw_tickets as dt
    root = str(repo)
    remote, ref = dt.registry(root)
    tip = dt.ensure(root, remote, ref)
    files = {}
    for ticket in tickets:
        path = "%s/%s.md" % (dt.FOLDER, ticket)
        files[path] = dt.render({
            "id": ticket, "title": "seeded for a test", "tier": TIERS[ticket.split("-")[0]],
            "created-by": "t <t@t>", "created": "2026-01-01T00:00:00Z",
            "parts": [{"repo": "project", "depends": [], "status": "active"}]}, path)
    sha = dt._commit(root, tip, files, "seed %s" % " ".join(tickets))
    assert dt._push(root, remote, sha) is None
    dt.fetch(root, remote, ref)
