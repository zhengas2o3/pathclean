# pathclean

Zero-dependency Python 3.10+ CLI and library for reversible batch filename cleaning.

```sh
pip install .
pathclean run ./photos                         # preview only
pathclean run ./photos --recursive --ascii --case lower --sep - --json
pathclean run ./photos --replace '^IMG=photo' --apply --manifest ./undo.json
pathclean rollback ./undo.json                 # preview restoration
pathclean rollback ./undo.json --apply
```

`--include-dirs` also normalizes directory names. Directory symlinks are not
traversed. `--apply` creates `pathclean-manifest.json` inside the root unless
`--manifest` is supplied. Existing manifests are never overwritten. Keep the
manifest outside directories being renamed.

```python
from pathclean import clean_filename, plan_renames, apply_plan, rollback_manifest

assert clean_filename('Hello World.TXT') == 'hello-world.txt'
plan = plan_renames('./photos', recursive=True, ascii_only=True)
if not plan['errors']:
    apply_plan(plan, manifest_path='./undo.json')
rollback_manifest('./undo.json')
```

Cleaning uses Unicode NFKC normalization, optional ASCII transliteration via
NFKD, case conversion, and replacement of punctuation/whitespace with `sep`.
The final extension is preserved and case-normalized; dotfiles lose their
leading dot. Empty stems become `untitled`. Library options also include
`keep_ext=False` and `regex_sub=(pattern, replacement)`.

Plans contain absolute `source`/`target` paths, `noop` markers and `errors`.
Collision detection conservatively treats case-folded, Unicode-equivalent
targets as identical, even on case-sensitive systems. Apply revalidates sources
and destinations, stages changed entries under unique temporary names, then
finalizes them, supporting swaps, nested directories and case-only renames.
Caught rename failures unwind completed moves. Rollback refuses occupied targets.

Use with a quiescent directory: filesystem operations are not a transaction
against concurrent writers. A crash or power loss can leave temporary files and
a `pending` manifest requiring manual recovery; rollback accepts only `applied`
manifests. Manifests are trusted local files and restore paths, not file contents.
No changes are made during previews. CLI failures return exit status 1.

Run tests:

```sh
python3 -m unittest discover -s tests -v
```
