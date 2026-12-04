import subprocess
import tempfile
import unittest
from pathlib import Path

from test_campaign import engine


class SourceIntegrityTests(unittest.TestCase):
    def test_source_check_never_executes_local_clean_filter(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve() / 'repo'
            root.mkdir()
            def git(*args):
                return subprocess.run(['git', '-C', str(root), *args], check=True,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            git('init', '-q')
            git('config', 'user.name', 'Synthetic Test')
            git('config', 'user.email', 'synthetic@example.invalid')
            (root / '.gitattributes').write_text('source.txt filter=host-execution\n')
            (root / 'source.txt').write_text('approved\n')
            git('add', '.')
            git('commit', '-qm', 'synthetic')
            marker = root.parent / 'filter-ran'
            script = root.parent / 'clean-filter'
            script.write_text('#!/bin/sh\ntouch "' + str(marker) + '"\ncat\n')
            script.chmod(0o700)
            git('config', 'filter.host-execution.clean', str(script))
            (root / 'source.txt').write_text('modified\n')
            with self.assertRaises(ValueError):
                engine()['campaign_source_candidate'](root)
            self.assertFalse(marker.exists(), 'source verification ran a Git filter')

    def test_source_check_never_executes_local_fsmonitor_hook(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve() / 'repo'
            root.mkdir()
            def git(*args):
                subprocess.run(['git', '-C', str(root), *args], check=True,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            git('init', '-q')
            git('config', 'user.name', 'Synthetic Test')
            git('config', 'user.email', 'synthetic@example.invalid')
            (root / 'source.txt').write_text('approved\n')
            git('add', 'source.txt')
            git('commit', '-qm', 'synthetic')
            marker = root.parent / 'hook-ran'
            hook = root.parent / 'monitor'
            hook.write_text('#!/bin/sh\ntouch "' + str(marker) + '"\nprintf "2\\n"\n')
            hook.chmod(0o700)
            git('config', 'core.fsmonitor', str(hook))
            engine()['campaign_source_candidate'](root)
            self.assertFalse(marker.exists(), 'source verification ran a Git hook')

    def test_index_flags_cannot_hide_modified_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            def git(*args):
                return subprocess.run(['git', '-C', str(root), *args], check=True,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            git('init', '-q')
            git('config', 'user.name', 'Synthetic Test')
            git('config', 'user.email', 'synthetic@example.invalid')
            source = root / 'source.txt'
            source.write_text('approved\n')
            git('add', 'source.txt')
            git('commit', '-qm', 'synthetic')
            api = engine()
            api['campaign_source_candidate'](root)
            for flag, clear in (('--assume-unchanged', '--no-assume-unchanged'),
                                ('--skip-worktree', '--no-skip-worktree')):
                git('update-index', flag, 'source.txt')
                source.write_text('changed\n')
                self.assertEqual(git('status', '--porcelain').stdout, b'')
                with self.assertRaises(ValueError):
                    api['campaign_source_candidate'](root)
                source.write_text('approved\n')
                git('update-index', clear, 'source.txt')

            source.write_text('staged change\n')
            git('add', 'source.txt')
            with self.assertRaises(ValueError):
                api['campaign_source_candidate'](root)
