"""The desktop build installs the sharp Windows binary in the version sharp itself declares.

The step used to run `npm install --no-save @img/sharp-win32-x64` without a version. When
sharp 0.35.6 was published (2026-11-28) while upstream's lock file still pinned 0.35.5, the
project root received 0.35.6 next to the 0.35.5 that sharp really depends on, upstream's
packaging check listed a file that electron-builder does not package, and every desktop
build failed with "Packaged runtime is missing closure entry".

The step's script is taken from the workflow and run by PowerShell against a small project
tree with a stand-in for npm, so the test follows the workflow text itself.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

try:
    import yaml
except ImportError:  # pragma: no cover - PyYAML ships with the GitHub ubuntu images
    yaml = None

WORKFLOW = Path(__file__).resolve().parents[1] / '.github' / 'workflows' / 'vcp-build-release.yml'
STEP = '修正原生模块编译环境'
PACKAGE = '@img/sharp-win32-x64'
PWSH = shutil.which('pwsh')

# What GitHub Actions puts around a `shell: pwsh` script, plus a stand-in for npm.
# The stand-in writes the package it was asked for; FAKE_NPM_LATEST is what an install
# without a version would get, FAKE_NPM_GIVES forces another version, FAKE_NPM_FAIL fails.
HARNESS = r'''
$ErrorActionPreference = 'stop'
function npm {
    Add-Content -LiteralPath $env:FAKE_NPM_LOG -Value ($args -join ' ')
    if ($env:FAKE_NPM_FAIL -eq '1') { $global:LASTEXITCODE = 1; return }
    $name = [string]$args[-1]
    $version = $env:FAKE_NPM_LATEST
    if ($name -match '^(@[^@]+)@(.+)$') { $name = $Matches[1]; $version = $Matches[2] }
    if ($env:FAKE_NPM_GIVES) { $version = $env:FAKE_NPM_GIVES }
    $dir = "node_modules/$name"
    if (Test-Path $dir) { Remove-Item $dir -Recurse -Force }
    New-Item -ItemType Directory -Force -Path "$dir/lib" | Out-Null
    Set-Content -LiteralPath "$dir/package.json" -Value (@{ name = $name; version = $version } | ConvertTo-Json)
    Set-Content -LiteralPath "$dir/lib/sharp-win32-x64-$version.node" -Value 'binary'
    $global:LASTEXITCODE = 0
}
__STEP__
if ((Test-Path -LiteralPath variable:\LASTEXITCODE)) { exit $LASTEXITCODE }
'''


def step_script():
    flow = yaml.safe_load(WORKFLOW.read_text(encoding='utf-8'))
    steps = [s for s in flow['jobs']['desktop']['steps'] if s.get('name') == STEP]
    assert len(steps) == 1 and steps[0].get('shell') == 'pwsh', 'the desktop step was renamed or changed shell'
    return steps[0]['run']


@unittest.skipUnless(yaml, 'PyYAML is not installed')
class SharpStepTextTests(unittest.TestCase):
    def test_every_install_of_the_platform_binary_names_a_version(self):
        installs = [line.strip() for line in step_script().splitlines()
                    if line.strip().startswith('npm install')]
        self.assertTrue(installs, 'the step no longer installs anything; review this test')
        for line in installs:
            with self.subTest(line=line):
                self.assertIn('@${want}', line)
                self.assertNotRegex(line, r'sharp-win32-x64(\s|"|$)')


@unittest.skipUnless(yaml and PWSH, 'PyYAML or PowerShell (pwsh) is not installed')
class SharpStepTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.project = self.root / 'src'
        (self.project / 'node_modules').mkdir(parents=True)
        self.log = self.root / 'npm-calls.txt'
        self.harness = self.root / 'step.ps1'
        self.harness.write_text(HARNESS.replace('__STEP__', step_script()), encoding='utf-8')

    def sharp(self, version='0.35.5', binary='0.35.5'):
        folder = self.project / 'node_modules' / 'sharp'
        folder.mkdir(parents=True)
        manifest = {'name': 'sharp', 'version': version}
        if binary:
            manifest['optionalDependencies'] = {PACKAGE: binary, '@img/sharp-linux-x64': binary}
        (folder / 'package.json').write_text(json.dumps(manifest), encoding='utf-8')

    def binary(self, version, with_node_file=True):
        folder = self.project / 'node_modules' / PACKAGE
        (folder / 'lib').mkdir(parents=True)
        (folder / 'package.json').write_text(json.dumps({'name': PACKAGE, 'version': version}), encoding='utf-8')
        if with_node_file:
            (folder / 'lib' / f'sharp-win32-x64-{version}.node').write_text('binary')

    def installed(self):
        manifest = self.project / 'node_modules' / PACKAGE / 'package.json'
        return json.loads(manifest.read_text(encoding='utf-8-sig'))['version'] if manifest.exists() else None

    def calls(self):
        return self.log.read_text(encoding='utf-8-sig').split('\n')[:-1] if self.log.exists() else []

    def run_step(self, **fake):
        env = dict(os.environ, FAKE_NPM_LOG=str(self.log), FAKE_NPM_LATEST='0.35.6')
        env.setdefault('DOTNET_SYSTEM_GLOBALIZATION_INVARIANT', '1')  # PowerShell without ICU
        env.update(fake)
        return subprocess.run([PWSH, '-NoLogo', '-NoProfile', '-NonInteractive', '-File', str(self.harness)],
                              cwd=self.project, env=env, capture_output=True, text=True, encoding='utf-8',
                              errors='replace', timeout=120)

    def test_missing_binary_is_installed_in_the_version_sharp_declares(self):
        # npm's newest is 0.35.6; the installed sharp 0.35.5 wants 0.35.5.
        self.sharp()
        result = self.run_step()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.calls(), [f'install --no-save {PACKAGE}@0.35.5'])
        self.assertEqual(self.installed(), '0.35.5')

    def test_binary_of_another_version_is_replaced(self):
        self.sharp()
        self.binary('0.35.6')
        result = self.run_step()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.calls(), [f'install --no-save {PACKAGE}@0.35.5'])
        self.assertEqual(self.installed(), '0.35.5')

    def test_matching_binary_is_left_alone(self):
        self.sharp()
        self.binary('0.35.5')
        result = self.run_step()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.calls(), [])

    def test_follows_sharp_when_upstream_moves_to_a_newer_one(self):
        self.sharp(version='0.36.0', binary='0.36.0')
        result = self.run_step()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.installed(), '0.36.0')

    def test_project_without_sharp_is_untouched(self):
        result = self.run_step()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.calls(), [])

    def test_build_stops_here_when_the_binary_cannot_be_made_to_match(self):
        cases = {
            'sharp declares no Windows binary': (dict(binary=None), {}, None),
            'npm fails': ({}, {'FAKE_NPM_FAIL': '1'}, None),
            'npm leaves another version': ({}, {'FAKE_NPM_GIVES': '0.35.6'}, None),
            'binary package has no .node file': ({}, {}, '0.35.5'),
        }
        for name, (sharp, fake, empty_binary) in cases.items():
            with self.subTest(case=name):
                shutil.rmtree(self.project / 'node_modules')
                (self.project / 'node_modules').mkdir()
                self.log.unlink(missing_ok=True)
                self.sharp(**sharp)
                if empty_binary:
                    self.binary(empty_binary, with_node_file=False)
                result = self.run_step(**fake)
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_spectre_requirement_is_still_switched_off_for_node_pty(self):
        gyp = self.project / 'node_modules' / 'node-pty' / 'binding.gyp'
        gyp.parent.mkdir(parents=True)
        gyp.write_text("{ 'msvs_configuration_attributes': { 'SpectreMitigation': 'Spectre' } }", encoding='utf-8')
        result = self.run_step()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("'SpectreMitigation': 'false'", gyp.read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
