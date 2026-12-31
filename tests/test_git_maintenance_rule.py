"""#248: no test takes away what keeps git from cleaning up behind it.

`tests/conftest.py` turns `maintenance.auto` and `gc.auto` off for every test
and every process a test starts. This reads the syntax tree of every file of
`tests/` and refuses, naming the file and the line, a test that

- gives either key a value that leaves the cleaning on, or one that cannot be
  read from the source;
- sets, changes or takes out the variables that carry the setting;
- hands a process an environment that does not come from `os.environ`, so the
  variables never reach it;
- empties `os.environ`;

outside `EXCEPTIONS`, where one nobody needs any more is refused too. Naming
another file with `GIT_CONFIG_GLOBAL` passes: the setting holds there.
"""
import ast
import os
import re

import pytest

TESTS = os.path.dirname(os.path.abspath(__file__))

# What an exception may cover, beside the name of a call that is given an `env=`.
KEYS, VARIABLES, ENVIRON = "the keys", "the variables", "os.environ"
USE = {
    KEYS: "leave both as tests/conftest.py sets them",
    VARIABLES: "only tests/conftest.py touches them",
    ENVIRON: "change what the test needs with `monkeypatch`, or `pytest.MonkeyPatch.context()`",
    None: "build it from `os.environ`, `dict(os.environ, ...)`, or with `conftest.only(...)`",
}

# (path under tests/, what it covers, why).
EXCEPTIONS = [
    ("test_git_maintenance.py", KEYS, "its control turns them on, to see that git's trace says so"),
    ("test_bare_remote_scoping.py", VARIABLES,
     "it takes every `GIT_` out for a pytest of its own, whose conftest.py sets them again"),
    ("test_headless.py", "daw_state.run_scope_reason", "it reads the mapping and starts nothing"),
    ("test_worker_identity.py", "daw_worker.full_access_allowed",
     "it reads the mapping and starts nothing"),
]

KEY = re.compile(r"(?:maintenance|gc)\.auto", re.I)
NAME = re.compile(r"GIT_CONFIG_COUNT|GIT_CONFIG_(?:KEY|VALUE)_[\w\0]+|GIT_TEMPLATE_DIR")
# One of each, to ask a condition about, and one no condition names.
SHARED = ("GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0", "GIT_TEMPLATE_DIR")
OTHER = "?"

# In a text, what cannot be read from the source.
UNREAD = "\0"
SETTERS = {"setenv": 0, "delenv": 0, "putenv": 0, "unsetenv": 0, "pop": 0, "setdefault": 0,
           "__setitem__": 0, "__delitem__": 0, "setitem": 1, "delitem": 1}
REMOVERS = {"delenv": 0, "unsetenv": 0, "pop": 0, "__delitem__": 0, "delitem": 1}
# Where the environment is among the arguments of the calls that take it bare.
BARE = dict({"os." + f: -1 for f in ("execle", "execlpe", "execve", "execvpe", "spawnle",
                                     "spawnlpe", "spawnve", "spawnvpe")},
            **{"os.posix_spawn": 2, "os.posix_spawnp": 2})
# DAW's own that copy `os.environ` when they are given no other base: its place.
COPIES = {"daw_worker.git_env": 1, "daw_worker.forge_env": 0}

# Inside a program a test holds as text.
SET_IN_TEXT = [re.compile(p % NAME.pattern) for p in (
    r"(%s)['\"]?\]?\s*=(?!=)", r"(%s)['\"]\s*:",
    r"(?:\b(?:unset|export|del)\s|\s-u\s|\b(?:pop|delenv|setenv|putenv|unsetenv|setdefault)\()"
    r"[^\n;|&]*?(%s)")]
EMPTIED_IN_TEXT = re.compile(r"\bos\.environ\.clear\(")

FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
COMPREHENSIONS = (ast.DictComp, ast.ListComp, ast.SetComp, ast.GeneratorExp)


# ── The keys ─────────────────────────────────────────────────────────────────

def is_off(key, value):
    """Whether git starts nothing with `key` at `value`, as git reads each."""
    if key.lower() == "gc.auto":
        return re.fullmatch(r"0+|-\d+", value) is not None
    return value.lower() in ("false", "no", "off", "0", "")


def _keys(options):
    return [o for o in options if KEY.fullmatch(o)]


def on_in_words(words, pair):
    """The keys that `words` turn on: a command line, or a key and its value.
    Each word is the tuple of what it may be. `pair`: they are nothing but that."""
    said = []
    for i, word in enumerate(words):
        before = [o for w in words[:i] for o in w]
        config = "config" in before
        for key in _keys(word):
            after = words[i + 1] if i + 1 < len(words) else None
            if before[-1:] and before[-1] in ("-c", "--config"):
                said.append(key)                        # git's own: no value is `true`
            elif config and any(o.lstrip("-").startswith("unset") for o in before):
                said.append(key)
            elif config and any(o == "get" or o.startswith("--get") for o in before):
                continue
            elif after is None or all(map(KEY.fullmatch, after)):
                continue                                # it is read, or a list of names
            elif UNREAD in "".join(after) and not (config or pair):
                continue
            elif not all(is_off(key, o) for o in after):
                said.append(key)
    return said


def on_in_text(text):
    """The keys a text turns on: a command, a line of one, or a configuration."""
    said = [key for key, value in re.findall(r"(?i)\b((?:maintenance|gc)\.auto)=[\"']?"
                                             r"([^\s\"';|&)]*)", text) if not is_off(key, value)]
    for line in text.splitlines():
        for command in re.split(r"&&|\|\||[;|>]", line):
            words = [(w,) for w in re.split(r"[\s\"',\[\]()]+", command) if w]
            if ("config",) in words or ("-c",) in words:
                said += on_in_words(words, False)
    section = None
    for line in re.sub(r"(\[[^\]\n]*\])", r"\n\1\n", text).splitlines():
        line = line.strip()
        if line.startswith("["):
            section = line.strip("[] \t").lower()
        elif section in ("maintenance", "gc"):
            name, given, value = re.split(r"\s[;#]", line)[0].partition("=")
            if name.strip().lower() == "auto" and not (
                    given and is_off(section + ".auto", value.strip().strip('"'))) \
                    or name.startswith(UNREAD):
                said.append(section + ".auto")
    return said


