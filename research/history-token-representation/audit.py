"""Compare representations of source-file history; never executes repository code."""
from __future__ import annotations

import argparse

import hashlib
import json
import os
from pathlib import Path
import subprocess

import tiktoken

SUFFIXES = (".py", ".pyi", ".c", ".h")
MODES = {b"100644", b"100755"}
SOURCES = {
    "itsdangerous": "672971d66a2ef9f85151e53283113f33d642dabd",
    "markupsafe": "4e111271b1494995708a9e878a10829b5e10c7ba",
}


def git(repo, *args):
    return subprocess.check_output(
        ["git", "--no-replace-objects", "-C", str(repo), *args],
        env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"},
        timeout=60,
    )


def eligible(path, mode):
    return mode in MODES and path.endswith(SUFFIXES)


def tree(repo, commit):
    result = {}
    for row in git(repo, "ls-tree", "-rz", commit).split(b"\0"):
        if not row:
            continue
        meta, raw_path = row.split(b"\t", 1)
        mode, kind, oid = meta.split()
        path = raw_path.decode("utf-8")
        if kind == b"blob" and eligible(path, mode):
            assert path not in result
            result[path] = oid.decode("ascii")
    return result


def sum_occurrences(oids, blob_metrics):
    oids = list(oids)
    return {
        "files": len(oids),
        "bytes": sum(blob_metrics[x]["bytes"] for x in oids),
        "o200k_base": sum(blob_metrics[x]["o200k_base"] for x in oids),
        "cl100k_base": sum(blob_metrics[x]["cl100k_base"] for x in oids),
    }


def summarize(commits, trees, parents, blobs):
    snapshots = [oid for c in commits for oid in trees[c].values()]
    pairs = {(path, oid) for c in commits for path, oid in trees[c].items()}
    changed = []
    for c in commits:
        before = trees[parents[c][0]] if parents[c] else {}
        changed.extend(oid for path, oid in trees[c].items() if before.get(path) != oid)
    return {
        "commits": len(commits),
        "merges": sum(len(parents[c]) > 1 for c in commits),
        "snapshot_occurrences": sum_occurrences(snapshots, blobs),
        "distinct_path_blob": sum_occurrences((oid for _, oid in pairs), blobs),
        "distinct_blobs": sum_occurrences(set(snapshots), blobs),
        "changed_postimage_events": sum_occurrences(changed, blobs),
        "historical_blobs_absent_from_tip": sum_occurrences(
            set(snapshots) - set(trees[commits[0]].values()), blobs
        ),
    }


def audit(repo, tip, encoders):
    if git(repo, "rev-parse", "--is-shallow-repository").strip() != b"false":
        raise ValueError("not a complete local ancestry")
    if git(repo, "rev-parse", tip + "^{commit}").strip().decode() != tip:
        raise ValueError("expected pinned commit OID")
    parents = {}
    for line in git(repo, "rev-list", "--parents", tip).decode().splitlines():
        c, *p = line.split()
        parents[c] = p
    commits = list(parents)
    assert commits[0] == tip
    first = git(repo, "rev-list", "--first-parent", tip).decode().splitlines()
    trees = {c: tree(repo, c) for c in commits}
    keys = {oid for t in trees.values() for oid in t.values()}
    blobs = {}
    for oid in sorted(keys):
        raw = git(repo, "cat-file", "blob", oid)
        if b"\0" in raw:
            raise ValueError(f"binary file meeting suffix filter: {oid}")
        text = raw.decode("utf-8", errors="strict")
        blobs[oid] = {
            "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            **{enc.name: len(enc.encode_ordinary(text)) for enc in encoders},
        }
    report = {
        "tip": tip,
        "tip_path_occurrences": sum_occurrences(trees[tip].values(), blobs),
        "tip_distinct_blobs": sum_occurrences(set(trees[tip].values()), blobs),
        "full_ancestry": summarize(commits, trees, parents, blobs),
        "first_parent_ancestry": summarize(first, trees, parents, blobs),
        "tip_license_sha256": hashlib.sha256(
            git(repo, "show", tip + ":LICENSE.txt")
        ).hexdigest(),
    }
    return report, (trees, parents, first, blobs)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("repos", type=Path, help="directory containing the two pinned clones")
    p.add_argument("--output", type=Path, default=Path("results.json"))
    a = p.parse_args()
    encoders = [tiktoken.get_encoding(n) for n in ("o200k_base", "cl100k_base")]
    results = {
        "schema": "history-representation-study-v1",
        "tiktoken": tiktoken.__version__,
        "suffixes": list(SUFFIXES),
        "repositories": {},
    }
    for name, tip in SOURCES.items():
        results["repositories"][name] = audit(a.repos / name, tip, encoders)[0]
    a.output.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
