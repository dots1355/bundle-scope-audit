"""Independent Git mirror-import check against the public CLI on an invented repo."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def cmd(args, cwd, *, code=0):
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_AUTHOR_DATE="2020-01-01T00:00:00Z", GIT_COMMITTER_DATE="2020-01-01T00:00:00Z")
    result = subprocess.run(args, cwd=cwd, env=env, capture_output=True)
    if result.returncode != code:
        raise RuntimeError((args[0], result.returncode, result.stderr.decode(errors="replace")))
    return result.stdout


def git(cwd, *args):
    return cmd(["git", *args], cwd)


def refs(cwd):
    # A separate Git command from the tool, after real mirror imports.
    return dict(line.split()[::-1] for line in git(cwd, "show-ref").decode().splitlines())


def demo():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        source = root / "source"
        source.mkdir()
        git(source, "init", "-q", "-b", "main")
        git(source, "config", "user.email", "fixture@example.invalid")
        git(source, "config", "user.name", "Fixture")
        f = source / "file.txt"
        f.write_text("base\n")
        git(source, "add", "file.txt")
        git(source, "commit", "-qm", "base")
        git(source, "switch", "-qc", "legacy")
        f.write_text("legacy\n")
        git(source, "commit", "-qam", "legacy")
        git(source, "tag", "-am", "legacy-release", "release")
        git(source, "switch", "-q", "main")
        f.write_text("main\n")
        git(source, "commit", "-qam", "main")
        source_refs = refs(source)
        m = root / "source.json"
        raw = cmd([sys.executable, "-m", "bundle_scope", "capture", str(source)], ROOT)
        m.write_bytes(raw)
        assert json.loads(raw)["refs"] == source_refs
        digest = hashlib.sha256(raw).hexdigest()
        cases = {}
        for name, args, status in (("all", ("--branches", "--tags"), 0), ("main", ("main",), 1)):
            bundle = root / (name + ".bundle")
            mirror = root / (name + ".git")
            git(source, "bundle", "create", str(bundle), *args)
            git(root, "clone", "-q", "--mirror", str(bundle), str(mirror))
            git(mirror, "fsck", "--full", "--strict")
            found = refs(mirror)
            receipt = json.loads(cmd([sys.executable, "-m", "bundle_scope", "verify",
                                      str(m), str(bundle), "--manifest-sha256", digest], ROOT, code=status))
            assert receipt["integrity"] == "pass"
            assert receipt["bundle_sha256"] == hashlib.sha256(bundle.read_bytes()).hexdigest()
            assert receipt["expected_refs"] == len(source_refs)
            assert receipt["observed_refs"] == len(found)
            assert receipt["differences"] == {
                "missing": sorted(set(source_refs) - set(found)), "unexpected": [], "changed": {}}
            assert all(source_refs[r] == oid for r, oid in found.items())
            cases[name] = {"integrity": receipt["integrity"],
                           "scope": receipt["scope"], "status": receipt["status"],
                           "refs": len(found), "reachable_commits": int(git(mirror, "rev-list", "--all", "--count")),
                           "missing": receipt["differences"]["missing"]}
        assert cases["all"]["reachable_commits"] == 3
        assert cases["main"]["reachable_commits"] == 2
        return {"source_refs": len(source_refs),
                "source_reachable_commits": int(git(source, "rev-list", "--all", "--count")),
                "cases": cases}


if __name__ == "__main__":
    print(json.dumps(demo(), indent=2, sort_keys=True))