# ── Reading the files ────────────────────────────────────────────────────────

class File:
    """One file: its tree, what each name of it is bound to, and where."""

    def __init__(self, rel, source):
        self.rel, self.lines, self.tree = rel, source.splitlines(), ast.parse(source)
        self.up, self.modules, self.bound, self.cleared = {}, {}, {}, set()
        for node in ast.walk(self.tree):
            for child in ast.iter_child_nodes(node):
                self.up[child] = node
        for node in ast.walk(self.tree):
            self._bind(node)

    def scope(self, node):
        """The function a node is in, or the module."""
        node = self.up.get(node)
        while node is not None and not isinstance(node, FUNCTIONS + (ast.Module,)):
            node = self.up.get(node)
        return node

    def _bind(self, node):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for one in node.names:
                whole = one.name if isinstance(node, ast.Import) else "%s.%s" % (node.module or "",
                                                                                one.name)
                name = one.asname or one.name.split(".")[0]
                self.modules[name] = whole if one.asname or isinstance(node, ast.ImportFrom) \
                    else name
        elif isinstance(node, FUNCTIONS):
            if not isinstance(node, ast.Lambda) and not isinstance(self.up[node], ast.ClassDef):
                self._add(self.scope(node), node.name, ("def", node, ()))
            args = node.args
            for one in args.posonlyargs + args.args + args.kwonlyargs:
                self._add(node, one.arg, ("param", node, ()))
            for one in (args.vararg, args.kwarg):
                if one:
                    self._add(node, one.arg, ("other", node, ()))
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                self._target(node, target, "value", node.value)
        elif isinstance(node, ast.AnnAssign) and node.value:
            self._target(node, node.target, "value", node.value)
        elif isinstance(node, ast.NamedExpr):
            self._target(node, node.target, "value", node.value)
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            self._target(node, node.target, "each", node.iter)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == "clear" and isinstance(node.func.value, ast.Name):
            self.cleared.add((self.scope(node), node.func.value.id))
        elif isinstance(node, ast.withitem) and node.optional_vars:
            self._target(node, node.optional_vars, "other", node.context_expr)

    def _target(self, node, target, kind, value, path=()):
        if isinstance(target, ast.Name):
            self._add(self.scope(node), target.id, (kind, value, path))
        elif isinstance(target, (ast.Tuple, ast.List)):
            for i, one in enumerate(target.elts):
                self._target(node, one, kind, value, path + (i,))

    def _add(self, scope, name, binding):
        self.bound.setdefault((scope, name), []).append(binding)

    def bindings(self, node):
        """What the name `node` may be bound to where it is used."""
        at = node
        while at is not None:
            at = self.up.get(at)
            if isinstance(at, COMPREHENSIONS):
                found = []
                for one in at.generators:
                    targets = one.target.elts if isinstance(one.target, ast.Tuple) else [one.target]
                    found += [("each", one.iter, (i,) if len(targets) > 1 else ())
                              for i, t in enumerate(targets)
                              if isinstance(t, ast.Name) and t.id == node.id]
                if found:
                    return found
            elif isinstance(at, FUNCTIONS + (ast.Module,)) and (at, node.id) in self.bound:
                return self.bound[at, node.id]
        return []

    def dotted(self, node):
        """`a.b.c`, its first part as it was imported; "" for the part that is no name."""
        parts = []
        while isinstance(node, ast.Attribute):
            parts.append(node.attr)
            node = node.value
        parts.append(self.modules.get(node.id, node.id) if isinstance(node, ast.Name) else "")
        return ".".join(reversed(parts))

    def line(self, node, needle):
        """The line of a text that has `needle`, or where the text starts."""
        return next((n for n in range(node.lineno, node.end_lineno + 1)
                     if needle.lower() in self.lines[n - 1].lower()), node.lineno)


