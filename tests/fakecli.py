"""Fake `gh`, `az` and `git fetch` for the tests of #100: no real forge is asked.

`FakeCLI(tmp_path, monkeypatch)` puts a directory first on PATH. `.add(name,
routes)` writes a fake `name` there: it appends its argv (as JSON) to a calls
file and answers from `routes`, a dict whose keys are argv prefixes joined by
spaces; the longest prefix that matches wins, and each value is
`{"out": str, "err": str, "rc": int, "sleep": float, "out_file": path}`;
`out_file` copies that file to the argv value after `--out-file`, as
`az devops invoke` writes a download (#90). An argv no route
matches exits 1 with `no route` on stderr, so a call nobody expected is a
failure, never an empty answer. `.cwds(name)` is the directory each call ran
in: the repository the forge's CLI would have resolved.
"""
import json
import os
import stat
import sys

_STUB = r'''#!{py}
import json, os, shutil, sys, time
args = sys.argv[1:]
with open({calls!r}, "a") as fh:
    fh.write(json.dumps(args) + "\n")
with open({calls!r} + ".cwd", "a") as fh:
    fh.write(os.getcwd() + "\n")
with open({routes!r}) as fh:
    routes = json.load(fh)
line = " ".join(args)
best = None
for key in routes:
    if line == key or line.startswith(key + " "):
        if best is None or len(key) > len(best):
            best = key
if best is None:
    sys.stderr.write("no route for: %s\n" % line)
    sys.exit(1)
r = routes[best]
if r.get("sleep"):
    time.sleep(float(r["sleep"]))
if r.get("out_file") and "--out-file" in args:
    shutil.copyfile(r["out_file"], args[args.index("--out-file") + 1])
sys.stdout.write(r.get("out", ""))
sys.stderr.write(r.get("err", ""))
sys.exit(int(r.get("rc", 0)))
'''

# `git` passes through to the real one, except `fetch`, which is recorded
# and answered from its route: no test reaches a network.
_GIT = r'''#!{py}
import json, os, subprocess, sys, time
args = sys.argv[1:]
with open({calls!r}, "a") as fh:
    fh.write(json.dumps(args) + "\n")
if "fetch" in args:
    sys.exit(int(os.environ.get("FAKE_GIT_FETCH_RC", "0")))
for word, seconds in {sleep!r}.items():
    if word in args:
        time.sleep(seconds)
sys.exit(subprocess.call([{real!r}] + args))
'''


def _real_git():
    for d in os.environ.get("PATH", "").split(os.pathsep):
        p = os.path.join(d, "git")
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return "/usr/bin/git"


class FakeCLI:
    def __init__(self, tmp_path, monkeypatch):
        self.bin = os.path.join(str(tmp_path), "fakebin")
        os.makedirs(self.bin, exist_ok=True)
        self.real_git = _real_git()
        monkeypatch.setenv("PATH", self.bin + os.pathsep + os.environ.get("PATH", ""))

    def _calls(self, name):
        return os.path.join(self.bin, name + ".calls")

    def _write(self, name, text):
        path = os.path.join(self.bin, name)
        with open(path, "w") as fh:
            fh.write(text)
        os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)

    def add(self, name, routes=None):
        rpath = os.path.join(self.bin, name + ".routes.json")
        with open(rpath, "w") as fh:
            json.dump(routes or {}, fh)
        open(self._calls(name), "a").close()
        self._write(name, _STUB.format(py=sys.executable, calls=self._calls(name), routes=rpath))
        return self

    def git(self, sleep=None):
        """A recording `git` whose `fetch` never leaves the machine.

        `sleep` maps a word of the argv (`"remote"`) to the seconds the call
        waits before passing through: a machine under load, forced."""
        open(self._calls("git"), "a").close()
        self._write("git", _GIT.format(py=sys.executable, calls=self._calls("git"),
                                       real=self.real_git, sleep=dict(sleep or {})))
        return self

    def cwds(self, name):
        """The directory each call of the fake `name` ran in, in order."""
        try:
            with open(self._calls(name) + ".cwd") as fh:
                return [line.rstrip("\n") for line in fh if line.strip()]
        except OSError:
            return []

    def calls(self, name):
        try:
            with open(self._calls(name)) as fh:
                return [json.loads(line) for line in fh if line.strip()]
        except OSError:
            return []
