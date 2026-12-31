#!/usr/bin/env python3
"""Which tests the text of a test file defines, and which are skipped (#252).

`tests_of(path, text)` answers it for one file, from its text alone: no git, no
config, and nothing of the project is imported or run. VERIFY's F-VER-10
(`daw_levels.verify_findings`) asks it of a file at the merge base and of the
same file now.

Python is read with the standard library's own parser. The rest are read by
pattern, from one table by extension: comments and the inside of strings are
blanked first (`_mask`), so a test commented out is not there and one quoted in
a string is not counted, and a skip on a group covers the tests indented under
it, as every formatter of these languages writes them.

A conditional skip counts as a skip: whether it applies cannot be judged here.
What is not seen: a title that is not a literal, a skip the runner's
configuration makes, and an `.only`, which leaves the others out.
"""
import ast
import bisect
import os
import re
import warnings


class Unreadable(Exception):
    """A file of a language this reads, whose text does not parse."""


def tests_of(path, text):
    """`[(name, skipped)]` of the tests the text of `path` defines, in order,
    one for each definition. None when the language is not one this reads.
    Raises `Unreadable` when it is and the text cannot be parsed."""
    kind = LANGUAGES.get(os.path.splitext(path)[1].lower())
    if kind is None:
        return None
    text = text.replace("\r\n", "\n").lstrip("\ufeff")
    if kind == "python":
        return _python(text)
    source = _Source(text, kind)
    return _sweep(source, READERS[kind](source))


# ── Python ───────────────────────────────────────────────────────────────────

_SKIP_MARKS = {"skip", "skipif", "skipIf", "skipUnless"}
_SKIP_CALLS = {"skip", "importorskip", "skipTest", "SkipTest"}
_SETUPS = {"setUp", "setUpClass", "asyncSetUp", "setup_method", "setup_class"}


def _python(text):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(text)
        marks = {t.id for node in tree.body if isinstance(node, ast.Assign)
                 and _is_mark(node.value, ()) for t in node.targets if isinstance(t, ast.Name)}
        out = []
        _python_body(tree.body, _own_skip(tree.body, marks, ("setUpModule", "setup_module")),
                     marks, out)
        return out
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        raise Unreadable("line %s" % exc.lineno if getattr(exc, "lineno", None)
                         else type(exc).__name__)


def _python_body(body, skipped, marks, out):
    """The tests of a module's or a class's statements, those under an `if`, a
    `try` or a `with` included, and none defined inside a function."""
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith("test"):
                out.append((node.name, skipped or _marked(node, marks) or _calls_skip(node)))
        elif isinstance(node, ast.ClassDef):
            _python_body(node.body, skipped or _marked(node, marks)
                         or _own_skip(node.body, marks, _SETUPS), marks, out)
        else:
            for part in ("body", "orelse", "finalbody"):
                _python_body(getattr(node, part, None) or [], skipped, marks, out)
            for handler in getattr(node, "handlers", None) or []:
                _python_body(handler.body, skipped, marks, out)


def _own_skip(body, marks, setups):
    """Does a module or a class skip all it holds: `pytestmark`, a skip among
    its own statements, or one in the function that sets it up?"""
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name in setups and _calls_skip(node):
                return True
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in targets):
                value = node.value
                each = value.elts if isinstance(value, (ast.List, ast.Tuple)) else [value]
                if any(_is_mark(v, marks) for v in each):
                    return True
            elif _calls_skip(node, whole=True):
                return True
        elif not isinstance(node, ast.ClassDef) and _calls_skip(node, whole=True):
            return True
    return False


def _marked(node, marks):
    return any(_is_mark(d, marks) for d in node.decorator_list)


def _is_mark(node, marks):
    """`pytest.mark.skipif(…)`, `unittest.skip("…")`, or a name of the module
    that holds one."""
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Name) and node.id in marks:
        return True
    return _last(node) in _SKIP_MARKS


def _last(node):
    return node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", None)