class Suite:
    """The files of a `tests/`, read together: one test's helper is another's."""

    def __init__(self, top):
        self.files = []
        for folder, _, names in sorted(os.walk(top)):
            for name in sorted(names):
                if name.endswith(".py"):
                    path = os.path.join(folder, name)
                    with open(path, encoding="utf-8") as fh:
                        self.files.append(File(os.path.relpath(path, top).replace(os.sep, "/"),
                                               fh.read()))
        self.by_name = {f.rel[:-len(".py")]: f for f in self.files if "/" not in f.rel}
        self.found, self.handed, self.runs = set(), [], {}
        self.calls = [(f, node) for f in self.files for node in ast.walk(f.tree)
                      if isinstance(node, ast.Call)]

    # ── What an expression is ────────────────────────────────────────────────

    def module(self, f, node):
        """The file of `tests/` that `node` is, as a module, or None."""
        if isinstance(node, ast.Attribute):
            inside = self.module(f, node.value)
            if inside is None:
                return None
            f, node = inside, ast.Name(node.attr)
            found = f.bound.get((f.tree, node.id), [])
        elif isinstance(node, ast.Name):
            found = f.bindings(node)
        else:
            return None
        if not found:
            return self.by_name.get(f.modules.get(node.id))
        # `V = _load("test_validators")`
        for kind, value, path in found:
            if kind == "value" and isinstance(value, ast.Call) and not path:
                for one in value.args:
                    if isinstance(one, ast.Constant) and one.value in self.by_name:
                        return self.by_name[one.value]
        return None

    def lookup(self, f, node):
        """[(file, binding)] of a name, or of one of another file of `tests/`."""
        if isinstance(node, ast.Name):
            found = [(f, b) for b in f.bindings(node)]
            if not found and "." in f.modules.get(node.id, ""):
                module, name = f.modules[node.id].rsplit(".", 1)
                return self.inside(self.by_name.get(module), name)
            return found
        if isinstance(node, ast.Attribute):
            return self.inside(self.module(f, node.value), node.attr)
        return []

    def inside(self, f, name):
        """The bindings of `name` at the top of a file, or where that file has it from."""
        if f is None:
            return []
        found = [(f, b) for b in f.bound.get((f.tree, name), [])]
        whole = f.modules.get(name, "")
        if not found and "." in whole:
            module, name = whole.rsplit(".", 1)
            return self.inside(self.by_name.get(module), name)
        return found

    def functions(self, f, node):
        """[(file, function)] of `tests/` that a call of `node` runs."""
        if node not in self.runs:
            self.runs[node] = self._functions(f, node)
        return self.runs[node]

    def _functions(self, f, node):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) \
                and node.value.id == "self":
            return [(f, sub) for cls in ast.walk(f.tree) if isinstance(cls, ast.ClassDef)
                    for sub in cls.body if isinstance(sub, FUNCTIONS) and sub.name == node.attr]
        out = []
        for where, (kind, value, path) in self.lookup(f, node):
            if kind == "def":
                out.append((where, value))
            elif kind == "value" and not path and isinstance(value, (ast.Name, ast.Attribute)) \
                    and value is not node:
                out += self.functions(where, value)
        return out

    def is_environ(self, f, node):
        """`os.environ` itself, also under another name."""
        if isinstance(node, (ast.Name, ast.Attribute)) and f.dotted(node) == "os.environ":
            return True
        found = f.bindings(node) if isinstance(node, ast.Name) else []
        return bool(found) and all(kind == "value" and isinstance(value, ast.Attribute)
                                   and f.dotted(value) == "os.environ" for kind, value, _ in found)

    def options(self, f, node, deep=0):
        """Every text `node` may be, with `UNREAD` for what cannot be read."""
        if isinstance(node, ast.Constant):
            return (node.value if isinstance(node.value, str) else str(node.value),)
        if isinstance(node, ast.JoinedStr):
            return ("".join(v.value if isinstance(v, ast.Constant) else UNREAD
                            for v in node.values),)
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mod)):
            left, right = self.options(f, node.left, deep), self.options(f, node.right, deep)
            if isinstance(node.op, ast.Mod):
                return tuple(re.sub(r"%(?:\(\w+\))?[-\d.]*[a-z]", UNREAD, o) for o in left)
            return tuple(a + b for a in left for b in right)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == "format":
            return tuple(re.sub(r"\{[^{}]*\}", UNREAD, o)
                         for o in self.options(f, node.func.value, deep))
        if isinstance(node, ast.IfExp):
            return self.options(f, node.body, deep) + self.options(f, node.orelse, deep)
        if isinstance(node, (ast.Name, ast.Attribute)) and deep < 5:
            out = ()
            for where, (kind, value, path) in self.lookup(f, node):
                if kind == "value" and not path:
                    out += self.options(where, value, deep + 1)
                elif kind == "each":
                    out += sum((self.options(where, one, deep + 1)
                                for one in self.elements(where, value, path)), ())
                else:
                    out += (UNREAD,)
            return out or (UNREAD,)
        return (UNREAD,)

    def parts(self, node):
        """The nodes `options` puts a text together from."""
        yield node
        inner = []
        if isinstance(node, ast.BinOp):
            inner = [node.left, node.right]
        elif isinstance(node, ast.JoinedStr):
            inner = node.values
        elif isinstance(node, ast.IfExp):
            inner = [node.body, node.orelse]
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            inner = [node.func.value] if node.func.attr == "format" else []
        for one in inner:
            yield from self.parts(one)

    def elements(self, f, node, path=()):
        """The items of a list written in the source, `path` into each; a node
        nothing can be read from when it is not one."""
        unread = [ast.Constant(UNREAD)]
        if isinstance(node, ast.Name):
            out = []
            for where, (kind, value, inner) in self.lookup(f, node):
                out += self.elements(where, value, path) if kind == "value" and not inner \
                    and value is not node else unread
            return out or unread
        if isinstance(node, ast.Call) and node.args and f.dotted(node.func) in (
                "list", "tuple", "sorted", "set"):
            return self.elements(f, node.args[0], path)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == "items" and isinstance(node.func.value, ast.Dict):
            node = node.func.value
            pairs = [(k, v) for k, v in zip(node.keys, node.values)]
            return [pair[path[0]] or unread[0] for pair in pairs] if path else unread
        if not isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return unread
        out = []
        for one in node.elts:
            for i in path:
                one = one.elts[i] if isinstance(one, (ast.List, ast.Tuple)) \
                    and i < len(one.elts) else unread[0]
            out.append(one)
        return out

    # ── The environment a process is given ───────────────────────────────────

    def built(self, f, node, path=(), frames=(), seen=(), follow=True):
        """Whether `node` is None, `os.environ` or comes from it. A parameter of
        a helper is what its callers give: it goes to `handed`, and they are
        judged. `frames`, the calls it is inside of; `follow` False: no parameter."""
        if (node, path) in seen:
            return True
        seen += ((node, path),)

        def also(one, where=f, path=(), frames=frames):
            return self.built(where, one, path, frames, seen, follow)

        if isinstance(node, (ast.Tuple, ast.List)) and path:
            return path[0] < len(node.elts) and also(node.elts[path[0]], path=path[1:])
        if isinstance(node, ast.Call):
            return self._call_is_built(f, node, path, frames, also)
        if isinstance(node, ast.IfExp):
            return also(node.body, path=path) and also(node.orelse, path=path)
        if isinstance(node, (ast.Name, ast.Attribute)):
            if self.is_environ(f, node):
                return True
            found = self._since_last(f, node, self.lookup(f, node))
            return bool(found) and not self._emptied(f, node) and all(
                self._binding_is_built(where, node, b, path, frames, also, follow)
                for where, b in found)
        if path:
            return False
        if isinstance(node, ast.Constant):
            return node.value is None
        if isinstance(node, ast.BoolOp):
            return all(also(v) for v in node.values)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            return also(node.left) or also(node.right)
        if isinstance(node, ast.Dict):
            return any(k is None and self.is_mapping(v) and also(v)
                       for k, v in zip(node.keys, node.values))
        if isinstance(node, ast.DictComp):
            over = self.environment_of(f, node.generators[0].iter, also)
            # One that takes the variables out with others is refused by name.
            return over and len(node.generators) == 1 and self._keeps(f, node, OTHER) is True
        return False

    @staticmethod
    def is_mapping(node):
        return not isinstance(node, ast.Constant)

    @staticmethod
    def _since_last(f, node, found):
        """The bindings of a name still in force at `node`: the ones before the
        last assignment its function always goes through are over."""
        scope, last = f.scope(node), 0
        for where, (kind, value, _) in found:
            stands = f.up.get(value) if where is f and kind == "value" else None
            if isinstance(stands, ast.Assign) and f.up[stands] is scope \
                    and stands.end_lineno < node.lineno:
                last = max(last, value.lineno)
        return [(where, b) for where, b in found if b[1].lineno >= last]

    @staticmethod
    def _emptied(f, node):
        return isinstance(node, ast.Name) and (f.scope(node), node.id) in f.cleared

    def _call_is_built(self, f, node, path, frames, also):
        name = f.dotted(node.func)
        if name == "conftest.only":
            return not path
        if name in COPIES:
            base = [k.value for k in node.keywords if k.arg == "base"] + node.args[COPIES[name]:]
            return not path and (not base or also(base[0]))
        if name == "dict":
            return not path and any(self.is_mapping(one) and also(one) for one in
                                    node.args[:1] + [k.value for k in node.keywords if not k.arg])
        if isinstance(node.func, ast.Attribute) and node.func.attr == "copy" and not node.args:
            return self.is_mapping(node.func.value) and also(node.func.value, path=path)
        if name in ("copy.copy", "copy.deepcopy") and node.args:
            return also(node.args[0], path=path)
        found = self.functions(f, node.func)
        return bool(found) and all(self._gives(where, fn, path, frames + ((fn, node, f),), also)
                                   for where, fn in found)

    def _gives(self, f, fn, path, frames, also):
        """Whether everything `fn` returns, or yields when it is a fixture, is built."""
        given = [one.value for one in ast.walk(fn)
                 if isinstance(one, (ast.Return, ast.Yield)) and f.scope(one) is fn]
        return bool(given) and all(v is not None and also(v, f, path, frames) for v in given)

    def _binding_is_built(self, f, node, binding, path, frames, also, follow):
        kind, value, inner = binding
        if kind == "value":
            return also(value, f, inner + path)
        if kind == "each":
            return all(also(one, f, path) for one in self.elements(f, value, inner))
        if kind != "param" or not follow:
            return False
        name = node.id
        for at in range(len(frames) - 1, -1, -1):
            fn, call, where = frames[at]
            if fn is value:
                given = self.argument(fn, call, name)
                return given is not None and also(given[0], where if given[1] else f, path,
                                                  frames[:at])
        if isinstance(value, ast.Lambda) or path:
            return False
        if value.name.startswith("test_") or self._is_fixture(value):
            fixture = [(w, b[1]) for w, b in self.inside(f, name) if b[0] == "def"]
            return bool(fixture) and all(self._is_fixture(fn) and self._gives(w, fn, path, frames,
                                                                              also)
                                         for w, fn in fixture)
        if (f, value, name) not in self.handed:
            self.handed.append((f, value, name))
        default = self.argument(value, None, name)
        return default is None or also(default[0], f)

    @staticmethod
    def _is_fixture(fn):
        return any("fixture" in ast.dump(one) for one in fn.decorator_list)

    @staticmethod
    def argument(fn, call, name):
        """(what `call` gives the parameter `name`, True), its default and
        False, or None when neither is there to read."""
        args = fn.args
        listed = [a.arg for a in args.posonlyargs + args.args]
        if call is not None:
            for k in call.keywords:
                if k.arg == name:
                    return k.value, True
            at = listed.index(name) - (listed[:1] == ["self"]) if name in listed else len(call.args)
            if at < len(call.args) and not any(isinstance(a, ast.Starred)
                                               for a in call.args[:at + 1]):
                return call.args[at], True
        defaults = dict(zip(reversed(listed), reversed(args.defaults)))
        defaults.update(zip([a.arg for a in args.kwonlyargs], args.kw_defaults))
        return (defaults[name], False) if defaults.get(name) else None

    def environment_of(self, f, node, also=None):
        """Whether `node` goes over the names of `os.environ`, or of a copy."""
        while isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute) and node.func.attr in ("items", "keys", "copy"):
                node = node.func.value
            elif f.dotted(node.func) in ("list", "tuple", "sorted", "set", "dict") and node.args:
                node = node.args[0]
            else:
                break
        also = also or (lambda one: self.built(f, one, follow=False))
        return self.is_mapping(node) and also(node)

    # ── A condition over the names of an environment ─────────────────────────

    def holds(self, f, test, var, name):
        """Whether `test` holds when the variable `var` is `name`: None when it
        cannot be told."""
        if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
            inner = self.holds(f, test.operand, var, name)
            return None if inner is None else not inner
        if isinstance(test, ast.BoolOp):
            parts = [self.holds(f, one, var, name) for one in test.values]
            decides = isinstance(test.op, ast.Or)
            return decides if decides in parts else None if None in parts else not decides
        if isinstance(test, ast.Compare) and len(test.ops) == 1 \
                and isinstance(test.left, ast.Name) and test.left.id == var:
            op, right = test.ops[0], test.comparators[0]
            if isinstance(op, (ast.Eq, ast.NotEq)):
                found = self._among(name, self.options(f, right))
            elif isinstance(op, (ast.In, ast.NotIn)):
                found = True if name != OTHER and self.built(f, right, follow=False) else \
                    self._among(name, sum((self.options(f, one)
                                           for one in self.elements(f, right)), ()))
            else:
                return None
            return None if found is None else found is isinstance(op, (ast.Eq, ast.In))
        if isinstance(test, ast.Call) and isinstance(test.func, ast.Attribute) \
                and isinstance(test.func.value, ast.Name) and test.func.value.id == var \
                and test.func.attr in ("startswith", "endswith") and len(test.args) == 1:
            given = test.args[0]
            parts = sum((self.options(f, one) for one in self.elements(f, given)), ()) \
                if isinstance(given, ast.Tuple) else self.options(f, given)
            if any(getattr(name, test.func.attr)(p) for p in parts if UNREAD not in p):
                return True
            return None if any(UNREAD in p for p in parts) else False
        return None

    @staticmethod
    def _among(name, options):
        return True if name in options else None if any(UNREAD in o for o in options) else False

    def _keeps(self, f, node, name):
        """Whether the comprehension `node` over an environment keeps `name`."""
        target = node.generators[0].target
        var = target.elts[0] if isinstance(target, ast.Tuple) else target
        if not isinstance(var, ast.Name) or not isinstance(node.key, ast.Name) \
                or node.key.id != var.id:
            return None
        kept = [self.holds(f, test, var.id, name) for test in node.generators[0].ifs]
        return False if False in kept else None if None in kept else True

    def _taken_out(self, f, loop):
        """[(node, its conditions)]: where a loop over an environment removes
        the name it is at; a condition is (test, whether it has to hold)."""
        target = loop.target.elts[0] if isinstance(loop.target, ast.Tuple) else loop.target
        if not isinstance(target, ast.Name):
            return []
        out = []
        for node in ast.walk(loop):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                    and node.func.attr in REMOVERS:
                name = node.args[REMOVERS[node.func.attr]:][:1]
            elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Del):
                name = [node.slice]
            else:
                continue
            if not (name and isinstance(name[0], ast.Name) and name[0].id == target.id):
                continue
            tests, at = [], node
            while at is not loop:
                above = f.up[at]
                for body in (getattr(above, "body", None), getattr(above, "orelse", None)):
                    if isinstance(body, list) and at in body:
                        tests += [(one.test, False) for one in body[:body.index(at)]
                                  if isinstance(one, ast.If)
                                  and isinstance(one.body[-1], ast.Continue)]
                if isinstance(above, ast.If) and at is not above.test:
                    tests.append((above.test, at in above.body))
                at = above
            out.append((node, target.id, tests))
        return out

    # ── The four rules ───────────────────────────────────────────────────────

    def refuse(self, f, line, what, said):
        self.found.add((f.rel, line, what, said))

    def judge(self):
        """{(path, line, what an exception would cover, a sentence)}."""
        for f in self.files:
            inside, docs = set(), set()
            for node in ast.walk(f.tree):
                if isinstance(node, ast.Expr):
                    docs.add(node.value)
                self.keys(f, node)
                if node not in inside and node not in docs:
                    self.text(f, node, inside)
                if f.rel != "conftest.py":
                    self.variables(f, node)
                self.emptied(f, node)
        for f, call in self.calls:
            self.environment(f, call)
        for f, fn, name in self.handed:                 # it grows while it is read
            for where, call in self.calls:
                if any(one is fn for _, one in self.functions(where, call.func)):
                    given = self.argument(fn, call, name)
                    if given and given[1]:
                        self.process(where, call, given[0])
        return self.found

    def keys(self, f, node):
        if isinstance(node, (ast.Call, ast.List, ast.Tuple)):
            items = node.args if isinstance(node, ast.Call) else node.elts
            # A key that comes with its value out of a list of pairs is judged there.
            words = [(UNREAD,) if isinstance(i, ast.Name) and any(
                kind == "each" and path for _, (kind, _, path) in self.lookup(f, i))
                else self.options(f, i) for i in items]
            pair = len(items) == 2 and not isinstance(node, ast.Call)
            on = [(node, key) for key in on_in_words(words, pair)]
        elif isinstance(node, ast.Dict):
            on = [(k, key) for k, v in zip(node.keys, node.values) if k is not None
                  for key in on_in_words([self.options(f, k), self.options(f, v)], True)]
        elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Subscript):
            on = [(node, key) for key in on_in_words(
                [self.options(f, node.targets[0].slice), self.options(f, node.value)], True)]
        else:
            return
        for at, key in on:
            self.refuse(f, f.line(at, key), KEYS, "`%s` is turned on, or set to what cannot be "
                                                  "read here" % key.lower())

    def text(self, f, node, inside):
        """What a text says, whole: the parts it is put together from are not read again."""
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)
                or isinstance(node, (ast.JoinedStr, ast.BinOp))
                or isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "format"):
            return
        for text in set(self.options(f, node)):
            if not text.strip(UNREAD):
                continue
            inside.update(self.parts(node))
            for key in on_in_text(text):
                self.refuse(f, f.line(node, key if key in text.lower() else "auto"), KEYS,
                            "`%s` is turned on, or set to what cannot be read here" % key.lower())
            names = {m.group(1) for rx in SET_IN_TEXT for m in rx.finditer(text)}
            for name in names if f.rel != "conftest.py" else ():
                self.touched(f, f.line(node, name.split(UNREAD)[0]), [name])
            if EMPTIED_IN_TEXT.search(text):
                self.refuse(f, f.line(node, "os.environ.clear"), ENVIRON, "`os.environ` is emptied")

    def touched(self, f, line, names):
        self.refuse(f, line, VARIABLES, "%s set, changed or taken out" % ", ".join(
            "`%s`" % n.replace(UNREAD, "<n>") for n in sorted(names)))

    def variables(self, f, node):
        given = []
        if isinstance(node, ast.Call):
            given = [ast.Constant(k.arg) for k in node.keywords if k.arg]
            if isinstance(node.func, ast.Attribute) and node.func.attr in SETTERS:
                given += node.args[SETTERS[node.func.attr]:][:1]
        elif isinstance(node, ast.Subscript) and isinstance(node.ctx, (ast.Store, ast.Del)):
            given = [node.slice]
        elif isinstance(node, ast.Dict):
            given = [k for k in node.keys if k is not None]
        elif isinstance(node, ast.DictComp):
            given = [node.key]
            if self.environment_of(f, node.generators[0].iter):
                # An allow-list is no copy of `os.environ`: `built` refuses it.
                names = [n for n in SHARED if self._keeps(f, node, n) is not True]
                if names and self._keeps(f, node, OTHER) is True:
                    self.touched(f, node.lineno, names)
        elif isinstance(node, ast.For) and self.environment_of(f, node.iter):
            for at, var, tests in self._taken_out(f, node):
                names = [n for n in SHARED if not any(
                    self.holds(f, test, var, n) is (not wanted) for test, wanted in tests)]
                if names and tests:
                    self.touched(f, at.lineno, names)
                elif names:
                    self.refuse(f, at.lineno, ENVIRON, "`os.environ` is emptied")
        names = {o for one in given for o in self.options(f, one) if NAME.fullmatch(o)}
        if names:
            self.touched(f, f.line(node, sorted(names)[0].split(UNREAD)[0]), names)

    def emptied(self, f, node):
        said = False
        if isinstance(node, ast.Call):
            name, first = f.dotted(node.func), (node.args + [None])[0]
            words = [self.options(f, a) for a in node.args[:2]]
            whole = words[:1] == [("os.environ",)] or (
                first is not None and self.is_environ(f, first))
            if isinstance(node.func, ast.Attribute) and node.func.attr in ("clear", "popitem"):
                said = self.is_environ(f, node.func.value)
            if whole and any(k.arg == "clear" and not (isinstance(k.value, ast.Constant)
                                                       and not k.value.value)
                             for k in node.keywords):
                said = True
            if name.split(".")[-1] in ("setattr", "patch", "object") and len(node.args) > 1:
                said = said or words[0] == ("os.environ",) or (
                    words[1] == ("environ",) and f.dotted(first) == "os")
        elif isinstance(node, (ast.Assign, ast.Delete)):
            said = any(isinstance(t, ast.Attribute) and f.dotted(t) == "os.environ"
                       for t in node.targets)
        if said:
            self.refuse(f, node.lineno, ENVIRON, "`os.environ` is emptied")

    def environment(self, f, call):
        """The environments a call gives, when what it calls does not merge them."""
        name = f.dotted(call.func)
        if name in BARE and len(call.args) > 2:
            self.process(f, call, call.args[BARE[name]])
        given = []
        for k in call.keywords:
            if k.arg == "env":
                given.append(k.value)
            elif k.arg is None:                         # **{"env": ...}, or a name of it
                shown = [k.value] + [b[1] for _, b in self.lookup(f, k.value) if b[0] == "value"]
                given += [v for one in shown if isinstance(one, ast.Dict)
                          for key, v in zip(one.keys, one.values)
                          if isinstance(key, ast.Constant) and key.value == "env"]
        # A helper that takes an `env` says itself what it does with it (`handed`).
        takes = [fn for _, fn in self.functions(f, call.func)
                 if ("env" in [a.arg for a in fn.args.posonlyargs + fn.args.args
                               + fn.args.kwonlyargs])]
        for value in given if not takes else ():
            self.process(f, call, value)

    def process(self, f, call, value):
        if not self.built(f, value):
            name = f.dotted(call.func)
            self.refuse(f, value.lineno, name, "`%s` is given an environment that does not come "
                                               "from `os.environ`" % name)


