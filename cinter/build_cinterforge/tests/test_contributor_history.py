"""Regression tests for read-only contributor inspection and its shared cache."""
from __future__ import annotations

import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[1] / 'creativeSuite/shared/source'
sys.path.insert(0, str(SOURCE))
from contributor_history import collect  # noqa: E402


class ContributorHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.git('init', '-q')
        self.git('config', 'commit.gpgsign', 'false')
        self.git('config', 'user.name', 'Test User')
        self.git('config', 'user.email', 'test@example.com')

    def git(self, *args):
        return subprocess.run(['git', '-C', str(self.repo), *args], check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, name, email, text):
        self.git('config', 'user.name', name)
        self.git('config', 'user.email', email)
        path = self.repo / 'contributions.txt'
        with path.open('a', encoding='utf-8') as stream:
            stream.write(text + '\n')
        self.git('add', 'contributions.txt')
        self.git('commit', '-qm', text)

    def rows(self, app):
        with (self.root / 'Inspection' / 'Sources' / app / 'Contributors.csv').open(newline='') as f:
            return list(csv.DictReader(f))

    def run_inspect(self, app='audio'):
        return collect([self.repo], self.root / 'Inspection' / 'Sources' / app)

    def test_duplicate_emails_are_summed_with_aliases(self):
        self.commit('Alice Example', 'old@example.org', 'a')
        self.commit('ALICE   EXAMPLE', 'new@example.org', 'b')
        self.commit('Bob Example', 'bob@example.org', 'c')
        result = self.run_inspect()
        self.assertEqual(result['contributors'], 2)
        alice = next(row for row in self.rows('audio') if row['contributor'].casefold() == 'alice example')
        self.assertEqual(int(alice['commits']), 2)
        self.assertEqual(int(alice['lines_added']), 2)
        self.assertEqual(alice['emails'], 'new@example.org; old@example.org')
        self.assertEqual(len(result['identities']), 2)

    def test_global_cache_is_reused_between_applications(self):
        self.commit('Alice Example', 'a@example.org', 'a')
        first = self.run_inspect('audio')
        second = self.run_inspect('photo')
        self.assertEqual(first['repositories'][0]['status'], 'inspected')
        self.assertEqual(second['repositories'][0]['status'], 'cached')
        self.assertEqual(self.rows('audio'), self.rows('photo'))
        self.assertEqual(len(list((self.root / 'Inspection' / 'Sources' / 'ContributorsCache').glob('*.json'))), 1)

    def test_incremental_fast_forward_preserves_old_counts(self):
        self.commit('Alice Example', 'a@example.org', 'a')
        self.run_inspect()
        self.commit('Alice Example', 'another@example.org', 'b')
        result = self.run_inspect()
        self.assertEqual(result['repositories'][0]['status'], 'incremental')
        self.assertEqual(result['statistics'][0]['total_commits'], 2)
        self.assertEqual(result['contributors'], 1)
        self.assertEqual(int(self.rows('audio')[0]['commits']), 2)
        self.assertEqual(int(self.rows('audio')[0]['lines_changed']), 2)
        self.assertEqual(self.run_inspect()['repositories'][0]['status'], 'cached')

    def test_rewritten_history_forces_full_rescan(self):
        self.commit('Alice Example', 'a@example.org', 'a')
        base = self.git('rev-parse', 'HEAD')
        self.commit('Bob Example', 'b@example.org', 'b')
        self.run_inspect()
        self.git('reset', '--hard', base)
        result = self.run_inspect()
        self.assertEqual(result['repositories'][0]['status'], 'inspected')
        self.assertEqual(result['statistics'][0]['total_commits'], 1)
        self.assertEqual(result['contributors'], 1)

    def test_mailmap_change_rechecks_identity(self):
        self.commit('Alice Example', 'a@example.org', 'a')
        self.commit('Different Name', 'b@example.org', 'b')
        self.run_inspect()
        self.assertEqual(len(self.rows('audio')), 2)
        (self.repo / '.mailmap').write_text('Alice Example <a@example.org> Different Name <b@example.org>\n')
        result = self.run_inspect()
        self.assertEqual(result['repositories'][0]['status'], 'inspected')
        self.assertEqual(result['contributors'], 1)
        self.assertEqual(int(self.rows('audio')[0]['commits']), 2)

    def test_same_email_connects_different_display_names(self):
        self.commit('Alice Example', 'a@example.org', 'a')
        self.commit('Alice E.', 'a@example.org', 'b')
        self.assertEqual(self.run_inspect()['contributors'], 1)


if __name__ == '__main__':
    unittest.main()