def _calls_skip(node, whole=False):
    """Is there a call that skips in `node`? `whole`: outside every function and
    class it defines, for a statement of a module or of a class, where a mark
    (`pytest.mark.skip`) is only a value."""
    todo = [node]
    while todo:
        at = todo.pop()
        if whole and isinstance(at, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef,
                                     ast.Lambda)):
            continue
        if isinstance(at, ast.Call) and _last(at.func) in _SKIP_CALLS and _skips(at.func):
            return True
        if isinstance(at, ast.Raise) and _last(at.exc) == "SkipTest":
            return True
        todo.extend(ast.iter_child_nodes(at))
    return False


def _skips(func):
    """`pytest.skip`, `self.skipTest` or a bare `skip`, and not the `skip` of
    something else (`reader.skip(3)`, `pytest.mark.skip`)."""
    if isinstance(func, ast.Name) or func.attr != "skip":
        return True
    return isinstance(func.value, ast.Name) and func.value.id == "pytest"


# ── The rest: comments and strings blanked, structure by pattern ─────────────

_DQ = r'"(?:\\[\s\S]|[^"\\\n])*"?'
_SQ = r"'(?:\\[\s\S]|[^'\\\n])*'?"
_CHAR = r"'(?:\\[^\n]|[^\\'\n]){1,12}'"
_SLASHES = r"(?P<comment>//[^\n]*)|(?P<block>/\*)"
_TRIPLE = r'"""[\s\S]*?"""'

# For each language: what a comment, a string and, in JavaScript, a regular
# expression look like. A `/*` nests in Rust and Kotlin.
SYNTAX = {
    "js": re.compile(_SLASHES + r"|(?P<template>`)|(?P<string>%s|%s)|(?P<regex>(?:[(,=:\[!&|?{};\n]"
                     r"|\breturn\b)[ \t]*/(?![*/\s>])(?:[^\\/\n\[]|\\.|\[(?:[^\]\\\n]|\\.)*\])+/)"
                     % (_DQ, _SQ)),
    "go": re.compile(_SLASHES + r"|(?P<string>`[^`]*`|%s|%s)" % (_DQ, _CHAR)),
    "java": re.compile(_SLASHES + r"|(?P<string>%s|%s|%s)" % (_TRIPLE, _DQ, _CHAR)),
    "kotlin": re.compile(_SLASHES + r"|(?P<string>%s|`[^`\n]*`|%s|%s)" % (_TRIPLE, _DQ, _CHAR)),
    "csharp": re.compile(_SLASHES + r'|(?P<string>%s|(?:@\$?|\$@)"(?:[^"]|"")*"|%s|%s)'
                         % (_TRIPLE, _DQ, _CHAR)),
    "rust": re.compile(_SLASHES + r'|(?P<string>\bb?r(?P<hash>#*)"[\s\S]*?"(?P=hash)'
                       r'|"(?:\\[\s\S]|[^"\\])*"|%s)' % r"'(?:\\[^\n']{1,10}|[^\\'\n])'"),
    "php": re.compile(_SLASHES + r"|(?P<hash>#(?!\[)[^\n]*)|(?P<string>"
                      r"<<<[ \t]*(?P<q>['\"]?)(?P<doc>\w+)(?P=q)\n(?:[\s\S]{0,20000}?\n)??[ \t]*(?P=doc)\b"
                      r"|\"(?:\\[\s\S]|[^\"\\])*\"|'(?:\\[\s\S]|[^'\\])*')"),
    "ruby": re.compile(r"(?P<comment>#[^\n]*|^=begin\b[\s\S]*?^=end\b|^__END__$[\s\S]*)|(?P<string>"
                       r"<<[~-]?(?P<q>['\"]?)(?P<doc>[A-Z_]\w*)(?P=q)[^\n]*\n(?:[\s\S]{0,20000}?\n)??"
                       r"[ \t]*(?P=doc)\b|%s|%s)" % (_DQ, _SQ), re.M),
}
NESTED = ("rust", "kotlin")
# What stands, in the mask, for a PHP comment that says `@test`.
DOC_TEST = "\x01"


