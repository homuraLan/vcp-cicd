import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts' / 'patch-dockerfile.py'
spec = importlib.util.spec_from_file_location('patch_dockerfile', SCRIPT)
patch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(patch)
FIXTURES = ROOT / 'tests' / 'fixtures'
UPSTREAM = (FIXTURES / 'Dockerfile.85728b72').read_text(encoding='utf-8')
# Upstream revisions the patch must keep working on: (fixture, runtime stage line).
#   85728b72  2026-10: Node 20, depends on triviumdb
#   25887528  2026-12: Node 22, triviumdb removed upstream (29ae7003, cold knowledge moves into Vexus)
REVISIONS = [
    ('Dockerfile.85728b72', 'FROM node:20-alpine\n'),
    ('Dockerfile.25887528', 'FROM node:22-alpine\n'),
]
PROBE_RUN = 'RUN node ./vcp-ci-smoke-triviumdb.cjs'


def runtime_stage(name, stage_line):
    text = (FIXTURES / name).read_text(encoding='utf-8')
    build, runtime = patch.patch_dockerfile(text).split(stage_line, 1)
    return build, runtime


class DockerfilePatchTests(unittest.TestCase):
    def test_runtime_check_runs_after_native_dependencies_are_copied(self):
        for name, stage_line in REVISIONS:
            with self.subTest(revision=name):
                build, runtime = runtime_stage(name, stage_line)
                self.assertIn('  gcompat \\\n', build)
                self.assertIn('  gcompat \\\n', runtime)
                self.assertLess(runtime.index('COPY --from=build /usr/src/app/node_modules'),
                                runtime.index(PROBE_RUN))
                self.assertIn('COPY --from=build /usr/src/app/vcp-ci-smoke-triviumdb.cjs', runtime)
                self.assertIn(patch.MARKER, build)

    def test_probe_runs_where_it_can_read_the_application_manifest(self):
        # The probe decides from the image's own package.json whether there is a
        # TriviumDB to exercise, so that file must be in the runtime stage before it runs,
        # and the probe must sit in the application root next to it.
        for name, stage_line in REVISIONS:
            with self.subTest(revision=name):
                _, runtime = runtime_stage(name, stage_line)
                self.assertLess(runtime.index('WORKDIR /usr/src/app\n'), runtime.index(PROBE_RUN))
                self.assertLess(runtime.index('COPY --from=build /usr/src/app/package*.json ./\n'),
                                runtime.index(PROBE_RUN))
                self.assertIn('COPY --from=build /usr/src/app/vcp-ci-smoke-triviumdb.cjs ./vcp-ci-smoke-triviumdb.cjs\n',
                              runtime)

    def test_musl_loader_name_aliases_gnu_addon_before_smoke(self):
        for name, stage_line in REVISIONS:
            with self.subTest(revision=name):
                _, runtime = runtime_stage(name, stage_line)
                link = runtime.index('m="${f%-gnu.node}-musl.node"')
                self.assertLess(runtime.index('COPY --from=build /usr/src/app/node_modules'), link)
                self.assertLess(link, runtime.index(PROBE_RUN))
                self.assertIn('[ -e "$m" ] || ln -s "$(basename "$f")" "$m"', runtime)
                # A revision without triviumdb has no addon to alias; the loop must pass over it.
                self.assertIn('[ -e "$f" ] || continue', runtime)

    def test_repeated_patch_is_identical(self):
        for name, _ in REVISIONS:
            with self.subTest(revision=name):
                once = patch.patch_dockerfile((FIXTURES / name).read_text(encoding='utf-8'))
                self.assertEqual(patch.patch_dockerfile(once), once)

    def test_existing_plugin_patch_still_gets_runtime_fix(self):
        anchor = '\n# 查找所有插件目录下的 requirements.txt'
        older_patch = UPSTREAM.replace(anchor, '\n' + patch.BLOCK + anchor, 1)
        updated = patch.patch_dockerfile(older_patch)
        self.assertEqual(updated.count(patch.MARKER), 1)
        self.assertEqual(updated.count(patch.SMOKE_MARKER), 1)
        self.assertEqual(updated.count('  gcompat \\\n'), 2)

    def test_upstream_stage_changes_require_review(self):
        with self.assertRaises(ValueError):
            patch.patch_dockerfile(UPSTREAM.replace('node:20-alpine', 'node:20-bookworm'))
        with self.assertRaises(ValueError):
            patch.patch_dockerfile(UPSTREAM.replace('COPY --from=build /usr/src/app/AdminPanel-Vue/dist ./AdminPanel-Vue/dist',
                                                   'COPY --from=build /another/dist ./dist'))

    def test_cli_stages_reviewed_probe_in_upstream_build_context(self):
        for name, _ in REVISIONS:
            with self.subTest(revision=name), tempfile.TemporaryDirectory() as folder:
                target = Path(folder) / 'Dockerfile'
                source = (FIXTURES / name).read_text(encoding='utf-8')
                target.write_bytes(source.replace('\n', '\r\n').encode('utf-8'))
                command = [sys.executable, str(SCRIPT), str(target)]
                first = subprocess.run(command, capture_output=True, check=True)
                self.assertNotIn(b'\r\n', target.read_bytes())
                probe = target.with_name(patch.SMOKE_NAME)
                self.assertEqual(probe.read_bytes(), patch.SMOKE_SOURCE.read_bytes().replace(b'\r\n', b'\n'))
                saved = target.read_bytes()
                subprocess.run(command, capture_output=True, check=True)
                self.assertEqual(target.read_bytes(), saved)
                self.assertEqual(first.returncode, 0)


if __name__ == '__main__':
    unittest.main()
