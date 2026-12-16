# The reference ticket: FEAT-001

A fixed FEATURE ticket, so the speed work that follows (a model per role,
parallel blocks, fewer reviews) is measured on the same thing before and
after. It holds:

- `request.md`: the request the person types, word for word;
- `answers.yaml`: the person's answer at each approval, in order;
- `fixture/`: the small repository the ticket starts from.

**Running it is a manual step with a paid model.** No CI job runs it and
none may: a workflow that named this folder would spend money on every push,
and the suite fails if one does (`tests/test_daw_report.py`).

## How to run it by hand

1. Copy `fixture/` to a scratch directory, `git init` it, commit it, and
   install DAW into it the way you are measuring (`install.sh <dir> --target
   <tool>`, or the plugin).
2. Open the tool in that directory, with the model you are measuring.
3. Type `request.md`'s request. At each approval, give the answer
   `answers.yaml` names for it, and nothing else.
4. When the ticket closes, run `python3 .daw/scripts/daw.py report FEAT-001`
   (and `--json`, to keep it).

## What to record

- the tool, its version and the model;
- the DAW commit you ran;
- `daw report FEAT-001 --json`, whole;
- any question the agent asked that `answers.yaml` does not cover, and what
  you answered;
- whether the ticket closed with its pull request opened, and anything you
  had to do by hand.

Compare runs on the same tool: what one tool cannot measure (`daw report`'s
"Not measured on this tool") is not zero on another. `docs/MEASURING.md`
says what each figure means.