class _Source:
    """A text, its language, and what `_mask` makes of it, with `closes`: where
    each `(`, `[` and `{` ends."""

    def __init__(self, text, kind):
        self.text, self.kind = text, kind
        self.mask, self.spans, self.inner = _mask(text, kind)
        self.closes, opened = {}, []
        for m in re.finditer(r"[()\[\]{}]", self.mask):
            if m.group() in "([{":
                opened.append(m.start())
            elif opened:
                self.closes[opened.pop()] = m.start()

    def arguments(self, at):
        """`(where each argument starts, where it ends)` of what opens at `at`,
        and where all of it ends. Of what never closes, nothing."""
        end = self.closes.get(at)
        if end is None:
            return [(at + 1, at + 1)], at + 1
        out, start, here = [], at + 1, at + 1
        while True:
            m = _DEEPER.search(self.mask, here, end)
            if not m:
                return out + [(start, end)], end + 1
            here = m.end()
            if m.group() == ",":
                out.append((start, m.start()))
                start = here
            else:
                here = self.closes.get(m.start(), m.start()) + 1

    def literal(self, at):
        """The string that starts at `at`, as the runner names the test, or None
        when it is not one, or holds a value (`${…}`, `#{…}`)."""
        end = self.spans.get(at)
        if end is None:
            return None
        body, quote = self.text[at + 1:end - 1], self.text[at]
        if (quote == "`" and "${" in body) or (quote == '"' and "#{" in body):
            return None
        return re.sub(r"\\(['\"`\\])", r"\1", body)


_DEEPER = re.compile(r"[(\[{,]")


def _mask(text, kind):
    """`(mask, spans, inner)`: `text` with every comment and the inside of
    every string blanked, each character in its place; `{start: end}` of its
    strings; and the lines that begin inside a string or a comment."""
    syntax = SYNTAX[kind]
    out, spans, inner, at, line, templates = [], {}, set(), 0, 0, True
    while True:
        m = syntax.search(text, at)
        if not m:
            out.append(text[at:])
            break
        start, end = m.start(), m.end()
        # Not `lastgroup`: a group may sit inside another.
        what = next(k for k in ("comment", "block", "template", "regex", "string", "hash")
                    if m.groupdict().get(k) is not None)
        if what == "block":
            end = _comment_end(text, start, kind in NESTED)
        elif what == "template":
            end = _template_end(text, start) if templates else None
            if end is None:             # a lone backtick, in JSX or in a pattern
                templates, end = False, start + 1
                what = "alone"
        elif what == "regex":
            start = text.index("/", start)
        out.append(text[at:start])
        body = text[start:end]
        if what == "alone":
            out.append(body)
        elif what == "string" and body[0] in "'\"" and (len(body) < 2 or body[-1] != body[0]):
            out.append(body[0] + _blank(body[1:]))              # a line that never closes it
        elif what in ("template", "string"):
            spans[start] = end
            out.append(body[0] + _blank(body[1:-1]) + body[-1])
        elif what == "block" and kind == "php" and re.search(r"@test\b", body):
            out.append(DOC_TEST + _blank(body[1:]))
        else:
            out.append(_blank(body))
        line += text.count("\n", at, start)
        lines = body.count("\n")
        inner.update(range(line + 1, line + lines + 1))
        line += lines
        at = end
    return "".join(out), spans, inner


def _blank(text):
    return re.sub(r"[^\n]", " ", text)


def _comment_end(text, start, nested):
    if not nested:
        end = text.find("*/", start + 2)
        return len(text) if end < 0 else end + 2
    depth = 0
    for m in re.compile(r"/\*|\*/").finditer(text, start):
        depth += 1 if m.group() == "/*" else -1
        if not depth:
            return m.end()
    return len(text)


_IN_TEMPLATE = re.compile(r"\\[\s\S]|`|\$\{")
_IN_CODE = re.compile(r"`|[{}]|%s|%s" % (_DQ, _SQ))


def _template_end(text, start):
    """Where the template literal that opens at `start` ends, `${…}` and the
    ones inside it included, or None when it does not."""
    stack, at = ["`"], start + 1
    while stack:
        m = (_IN_TEMPLATE if stack[-1] == "`" else _IN_CODE).search(text, at)
        if not m:
            return None
        at, what = m.end(), m.group()
        if stack[-1] == "`":
            if what == "`":
                stack.pop()
            elif what == "${":
                stack.append("{")
        elif what == "}":
            stack.pop()
        elif what in ("`", "{"):
            stack.append(what)
    return at


