import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import tiktoken

from audit import audit
from verify import check


class HistoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "core.filemode", "true")
        self.enc = [tiktoken.get_encoding(n) for n in ("o200k_base", "cl100k_base")]

    def git(self, *args):
        return subprocess.check_output(["git","-C",str(self.repo),*args],stderr=subprocess.STDOUT).decode().strip()

    def put(self, path, text):
        (self.repo/path).write_text(text,encoding="utf8")

    def commit(self, msg):
        self.git("add","-A")
        self.git("commit","-qm",msg)
        return self.git("rev-parse","HEAD")

    def test_rename_revert_merge_and_mode(self):
        a,b = "alpha\n","beta <|endoftext|>\n"
        self.put("a.py", a)
        self.put("copy.py", a)
        self.put("LICENSE.txt", "Synthetic fixture")
        self.put("ignored.txt", "not selected")
        self.commit("root")
        self.git("checkout","-qb","feature")
        self.put("a.py",b)
        self.commit("feature")
        self.git("checkout","-q","main")
        self.git("mv","copy.py","b.py")
        self.commit("rename")
        self.git("merge","--no-ff","--no-edit","feature")
        self.put("a.py",a)
        self.commit("revert")
        os.chmod(self.repo/"a.py",0o755)
        tip=self.commit("mode only")
        report,_=audit(self.repo,tip,self.enc)
        def expected(na,nb):
            return {
                "files":na+nb,
                "bytes":na*len(a.encode())+nb*len(b.encode()),
                **{e.name:na*len(e.encode_ordinary(a))+nb*len(e.encode_ordinary(b)) for e in self.enc},
            }
        self.assertEqual(report["tip_path_occurrences"],expected(2,0))
        self.assertEqual(report["tip_distinct_blobs"],expected(1,0))
        for name,commits,occurrence,events in (
            ("full_ancestry",6,(10,2),(4,2)),
            ("first_parent_ancestry",5,(9,1),(4,1)),
        ):
            r=report[name]
            self.assertEqual(r["commits"],commits)
            self.assertEqual(r["merges"],1)
            self.assertEqual(r["snapshot_occurrences"],expected(*occurrence))
            # On first-parent path the branch's version appears on the merge itself.
            self.assertEqual(r["distinct_path_blob"],expected(3,1))
            self.assertEqual(r["distinct_blobs"],expected(1,1))
            self.assertEqual(r["changed_postimage_events"],expected(*events))
            self.assertEqual(r["historical_blobs_absent_from_tip"],expected(0,1))
        self.assertEqual(check(self.repo,report)["commits_reconstructed_and_compared"],6)

    def test_invalid_utf8_fails(self):
        self.put("LICENSE.txt","fixture")
        (self.repo/"invalid.py").write_bytes(b"\xff")
        tip=self.commit("invalid text")
        with self.assertRaises(UnicodeDecodeError):
            audit(self.repo,tip,self.enc)

    def test_nul_fails(self):
        self.put("LICENSE.txt","fixture")
        (self.repo/"binary.c").write_bytes(b"\0")
        tip=self.commit("binary source suffix")
        with self.assertRaisesRegex(ValueError,"binary file"):
            audit(self.repo,tip,self.enc)

    def test_symlinks_excluded(self):
        self.put("LICENSE.txt","fixture")
        self.put("a.py","a")
        (self.repo/"link.py").symlink_to("a.py")
        self.put("other.txt","excluded")
        tip=self.commit("symlinks")
        r,_=audit(self.repo,tip,self.enc)
        self.assertEqual(r["tip_path_occurrences"]["files"],1)


if __name__=="__main__":
    unittest.main()
