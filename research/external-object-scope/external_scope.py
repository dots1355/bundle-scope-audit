"""Inventory canonical three-line LFS pointers and gitlinks at explicit Git commits.

Read trusted local Git metadata only; never checkout, hydrate, fetch, or run a filter.
"""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess

VERSION = b"version https://git-lfs.github.com/spec/v1\n"
POINTER = re.compile(re.escape(VERSION) + rb"oid sha256:([0-9a-f]{64})\nsize (0|[1-9][0-9]{0,18})\n")
OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")


def git(repo, *args, data=None):
    env = {"PATH": os.environ.get("PATH", os.defpath), "LC_ALL": "C",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_NO_REPLACE_OBJECTS": "1", "GIT_NO_LAZY_FETCH": "1",
           "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": ""}
    return subprocess.run(["git", "-c", "protocol.allow=never", *args],
                          input=data, cwd=repo, env=env, check=True,
                          capture_output=True, timeout=300).stdout


def pointer(data):
    # Only the canonical, extension-free v1 subset. Do not silently treat
    # recognizable unsupported candidates as ordinary inline source.
    m = POINTER.fullmatch(data)
    if m and int(m[2]) <= 2**63 - 1:
        return ("pointer", m[1].decode(), int(m[2]))
    if b"git-lfs.github.com/spec/" in data or b"git-media.io/v/" in data or b"hawser.github.com/spec/" in data:
        return ("unsupported_candidate", None, None)
    return ("inline_or_unclassified", None, None)


def small_blobs(repo, sizes):
    result = {}
    # Bound each batch's memory as each requested blob is shorter than 1024 bytes.
    keys = sorted(sizes)
    for i in range(0, len(keys), 1024):
        batch = keys[i:i+1024]
        data = git(repo, "cat-file", "--batch", data=("\n".join(batch)+"\n").encode())
        cursor = 0
        for oid in batch:
            end = data.index(b"\n", cursor)
            expected = f"{oid} blob {sizes[oid]}".encode()
            if data[cursor:end] != expected:
                raise ValueError("unexpected Git blob header")
            start = end + 1
            finish = start + sizes[oid]
            if data[finish:finish+1] != b"\n":
                raise ValueError("invalid Git blob framing")
            result[oid] = pointer(data[start:finish])
            cursor = finish + 1
        if cursor != len(data):
            raise ValueError("trailing Git blob data")
    return result


def inventory(repo, commits):
    if not commits or len(set(commits)) != len(commits):
        raise ValueError("supply unique exact commit IDs")
    fmt = git(repo, "rev-parse", "--show-object-format").strip()
    length = {b"sha1": 40, b"sha256": 64}[fmt]
    snapshots, sizes = [], {}
    for commit in commits:
        if not OID.fullmatch(commit) or len(commit) != length:
            raise ValueError("require full lowercase object ID in repository format")
        if git(repo, "cat-file", "-t", commit).strip() != b"commit":
            raise ValueError("object is not a commit")
        entries = []
        for row in git(repo, "ls-tree", "-r", "-l", "-z", commit).split(b"\0"):
            if not row:
                continue
            head, path = row.split(b"\t", 1)
            mode, kind, oid, size = head.decode("ascii").split()
            if mode == "160000" and kind == "commit":
                entries.append((os.fsdecode(path), "gitlink", oid, None))
            elif mode in ("100644", "100755") and kind == "blob":
                n = int(size)
                entries.append((os.fsdecode(path), "file", oid, n))
                if n < 1024:
                    if sizes.setdefault(oid, n) != n:
                        raise ValueError("inconsistent Git blob size")
            elif mode == "120000" and kind == "blob":
                entries.append((os.fsdecode(path), "symlink", oid, int(size)))
            else:
                raise ValueError("unexpected tree entry")
        snapshots.append((commit, entries))
    blobs = small_blobs(repo, sizes)
    out = []
    for commit, entries in snapshots:
        lfs, gitlinks, candidates = [], [], []
        for path, kind, oid, n in entries:
            if kind == "gitlink":
                gitlinks.append({"path":path,"commit":oid})
            elif kind == "file" and n < 1024:
                category, content, size = blobs[oid]
                if category == "pointer":
                    lfs.append({"path":path,"pointer_blob":oid,"oid":content,"size":size})
                elif category == "unsupported_candidate":
                    candidates.append({"path":path,"blob":oid})
        out.append({"commit":commit, "tree_entries":len(entries),
                    "small_regular_paths":sum(k=="file" and n<1024 for _,k,_,n in entries),
                    "lfs":lfs,"gitlinks":gitlinks,"unsupported_candidates":candidates})
    return out


def payload_status(directory, oid, sizes):
    if len(sizes) != 1:
        return "conflicting_size"
    if directory is None:
        return "not_checked"
    expected = next(iter(sizes))
    try:
        fd = os.open(directory / oid, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "unreadable"
    with os.fdopen(fd, "rb") as stream:
        try:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                return "unreadable"
            if info.st_size != expected:
                return "size_mismatch"
            digest = sha256()
            remaining = expected
            while remaining:
                chunk = stream.read(min(remaining, 1024*1024))
                if not chunk:
                    return "size_mismatch"
                remaining -= len(chunk)
                digest.update(chunk)
            if stream.read(1):
                return "size_mismatch"
            return "verified" if digest.hexdigest() == oid else "hash_mismatch"
        except OSError:
            return "unreadable"


def summarize(snapshots, directory=None):
    sizes = defaultdict(set)
    path_bytes = 0
    for snap in snapshots:
        for x in snap["lfs"]:
            sizes[x["oid"]].add(x["size"])
            path_bytes += x["size"]
    objects = [{"oid": oid, "declared_sizes": sorted(ns),
                "status": payload_status(directory, oid, ns)} for oid, ns in sorted(sizes.items())]
    return {"snapshot_count":len(snapshots),
            "snapshot_entries":sum(s["tree_entries"] for s in snapshots),
            "small_regular_path_occurrences":sum(s["small_regular_paths"] for s in snapshots),
            "lfs_path_occurrences":sum(len(s["lfs"]) for s in snapshots),
            "lfs_distinct_oid_count":len(objects),
            "lfs_declared_path_bytes":path_bytes,
            "lfs_distinct_declared_bytes_nonconflicting":sum(next(iter(ns)) for ns in sizes.values() if len(ns)==1),
            "payload_object_statuses":dict(sorted(Counter(x["status"] for x in objects).items())),
            "gitlink_path_occurrences":sum(len(s["gitlinks"]) for s in snapshots),
            "gitlink_distinct_commit_strings":len({x["commit"] for s in snapshots for x in s["gitlinks"]}),
            "unsupported_candidate_occurrences":sum(len(s["unsupported_candidates"]) for s in snapshots),
            "objects":objects}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("commit", nargs="+")
    parser.add_argument("--payload-dir",type=Path, help="trusted flat directory of SHA-256 filenames")
    parser.add_argument("--aggregate-only",action="store_true")
    args=parser.parse_args()
    if args.payload_dir is not None and not args.payload_dir.is_dir():
        parser.error("payload directory must exist")
    snapshots=inventory(args.repo,args.commit)
    result=summarize(snapshots,args.payload_dir)
    result["commits"]=args.commit
    if args.aggregate_only:
        del result["objects"]
    else:
        result["snapshots"]=snapshots
    print(json.dumps(result,sort_keys=True,indent=2))


if __name__=="__main__":
    main()