def problems(top, exceptions):
    """What is wrong under `top`, a sentence each: what nobody excepted, and an
    exception nobody needs."""
    said, needed = [], set()
    for rel, line, what, sentence in sorted(Suite(top).judge()):
        if any((rel, what) == e[:2] for e in exceptions):
            needed.add((rel, what))
        else:
            said.append("tests/%s:%d: %s: %s" % (rel, line, sentence, USE.get(what, USE[None])))
    return said + ["tests/%s needs no exception for %s any more: take it out of EXCEPTIONS"
                   % (where, what) for where, what, _ in exceptions
                   if (where, what) not in needed]


def tree(tmp_path, **files):
    """A `tests/` of its own; the names nobody may write whole are put together
    here, so that this file is not refused by its own check."""
    for name, text in files.items():
        for short, whole in (("<gc>", "gc.auto"), ("<m>", "maintenance.auto"),
                             ("<Gc>", "GC.Auto"), ("<section>", "[Maintenance]"),
                             ("<COUNT>", "GIT_CONFIG_COUNT"), ("<KEY>", "GIT_CONFIG_KEY_"),
                             ("<VALUE>", "GIT_CONFIG_VALUE_"), ("<TEMPLATE>", "GIT_TEMPLATE_DIR"),
                             ("<environ>", "os.environ")):
            text = text.replace(short, whole)
        (tmp_path / (name + ".py")).write_text(text, encoding="utf-8")
    return str(tmp_path)


