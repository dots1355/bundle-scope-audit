import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from external_scope import VERSION, inventory, pointer, summarize, payload_status

ENV = dict(os.environ, GIT_AUTHOR_DATE="2026-01-01T00:00:00Z", GIT_COMMITTER_DATE="2026-01-01T00:00:00Z",
           GIT_AUTHOR_NAME="Synthetic",GIT_COMMITTER_NAME="Synthetic",
           GIT_AUTHOR_EMAIL="fixture@example.invalid",GIT_COMMITTER_EMAIL="fixture@example.invalid",
           GIT_CONFIG_NOSYSTEM="1",GIT_CONFIG_GLOBAL=os.devnull)


def git(repo,*args,data=None):
    return subprocess.run(["git", "-c", "core.hooksPath="+os.devnull,*args], cwd=repo,env=ENV,
                          input=data,capture_output=True,check=True).stdout


def make_pointer(payload):
    return VERSION + f"oid sha256:{hashlib.sha256(payload).hexdigest()}\nsize {len(payload)}\n".encode()


def seed(root, fmt="sha1"):
    src=root/"source"
    dep=root/"dep"
    for p in (src, dep):
        p.mkdir()
        git(p,"init","-q","--template=","--initial-branch=main","--object-format="+fmt)
    (dep/"code").write_bytes(b"dependency\n")
    git(dep,"add","code")
    git(dep,"commit","-qm","dep")
    dep_id=git(dep,"rev-parse","HEAD").decode().strip()
    payload=b"exact object content\n"
    absent=b"external absent\n"
    for path,content in (("model.bin",payload),("duplicate\nname.bin",payload),("missing.bin",absent)):
        (src/path).write_bytes(make_pointer(content))
        subprocess.run(["git","lfs","pointer","--check","--strict","--file="+str(src/path)],
                       cwd=src,env=ENV,capture_output=True,check=True)
    # A pointer-looking symlink and noncanonical text are not accepted as ordinary LFS pointers.
    (src/"noncanonical.txt").write_bytes(make_pointer(payload).replace(b"size ",b"size 0"))
    os.symlink("model.bin",src/"link")
    (src/".gitattributes").write_text("*.bin filter=lfs diff=lfs merge=lfs -text\n")
    # Stage literal pointer bytes via hash-object and update-index, never invoke a smudge/clean filter.
    for p in src.iterdir():
        if p.name == ".git":
            continue
        mode="120000" if p.is_symlink() else "100644"
        data=os.fsencode(os.readlink(p)) if p.is_symlink() else p.read_bytes()
        oid=git(src,"hash-object","-w","--stdin",data=data).decode().strip()
        git(src,"update-index","--add","--cacheinfo",mode,oid,p.name)
    (src/".gitmodules").write_text('[submodule "dep"]\n\tpath = deps/dep\n\turl = ../dep\n')
    git(src,"add",".gitmodules")
    git(src,"update-index","--add","--cacheinfo","160000",dep_id,"deps/dep")
    git(src,"commit","-qm","external dependencies")
    historical=git(src,"rev-parse","HEAD").decode().strip()
    git(src,"rm","-qf","model.bin","duplicate\nname.bin","missing.bin","noncanonical.txt","link",".gitattributes",".gitmodules","deps/dep")
    (src/"README").write_text("no external references at this tip\n")
    git(src,"add","README")
    git(src,"commit","-qm","clean tip")
    tip=git(src,"rev-parse","HEAD").decode().strip()
    bundle=root/"source.bundle"
    git(src,"bundle","create",str(bundle),"--branches")
    received=root/"received"
    received.mkdir()
    git(received,"init","--bare","-q","--template=","--object-format="+fmt)
    git(received,"bundle","verify",str(bundle))
    git(received,"bundle","unbundle",str(bundle))
    git(received,"update-ref","refs/heads/main",tip)
    git(received,"fsck","--strict","--full","--no-reflogs","--no-dangling")
    # Scope identity as well as integrity: one intended source branch, exact raw tip.
    refs=("for-each-ref","--format=%(objectname) %(refname)","refs/heads","refs/tags")
    expected=git(src,*refs)
    assert expected==git(received,*refs)==git(received,"bundle","list-heads",str(bundle))
    return received,historical,tip,payload,absent,dep_id


def fixture_result(root, fmt="sha1"):
    repo,old,tip,payload,absent,dep=seed(root,fmt)
    history=inventory(repo,[old,tip])
    latest=inventory(repo,[tip])
    directory=root/"payloads"
    directory.mkdir()
    oid=hashlib.sha256(payload).hexdigest()
    path=directory/oid
    path.write_bytes(payload)
    good=summarize(history,directory)
    path.write_bytes(b"x"*len(payload))
    corrupt=summarize(history,directory)
    path.write_bytes(payload[:-1])
    short=summarize(history,directory)
    # The exact referenced dependency commit is not stored in the superproject.
    missing=subprocess.run(["git","cat-file","-t",dep],cwd=repo,env=ENV,capture_output=True).returncode!=0
    def compact(r):
        return {k:v for k,v in r.items() if k!="objects"}
    return {"native_bundle_verify_and_fsck":"pass","exact_ref_scope":"match",
            "tip_only":compact(summarize(latest)),
            "both_commits_verified_payload":compact(good),
            "both_commits_same_length_corrupt_payload":compact(corrupt),
            "both_commits_short_payload":compact(short),
            "gitlink_commit_not_in_superproject":missing,
            "historical_pointer_paths":len(history[0]["lfs"]),
            "historical_gitlink_paths":len(history[0]["gitlinks"])}


