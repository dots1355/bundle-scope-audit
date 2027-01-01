"""Independent reconstruction from first-parent raw Git diffs and SQL totals."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import tiktoken


def command(repo, *args):
    return subprocess.check_output(
        ["git", "--no-replace-objects", "-C", str(repo), *args],
        timeout=60,
        env={**os.environ, "LC_ALL": "C", "GIT_OPTIONAL_LOCKS": "0"},
    )


def selected(mode, path):
    return mode in ("100644", "100755") and path.endswith((".py", ".pyi", ".c", ".h"))


def check(repo, expected):
    tip = expected["tip"]
    relations = [
        line.split() for line in command(
            repo, "rev-list", "--reverse", "--topo-order", "--parents", tip
        ).decode().splitlines()
    ]
    first = set(command(repo, "rev-list", "--first-parent", tip).decode().splitlines())
    db = sqlite3.connect(":memory:")
    db.executescript("""
        CREATE TABLE commits(c TEXT PRIMARY KEY, fp INT, merge INT);
        CREATE TABLE occurrences(c TEXT, path TEXT, oid TEXT, PRIMARY KEY(c,path));
        CREATE TABLE events(c TEXT, path TEXT, oid TEXT, PRIMARY KEY(c,path));
        CREATE TABLE blobs(oid TEXT PRIMARY KEY, bytes INT, o200k_base INT, cl100k_base INT);
    """)
    reconstructed = {}
    for c, *ps in relations:
        current = reconstructed[ps[0]].copy() if ps else {}
        args = ["diff-tree", "-r", "--raw", "-z", "--no-renames",
                "--no-commit-id", "--no-abbrev"]
        args += [ps[0], c] if ps else ["--root", c]
        fields = command(repo, *args).split(b"\0")
        assert fields.pop() == b"" and len(fields) % 2 == 0
        events = []
        for meta, rawpath in zip(fields[::2], fields[1::2], strict=True):
            oldmode, newmode, oldoid, newoid, status = meta.decode().removeprefix(":").split()
            path = rawpath.decode()
            if selected(oldmode, path):
                assert current.pop(path) == oldoid
            if selected(newmode, path):
                current[path] = newoid
                if not selected(oldmode, path) or oldoid != newoid:
                    events.append((c, path, newoid))
        db.execute("INSERT INTO commits VALUES (?,?,?)", (c, c in first, len(ps) > 1))
        db.executemany("INSERT INTO occurrences VALUES (?,?,?)", ((c,p,o) for p,o in current.items()))
        db.executemany("INSERT INTO events VALUES (?,?,?)", events)
        reconstructed[c] = current

    enc = [tiktoken.get_encoding(n) for n in ("o200k_base", "cl100k_base")]
    all_oids = [r[0] for r in db.execute("SELECT DISTINCT oid FROM occurrences")]
    for oid in all_oids:
        raw = command(repo, "cat-file", "blob", oid)
        # Independently check SHA-1 Git object identity and exact token round-trip.
        assert hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest() == oid
        assert b"\0" not in raw
        value = raw.decode("utf8")
        toks = [e.encode(value, disallowed_special=()) for e in enc]
        for e, ids in zip(enc, toks, strict=True):
            assert e.decode_bytes(ids) == raw
        db.execute("INSERT INTO blobs VALUES (?,?,?,?)", (oid,len(raw),*(len(t) for t in toks)))

    def compare(sql, ref):
        row = db.execute(
            f"SELECT count(*),coalesce(sum(bytes),0),coalesce(sum(o200k_base),0),coalesce(sum(cl100k_base),0) FROM ({sql}) q JOIN blobs USING (oid)"
        ).fetchone()
        assert dict(zip(("files","bytes","o200k_base","cl100k_base"),row)) == ref

    compare(f"SELECT oid FROM occurrences WHERE c='{tip}'", expected["tip_path_occurrences"])
    compare(f"SELECT DISTINCT oid FROM occurrences WHERE c='{tip}'", expected["tip_distinct_blobs"])
    subtotal_checks = 8
    for scope, predicate in (("full_ancestry","1"), ("first_parent_ancestry","fp=1")):
        ref = expected[scope]
        assert db.execute(f"SELECT count(*),sum(merge) FROM commits WHERE {predicate}").fetchone() == (ref["commits"],ref["merges"])
        sub = f"FROM occurrences JOIN commits USING(c) WHERE {predicate}"
        compare("SELECT oid "+sub, ref["snapshot_occurrences"])
        compare("SELECT DISTINCT path,oid "+sub, ref["distinct_path_blob"])
        compare("SELECT DISTINCT oid "+sub, ref["distinct_blobs"])
        compare(f"SELECT oid FROM events JOIN commits USING(c) WHERE {predicate}", ref["changed_postimage_events"])
        compare("SELECT DISTINCT oid "+sub+f" EXCEPT SELECT oid FROM occurrences WHERE c='{tip}'", ref["historical_blobs_absent_from_tip"])
        subtotal_checks += 22
    # Compare reconstructed tip and independent git ls-tree for every commit.
    for c, _ in db.execute("SELECT c,fp FROM commits"):
        row_map = {}
        for entry in command(repo,"ls-tree","-rz",c).split(b"\0"):
            if entry:
                meta,p = entry.split(b"\t",1)
                mode,kind,oid = meta.decode().split()
                if selected(mode,p.decode()) and kind=="blob":
                    row_map[p.decode()] = oid
        assert row_map == reconstructed[c]
    return {
        "commits_reconstructed_and_compared": len(relations),
        "blob_hash_and_two_token_roundtrips": len(all_oids),
        "sql_scalar_checks": subtotal_checks,
        "eligible_occurrences": db.execute("SELECT count(*) FROM occurrences").fetchone()[0],
    }


if __name__ == "__main__":
    root = Path(sys.argv[1])
    result = json.loads(Path(sys.argv[2]).read_text())
    print(json.dumps({n: check(root/n, v) for n,v in result["repositories"].items()},indent=2, sort_keys=True))
