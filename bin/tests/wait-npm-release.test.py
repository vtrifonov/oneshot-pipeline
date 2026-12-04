"""wait-npm-release against a stub `npm` on PATH that serves a fixture registry and logs every call."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

BIN = Path(__file__).resolve().parents[1]

STUB = '''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open(os.environ["NPM_LOG"], "a") as log:
    log.write(" ".join(args) + "\\n")
registry = json.load(open(os.environ["NPM_REGISTRY"]))
if os.environ.get("NPM_FAIL"):
    sys.stderr.write("npm error code ENOBUFS\\n")
    sys.exit(1)
spec, field = args[1], args[2]
name, _, version = spec.rpartition("@") if spec.count("@") > (1 if spec.startswith("@") else 0) else (spec, "", "")
times = registry.get(name)
if times is None:
    sys.stderr.write("npm error code E404\\nnpm error 404 Not Found\\n")
    sys.exit(1)
if version and version not in times:
    sys.stderr.write(f"npm error code E404\\nnpm error 404 No match found for version {version}\\n")
    sys.exit(1)
if field == "version":
    print(version)
elif field == "versions":
    print(json.dumps(list(times)))
elif field == f"time[{version}]":
    print(times[version])
else:
    sys.stderr.write(f"stub npm: unhandled {args}\\n")
    sys.exit(99)
'''


class WaitNpmReleaseTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        (root / "bin").mkdir()
        stub = root / "bin" / "npm"
        stub.write_text(STUB)
        stub.chmod(0o755)
        self.registry = root / "registry.json"
        self.log = root / "npm.log"
        self.log.touch()
        self.publish({
            "1.0.0": "2026-12-01T10:00:00.000Z",
            "1.1.0-beta.1": "2026-12-03T20:42:00.000Z",
            "1.1.0-beta.2": "2026-12-04T00:36:00.000Z",
        })
        self.env = {**os.environ, "PATH": f"{root / 'bin'}:{os.environ['PATH']}",
                    "NPM_LOG": str(self.log), "NPM_REGISTRY": str(self.registry)}

    def tearDown(self):
        self.temporary.cleanup()

    def publish(self, times):
        self.registry.write_text(json.dumps({"@acme/contracts": times}))

    def run_tool(self, *args, env=None):
        return subprocess.run([str(BIN / "wait-npm-release"), "@acme/contracts", *args, "--interval", "0",
                               "--timeout", "0"], env=env or self.env, text=True, capture_output=True)

    def calls(self):
        return self.log.read_text().splitlines()

    def test_exact_version_published_prints_it(self):
        result = self.run_tool("--version", "1.0.0")
        self.assertEqual((result.returncode, result.stdout), (0, "1.0.0\n"), result.stderr)

    def test_exact_version_not_yet_published_times_out(self):
        result = self.run_tool("--version", "1.1.0")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("TIMEOUT", result.stderr)

    def test_after_skips_prereleases_and_older_releases(self):
        self.assertEqual(self.run_tool("--after", "2026-12-03T20:00:00Z").returncode, 2)
        self.publish({
            "1.0.0": "2026-12-01T10:00:00.000Z",
            "1.1.0-beta.1": "2026-12-03T20:42:00.000Z",
            "1.1.0": "2026-12-04T08:03:00.000Z",
            "1.2.0": "2026-12-04T09:00:00.000Z",
        })
        result = self.run_tool("--after", "2026-12-03T20:00:00Z")
        self.assertEqual((result.returncode, result.stdout), (0, "1.1.0\n"), result.stderr)

    def test_after_never_reads_the_dist_tag_or_the_whole_time_map(self):
        self.run_tool("--after", "2026-12-03T20:00:00Z")
        self.run_tool("--version", "1.0.0")
        for call in self.calls():
            self.assertNotIn("latest", call)
            self.assertNotRegex(call, r"(^| )time($| )")
            self.assertNotRegex(call, r"dist-tags")
        self.assertNotIn("view @acme/contracts@1.1.0-beta.1 time[1.1.0-beta.1]", self.calls())

    def test_a_failing_npm_call_is_an_error_not_a_wait(self):
        result = self.run_tool("--after", "2026-12-03T20:00:00Z", env={**self.env, "NPM_FAIL": "1"})
        self.assertEqual(result.returncode, 1)
        self.assertIn("ENOBUFS", result.stderr)
        result = self.run_tool("--version", "1.0.0", env={**self.env, "NPM_FAIL": "1"})
        self.assertEqual(result.returncode, 1)

    def test_an_unknown_package_is_an_error(self):
        result = subprocess.run([str(BIN / "wait-npm-release"), "@acme/missing", "--version", "1.0.0",
                                 "--interval", "0", "--timeout", "0"], env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("E404", result.stderr)

    def test_usage(self):
        result = subprocess.run([str(BIN / "wait-npm-release"), "@acme/contracts"], env=self.env, text=True,
                                capture_output=True)
        self.assertEqual(result.returncode, 64)
        result = self.run_tool("--after", "yesterday")
        self.assertEqual(result.returncode, 64)


if __name__ == "__main__":
    unittest.main()