# ── C4: what is refused, and what is not ─────────────────────────────────────

def test_c4_no_test_turns_the_cleaning_on_or_starts_git_without_the_setting():
    said = problems(TESTS, EXCEPTIONS)
    assert not said, "\n" + "\n".join(said)


TURNED_ON = [
    ("subprocess.run(['git', 'config', '<gc>', '1'])\n", 1),
    ("git(repo, 'config', '--local',\n    '<m>', 'true')\n", 2),
    ("git(repo, 'config', 'set', '<Gc>', '6700')\n", 1),
    ("git(repo, 'config', '--unset', '<gc>')\n", 1),
    ("git(repo, '-c', '<m>=true', 'commit')\n", 1),
    ("git(repo, '-c', '<m>', 'commit')\n", 1),                        # `true`, for git
    ("git(repo, 'clone', '--config=<gc>=50', url)\n", 1),
    ("git(repo, 'config', '<gc>', value)\n", 1),
    ("git(repo, 'config', '<gc>', 'false')\n", 1),                    # no number: git stops
    ("def test(n):\n    git(repo, '-c', '<gc>=%d' % n, 'gc')\n", 2),
    ("def test(n):\n    git(repo, '-c', f'<gc>={n}', 'gc')\n", 2),
    ("for key, value in (('<m>', 'false'), ('<gc>', '1')):\n    git('config', key, value)\n", 1),
    ("SETTINGS = {'<m>': 'yes'}\n", 1),
    ("cfg.write_text('[user]\\n\\tname = t\\n[gc]\\n\\tauto = 1\\n')\n", 1),
    ("cfg.write_text('''<section>\n  auto\n''')\n", 2),
    ("cfg.write_text('[gc]\\n\\tauto = %s\\n' % n)\n", 1),
    ("SCRIPT = '''#!/bin/sh\ngit config <gc> 1 && git gc\n'''\n", 2),
    ("SCRIPT = '''#!/bin/sh\ngit -c <m>=1 commit\n'''\n", 2),
]
TOUCHED = [
    ("monkeypatch.setenv('<COUNT>', '0')\n", 1),
    ("monkeypatch.delenv('<TEMPLATE>')\n", 1),
    ("monkeypatch.setitem(<environ>, '<KEY>0', 'a.b')\n", 1),
    ("import os\n<environ>['<VALUE>1'] = 'true'\n", 2),
    ("import os\ndel <environ>['<COUNT>']\n", 2),
    ("import os\n<environ>.pop('<COUNT>', None)\n", 2),
    ("import os\nenv = dict(<environ>, <COUNT>='0')\n", 2),
    ("import os\nenv = {**<environ>, '<KEY>%d' % 3: 'a.b'}\n", 2),
    ("for name in ('HOME', '<COUNT>'):\n    monkeypatch.delenv(name)\n", 2),
    ("import os\nfor name in list(<environ>):\n    if name.startswith('GIT_'):\n"
     "        monkeypatch.delenv(name)\n", 4),
    ("import os\nfor name in list(<environ>):\n    if name == 'PATH':\n        continue\n"
     "    del <environ>[name]\n", 5),
    ("import os\nenv = {k: v for k, v in <environ>.items() if not k.startswith(('A', 'GIT'))}\n",
     2),
    ("import os\nenv = dict(<environ>)\nfor k in list(env):\n    if 'GIT' == k[:3] or k:\n"
     "        del env[k]\n", 5),
    ("SCRIPT = '''#!/bin/sh\n<COUNT>=0 git gc\n'''\n", 2),
    ("SCRIPT = '''#!/bin/sh\nunset GIT_DIR <COUNT>\n'''\n", 2),
    ("SCRIPT = '''import os\n<environ>[\"<COUNT>\"] = \"0\"\n'''\n", 2),
]
EMPTIED = [
    ("import os\n<environ>.clear()\n", 2),
    ("from os import environ\nenviron.clear()\n", 2),
    ("import os\nwith mock.patch.dict(<environ>, {'A': 'b'}, clear=True):\n    pass\n", 2),
    ("with mock.patch.dict('<environ>', {'A': 'b'}, clear=True):\n    pass\n", 1),
    ("import os\n<environ> = {}\n", 2),
    ("import os\nmonkeypatch.setattr(os, 'environ', {})\n", 2),
    ("import os\nfor name in list(<environ>):\n    monkeypatch.delenv(name)\n", 3),
    ("SCRIPT = '''import os\n<environ>.clear()\n'''\n", 2),
]
RUN = "import os, subprocess\n"
NOT_BUILT = [
    (RUN + "subprocess.run(argv, env={})\n", 2),
    (RUN + "subprocess.run(argv,\n               env={'PATH': <environ>['PATH']})\n", 3),
    (RUN + "env = {}\nenv['HOME'] = '/tmp'\nsubprocess.check_output(argv, env=env)\n", 4),
    (RUN + "subprocess.run(argv, env={k: v for k, v in <environ>.items() if k in ('A', 'B')})\n",
     2),
    (RUN + "subprocess.run(argv, env={k: <environ>[k] for k in ('PATH', 'HOME')})\n", 2),
    (RUN + "env = dict(<environ>)\nenv.clear()\nsubprocess.run(argv, env=env)\n", 4),
    (RUN + "subprocess.run(argv, env=unknown())\n", 2),
    (RUN + "subprocess.run(argv, **{'env': {}})\n", 2),
    (RUN + "daw_run.run(repo, env={})\n", 2),
    (RUN + "os.execve(path, argv, {})\n", 2),
    (RUN + "os.spawnle(os.P_WAIT, path, 'git', {})\n", 2),
    (RUN + "os.posix_spawn(path, argv, {}, setsid=True)\n", 2),
    (RUN + "import daw_worker\nsubprocess.run(argv, env=daw_worker.forge_env({}))\n", 3),
    # A helper that hands its own parameter to a process: who calls it is judged.
    (RUN + "def run(argv, env=None):\n    return subprocess.run(argv, env=env)\n\n\n"
           "def test():\n    run(argv, env={})\n", 7),
    (RUN + "def run(argv, given=None):\n    return subprocess.run(argv, env=given or None)\n\n\n"
           "def test():\n    run(argv, {'A': 'b'})\n", 7),
    (RUN + "def base(env):\n    return env\n\n\ndef test():\n"
           "    subprocess.run(argv, env=base({}))\n", 7),
    (RUN + "def test():\n    for env in (dict(<environ>), {}):\n"
           "        subprocess.run(argv, env=env)\n", 4),
]
KINDS = [("turned on", KEYS, TURNED_ON), ("set, changed or taken out", VARIABLES, TOUCHED),
         ("`os.environ` is emptied", ENVIRON, EMPTIED),
         ("does not come from `os.environ`", None, NOT_BUILT)]


