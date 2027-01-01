"""Verify branch and tag scope independently of bundle integrity."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

SCHEMA = "bundle-scope/v1"
FORMATS = {"sha1": 40, "sha256": 64}
MAX_HEADER = 4 * 1024 * 1024
MAX_MANIFEST = 4 * 1024 * 1024


class AuditError(ValueError):
    pass


def git(args, cwd, timeout=300, *, input=None):
    # No inherited Git config, object store, credentials or helper environment.
    env = {"PATH": os.environ.get("PATH", os.defpath), "LC_ALL": "C",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": "",
           "GIT_NO_REPLACE_OBJECTS": "1", "GIT_NO_LAZY_FETCH": "1"}
    result = subprocess.run(["git", "-c", "core.hooksPath=" + os.devnull,
                             "-c", "protocol.allow=never", *args],
                            cwd=cwd, env=env, input=input, capture_output=True,
                            timeout=timeout)
    if result.returncode:
        # Do not quote untrusted object/commit messages or local paths.
        raise AuditError(f"git {args[0]} failed (exit {result.returncode})")
    return result.stdout


def is_hex(value, length):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{" + str(length) + "}", value) is not None


def validate_refs(refs, object_format):
    if object_format not in FORMATS or not isinstance(refs, dict) or not refs:
        raise AuditError("invalid object format or empty ref map")
    for ref, oid in refs.items():
        if (not isinstance(ref, str) or not ref.startswith(("refs/heads/", "refs/tags/"))
                or any(ord(c) < 33 or ord(c) > 126 for c in ref)
                or not ref.split("/")[-1]
                or any(c in ref for c in "~^:?*[\\")
                or ".." in ref or "@{" in ref or "//" in ref
                or ref.endswith(".")
                or any(c.startswith(".") or c.endswith(".lock") for c in ref.split("/"))):
            raise AuditError("unsupported or invalid ref name")
        if not is_hex(oid, FORMATS[object_format]) or not int(oid, 16):
            raise AuditError("invalid object ID")
    return dict(sorted(refs.items()))


def no_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise AuditError("duplicate manifest key")
        result[key] = value
    return result


def canonical(value):
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=True) + "\n").encode()


def parse_manifest(raw, expected_sha):
    if not is_hex(expected_sha, 64):
        raise AuditError("expected manifest SHA-256 must be 64 lowercase hex digits")
    if sha256(raw).hexdigest() != expected_sha:
        raise AuditError("manifest digest mismatch")
    try:
        value = json.loads(raw, object_pairs_hook=no_duplicates)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise AuditError("invalid manifest JSON") from exc
    if not isinstance(value, dict) or set(value) != {"schema", "object_format", "refs"} or value["schema"] != SCHEMA:
        raise AuditError("unsupported manifest schema")
    if not isinstance(value["object_format"], str):
        raise AuditError("invalid object format")
    return value["object_format"], validate_refs(value["refs"], value["object_format"])


def parse_heads(output, object_format):
    refs = {}
    try:
        lines = output.decode("ascii").splitlines()
        for line in lines:
            oid, ref = line.split(" ", 1)
            if ref in refs:
                raise AuditError("duplicate advertised ref")
            refs[ref] = oid
    except (UnicodeDecodeError, ValueError) as exc:
        raise AuditError("invalid or unsupported advertised refs") from exc
    return validate_refs(refs, object_format)


def capture(repo, timeout=300):
    """Capture only from a trusted source checkout; not a completeness attestation."""
    path = Path(repo).resolve(strict=True)
    if not path.is_dir():
        raise AuditError("source must be a directory")
    bare = git(["rev-parse", "--is-bare-repository"], path, timeout).strip() == b"true"
    root = git(["rev-parse", "--absolute-git-dir" if bare else "--show-toplevel"], path, timeout)
    if Path(os.fsdecode(root.rstrip(b"\n"))).resolve() != path:
        raise AuditError("capture requires the repository root, not a child directory")
    fmt = git(["rev-parse", "--show-object-format"], path, timeout).decode().strip()
    if git(["rev-parse", "--is-shallow-repository"], path, timeout).strip() != b"false":
        raise AuditError("source is shallow")
    data = git(["for-each-ref", "--format=%(objectname) %(refname)", "refs/heads/", "refs/tags/"], path, timeout)
    return {"schema": SCHEMA, "object_format": fmt, "refs": parse_heads(data, fmt)}


def compare(expected, observed):
    return {
        "missing": sorted(expected.keys() - observed.keys()),
        "unexpected": sorted(observed.keys() - expected.keys()),
        "changed": {r: {"expected": expected[r], "observed": observed[r]}
                    for r in sorted(expected.keys() & observed.keys()) if expected[r] != observed[r]},
    }


def regular_open(path):
    """Check the opened descriptor rather than a separately stat'ed pathname."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise AuditError("input must be a regular file")
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def snapshot(path, target, max_bytes):
    digest = sha256()
    total = 0
    with regular_open(path) as source, target.open("xb") as dest:
        while chunk := source.read(1024 * 1024):
            total += len(chunk)
            if total > max_bytes:
                raise AuditError("bundle exceeds input byte limit")
            digest.update(chunk)
            dest.write(chunk)
    return digest.hexdigest(), total