# Events, in the order of the text: `(where, what, name, skipped)`. `test` and
# `group` open a scope; so does `setup`, whose skip is its group's, and `other`,
# a helper whose skip is nobody's. `mark` is a skip inside a scope, `direct` one
# that a group or the whole file takes too, `chain` one written after the test.

# A line that starts at a scope's own indentation and does not end it: the `{`
# of a style that gives it its own line, the end of a list of parameters, a
# label, a line of the C# preprocessor.
_GOES_ON = re.compile(r"\{|[)\]>:].*\{\s*$|\w+:\s*$|#(?:if|elif|else|endif|region|endregion"
                      r"|pragma|nullable)\b")


def _sweep(source, events):
    """The tests of `events`, each skipped by itself or by a group it is
    indented under."""
    lines = source.mask.split("\n")
    starts, at = [], 0
    for line in lines:
        starts.append(at)
        at += len(line) + 1
    by_line = {}
    for event in sorted(events, key=lambda e: e[0]):
        by_line.setdefault(bisect.bisect_right(starts, event[0]) - 1, []).append(event)
    whole = {"what": "group", "skipped": False, "up": None, "indent": -1}
    tests, stack, last, closed = [], [whole], None, False
    for n, line in enumerate(lines):
        code = line.strip()
        indent = len(line[:len(line) - len(line.lstrip())].expandtabs(4))
        if code and n not in source.inner and not _GOES_ON.match(code):
            while stack[-1]["indent"] >= indent:
                last = stack.pop()
        if code:
            closed = code[0] == "}" or (closed and code.startswith("->"))
        for _, what, name, skipped in by_line.get(n, ()):
            if what in ("mark", "direct"):
                _mark(stack, what == "direct")
            elif what == "chain":
                it = last if closed else stack[-1]
                if it and (closed or it.get("line") == n):
                    it["skipped"] = True
            else:
                scope = {"what": what, "name": name, "skipped": skipped, "up": stack[-1],
                         "indent": indent, "line": n}
                stack.append(scope)
                if what == "test":
                    tests.append(scope)
    return [(t["name"], t["skipped"] or _under_a_skip(t["up"])) for t in tests]


def _mark(stack, direct):
    """A skip written inside `stack[-1]`: the test's, or its group's when it is
    in what sets the group up, or written there directly."""
    for scope in reversed(stack):
        if scope["what"] == "test" or (scope["what"] == "group" and direct):
            scope["skipped"] = True
        elif scope["what"] == "setup":
            direct = True
            continue
        return


def _under_a_skip(scope):
    while scope:
        if scope["what"] == "group" and scope["skipped"]:
            return True
        scope = scope["up"]
    return False


# ── JavaScript and TypeScript ────────────────────────────────────────────────

_JS_CALL = re.compile(
    r"(?<![\w.$])(?:(?:Deno|QUnit|t)\s*\.\s*)?(?P<x>[xf]?)(?P<name>it|test|specify|describe|context"
    r"|suite|module)(?=\s*[.(])")
_JS_WORD = re.compile(r"\s*\.\s*(\w+)")
_JS_TYPES = re.compile(r"\s*(?:<[^()]{0,500}?>\s*(?=[(`]))?")       # each<Case>(…)
_JS_GROUPS = ("describe", "context", "suite", "module")
_JS_SKIPS = {"skip", "todo", "fixme", "skipIf", "runIf", "ignore"}
_JS_WORDS = _JS_SKIPS | {"only", "concurrent", "sequential", "serial", "parallel", "failing",
                         "fails", "fail", "slow", "each", "for", "shuffle"}
_JS_OPTION = re.compile(r"\b(?:skip|todo|ignore)\s*:(?!\s*false\b)")
_JS_FUNCTION = re.compile(r"\s*(?:async\b|function\b|\([^()]*\)\s*(?::[^=]*)?=>|\w+\s*=>)")
_JS_REST = re.compile(
    r"(?<![\w.$])(?:(?P<mark>(?:this|t|ctx|testInfo|test\.info\(\))\.(?:skip|fixme|todo)\(|pending\()"
    r"|(?P<setup>(?:before|beforeEach|beforeAll|setup|suiteSetup)\()"
    r"|(?P<other>function\s+\w+|(?:const|let|var)\s+\w+\s*=\s*(?:async\b\s*)?"
    r"(?:function\b|\([^()]*\)\s*=>|\w+\s*=>)))")


