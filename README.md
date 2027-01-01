# Bundle Scope Audit

**A healthy Git bundle may still omit an agreed branch or tag.** Check both what was promised and whether the received archive can stand alone.

Project initiated by **gagezhang**. A small Python CLI for offline transfer, escrow, software-data procurement and reproducibility.

## Why this exists

Git's [bundle documentation](https://git-scm.com/docs/git-bundle) distinguishes a complete bundle of selected revisions from an incremental bundle with prerequisites. [git fsck](https://git-scm.com/docs/git-fsck) checks the database it receives, not whether an exporter omitted a different branch. A source-side manifest must be frozen independently.

Our synthetic Git fixture has two divergent branches and one annotated tag. Both archives import and pass strict Git integrity checks:

| Bundle | Refs | Reachable commits | Scope |
|---|---:|---:|---|
| All branches and tags | 3 | 3 | match |
| Main only | 1 | 2 | mismatch |

The latter lacks the legacy branch and release tag. This is an actual local Git mirror import, not a simulation of Git. See [verification.json](examples/verification.json).

A second smoke test used the public MIT-licensed [Scoregap repository](https://github.com/dots1355/scoregap-eval) on January 1, 2027 (main at `87b33af0cee8ddc65eb759ac37284163a649a9af`). The captured branch/tag roster contained 19 refs. Full and main-only bundles had 410,394 and 409,093 bytes respectively; both passed actual mirror import and strict fsck. Main-only retained 99.68% as many bytes but omitted 18 named refs. Those refs need not represent 18 unique histories; byte size is not a scope check. The [frozen public manifest](examples/public-scoregap-manifest.json) and [receipts](examples/public-scoregap-receipt.json) record the historical run. A future clone may have different refs; reproduce the logical contrast using the pinned ref map if its objects remain accessible, not an expectation of identical compressed bundle bytes. No repository code or raw bundle is redistributed here.

## Quick start

Requires Python 3.10+ on a POSIX system and Git with SHA-1/SHA-256 bundle support (tested on Linux, Git 2.56.1, Python 3.12.16). Run directly from the checkout without installing anything:

**Source side** (trusted, authorized checkout, frozen refs):

```sh
python -m bundle_scope capture /path/to/source > source.json
sha256sum source.json
git -C /path/to/source bundle create /absolute/path/export.bundle --branches --tags
```

Capture must run on the root of the trusted source repository, not an untrusted delivered repository or child directory. Record the exact manifest bytes and the SHA-256 in a trusted channel **before** receiving the bundle. Freeze branches/tags during export; if they move, produce a new approved manifest. Avoid putting the manifest inside the source tree.

**Receiving side**, after independently obtaining the manifest hash:

```sh
python -m bundle_scope verify source.json export.bundle \
  --manifest-sha256 <trusted-64-hex-digest>
```

Use the actual digest, not the placeholder. Do not obtain the expected digest by hashing an unverified manifest supplied with the same bundle.

Outputs a JSON receipt with manifest and copied bundle SHA-256, bundle byte length, object format, expected/observed ref counts, missing, unexpected and changed refs, separate scope and integrity states, Git version when verified, overall status and bounded error category if invalid. Branch/tag refs and object IDs are exact; annotated tags are compared by their tag object ID, not their peeled commit.

| Exit | Status | Meaning |
|---:|---|---|
| 0 | pass | Exact branch/tag scope and successful standalone import + strict fsck |
| 1 | mismatch | Standalone import and fsck worked, but refs differ |
| 2 | invalid | Unverified/invalid input, unsupported bundle, missing prerequisites, integrity error or operational failure |

An integrity result of `unverified` is not success and is not proof of corruption. Mismatch is not a fraud allegation. It may be a legitimate narrower export. Lines that differ only in names still matter to the agreed scope.

## Scope and safety

- Exactly `refs/heads/*` and `refs/tags/*` with printable ASCII Git ref names. Other namespaces and pseudo-ref `HEAD` are rejected, rather than silently ignored. No `--all` or HEAD in this version's export command. SHA-1 and SHA-256 by declared object format; no filtered or prerequisite bundles.
- Read-only input handling: snapshot bytes to a temporary location, compare advertised refs, import into a fresh bare receiver with empty templates, materialize refs and run `git fsck --full --strict --no-reflogs --no-dangling`. No checkout, task execution, Git hooks, fetch or remote access. Git exit status is the integrity signal; warnings are not a separate policy.
- The expected manifest proves equality to that manifest only. It cannot authenticate the source, export date, licensing, authority, omitted source refs, source-side promisor/alternate objects, hidden refs or source-side ref races. The capture command refuses shallow sources and requires a root path, but must still be run on a trusted repository.
- This is **not a malware sandbox**. Git parses potentially hostile binary inputs; run a patched Git with OS-level isolation, no network, and disk/memory/CPU limits. Input byte cap defaults to 1 GiB (`--max-bytes`), Git subprocess timeout defaults to 300 s per command (`--timeout`); neither bounds decompression or total runtime. Only regular files accepted. Git is invoked with an isolated configuration and replacement refs disabled; capture still reads the trusted source's local configuration.
- Git's object graph does not include arbitrary working-tree files, Git LFS payloads, submodule repositories, issue/PR history, build dependencies or runtime state. Audit them separately, along with intellectual-property rights. No guarantee of task difficulty, functional correctness or solver isolation.
- The receipt is not signed or independently timestamped. Keep it with the trusted manifest and original archive through your evidence chain.

## Test

```sh
python -m unittest discover -s tests -v
python examples/verify_demo.py > /tmp/bundle-demo.json
cmp examples/verification.json /tmp/bundle-demo.json
```

16 tests include actual divergent Git histories, missing refs, moved tips, retagging, thin/filtered/truncated bundles, unsupported HEAD, mismatched digest, SHA-256, environment contamination, bare and shallow source capture, non-regular files, CLI status and 729 small ref-map comparisons. The independent example uses Git mirror clones and `show-ref` to cross-check the CLI. Inputs are synthetic; no customer repository or private data are included.

MIT license.
