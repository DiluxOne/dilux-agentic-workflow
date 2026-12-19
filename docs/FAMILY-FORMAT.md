# The family file: `families.yml`

A **family** is a set of repositories that change together: a shop's API and its web front end,
say. The family file says which repositories make up each family, in one place, and
`daw/scripts/families.py` is its one reader. This page is the contract between the two: the
format, what it refuses and why, and what the reader prints.

Today a repository still declares its family in the `## Repo family` table of its `AGENTS.md`
([`docs/AGENTS-MD.md`](AGENTS-MD.md)). Finding this file, using it in a ticket and moving the
tables to it come with the next issue; until then nothing in DAW reads it but the reader.

## The file

```yaml
version: 1
tickets: acme/factory      # optional: the repository that holds this file, by default
families:
  shop:
    description: Catalogue and checkout
    repos: [shop-api, shop-web]
```

| Key | Required | What it is |
|---|---|---|
| `version` | yes | The format's version. `1` is the only one, written as the integer `1`. |
| `tickets` | no | The repository that holds the families' tickets. By default, the repository that holds the file (the **holder**). |
| `families` | yes | Each family by its name, at least one. |
| `families.<name>.description` | no | One line of text. The empty string when it is left out. |
| `families.<name>.repos` | yes | The family's repositories, at least one, as a flow list (`[a, b]`) or a block list (`- a`). |
| `families.<name>.tickets` | no | The repository that holds this family's tickets. By default, the file's `tickets`. |

No other key is read: any other is refused, so a misspelt `repo:` never goes unnoticed.

The file is written in the YAML subset DAW already reads for `.daw/config.yml`: mappings by
indentation (spaces, never tabs), scalars (a bare word, a quoted string, an integer, `true` or
`false`), lists of scalars, and comments. Anchors, aliases, tags, block scalars, flow mappings,
lists of mappings and a second document are refused. The file is at most 64 KiB.

## Names

- **A family's name** starts with a letter, then letters, digits, `_` or `-`: `shop`, `back-office`.
- **A repository** (in `repos` or `tickets`) is written bare, `shop-api`, when it belongs to the
  holder's organisation (and project, on Azure DevOps), or in full otherwise: `owner/repo` on
  GitHub, `org/project/repo` on Azure DevOps, always in the holder's own forge shape. Each part is
  letters, digits, `.`, `_` or `-`, does not start with `-`, and is never `.` or `..`, so a name can
  never climb a path or pass for an option when a caller turns it into one.

The holder is the repository the file is in: `--holder` on the command line, said by the caller,
which takes it from the forge. Without `--holder`, the file's own `tickets`, when it is a full
name, stands for the holder. The reader does not decide who the holder is: a file names one only
through `tickets`, and a caller has to check that against where the file came from.

## What the reader prints

```bash
python3 daw/scripts/families.py --holder acme/factory families.yml
python3 daw/scripts/families.py --holder contoso/shop/factory - < families.yml
```

For a valid file, the normalised form, which [`daw/family.schema.json`](../daw/family.schema.json)
describes: every name in full (a bare name becomes `<owner>/<name>` on GitHub,
`<org>/<project>/<name>` on Azure DevOps), every default filled in, the families sorted by name and
each family's repositories in the file's order.

```json
{
  "version": 1,
  "provider": "github",
  "holder": "acme/factory",
  "tickets": "acme/factory",
  "families": [
    {"name": "shop", "description": "Catalogue and checkout", "tickets": "acme/factory",
     "repos": ["acme/shop-api", "acme/shop-web"]}
  ]
}
```

For an invalid file, every error found, sorted by line, each with its `code`, its `line` and a
`message` (some carry more: the `key`, the `family`, the `name`, or for a duplicate the `repo`, both
`families` and both `lines`):

```json
{"errors": [{"code": "duplicate-repo", "line": 10, "message": "…", "repo": "acme/shop-api",
             "families": ["shop", "blog"], "lines": [5, 10]}]}
```

| Exit | When |
|---|---|
| 0 | The file is valid; the normalised JSON is on stdout. |
| 1 | The file is invalid; the errors are on stdout. |
| 2 | The file or the arguments could not be read: a missing file, one over 64 KiB, one that is not UTF-8, a `--holder` that is not `owner/repo` or `org/project/repo`. The reason is on stderr. |

The reader is one file with the standard library only: no network, no environment, no file read
but the one it is given, nothing written, and no import from DAW. Copied alone anywhere, it gives
the same answer.

## The errors

The version is read first, from the first top-level `version:` line, before anything else: a file
of another version is refused for its version alone, never for being badly written as version 1.
Then the file is parsed, and a file that is not the subset stops there with that one error. Every
other error is collected, all of them at once.

| Code | What it refuses | Example |
|---|---|---|
| `unknown-version` | A `version` other than the integer `1`. | `version: 2` |
| `not-yaml-subset` | Text that is not the YAML subset: an anchor, an alias, a tab in the indentation, a key written twice, a list of mappings. | `repos: &shop [shop-api]` |
| `unknown-key` | A key that is not `version`, `tickets` or `families` at the top, or `description`, `repos` or `tickets` in a family. | `owner: acme` |
| `bad-name` | A family's name that is not a name; a repository's name with a bad part (`..`, `-rf`), or a full name in the other forge's shape. | `9lives:`, `- ../secrets`, `contoso/finance/ledger` under a GitHub holder |
| `duplicate-repo` | A repository in two families, or twice in one, compared without case once normalised. Its line is the second; the error names the repository, both families and both lines. | `shop-api` in `shop` and `Shop-API` in `blog` |
| `bad-shape` | A required key missing (`version`, `families`, a family's `repos`); a value of the wrong type (`families` not a mapping, `repos` not a list of names, a `description` that is not text); an empty `repos`; a bare name with no holder to resolve it. | a family with no `repos` |

## The examples

[`docs/family-format/examples/`](family-format/examples/) holds a file for each case, valid and
invalid, with the result expected of it in `expected.json`: the normalised JSON for a valid one,
each error's `code` and `line` for an invalid one. The reader runs with `--holder acme/factory`,
or with the case's `holder` file when it has one (an empty one: no `--holder`).
`tests/test_families.py` runs the reader on every one, checks the valid ones against the schema,
and runs it again copied alone to an empty directory.