def _js(source):
    out = []
    for m in _JS_REST.finditer(source.mask):
        out.append((m.start(), m.lastgroup, None, False))
    for m in _JS_CALL.finditer(source.mask):
        event = _js_call(source, m)
        if event:
            out.append(event)
    return out


def _js_call(source, m):
    """The event of `it.skip.each(table)("title", …)` and its like, or None."""
    mask, spans = source.mask, source.spans
    what = "group" if m.group("name") in _JS_GROUPS else "test"
    at, skipped = m.end(), m.group("x") == "x"
    while True:
        word = _JS_WORD.match(mask, at)
        if not word:
            break
        at = word.end()
        name = word.group(1)
        if name in _JS_GROUPS:
            what = "group"
        elif name in ("beforeEach", "beforeAll"):
            return m.start(), "setup", None, False
        elif name not in _JS_WORDS:
            return None
        skipped = skipped or name in _JS_SKIPS
        if name in ("each", "for", "skipIf", "runIf"):
            at = _JS_TYPES.match(mask, at).end()
            if mask[at:at + 1] == "(":
                at = source.arguments(at)[1]
            elif at in spans:
                at = spans[at]
    call = re.compile(r"\s*\(\s*").match(mask, at)
    if not call:
        return None
    args = source.arguments(mask.index("(", at))[0]
    first = call.end()
    if mask[first:first + 1] == "{":            # Deno.test({ name: "…", ignore: true })
        said = re.compile(r"\bname\s*:\s*").search(mask, first, args[0][1])
        skipped = skipped or bool(_JS_OPTION.search(mask, first, args[0][1]))
        first = said.end() if said else first
    if first not in spans:
        # `test.skip(browser === "x", "why")` skips what it is written in, and
        # `context.skip()` its test; `it.skip(title, () => …)` is a test whose
        # title is no literal.
        if skipped and not (len(args) > 1 and _JS_FUNCTION.match(mask, args[1][0])):
            return m.start(), "direct" if what == "test" else "mark", None, True
        if what == "test":
            return None
    name = source.literal(first)
    if what == "test" and name is None:
        return None
    if len(args) > 1 and mask[args[1][0]:args[1][1]].lstrip().startswith("{"):
        skipped = skipped or bool(_JS_OPTION.search(mask, *args[1]))
    return m.start(), what, name, skipped


# ── Go ───────────────────────────────────────────────────────────────────────

_GO_FUNC = re.compile(r"^func\s+(?:\([^()\n]*\)\s*)?(?P<name>\w+)\s*(?:\(\s*(?P<t>\w+)\s+"
                      r"\*testing\.[TF]\b)?", re.M)


def _go(source):
    mask, out, names = source.mask, [], {"t"}
    for m in _GO_FUNC.finditer(mask):
        name = m.group("name")
        test = re.match(r"(?:Test|Fuzz|Example)(?![a-z])", name) and name != "TestMain"
        out.append((m.start(), "test" if test else "other", name, False))
        names.update([m.group("t")] if m.group("t") else [])
    skip = re.compile(r"(?:(?<![\w.])(?:%s)|\.T\(\))\.Skip(?:f|Now)?\(" % "|".join(sorted(names)))
    return out + [(m.start(), "mark", None, True) for m in skip.finditer(mask)]


# ── Java, Kotlin, C#, Rust and PHP: a test is a method with an attribute ─────

class _Attributed:
    """How a language marks a method as a test, and as one that is skipped."""

    def __init__(self, opens, decl, tests, skips=r"(?!)", in_args=r"(?!)", marks=r"(?!)",
                 setup=r"(?!)", named=r"(?!)"):
        self.token = re.compile(r"(?P<attr>%s)|%s|(?P<end>[;{}])" % (opens, decl), re.M)
        self.tests, self.skips = re.compile(tests), re.compile(skips)
        self.in_args, self.marks = re.compile(in_args), re.compile(marks)
        self.setup, self.named = re.compile(setup), re.compile(named)


