# Facts about the code: how they are written and checked

`.daw/scripts/check_facts.py` reads one section of a text (a Spec, a plan) and
checks each fact it states about the code against the files of the checkout's
`HEAD` commit, never the working tree:

    python3 .daw/scripts/check_facts.py --text spec.md --checkout . [--section <title>] [--json]

`--section` is the heading to read, at any level (`#` to `######`), `Facts about
the code` by default. The section runs to the next heading of the same or a
higher level; a heading inside a fenced block does not count. No section, or two
with that title, is `E-SECTION`.

## The syntax

Each item is a top-level bullet, its ID, its kind (or an assumption's state) and
what rests on it, then indented `key: value` lines. A text is written in
backticks, so it may hold a colon or spaces; a path is written bare, and a list
of paths is separated by commas.

```
- FACT-01 quote supports: C1, C3
  file: app/main.py
  line: 6
  text: `def main(argv=None):`
- FACT-02 absent supports: C2
  text: `print(`
  in: app/, scripts/
  control: `LOG.info(`
- FACT-03 writers supports: C4
  search: `json.dump(`
  in: app/
  files: app/report.py, app/store.py
- ASSUME-01 confirmed fact: FACT-01 supports: C1
  text: `main takes an argv`
- ASSUME-02 false supports: C2
  text: `main reads the environment`
- ASSUME-03 unverified supports: C3
  text: `the caller always passes argv`
```

- **`quote`**: the text is on one line of `file`, and `line` is a hint. At its
  line it is `confirmed`; once in the file at another line it is `moved`, which
  passes and gives the new line. Not in the file is `E-NO-TEXT`; not at its line
  and at two or more others is `E-AMBIGUOUS`; a file not in `HEAD` is
  `E-NO-FILE`.
- **`absent`**: `text` appears nowhere under `in`, and the control search
  `control` appears there at least once, so a search that looks in the wrong
  place cannot pass. A text that appears is `E-FOUND`, with every place; a
  control that matches nothing is `E-CONTROL`.
- **`writers`**: the files under `in` with a line that holds `search` are
  exactly `files`. Otherwise `E-WRITERS`, naming each file the list misses and
  each listed file that does not match.
- **Assumptions** are not checked; they are listed with their state.
  `confirmed` cites the fact it rests on, and becomes `A-FALSE` when that fact
  does not hold; `false` is reported as `A-FALSE`; `unverified` as is. `A-FALSE`
  never changes `ok` or the exit code. A state that is none of the three, a
  `confirmed` one with no `fact:` or one citing a fact not in the section, or a
  `false` or `unverified` one citing a fact, is `E-ASSUMPTION`.

IDs are `FACT-NN` and `ASSUME-NN`, two digits or more, each once in the section
(`E-ID`). A missing or unknown key, a missing `supports`, a `line` that is not a
positive integer or an unknown kind is `E-FORMAT`. A searched text is one line of
1 to 200 characters (`E-QUOTE`).

## What a check means, and what it does not

Every search is **literal text**, matched line by line, never a regular
expression. A path is relative, with no `.` or `..` part, and it is resolved in
the listing of `HEAD` only: a path that is or goes through a link or a submodule
is `E-PATH`, and the links, submodules and binary files under a directory
searched are skipped and named in the report.

An `absent` that passes says **"this text does not appear in <paths>"**, and
nothing more. It does not say that nobody does what the text does: the same
thing written another way, or in a file outside the paths, is not seen.

A searched text that looks like a credential is refused, `E-SECRET`, before
anything is matched, and no searched text ever appears in the output: messages
name the item, the key, files and lines.

## The verdict

`--json` prints one object, whose shape is `.daw/check-facts.schema.json`:
`format`, `commit`, `ok`, `facts` (`id`, `kind`, `supports`, `state`, `found`,
`code`), `assumptions` (`id`, `state`, `fact`, `supports`, `code`) and `errors`
(`code`, `id`, `line`, `message`).

| Exit | When | `ok` |
|---|---|---|
| 0 | every fact holds (`confirmed` or `moved`) | `true` |
| 1 | at least one fact is `refuted` | `false` |
| 2 | something could not be checked: the section, the form, an ID, a path, a quote, a credential, the checkout or `git`; never a pass | `false` |

## The examples

Each directory here is one case: `repo/` is the tree committed, `uncommitted/`
the files written after the commit and never committed (they must change
nothing), `links` the links to commit (`name -> target`, one a line),
`text.md` the text, `args` the extra arguments, and `expected.json` the report
(`"commit": "<HEAD>"` stands for the commit made). `tests/test_check_facts.py`
runs the script alone, in an empty directory, on each.
