import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pathclean import clean_filename, plan_renames, apply_plan, rollback_manifest
from pathclean.cli import main


class PathcleanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def touch(self, name, text='payload'):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return p

    def cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            status = main(list(args))
        return status, out.getvalue()

    def test_normalization(self):
        self.assertEqual(clean_filename('  Héllo___World!!.TXT'), 'héllo-world.txt')
        self.assertEqual(clean_filename('Ｃafé.txt', ascii_only=True), 'cafe.txt')
        self.assertEqual(clean_filename('Hello World.TxT', case='keep', sep='_'), 'Hello_World.TxT')
        self.assertEqual(clean_filename('Hello.txt', case='upper'), 'HELLO.TXT')
        self.assertEqual(clean_filename('a.tar.gz'), 'a-tar.gz')
        self.assertEqual(clean_filename('a.txt', keep_ext=False), 'a-txt')
        self.assertEqual(clean_filename('!!!'), 'untitled')
        self.assertEqual(clean_filename('IMG 123.JPG', regex_sub=(r'IMG ', 'Photo ')), 'photo-123.jpg')

    def test_invalid_inputs(self):
        for name in ('', '../bad', 'a\\b', 'a\0b'):
            with self.assertRaises(ValueError):
                clean_filename(name)
        for opts in ({'sep': '/'}, {'sep': ''}, {'case': 'title'}):
            with self.assertRaises(ValueError):
                clean_filename('a', **opts)

    def test_dry_run_and_noop(self):
        self.touch('Hello World.txt')
        self.touch('clean.txt')
        plan = plan_renames(self.root)
        self.assertFalse(plan['errors'])
        self.assertTrue(any(e['noop'] for e in plan['entries']))
        self.assertTrue((self.root / 'Hello World.txt').exists())
        apply_plan(plan)
        self.assertEqual((self.root / 'hello-world.txt').read_text(), 'payload')

    def test_collision(self):
        self.touch('A B.txt')
        self.touch('a-b.txt')
        plan = plan_renames(self.root)
        self.assertTrue(plan['errors'])
        with self.assertRaises(ValueError):
            apply_plan(plan)
        self.assertTrue((self.root / 'A B.txt').exists())

    def test_case_only_and_rollback(self):
        self.touch('HELLO.TXT')
        manifest = self.root / 'manifest.json'
        apply_plan(plan_renames(self.root), manifest)
        self.assertIn('hello.txt', [p.name for p in self.root.iterdir()])
        self.assertEqual(json.loads(manifest.read_text())['status'], 'applied')
        rollback_manifest(manifest)
        self.assertIn('HELLO.TXT', [p.name for p in self.root.iterdir()])
        with self.assertRaises(ValueError):
            rollback_manifest(manifest)

    def test_recursive_directories(self):
        self.touch('Outer Dir/Inner Dir/A File.TXT')
        self.assertEqual(plan_renames(self.root)['entries'], [])
        manifest = self.root / 'manifest.json'
        apply_plan(plan_renames(self.root, recursive=True, include_dirs=True), manifest)
        self.assertEqual((self.root / 'outer-dir/inner-dir/a-file.txt').read_text(), 'payload')
        rollback_manifest(manifest)
        self.assertTrue((self.root / 'Outer Dir/Inner Dir/A File.TXT').exists())

    def test_swap(self):
        a, b = self.touch('a', 'A'), self.touch('b', 'B')
        apply_plan({'entries': [{'source': str(a), 'target': str(b)},
                                {'source': str(b), 'target': str(a)}]})
        self.assertEqual(a.read_text(), 'B')
        self.assertEqual(b.read_text(), 'A')

    def test_stale_plan(self):
        self.touch('A B')
        plan = plan_renames(self.root)
        self.touch('a-b', 'keep')
        with self.assertRaises(ValueError):
            apply_plan(plan)
        self.assertEqual((self.root / 'a-b').read_text(), 'keep')

    def test_manifest_exclusive(self):
        self.touch('A B')
        manifest = self.touch('manifest.json')
        with self.assertRaises(FileExistsError):
            apply_plan(plan_renames(self.root), manifest)
        self.assertTrue((self.root / 'A B').exists())

    def test_failure_restores(self):
        self.touch('A B')
        original = Path.rename
        calls = []
        def rename(src, dst):
            calls.append(dst)
            if len(calls) == 2:
                raise OSError('injected')
            return original(src, dst)
        with patch.object(Path, 'rename', rename):
            with self.assertRaises(OSError):
                apply_plan(plan_renames(self.root))
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ['A B'])

    def test_cli_flags(self):
        self.touch('Folder/IMG Café.TXT')
        args = ('run', str(self.root), '--recursive', '--ascii', '--case', 'upper',
                '--sep', '_', '--replace', 'IMG=Photo', '--json')
        status, output = self.cli(*args)
        self.assertEqual(status, 0)
        self.assertTrue(json.loads(output)['entries'][0]['target'].endswith('PHOTO_CAFE.TXT'))
        self.assertTrue((self.root / 'Folder/IMG Café.TXT').exists())
        manifest = str(self.root / 'undo.json')
        self.assertEqual(self.cli(*args, '--apply', '--manifest', manifest)[0], 0)
        self.assertEqual(self.cli('rollback', manifest)[0], 0)
        self.assertTrue((self.root / 'Folder/PHOTO_CAFE.TXT').exists())
        self.assertEqual(self.cli('rollback', manifest, '--apply')[0], 0)
        self.assertTrue((self.root / 'Folder/IMG Café.TXT').exists())

    def test_cli_errors_and_default_manifest(self):
        self.touch('A B')
        self.assertEqual(self.cli('run', str(self.root), '--replace', 'bad')[0], 1)
        self.assertEqual(self.cli('run', str(self.root), '--apply')[0], 0)
        self.assertTrue((self.root / 'pathclean-manifest.json').exists())


if __name__ == '__main__':
    unittest.main()