def header(path, object_format):
    """Reject thin or filtered bundles, and unknown v3 capabilities."""
    with path.open("rb") as file:
        version = file.readline(128)
        if version not in (b"# v2 git bundle\n", b"# v3 git bundle\n"):
            raise AuditError("unsupported bundle header")
        capabilities = {}
        prerequisites = 0
        consumed = len(version)
        while True:
            line = file.readline(MAX_HEADER + 1)
            consumed += len(line)
            if consumed > MAX_HEADER or not line:
                raise AuditError("truncated or oversized bundle header")
            if line == b"\n":
                break
            if line.startswith(b"-"):
                prerequisites += 1
            elif line.startswith(b"@"):
                name, sep, value = line[1:-1].partition(b"=")
                if not sep or name in capabilities or name != b"object-format":
                    raise AuditError("filtered or unsupported bundle capability")
                capabilities[name] = value
        fmt = capabilities.get(b"object-format", b"sha1")
        if fmt != object_format.encode() or (version.startswith(b"# v2") and capabilities):
            raise AuditError("bundle object format mismatch")
        if prerequisites:
            raise AuditError("bundle has prerequisite objects")


def read_manifest(path):
    with regular_open(path) as file:
        raw = file.read(MAX_MANIFEST + 1)
    if len(raw) > MAX_MANIFEST:
        raise AuditError("manifest exceeds byte limit")
    return raw


def audit(manifest, expected_sha, bundle, *, max_bytes=1024**3, timeout=300):
    receipt = {"schema": SCHEMA, "manifest_sha256": expected_sha, "integrity": "unverified",
               "scope": "unverified", "status": "invalid"}
    try:
        fmt, expected = parse_manifest(read_manifest(Path(manifest)), expected_sha)
        receipt.update(object_format=fmt, expected_refs=len(expected))
        with tempfile.TemporaryDirectory(prefix="bundle-scope-") as temp:
            root = Path(temp)
            local = root / "input.bundle"
            digest, size = snapshot(Path(bundle), local, max_bytes)
            receipt.update(bundle_sha256=digest, bundle_bytes=size)
            # The Git parser enumerates refs; our header check rejects thin/filtered bundles.
            observed = parse_heads(git(["bundle", "list-heads", str(local)], root, timeout), fmt)
            diff = compare(expected, observed)
            receipt.update(observed_refs=len(observed), differences=diff,
                           scope="match" if not any(diff.values()) else "mismatch")
            header(local, fmt)
            repo = root / "receiver.git"
            git(["init", "--bare", "--template=", "--object-format=" + fmt, str(repo)], root, timeout)
            git(["bundle", "verify", str(local)], repo, timeout)
            imported = parse_heads(git(["bundle", "unbundle", str(local)], repo, timeout), fmt)
            if imported != observed:
                raise AuditError("unbundled references differ from advertised refs")
            update = "".join(f"create {ref} {oid}\n" for ref, oid in observed.items()).encode()
            git(["update-ref", "--stdin"], repo, timeout, input=update)
            materialized = parse_heads(git(["for-each-ref", "--format=%(objectname) %(refname)"], repo, timeout), fmt)
            if materialized != observed:
                raise AuditError("materialized references differ")
            git(["fsck", "--full", "--strict", "--no-reflogs", "--no-dangling"], repo, timeout)
            receipt["integrity"] = "pass"
            receipt["git_version"] = git(["--version"], root, timeout).decode().strip()
            receipt["status"] = "pass" if receipt["scope"] == "match" else "mismatch"
    except (AuditError, OSError, subprocess.SubprocessError, UnicodeError) as exc:
        receipt["error"] = str(exc) if isinstance(exc, AuditError) else type(exc).__name__
    return receipt


def positive_int(value):
    n = int(value)
    if n <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    return n


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    cap = sub.add_parser("capture", help="emit trusted source branch/tag manifest")
    cap.add_argument("repo", type=Path)
    cap.add_argument("--timeout", type=positive_int, default=300)
    check = sub.add_parser("verify", help="compare exact ref scope and import in a fresh bare repository")
    check.add_argument("manifest", type=Path)
    check.add_argument("bundle", type=Path)
    check.add_argument("--manifest-sha256", required=True)
    check.add_argument("--max-bytes", type=positive_int, default=1024**3)
    check.add_argument("--timeout", type=positive_int, default=300)
    args = parser.parse_args(argv)
    if args.command == "capture":
        try:
            print(canonical(capture(args.repo, args.timeout)).decode(), end="")
        except (AuditError, OSError, subprocess.SubprocessError, UnicodeError) as exc:
            parser.exit(2, f"capture failed: {exc if isinstance(exc, AuditError) else type(exc).__name__}\n")
        return 0
    result = audit(args.manifest, args.manifest_sha256, args.bundle,
                   max_bytes=args.max_bytes, timeout=args.timeout)
    print(canonical(result).decode(), end="")
    return {"pass": 0, "mismatch": 1, "invalid": 2}[result["status"]]