@pytest.mark.parametrize("said, kind, source, line", [
    pytest.param(said, kind, source, line, id="%s-%d" % (said.split()[0].strip("`"), n))
    for said, kind, ways in KINDS for n, (source, line) in enumerate(ways)])
def test_c4_each_way_is_refused_naming_the_file_the_line_and_what_to_do(tmp_path, said, kind,
                                                                       source, line):
    got = problems(tree(tmp_path, test_new=source), [])
    assert len(got) == 1, got
    assert got[0].startswith("tests/test_new.py:%d: " % line), got
    assert said in got[0] and got[0].endswith(USE[kind]), got


PASS = [
    # Off, by any way to say it, and only read.
    "git(repo, 'config', '<gc>', '0')\ngit(repo, 'config', '<m>', 'false')\n",
    "git(repo, '-c', '<gc>=0', '-c', '<m>=off', 'commit')\n",
    "for key, value in (('<m>', 'false'), ('<gc>', '0')):\n    git('config', key, value)\n",
    "cfg.write_text('[gc]\\n\\tauto = 0\\n\\tautoDetach = true\\n[maintenance]\\nauto = false')\n",
    "assert git(repo, 'config', '--get', '<gc>') == '0'\n",
    "for key in ('<m>', '<gc>'):\n    git(repo, 'config', key)\n",
    '"""It never runs `git config <gc> 1`."""\n',
    "SCRIPT = 'git config --get <gc>'\n",
    # Another file of configuration.
    "monkeypatch.setenv('GIT_CONFIG_GLOBAL', '/dev/null')\n"
    "monkeypatch.delenv('GIT_CONFIG_GLOBAL')\n",
    # The variables, read.
    "import os\nassert '<COUNT>' in <environ> and <environ>['<COUNT>'] == '2'\n",
    "import os\nassert <environ>.get('<TEMPLATE>')\nSCRIPT = 'echo $<COUNT>'\n",
    # What only leaves other names out.
    "import os\nfor name in list(<environ>):\n"
    "    if name.startswith(('DAW_', 'CLAUDE_')) or name == 'HOME':\n"
    "        monkeypatch.delenv(name)\n",
    "import conftest\nimport os\nkept = conftest.only()\nfor name in <environ>.copy():\n"
    "    if name not in kept:\n        monkeypatch.delenv(name)\n",
    "import os\nfor name in ('A', 'B'):\n    <environ>.pop(name, None)\n",
    # Every way an environment comes from `os.environ`.
    RUN + "subprocess.run(argv)\nsubprocess.run(argv, env=None)\n"
          "subprocess.run(argv, env=<environ>)\n",
    RUN + "env = dict(<environ>, A='b')\nenv['C'] = 'd'\nsubprocess.run(argv, env=env)\n",
    RUN + "env = {**<environ>, 'A': 'b'}\nsubprocess.run(argv, env=env)\n",
    RUN + "env = <environ>.copy()\nenv.pop('HOME')\nsubprocess.run(argv, env=env)\n",
    RUN + "subprocess.run(argv, env=<environ> | {'A': 'b'})\n",
    RUN + "env = {k: v for k, v in <environ>.items() if not k.startswith('DAW_')}\n"
          "subprocess.run(argv, env=env)\nos.execve(path, argv, env)\n",
    RUN + "import conftest\nsubprocess.run(argv, env=conftest.only(PATH='/bin'))\n",
    RUN + "from conftest import only\nsubprocess.run(argv, env=only(PATH='/bin'))\n",
    RUN + "import daw_worker\nsubprocess.run(argv, env=daw_worker.git_env(who))\n",
    RUN + "def start(n, **env):\n    env = dict(<environ>, N=n, **env)\n"
          "    subprocess.run(argv, env=env)\n",
    # A helper that merges what it is given over `os.environ`: its callers are free.
    RUN + "def run(argv, env=None):\n    return subprocess.run(argv, env=dict(<environ>, "
          "**(env or {})))\n\n\ndef test():\n    run(argv, env={'A': 'b'})\n",
    RUN + "def pair():\n    return 1, dict(<environ>)\n\n\ndef test():\n    n, env = pair()\n"
          "    subprocess.run(argv, env=env)\n",
    RUN + "import pytest\n\n\n@pytest.fixture()\ndef env():\n    yield dict(<environ>)\n\n\n"
          "def test(env):\n    subprocess.run(argv, env=env)\n",
]


