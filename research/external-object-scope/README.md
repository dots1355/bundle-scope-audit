# Git objects are not the whole delivery

A reproducible study commissioned by **gagezhang**, with AI-assisted implementation and verification. A Git bundle can contain every intended Git reference and pass strict object integrity checks while not containing external payload bytes or submodule repositories.

## Public snapshot: ONNX Model Zoo

We inspected [onnx/models, commit c5cae0f1942c8d7727372c7b1f6b485aa39e4421](https://github.com/onnx/models/tree/c5cae0f1942c8d7727372c7b1f6b485aa39e4421) (repository license Apache-2.0). A no-checkout shallow Git clone was sufficient to read this **one snapshot's** Git tree and pointer metadata. No model payload was downloaded, opened, or redistributed. The published receipt contains only totals.

| Scope at the selected commit | Count or bytes |
|---|---:|
| Tree entries (recursive, excluding tree directories) | 4,890 |
| Regular paths shorter than 1,024 bytes | 2,579 |
| Canonical LFS pointer path occurrences | 2,564 |
| Distinct declared SHA-256 object IDs | 2,493 |
| Sum of declared bytes over pointer paths | 721,064,516,426 |
| Sum of declared bytes over distinct OIDs | 704,678,568,612 |
| Gitlinks | 0 |

The 71 extra pointer path occurrences declare another 16,385,947,814 bytes relative to per-OID counting. These are **declared** sizes, not measured disk usage, downloadable bytes, compression ratio, actual data quality, or a billable quantity. No payload was checked (2,493 not checked), and there was no conflicting size declaration. This is one snapshot, not the repository's historical or current full scope, and not evidence of missing objects from the public service.

Independently, Git LFS 3.6.1's native inventory agreed on all 2,564 path/OID/size triples. A separate SQLite aggregation reproduced all four count/byte totals. We used Git 2.56.1 and Python 3.12.16.

## Synthetic actual Git bundles

Two separately generated repositories use Git's SHA-1 and SHA-256 object formats. Each contains a historical commit with three canonical pointers (two point to the very same payload), a noncanonical version-marked candidate, a gitlink to a real second repository, and a later commit without any of these references.

For each format, Git creates a full branch bundle, imports it into a new bare repository, recreates the branch reference, matches the exact source and advertised reference map, and passes native bundle verification and strict fsck. The submodule commit does not exist in the superproject receiver. The native Git history is present; the payload and submodule storage are separate concerns.

| Check | Result in each synthetic repository |
|---|---|
| Tip-only inventory | 0 pointers, 0 gitlinks |
| Both commits | 3 pointer paths, 2 distinct payload OIDs, 1 gitlink |
| Declared path vs distinct bytes | 58 vs 37 |
| Explicit flat sidecar, one correct object | 1 verified, 1 missing |
| Same-length replacement of that object | 1 hash mismatch, 1 missing |
| One byte truncated | 1 size mismatch, 1 missing |
| Both objects supplied | 2 verified (unit test) |

Git LFS's native strict pointer checker accepts every canonical fixture pointer; the native pointer encoder and an independent SHA-256 command also agree with both supplied payloads. This fixture demonstrates why a history-aware handoff and a tip-only checkout can require different external objects. It does not show that every project needs all historical payloads.

## Scope and use

The research CLI takes a trusted local Git repository and **explicit full commit IDs**. It inventories regular files shorter than 1,024 bytes matching the exact three-line canonical v1 pointer grammar, independently lists mode-160000 gitlinks, and separates path occurrences from distinct SHA-256 strings. It does not read submodule URLs, automatically fetch, checkout, execute code, or invoke clean/smudge filters. A user-specified trusted, flat payload directory maps lowercase SHA-256 filenames to bytes; when supplied, the CLI opens only those filenames (rejecting symlink/non-regular entries) and compares length and streaming SHA-256. Without that directory objects are **not checked**, not missing. Conflicting declared sizes get their own status; their bytes are excluded from the nonconflicting distinct total. An empty receipt does not prove all files are available.

Important boundaries: this is an inventory of canonical extension-free LFS declarations, not an implementation of all Git LFS formats or .gitattributes matching. Recognizable noncanonical/legacy/extension candidates in short regular blobs are reported for review (a short ordinary text mentioning a version URL may also be a candidate); other malformed, oversized, or alternative pointer representations can escape detection. A canonical-looking text file is a content declaration, not proof of an LFS attribute or intended hydration. Symlinks are not interpreted as LFS pointers. Empty content, custom extensions, remote storage, nested submodule graphs, provenance, license, build, Git integrity and full history selection are separate. Gitlink commit strings are neither verified nor a count of independent submodule repositories. Specific snapshots need not be exhaustive.

Use stable read-only inputs; concurrent mutation is outside the contract. Only scan trusted local Git metadata or a separately integrity-verified receiver; this process is not a sandbox, and subprocess timeouts are not memory/disk limits. The native Git LFS verifier here is for the pinned public fixture, not arbitrary untrusted repositories. This tool does not issue a repository acceptance verdict.

## Reproduce

Linux, Git, Git LFS, Python 3.10+, sha256sum. From this directory:

```sh
git clone --no-checkout --depth 1 https://github.com/onnx/models.git onnx
git -C onnx fetch --depth 1 origin c5cae0f1942c8d7727372c7b1f6b485aa39e4421
python external_scope.py onnx c5cae0f1942c8d7727372c7b1f6b485aa39e4421 --aggregate-only > onnx-reproduced.json
cmp onnx-reproduced.json onnx-results.json
python verify_onnx.py onnx onnx-reproduced.json > verification-reproduced.json
cmp verification-reproduced.json verification.json
python fixture_receipt.py > fixture-reproduced.json
cmp fixture-reproduced.json fixture-results.json
python -m unittest -v
```

Six tests exercise both Git formats, native pointer encoding/checks, exact commit selection, conflict cases, malformed candidates, blank objects, absent objects, same-length corruption, truncation, symlink/FIFO controls, and CLI output. The full pinned public receipt can also be checked by reproducing the native inventory; this is independent computation, not external peer review.

Primary references: [Git bundle](https://git-scm.com/docs/git-bundle), [Git submodules](https://git-scm.com/docs/gitsubmodules), [Git LFS pointer specification](https://github.com/git-lfs/git-lfs/blob/main/docs/spec.md), [Git LFS pointer command](https://github.com/git-lfs/git-lfs/blob/main/docs/man/git-lfs-pointer.adoc).