_JUNIT = dict(
    tests=r"(?:Test|ParameterizedTest|RepeatedTest|TestFactory|TestTemplate|Property)\Z",
    skips=r"(?:Ignore|(?:Dis|En)abled\w*)\Z", in_args=r"\benabled\s*=\s*false\b",
    marks=r"(?<![\w])assume(?:True|False|That|NoException|NotNull|ingThat)?\s*\("
          r"|\bnew\s+(?:SkipException|AssumptionViolatedException)\b",
    setup=r"Before\w*\Z", named=r"test")
_CLASS = r"\b(?:class|interface|enum|record|object)\s+(?P<group>\w+)"
ATTRIBUTED = {
    "java": _Attributed(r"@[\w.]+", _CLASS + r"|\bvoid\s+(?P<name>\w+)\s*\(|(?P<call>\w+)\s*\(",
                        **_JUNIT),
    "kotlin": _Attributed(r"@[\w.:]+", _CLASS + r"|\bfun\s+(?:<[^<>\n]*>\s*)?(?P<name>\w+|`)",
                          **_JUNIT),
    "csharp": _Attributed(
        r"(?:^|(?<=\]))[ \t]*\[", r"\b(?:class|struct|record)\s+(?P<group>\w+)"
        r"|(?P<call>\w+)\s*(?:<[^<>()\n]*>\s*)?\(",
        tests=r"(?:(?:Skippable)?(?:Fact|Theory)|Test|TestCase|TestCaseSource|(?:Data)?TestMethod)"
              r"(?:Attribute)?\Z",
        skips=r"(?:Ignore|Explicit)(?:Attribute)?\Z", in_args=r"\b(?:Skip|Ignore)\w*\s*=",
        marks=r"\bAssert\.(?:Ignore|Inconclusive|Skip\w*)\s*\(|\bSkip\.(?:If|IfNot|When|Unless)\s*\(",
        setup=r"(?:SetUp|OneTimeSetUp|TestInitialize|ClassInitialize)(?:Attribute)?\Z"),
    "rust": _Attributed(
        r"#\[", r"\bmod\s+(?P<group>\w+)|\bfn\s+(?P<name>\w+)",
        tests=r"(?:test|rstest|test_case|wasm_bindgen_test|quickcheck)\Z", skips=r"ignore\Z",
        in_args=r"\bignore\b"),
    "php": _Attributed(
        r"#\[|" + DOC_TEST, r"(?<![$>:\\\w])(?:class|trait)\s+(?P<group>\w+)"
        r"|\bfunction\s+&?\s*(?P<name>\w+)",
        tests=r"Test\Z", skips=r"Requires\w+\Z",
        marks=r"(?:->|::)markTest(?:Skipped|Incomplete)\s*\(",
        setup=r"Before(?:Class)?\Z", named=r"test"),
}
_PHP_SETUP = ("setUp", "setUpBeforeClass")


def _attributed(source):
    mask, kind, lang = source.mask, source.kind, ATTRIBUTED[source.kind]
    out = [(m.start(), "mark", None, True) for m in lang.marks.finditer(mask)]
    at, pending = 0, []
    while True:
        m = lang.token.search(mask, at)
        if not m:
            return out
        at = m.end()
        if m.group("attr"):
            found, at = _attributes(source, m)
            pending += found
            continue
        if m.group("end"):
            pending = []
            continue
        given = m.groupdict()
        name = given.get("name") or given.get("call")
        if name == "`":                         # Kotlin: fun `a name with spaces`()
            name = source.literal(m.start("name"))
            at = source.spans.get(m.start("name"), at)
        skipped = any(lang.skips.match(n) or lang.in_args.search(args) for n, args in pending)
        if given.get("group"):
            out.append((m.start(), "group", given["group"], skipped))
        elif name and (any(lang.tests.match(n) for n, _ in pending)
                       or (given.get("name") and lang.named.match(name))):
            out.append((m.start(), "test", name, skipped))
        elif any(lang.setup.match(n) for n, _ in pending) or (
                kind == "php" and name in _PHP_SETUP):
            out.append((m.start(), "setup", None, False))
        elif given.get("name"):
            out.append((m.start(), "other", None, False))
        pending = []