@pytest.mark.parametrize("source", PASS)
def test_c4_what_leaves_the_setting_in_place_passes(tmp_path, source):
    assert problems(tree(tmp_path, test_new=source), []) == []


def test_c4_a_helper_of_another_file_is_followed_to_who_calls_it(tmp_path):
    kit = RUN + ("def run(argv, env=None):\n    return subprocess.run(argv, env=env)\n\n\n"
                 "def env():\n    return dict(<environ>, A='b')\n")
    top = tree(tmp_path, kit=kit,
               test_a="import kit\nkit.run(argv, env=kit.env())\nkit.run(argv, env={})\n",
               test_b="from kit import env as made, run\nrun(argv, made())\nrun(argv, {})\n",
               test_c="K = _load('kit')\nrun = K.run\nrun(argv, env=K.env())\nrun(argv, env={})\n")
    said = problems(top, [])
    assert [s.split(": ")[0] for s in said] == ["tests/test_a.py:3", "tests/test_b.py:3",
                                                "tests/test_c.py:4"], said


def test_c4_only_conftest_may_set_the_variables(tmp_path):
    sets = "import os\n<environ>['<COUNT>'] = '2'\n"
    said, = problems(tree(tmp_path, conftest=sets, test_new=sets), [])
    assert said.startswith("tests/test_new.py:2: ")
    said, = problems(tree(tmp_path, conftest="import os\n<environ>.clear()\n", test_new=""), [])
    assert said.startswith("tests/conftest.py:2: ")


