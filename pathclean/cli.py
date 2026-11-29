"""Command-line interface."""
import argparse
import json
import re
import sys
from pathlib import Path
from .core import apply_plan, plan_renames, rollback_manifest


def main(argv=None):
    parser = argparse.ArgumentParser(prog='pathclean')
    commands = parser.add_subparsers(dest='command', required=True)
    run = commands.add_parser('run', help='preview or apply filename cleaning')
    run.add_argument('directory')
    run.add_argument('--apply', action='store_true')
    run.add_argument('--recursive', action='store_true')
    run.add_argument('--include-dirs', action='store_true')
    run.add_argument('--case', choices=['lower', 'upper', 'keep'], default='lower')
    run.add_argument('--sep', default='-')
    run.add_argument('--ascii', action='store_true', dest='ascii_only')
    run.add_argument('--replace', metavar='PATTERN=REPL')
    run.add_argument('--manifest', metavar='FILE')
    run.add_argument('--json', action='store_true')
    rollback = commands.add_parser('rollback', help='preview or restore a manifest')
    rollback.add_argument('manifest')
    rollback.add_argument('--apply', action='store_true')
    args = parser.parse_args(argv)
    try:
        if args.command == 'rollback':
            if args.apply:
                rollback_manifest(args.manifest)
                print('Rollback complete')
            else:
                data = json.loads(Path(args.manifest).read_text(encoding='utf-8'))
                if data.get('status') != 'applied' or data.get('version') != 1:
                    raise ValueError('manifest is not an applied version 1 manifest')
                for e in data['entries']:
                    print(f"{e['target']} -> {e['source']}")
                print('Dry run; use --apply to restore')
            return 0
        replacement = None
        if args.replace is not None:
            if '=' not in args.replace:
                raise ValueError('--replace requires PATTERN=REPL')
            replacement = args.replace.split('=', 1)
        plan = plan_renames(args.directory, recursive=args.recursive,
                            include_dirs=args.include_dirs, case=args.case,
                            sep=args.sep, ascii_only=args.ascii_only,
                            regex_sub=replacement)
        if args.apply:
            manifest = args.manifest or str(Path(args.directory).resolve() / 'pathclean-manifest.json')
            apply_plan(plan, manifest)
        if args.json:
            print(json.dumps(plan, indent=2))
        else:
            for e in plan['entries']:
                print(f"{e['source']} -> {e['target']}" + (' (no-op)' if e['noop'] else ''))
            for error in plan['errors']:
                print(error, file=sys.stderr)
            print('Applied' if args.apply else 'Dry run; use --apply to rename')
        return 1 if plan['errors'] else 0
    except (OSError, ValueError, KeyError, TypeError, re.error) as exc:
        print(f'pathclean: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
