import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from bundle_scope.audit import audit, canonical, capture, compare, parse_manifest, AuditError


def run(*args, cwd, env=None):
    return subprocess.run(["git", *args], cwd=cwd, env=env,
                          capture_output=True, check=True).stdout


def seed(repo, fmt="sha1"):
    repo.mkdir()
    run("init", "-q", "--initial-branch=main", "--object-format=" + fmt, cwd=repo)
    run("config", "user.name", "Fixture", cwd=repo)
    run("config", "user.email", "fixture@example.invalid", cwd=repo)
    (repo / "README").write_text("base\n")
    run("add", "README", cwd=repo)
    run("commit", "-qm", "base", cwd=repo)
    base = run("rev-parse", "HEAD", cwd=repo).decode().strip()
    run("switch", "-qc", "legacy", cwd=repo)
    (repo / "README").write_text("legacy\n")
    run("commit", "-qam", "legacy", cwd=repo)
    run("tag", "-am", "release", "release", cwd=repo)
    run("switch", "-q", "main", cwd=repo)
    (repo / "README").write_text("main\n")
    run("commit", "-qam", "main", cwd=repo)
    return base


class BundleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.base = seed(self.source)
        self.manifest = self.root / "manifest.json"
        self.data = canonical(capture(self.source))
        self.manifest.write_bytes(self.data)
        self.pin = hashlib.sha256(self.data).hexdigest()

    def bundle(self, name, *args):
        path = self.root / (name + ".bundle")
        run("bundle", "create", str(path), *args, cwd=self.source)
        return path

    def check(self, path, **kwargs):
        return audit(self.manifest, self.pin, path, **kwargs)

    def test_full(self):
        p = self.bundle("full", "--branches", "--tags")
        r = self.check(p)
        self.assertEqual((r["status"], r["scope"], r["integrity"]), ("pass", "match", "pass"), r)
        self.assertEqual(r["expected_refs"], 3)
        self.assertEqual(r["bundle_sha256"], hashlib.sha256(p.read_bytes()).hexdigest())
        self.assertEqual(r["differences"], {"changed": {}, "missing": [], "unexpected": []})

    def test_valid_partial(self):
        r = self.check(self.bundle("main", "main"))
        self.assertEqual((r["status"], r["scope"], r["integrity"]), ("mismatch", "mismatch", "pass"), r)
        self.assertEqual(r["differences"]["missing"], ["refs/heads/legacy", "refs/tags/release"])

    def test_changed_tip_and_extra_ref(self):
        run("branch", "extra", cwd=self.source)
        run("commit", "--allow-empty", "-qm", "new", cwd=self.source)
        r = self.check(self.bundle("later", "--branches", "--tags"))
        self.assertEqual(r["status"], "mismatch", r)
        self.assertEqual(r["integrity"], "pass")
        self.assertEqual(r["differences"]["unexpected"], ["refs/heads/extra"])
        self.assertEqual(set(r["differences"]["changed"]), {"refs/heads/main"})

    def test_thin_and_truncated(self):
        t = self.bundle("thin", self.base + "..main")
        r = self.check(t)
        self.assertEqual(r["status"], "invalid", r)
        self.assertIn("prerequisite", r["error"])
        full = self.bundle("full", "--branches", "--tags")
        full.write_bytes(full.read_bytes()[:-32])
        r = self.check(full)
        self.assertEqual(r["scope"], "match")
        self.assertEqual(r["status"], "invalid")
        self.assertNotEqual(r["integrity"], "pass")

    def test_head_unsupported(self):
        r = self.check(self.bundle("with-head", "--branches", "--tags", "HEAD"))
        self.assertEqual(r["status"], "invalid", r)

    def test_filter_unsupported(self):
        r = self.check(self.bundle("filtered", "--filter=blob:none", "--branches", "--tags"))
        self.assertEqual(r["status"], "invalid", r)
        self.assertIn("capability", r["error"])

    def test_annotated_tag_identity(self):
        run("tag", "-d", "release", cwd=self.source)
        run("tag", "-am", "different annotation", "release", "legacy", cwd=self.source)
        r = self.check(self.bundle("retag", "--branches", "--tags"))
        self.assertEqual(r["status"], "mismatch", r)
        self.assertEqual(r["integrity"], "pass")
        self.assertEqual(set(r["differences"]["changed"]), {"refs/tags/release"})

    def test_capture_bare_and_shallow(self):
        bare = self.root / "bare.git"
        run("clone", "-q", "--mirror", str(self.source), str(bare), cwd=self.root)
        self.assertEqual(capture(bare), json.loads(self.data))
        shallow = self.root / "shallow"
        run("clone", "-q", "--depth=1", self.source.as_uri(), str(shallow), cwd=self.root)
        with self.assertRaises(AuditError):
            capture(shallow)

    def test_capture_root_and_fifo(self):
        child = self.source / "child"
        child.mkdir()
        with self.assertRaises(AuditError):
            capture(child)
        fifo = self.root / "fifo"
        os.mkfifo(fifo)
        self.assertEqual(self.check(fifo)["status"], "invalid")
        self.assertEqual(audit(fifo, self.pin, fifo)["status"], "invalid")

    def test_wrong_pin_and_byte_cap(self):
        p = self.bundle("full", "--branches", "--tags")
        r = audit(self.manifest, "0"*64, p)
        self.assertEqual(r["status"], "invalid")
        self.assertEqual(r["error"], "manifest digest mismatch")
        self.assertEqual(self.check(p, max_bytes=16)["status"], "invalid")

    def test_env_isolation(self):
        p = self.bundle("full", "--branches", "--tags")
        from unittest.mock import patch
        with patch.dict(os.environ, {"GIT_DIR": str(self.root / "missing"),
                                     "GIT_OBJECT_DIRECTORY": str(self.root / "other-objects"),
                                     "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "fsck.missingTree",
                                     "GIT_CONFIG_VALUE_0": "ignore"}):
            self.assertEqual(self.check(p)["status"], "pass")

    def test_cli_exit_codes(self):
        good = self.bundle("full", "--branches", "--tags")
        partial = self.bundle("only-main", "main")
        for path, pin, code in ((good, self.pin, 0), (partial, self.pin, 1), (good, "0"*64, 2)):
            r = subprocess.run([sys.executable, "-m", "bundle_scope", "verify",
                                str(self.manifest), str(path), "--manifest-sha256", pin],
                               capture_output=True)
            self.assertEqual(r.returncode, code, r.stderr)
            self.assertEqual(json.loads(r.stdout)["status"], ("pass", "mismatch", "invalid")[code])
        got = subprocess.check_output([sys.executable, "-m", "bundle_scope", "capture", str(self.source)])
        self.assertEqual(got, self.data)

    def test_sha256(self):
        source = self.root / "sha256"
        seed(source, "sha256")
        m = self.root / "sha256.json"
        raw = canonical(capture(source))
        m.write_bytes(raw)
        p = self.root / "sha256.bundle"
        run("bundle", "create", str(p), "--branches", "--tags", cwd=source)
        r = audit(m, hashlib.sha256(raw).hexdigest(), p)
        self.assertEqual(r["status"], "pass", r)
        self.assertEqual(r["object_format"], "sha256")
        self.assertEqual(self.check(p)["status"], "invalid")

    def test_duplicate_manifest(self):
        raw = b'{"schema":"bundle-scope/v1","object_format":"sha1","refs":{},"refs":{}}'
        with self.assertRaises(AuditError):
            parse_manifest(raw, hashlib.sha256(raw).hexdigest())

    def test_deep_malformed_manifest(self):
        raw = b"[" * 2000 + b"]" * 2000
        with self.assertRaises(AuditError):
            parse_manifest(raw, hashlib.sha256(raw).hexdigest())

    def test_compare_exhaustive(self):
        # Every ref absent, or one of two OIDs, independently in both maps.
        from itertools import product
        keys = ("a", "b", "c")
        states = list(product((None, "0", "1"), repeat=len(keys)))
        count = 0
        for before in states:
            for after in states:
                a = {k: v for k, v in zip(keys, before) if v is not None}
                b = {k: v for k, v in zip(keys, after) if v is not None}
                d = compare(a, b)
                for k, x, y in zip(keys, before, after):
                    self.assertEqual(k in d["missing"], x is not None and y is None)
                    self.assertEqual(k in d["unexpected"], x is None and y is not None)
                    self.assertEqual(k in d["changed"], x is not None and y is not None and x != y)
                count += 1
        self.assertEqual(count, 729)


if __name__ == "__main__":
    unittest.main()
