#!/usr/bin/env python3
"""DAW — the one answer to "does this branch name this ticket".

Every gate that closes a ticket on a pull request reads the ticket off the
branch the pull request was opened from, and every one of them must give the
same answer: two matchers that disagree are a gate a branch name can walk
around. The family gate, the `pr` gate and the index's row update import
this one function; none keeps a copy.
"""


def ticket_names_branch(ticket, head):
    """Does this branch NAME the ticket, as the branch convention writes it
    (`<prefix>/<TICKET>-short-name`)? Never a substring — T-1 must not close
    on T-11's merge — and never the index machinery's own
    `chore/<TICKET>-row-*` branches: a row update PR is not anyone's child
    work, and it must not satisfy the done-law for the workspace's row."""
    seg = (head or "").split("/", 1)[-1].lower()
    t = (ticket or "").lower()
    if not t or seg.startswith(t + "-row-"):
        return False
    return seg == t or seg.startswith(t + "-")
