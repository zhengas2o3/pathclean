"""Planning, validation and two-phase filesystem renames (standard library only)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import unicodedata
import uuid


def clean_filename(name, case="lower", sep="-", ascii_only=False,
                   keep_ext=True, regex_sub=None):
    """Normalize a single basename; preserve the final extension by default.

    regex_sub is a (pattern, replacement) pair applied before normalization.
    Separators must consist of hyphens, underscores, dots or spaces.
    """
    if case not in ("lower", "upper", "keep"):
        raise ValueError("case must be lower, upper or keep")
    if not sep or any(c not in '-_. ' for c in sep):
        raise ValueError("sep must contain only hyphens, underscores, dots or spaces")
    if not isinstance(name, str) or not name or '/' in name or '\\' in name or '\0' in name:
        raise ValueError("name must be a nonempty basename")
    if regex_sub is not None:
        name = re.sub(regex_sub[0], regex_sub[1], name)
    name = unicodedata.normalize("NFKC", name)
    if ascii_only:
        name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    stem, ext = os.path.splitext(name) if keep_ext else (name, "")

    def normalize(part):
        if case != "keep":
            part = getattr(part, case)()
        part = re.sub(r"[^\w]+", lambda _: sep, part, flags=re.UNICODE)
        part = re.sub(r"_+", lambda _: sep, part)
        return part.strip('-_. ')

    stem = normalize(stem) or "untitled"
    ext = normalize(ext.lstrip('.'))
    result = stem + ('.' + ext if ext else '')
    if result in ('.', '..') or '/' in result or '\\' in result or '\0' in result:
        raise ValueError("unsafe normalized filename")
    return result


def _exists(path):
    return os.path.lexists(path)


def _validate(entries):
    sources = [Path(e['source']) for e in entries]
    if len(set(sources)) != len(sources):
        raise ValueError("duplicate source")
    targets = {}
    for e in entries:
        src, dst = Path(e['source']), Path(e['target'])
        if not src.is_absolute() or not dst.is_absolute():
            raise ValueError("manifest paths must be absolute")
        if not _exists(src):
            raise ValueError(f"missing source: {src}")
        # Conservative across platforms: reject case-folded target aliases.
        key = unicodedata.normalize('NFC', str(dst)).casefold()
        if key in targets:
            raise ValueError(f"target collision: {dst}")
        targets[key] = src
        if _exists(dst) and dst not in sources:
            # samefile alone also accepts hard links, which must not be overwritten.
            case_alias = (src.parent == dst.parent and
                          src.name.casefold() == dst.name.casefold() and
                          dst.name not in os.listdir(src.parent) and
                          os.path.samefile(src, dst))
            if not case_alias:
                raise ValueError(f"target already exists: {dst}")


def plan_renames(root, recursive=False, include_dirs=False, **options):
    """Return a JSON-serializable plan including no-ops and collision errors.

    Symlink directories are never traversed or renamed. Targets include any
    ancestor directory renames. Collisions conservatively ignore case.
    """
    root = Path(root).resolve()
    if not root.is_dir():
        raise ValueError(f"not a directory: {root}")
    paths = []
    for parent, dirs, files in os.walk(root, followlinks=False):
        paths.extend(Path(parent) / n for n in files)
        paths.extend(Path(parent) / n for n in dirs if (Path(parent) / n).is_symlink())
        if include_dirs:
            paths.extend(Path(parent) / n for n in dirs if not (Path(parent) / n).is_symlink())
        if not recursive:
            break
    mapping = {p: p.with_name(clean_filename(p.name, **options)) for p in paths}
    entries = []
    for p in sorted(paths):
        parts = []
        for ancestor in reversed(p.relative_to(root).parents):
            if ancestor != Path('.'):
                a = root / ancestor
                parts.append(mapping.get(a, a).name)
        target = root.joinpath(*parts, mapping[p].name)
        entries.append(dict(source=str(p), target=str(target), noop=p == target))
    errors = []
    try:
        _validate(entries)
    except ValueError as exc:
        errors.append(str(exc))
    return dict(version=1, root=str(root), entries=entries, errors=errors)


def _execute(entries):
    """Stage all changed names, then finalize parents before children."""
    _validate(entries)
    active = [e for e in entries if e['source'] != e['target']]
    current = {e['source']: Path(e['source']) for e in active}
    moves = []

    def move(src, dst):
        if _exists(dst):
            raise ValueError(f"destination became occupied: {dst}")
        src.rename(dst)
        moves.append((src, dst))
        for key, value in list(current.items()):
            if value == src or src in value.parents:
                current[key] = dst / value.relative_to(src)

    try:
        for e in sorted(active, key=lambda e: len(Path(e['source']).parts), reverse=True):
            src = current[e['source']]
            move(src, src.with_name('.pathclean-' + uuid.uuid4().hex))
        for e in sorted(active, key=lambda e: len(Path(e['target']).parts)):
            move(current[e['source']], Path(e['target']))
    except BaseException:
        for src, dst in reversed(moves):
            if _exists(src):
                raise RuntimeError(f"cannot restore occupied path: {src}")
            dst.rename(src)
        raise


def apply_plan(plan, manifest_path=None):
    """Apply a valid plan and optionally create an exclusive JSON manifest.

    Manifest is written before changes; interrupted operations require inspection.
    Existing manifest files are never overwritten.
    """
    if plan.get('errors'):
        raise ValueError('; '.join(plan['errors']))
    _validate(plan['entries'])
    manifest = dict(version=1, entries=plan['entries'], status='pending')
    handle = None
    if manifest_path is not None:
        path = Path(manifest_path).absolute()
        for e in plan['entries']:
            if e['source'] == e['target']:
                continue
            for key in ('source', 'target'):
                p = Path(e[key])
                if path == p or p in path.parents:
                    raise ValueError("manifest must be outside renamed paths")
        handle = path.open('x', encoding='utf-8')
        json.dump(manifest, handle, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    try:
        _execute(plan['entries'])
        manifest['status'] = 'applied'
    finally:
        if handle:
            handle.seek(0)
            json.dump(manifest, handle, indent=2)
            handle.truncate()
            handle.close()
    return manifest


def rollback_manifest(manifest_path):
    """Restore original paths from an applied manifest; refuse occupied targets."""
    path = Path(manifest_path)
    manifest = json.loads(path.read_text(encoding='utf-8'))
    if manifest.get('version') != 1 or manifest.get('status') != 'applied':
        raise ValueError('manifest is not an applied version 1 manifest')
    reverse = [dict(source=e['target'], target=e['source']) for e in manifest['entries']]
    _execute(reverse)
    manifest['status'] = 'rolled_back'
    path.write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    return manifest
