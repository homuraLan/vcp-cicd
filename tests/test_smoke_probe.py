"""The TriviumDB probe runs exactly when the image's own package.json declares triviumdb.

Upstream removed TriviumDB on 2026-12-01. Until the probe learned to read the manifest,
every server image build failed on `Cannot find module 'triviumdb'`.
"""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PROBE = ROOT / 'scripts' / 'smoke-triviumdb.cjs'
# The name the probe has inside the image (scripts/patch-dockerfile.py SMOKE_NAME).
IMAGE_NAME = 'vcp-ci-smoke-triviumdb.cjs'
NODE = shutil.which('node')

# A stand-in with the calls the probe makes. `persist` decides whether data survives
# close + reopen, so both a healthy and a broken store can be shown to the probe.
STAND_IN = r'''
const fs = require('node:fs');
const PERSIST = %s;
class TriviumDB {
    constructor(file) {
        this.file = file;
        this.rows = PERSIST && fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, 'utf8')) : [];
    }
    insert(vector, payload) { this.rows.push({ id: this.rows.length + 1, vector, payload }); return this.rows.length; }
    indexText() {}
    buildTextIndex() {}
    nearest(vector, k) {
        const score = row => row.vector.reduce((sum, value, i) => sum + value * vector[i], 0);
        return [...this.rows].sort((a, b) => score(b) - score(a)).slice(0, k)
            .map(row => ({ id: row.id, payload: row.payload }));
    }
    search(vector, k) { return this.nearest(vector, k); }
    searchHybrid(vector, text, k) { return this.nearest(vector, k); }
    flush() { fs.writeFileSync(this.file, JSON.stringify(this.rows)); }
    close() {}
}
module.exports = { TriviumDB };
'''


@unittest.skipUnless(NODE, 'node is not installed')
class SmokeProbeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = Path(self.temp.name) / 'app'
        self.app.mkdir()
        shutil.copyfile(PROBE, self.app / IMAGE_NAME)

    def manifest(self, **sections):
        (self.app / 'package.json').write_text(json.dumps({'name': 'vcptoolbox', **sections}), encoding='utf-8')

    def stand_in(self, persist):
        module = self.app / 'node_modules' / 'triviumdb'
        module.mkdir(parents=True)
        (module / 'index.js').write_text(STAND_IN % ('true' if persist else 'false'), encoding='utf-8')

    def run_probe(self):
        return subprocess.run([NODE, IMAGE_NAME], cwd=self.app, capture_output=True, text=True, timeout=60)

    def test_revision_without_triviumdb_builds_and_says_the_probe_was_skipped(self):
        self.manifest(dependencies={'express': '^5.0.0'})
        result = self.run_probe()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('not a dependency of this upstream revision', result.stdout)
        self.assertIn('skipped', result.stdout)
        self.assertNotIn('smoke passed', result.stdout)

    def test_skip_does_not_depend_on_what_happens_to_be_installed(self):
        # Decided by the manifest alone: a leftover module directory is not probed.
        self.manifest(dependencies={'express': '^5.0.0'})
        self.stand_in(persist=False)
        result = self.run_probe()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('skipped', result.stdout)

    def test_declared_dependency_that_cannot_be_loaded_fails_the_build(self):
        for section in ('dependencies', 'optionalDependencies'):
            with self.subTest(section=section):
                self.manifest(**{section: {'triviumdb': '^0.9.3'}})
                result = self.run_probe()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Cannot find module 'triviumdb'", result.stderr)
                self.assertNotIn('skipped', result.stdout)

    def test_declared_dependency_is_exercised_through_close_and_reopen(self):
        self.manifest(dependencies={'triviumdb': '^0.9.3'})
        self.stand_in(persist=True)
        result = self.run_probe()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('TriviumDB native smoke passed', result.stdout)

    def test_store_that_forgets_after_reopen_fails_the_build(self):
        self.manifest(dependencies={'triviumdb': '^0.9.3'})
        self.stand_in(persist=False)
        result = self.run_probe()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('reopened', result.stderr)

    def test_unreadable_manifest_fails_instead_of_guessing(self):
        result = self.run_probe()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('package.json', result.stderr)
        (self.app / 'package.json').write_text('{ not json', encoding='utf-8')
        self.assertNotEqual(self.run_probe().returncode, 0)


if __name__ == '__main__':
    unittest.main()