def _attributes(source, m):
    """`[(name, its arguments)]` of the attribute that opens at `m`, and where
    it ends."""
    mask, opens = source.mask, m.group("attr").strip()
    if opens == DOC_TEST:
        return [("Test", "")], m.end()
    if opens.startswith("@"):
        name, at = opens[1:], m.end()
        if mask[at:at + 1] == "(":
            end = source.arguments(at)[1]
            return [(_short(name), mask[at:end])], end
        return [(_short(name), "")], at
    out = []
    args, end = source.arguments(m.end() - 1)
    for start, stop in args:
        said = re.compile(r"\s*(?:\w+\s*:\s*(?!:))?([\w.:\\]+)").match(mask, start, stop)
        if said:
            out.append((_short(said.group(1)), mask[said.end():stop]))
    return out, end


def _short(name):
    return re.split(r"[.:\\]", name)[-1]


# ── PHP's Pest, and Ruby ─────────────────────────────────────────────────────

_PEST = re.compile(r"(?<![\w>$:\\])(?P<name>it|test|describe)\s*\(\s*(?=['\"])"
                   r"|(?P<chain>->(?:skip\w*|todo)\s*\()|(?<![\w>$:\\])(?P<setup>beforeEach)\s*\(")


def _php(source):
    out = _attributed(source)
    for m in _PEST.finditer(source.mask):
        if m.group("name"):
            name = source.literal(m.end())
            if name is not None:
                out.append((m.start(), "group" if m.group("name") == "describe" else "test", name,
                            False))
        else:
            out.append((m.start(), "chain" if m.group("chain") else "setup", None, True))
    return out


_RUBY = re.compile(
    r"^[ \t]*(?:def\s+(?P<def>[\w.]+[?!]?)|(?P<class>class|module)\s+\w"
    r"|(?:RSpec\s*\.\s*)?(?P<gx>[xf]?)(?:describe|context|feature)\b(?P<grest>[^\n]*)"
    r"|(?P<x>[xf]?)(?P<word>it|specify|example|scenario|test|pending|skip)\b[ \t]*\(?[ \t]*(?=['\"])"
    r"|(?P<setup>before|setup)\b)", re.M)
_RUBY_SKIP = re.compile(r"(?<![\w.:@])skip\b(?!\s*[:=.])")
_RUBY_TAG = re.compile(r":skip\b|\bskip:(?!\s*(?:false|nil)\b)")


def _ruby(source):
    mask, spans, out, defined = source.mask, source.spans, [], set()
    for m in _RUBY.finditer(mask):
        name = m.group("def")
        if name:
            out.append((m.start("def"), "test" if name.startswith("test_") else
                        "setup" if name == "setup" else "other", name, False))
        elif m.group("class") or m.group("setup"):
            out.append((m.end(), "group" if m.group("class") else "setup", None, False))
        elif m.group("word"):
            at, eol = m.end(), mask.find("\n", m.end())
            rest = mask[spans.get(at, at):eol if eol >= 0 else len(mask)]
            block = re.search(r"\bdo\b|\{", rest)
            word = m.group("word")
            if word in ("skip", "pending") and not block:
                continue                        # a reason, not a title
            defined.add(m.start("word"))
            title = source.literal(at)
            if title is not None:
                # With no block at all RSpec runs nothing: "not yet implemented".
                out.append((m.start("word"), "test", title, m.group("x") == "x" or word == "skip"
                            or bool(_RUBY_TAG.search(rest)) or not rest.strip(" \t)")))
        else:
            out.append((m.end(), "group", None, m.group("gx") == "x"
                        or bool(_RUBY_TAG.search(m.group("grest")))))
    return out + [(m.start(), "mark", None, True) for m in _RUBY_SKIP.finditer(mask)
                  if m.start() not in defined]


LANGUAGES = {".py": "python", ".go": "go", ".java": "java", ".kt": "kotlin", ".kts": "kotlin",
             ".cs": "csharp", ".rs": "rust", ".rb": "ruby", ".php": "php"}
LANGUAGES.update(dict.fromkeys((".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"),
                               "js"))
READERS = {"js": _js, "go": _go, "ruby": _ruby, "php": _php}
READERS.update(dict.fromkeys(("java", "kotlin", "csharp", "rust"), _attributed))