class Tests(unittest.TestCase):
    def test_real_bundle_and_history(self):
        for fmt in ("sha1","sha256"):
            with self.subTest(fmt=fmt), tempfile.TemporaryDirectory() as d:
                r=fixture_result(Path(d),fmt)
                self.assertEqual(r["exact_ref_scope"],"match")
                self.assertEqual(r["tip_only"]["lfs_distinct_oid_count"],0)
                self.assertEqual(r["tip_only"]["gitlink_path_occurrences"],0)
                self.assertEqual(r["historical_pointer_paths"],3)
                self.assertEqual(r["historical_gitlink_paths"],1)
                self.assertTrue(r["gitlink_commit_not_in_superproject"])
                for label,status in (("verified","verified"),("same_length_corrupt","hash_mismatch"),("short","size_mismatch")):
                    s=r["both_commits_"+label+"_payload"]
                    self.assertEqual(s["payload_object_statuses"],{"missing":1,status:1})
                    self.assertEqual(s["lfs_path_occurrences"],3)
                    self.assertEqual(s["lfs_distinct_oid_count"],2)
                    self.assertEqual(s["unsupported_candidate_occurrences"],1)
                    self.assertEqual(s["lfs_declared_path_bytes"],58)
                    self.assertEqual(s["lfs_distinct_declared_bytes_nonconflicting"],37)

    def test_pointer_subset(self):
        payload=b"abc"
        p=make_pointer(payload)
        self.assertEqual(pointer(p),("pointer",hashlib.sha256(payload).hexdigest(),3))
        for bad in (p[:-1],p.replace(b"size 3",b"size 03"),p.replace(b"size 3",b"size -1"),
                    p.replace(b"size 3",b"size 9223372036854775808"),p.replace(b"\n",b"\r\n"),
                    p.replace(b"oid ",b"ext-1-a sha256:"+b"0"*64+b"\noid ")):
            self.assertEqual(pointer(bad)[0],"unsupported_candidate")
        self.assertEqual(pointer(b"ordinary source\n")[0],"inline_or_unclassified")

    def test_native_pointer_encoder_and_cli(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            repo,old,tip,payload,absent,_=seed(root)
            sidecars=root/"objects"
            sidecars.mkdir()
            for data in (payload,absent):
                oid=hashlib.sha256(data).hexdigest()
                p=sidecars/oid
                p.write_bytes(data)
                encoded=subprocess.check_output(["git","lfs","pointer","--file="+str(p)],cwd=repo,env=ENV)
                self.assertEqual(encoded,make_pointer(data))
                self.assertEqual(subprocess.check_output(["sha256sum",str(p)]).decode().split()[0],oid)
            script=Path(__file__).with_name("external_scope.py")
            cmd=[os.sys.executable,str(script),str(repo),old,tip,"--payload-dir",str(sidecars),"--aggregate-only"]
            r=json.loads(subprocess.check_output(cmd))
            self.assertEqual(r["payload_object_statuses"],{"verified":2})
            self.assertEqual(r["lfs_declared_path_bytes"],58)
            self.assertNotIn("objects",r)
            self.assertNotIn("snapshots",r)

    def test_symlink_fifo_and_empty(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            oid=hashlib.sha256(b"").hexdigest()
            path=root/oid
            self.assertEqual(payload_status(root,oid,{0}),"missing")
            path.write_bytes(b"")
            self.assertEqual(payload_status(root,oid,{0}),"verified")
            path.unlink()
            os.symlink("/dev/null",path)
            self.assertEqual(payload_status(root,oid,{0}),"unreadable")
            path.unlink()
            os.mkfifo(path)
            self.assertEqual(payload_status(root,oid,{0}),"unreadable")
            self.assertEqual(payload_status(root,oid,{0,1}),"conflicting_size")
            self.assertEqual(payload_status(None,oid,{0}),"not_checked")

    def test_conflicting_declarations(self):
        oid="a"*64
        f={"tree_entries":2,"small_regular_paths":2,"gitlinks":[],"unsupported_candidates":[],
           "lfs":[{"oid":oid,"size":4},{"oid":oid,"size":5}]}
        r=summarize([f])
        self.assertEqual(r["payload_object_statuses"],{"conflicting_size":1})
        self.assertEqual(r["lfs_declared_path_bytes"],9)
        self.assertEqual(r["lfs_distinct_declared_bytes_nonconflicting"],0)

    def test_commit_identity(self):
        with tempfile.TemporaryDirectory() as d:
            repo,old,tip,*_=seed(Path(d))
            for commits in (["HEAD"],[tip[:8]],[tip,tip],["0"*40]):
                with self.assertRaises((ValueError,subprocess.CalledProcessError)):
                    inventory(repo,commits)

if __name__=="__main__":
    unittest.main()
