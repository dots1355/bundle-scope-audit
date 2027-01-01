# Git history is not a token unit

A reproducible measurement study commissioned by **gagezhang**, with AI-assisted implementation and verification. It does not assess a private repository, price code, certify ownership, or measure learning value.

## Result

Both project histories are public; their pinned tip licenses are BSD-3-Clause. We publish only original measurement code and aggregates, not upstream content. This is a descriptive case study of two related Python/C projects, not a representative sample.

All numbers below use `o200k_base` (ordinary text mode, one encoding per file, no separator or special-token overhead).

| Representation | itsdangerous | MarkupSafe |
|---|---:|---:|
| Pinned tip, per path | 13,620 | 9,063 |
| All reachable commits, every file occurrence | 8,728,329 | 7,881,869 |
| All reachable commits, distinct (path, blob) | 676,925 | 460,373 |
| All reachable commits, distinct blob | 665,025 | 452,162 |
| All reachable commits, changed postimage events | 920,732 | 708,306 |
| First-parent ancestry, distinct blob | 620,584 | 340,362 |

Repeated snapshots count **13.12× and 17.43×** the distinct-blob history. Restricting to first-parent history removes **6.68% and 24.73%** of the distinct-blob token totals relative to full ancestry. Neither is an error: the representation changed. A changed postimage is the entire new file; it is not a patch or a diff-token count. It may recur on a revert or merge.

For example, a file edited on a side branch and later integrated via merge can be counted on both edges when all reachable commits are included. A rename can be a new path occurrence without adding any distinct blob. A mode-only edit adds no changed postimage. The synthetic fixture checks all three, plus a duplicate and revert. The second tokenizer in the receipt has identical selection rules but different token counts.

## Measurement contract

- **Scope:** exactly all commits reachable from each pinned commit, not every ref/tag, reflog, unreachable object, submodule, issue, PR or external asset. First-parent means following parent index 0 at each merge. The main branch name alone is not a frozen scope.
- **Files:** regular Git blobs (modes 100644 or 100755) whose complete path ends with `.py`, `.pyi`, `.c` or `.h` (case-sensitive). This intentionally includes tests, examples and build scripts matching the suffix. It is not a provenance or generated/vendor-code filter. Symlinks and gitlinks are excluded. Strict UTF-8, reject NULs; no newline conversion, Unicode normalization, text repair, filtering, special tokens or cross-file concatenation.
- **Units:** every snapshot path (including unchanged); exact path+blob across selected history; exact blob across selected history; or postimage events at root/first-parent edges comparing path and blob. Path rename detection disabled. Deletion only has no postimage. Historical blobs absent from tip means absent by identity, not necessarily deleted path. The token sum for each representation includes only the selected occurrences and is not a billable token definition.
- **Versions:** pinned Git commits and license-file SHA-256 in `results.json`. tiktoken 0.12.0; observed encoding-file hashes in `environment.json`. Git 2.56.1/Python 3.12.16. No project code was run.
- **Limitations:** no semantic/near deduplication, quality ranking, source ownership review, license audit over all historical files, patch tokenization, context/metadata overhead, training or model evaluation. Public accessibility and tip license do not establish all historical use rights. Other repositories may behave differently.

## Reproduce

Use an isolated Python environment, Git, internet access to download the two public repos and the encoding data; then local analysis. Do not substitute shallow clones or arbitrary latest commits.

```bash
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
mkdir -p inputs
git clone --no-checkout https://github.com/pallets/itsdangerous.git inputs/itsdangerous
git clone --no-checkout https://github.com/pallets/markupsafe.git inputs/markupsafe
python audit.py inputs --output reproduced.json
cmp reproduced.json results.json
python verify.py inputs reproduced.json > verification-reproduced.json
cmp verification-reproduced.json verification.json
python -m unittest -v
```

Do not use Python's optimization flag (-O), as these research checks use assertions. The script uses Git plumbing, not checkout or imports from the projects. Inspect a local repo's origin and isolation before using analogous methods on other input. The two clones can move their refs without changing pinned ancestry as long as the recorded objects remain available.

### Independent check

The main script reads every selected tree and deduplicates by the Git blob identity. The independent checker reconstructs trees from raw first-parent diffs in topological order, compares all 1,546 trees, verifies the Git SHA-1 blob object identity and exact byte roundtrip under both tokenizers for 666 distinct per-repository blobs, and independently aggregates counts in SQLite (104 scalar checks). All 23,184 eligible file occurrences were checked. This is independent implementation validation using the same Git and tiktoken binaries, not independent tokenizer implementations or external peer review.

### Sources

- [itsdangerous pinned commit](https://github.com/pallets/itsdangerous/tree/672971d66a2ef9f85151e53283113f33d642dabd)
- [MarkupSafe pinned commit](https://github.com/pallets/markupsafe/tree/4e111271b1494995708a9e878a10829b5e10c7ba)
- [Git rev-list](https://git-scm.com/docs/git-rev-list), [diff-tree](https://git-scm.com/docs/git-diff-tree), [ls-tree](https://git-scm.com/docs/git-ls-tree)
- [tiktoken 0.12.0](https://github.com/openai/tiktoken/tree/0.12.0)

## Practical takeaway

Record the exact ref/commit roster, eligible paths and exclusions, content identity, representation (including merge/rename/revert handling), encoding and boundary policy, separately from rights and any price or acceptance contract.