def test_c4_an_exception_covers_its_file_and_what_it_names_and_no_other(tmp_path):
    source = RUN + "reads(env={})\nsubprocess.run(argv, env={})\nmonkeypatch.delenv('<COUNT>')\n"
    top = tree(tmp_path, test_a=source, test_b=source)
    said = problems(top, [("test_a.py", "reads", "why"), ("test_a.py", VARIABLES, "why")])
    assert [s.split(": ")[0] for s in said] == [
        "tests/test_a.py:3", "tests/test_b.py:2", "tests/test_b.py:3", "tests/test_b.py:4"], said


def test_c4_an_exception_nothing_needs_any_more_is_refused_naming_it(tmp_path):
    top = tree(tmp_path, test_a="monkeypatch.delenv('<COUNT>')\n")
    needed = ("test_a.py", VARIABLES, "why")
    assert problems(top, [needed]) == []
    for where, what in (("test_a.py", KEYS), ("test_a.py", "subprocess.run"),
                        ("gone.py", VARIABLES)):
        said, = problems(top, [needed, (where, what, "it was needed once")])
        assert "tests/%s" % where in said and what in said and "EXCEPTIONS" in said, said


def test_c4_every_exception_says_why():
    assert all(why.strip() for _, _, why in EXCEPTIONS)
