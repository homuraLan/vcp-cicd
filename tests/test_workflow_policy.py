"""Policy checks for the GitHub Actions workflows."""
from pathlib import Path
import unittest

try:
    import yaml
except ImportError:  # pragma: no cover - PyYAML ships with the GitHub ubuntu images
    yaml = None

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


def load(name):
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


@unittest.skipUnless(yaml, "PyYAML is not installed")
class WorkflowPolicyTests(unittest.TestCase):
    def test_desktop_update_failure_does_not_fail_the_build(self):
        job = load("vcp-build-release.yml")["jobs"]["deploy-chat"]
        self.assertIs(job.get("continue-on-error"), True)
        notices = [s for s in job["steps"] if str(s.get("if", "")).strip() == "failure()"]
        self.assertEqual(len(notices), 1, "a failed client update must leave a visible warning")
        self.assertIn("::warning", notices[0]["run"])

    def test_deploys_follow_what_was_built_not_what_was_due(self):
        # A component can be due (upstream moved) and still fail to build. The release then
        # has nothing for it: the image tag was never pushed, the installer is not attached.
        jobs = load("vcp-build-release.yml")["jobs"]
        release = jobs["release"]
        for component, deploy in (("backend", "deploy-server"), ("desktop", "deploy-chat")):
            with self.subTest(component=component):
                self.assertIn(component, release["needs"])
                built = release["outputs"][f"{component}_built"]
                self.assertIn(f"needs.{component}.result == 'success'", built)
                self.assertNotIn("needs.detect", built)
                self.assertIn("release", jobs[deploy]["needs"])
                condition = jobs[deploy]["if"]
                self.assertIn(f"needs.release.outputs.{component}_built == 'true'", condition)
                self.assertNotIn("needs.detect", condition)

    def test_manual_chat_sync_does_not_touch_the_server(self):
        flow = load("vcp-deploy-sync.yml")
        triggers = flow.get("on", flow.get(True))  # PyYAML reads the bare key `on` as True
        target = triggers["workflow_dispatch"]["inputs"]["target"]
        self.assertEqual(target["default"], "all")
        self.assertEqual(set(target["options"]), {"all", "server", "chat"})
        self.assertIn("inputs.target != 'chat'", flow["jobs"]["sync-server"]["if"])
        self.assertIn("inputs.target != 'server'", flow["jobs"]["sync-chat"]["if"])

    def test_windows_powershell_blocks_are_ascii(self):
        # PowerShell 5.1 on the self-hosted runner reads run blocks in the system
        # code page (GBK); non-ASCII text there breaks quoting at run time.
        for name in ("vcp-build-release.yml", "vcp-deploy-sync.yml"):
            for job_id, job in load(name)["jobs"].items():
                for step in job.get("steps", []):
                    if step.get("shell") == "powershell" and "run" in step:
                        with self.subTest(workflow=name, job=job_id, step=step.get("name")):
                            step["run"].encode("ascii")


if __name__ == "__main__":
    unittest.main()
