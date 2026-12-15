"""Offline regression harness: substitutions affect only a private script copy."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).with_name("dexter_bootstrap.sh")
PIN = "fdf98aad59d6fb99a0fc42a0392956bd7f246793003c1789b798f20e38b8ae75"


class BootstrapTests(unittest.TestCase):
    def run_bootstrap(self, scenario, partial=None, setup=None):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            root = base / "root"
            downloads = root / "bootstrap/downloads"
            downloads.mkdir(parents=True)
            archive = downloads / (hashlib.sha256(b"trusted").hexdigest() + ".partial")
            if partial is not None:
                archive.write_bytes(partial)
            if setup:
                setup(root, archive)
            fake = base / "fake.py"
            fake.write_text('''#!/usr/bin/env python3
import json, os, pathlib, signal, sys
base = pathlib.Path(__file__).parent
args = sys.argv[1:]
with (base / "calls").open("a") as f: f.write(json.dumps(args) + "\\n")
scenario = os.environ["SCENARIO"]
if args and args[0] == "-I": sys.exit(1)
if "--output" not in args: sys.exit(0)
n = sum("--output" in json.loads(x) for x in (base / "calls").read_text().splitlines())
out = pathlib.Path(args[args.index("--output") + 1])
headers = pathlib.Path(args[args.index("--dump-header") + 1])
status, code = 200, 0
if scenario == "404": status, code = 404, 22
elif scenario == "network": status, code = 0, 7
elif scenario == "disk": status, code = 0, 23
elif scenario == "timeout": status, code = 0, 28
elif scenario == "tls": status, code = 0, 60
elif scenario == "disconnect" and n == 1:
 out.write_bytes(b"tru")
 status, code = 200, 18
elif scenario == "cancel":
 out.write_bytes(b"valid partial")
 os.kill(os.getppid(), signal.SIGTERM)
 sys.exit(143)
elif scenario == "range" and n == 1: status, code = 200, 33
elif scenario == "416": status, code = 416, 22
elif scenario == "retry" and n == 1: status, code = 429, 22
else: out.write_bytes(b"bad" if scenario == "checksum" else b"trusted")
headers.write_text("HTTP/2 %s\\r\\nRetry-After: 999999999999999999999\\r\\n\\r\\n" % status)
print(status, end="")
sys.exit(code)
''')
            fake.chmod(0o700)
            source = SCRIPT.read_text().replace(PIN, hashlib.sha256(b"trusted").hexdigest())
            source = source.replace("[ \"$(/usr/bin/uname -s)\" = 'Darwin' ] && [ \"$(/usr/bin/uname -m)\" = 'arm64' ]", "true")
            source = source.replace("command -v python3", "command -v __missing_python3")
            source = source.replace("/usr/bin/curl", str(fake))
            source = source.replace("/bin/sleep", "/usr/bin/true")
            # Keep extraction entirely offline; a fake archive must never reach real tar.
            source = source.replace('/usr/bin/tar -xzf "$archive" -C "$work/extracted"', 'exit 0')
            (base / "dexter_runtime.py").write_text("")
            script = base / "bootstrap.sh"
            script.write_text(source)
            result = subprocess.run(["/bin/sh", str(script), "--root", str(root), "install"],
                                    env=dict(os.environ, SCENARIO=scenario), capture_output=True, text=True, timeout=10)
            events = [json.loads(line) for line in result.stdout.splitlines()]
            calls = [json.loads(x) for x in (base / "calls").read_text().splitlines()] if (base / "calls").exists() else []
            self.assertEqual(list((root / "bootstrap").glob("download.*")), [])
            return result, events, [x for x in calls if "--output" in x], archive.read_bytes() if archive.is_file() else None

    def test_syntax(self):
        subprocess.run(["/bin/sh", "-n", str(SCRIPT)], check=True)

    def test_permanent_http(self):
        result, events, calls, partial = self.run_bootstrap("404", b"keep")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(events[-1]["errorCode"], "http")
        self.assertEqual(events[-1]["httpStatus"], 404)
        self.assertEqual(partial, b"keep")

    def test_transport_bound(self):
        _, events, calls, _ = self.run_bootstrap("network")
        self.assertEqual(len(calls), 6)
        self.assertEqual(events[-1]["errorCode"], "exhausted")
        self.assertEqual(events[-1]["download"]["attempt"], 6)

    def test_checksum_retry(self):
        _, events, calls, partial = self.run_bootstrap("checksum")
        self.assertEqual(len(calls), 2)
        self.assertEqual(events[-1]["errorCode"], "checksum")
        self.assertIsNone(partial)

    def test_resume_ignored_range(self):
        result, _, calls, partial = self.run_bootstrap("range", b"old")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(calls), 2)
        self.assertIn("--continue-at", calls[0])
        self.assertEqual(calls[1][calls[1].index("--continue-at") + 1], "-")
        self.assertEqual(partial, b"trusted")

    def test_verified_reuse(self):
        result, _, calls, _ = self.run_bootstrap("416", b"trusted")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, [])

    def test_disk(self):
        _, events, calls, partial = self.run_bootstrap("disk", b"keep")
        self.assertEqual(len(calls), 1)
        self.assertEqual(events[-1]["errorCode"], "disk")
        self.assertEqual(partial, b"keep")

    def test_cancel_retains(self):
        _, events, calls, partial = self.run_bootstrap("cancel")
        self.assertEqual(len(calls), 1)
        self.assertEqual(events[-1]["errorCode"], "cancelled")
        self.assertEqual(partial, b"valid partial")

    def test_retry_after_bounded(self):
        result, events, calls, _ = self.run_bootstrap("retry")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(e["download"]["retryAfterMs"] <= 30000 for e in events if "download" in e))

    def test_symlink_partial(self):
        def setup(root, archive):
            target = root / "outside"
            target.write_bytes(b"untouched")
            archive.symlink_to(target)
        _, events, calls, partial = self.run_bootstrap("404", setup=setup)
        self.assertEqual(events[-1]["errorCode"], "disk")
        self.assertEqual(calls, [])
        self.assertEqual(partial, b"untouched")

    def test_disconnect_resume(self):
        result, _, calls, partial = self.run_bootstrap("disconnect")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(calls), 2)
        self.assertEqual(partial, b"trusted")

    def test_416_resets_once(self):
        _, events, calls, partial = self.run_bootstrap("416", b"incomplete")
        self.assertEqual(len(calls), 2)
        self.assertEqual(events[-1]["errorCode"], "http")
        self.assertIsNone(partial)

    def test_timeout_budget(self):
        _, events, calls, _ = self.run_bootstrap("timeout", b"keep")
        self.assertEqual(len(calls), 6)
        self.assertEqual(events[-1]["errorCode"], "exhausted")

    def test_tls_failure_retains(self):
        _, events, calls, partial = self.run_bootstrap("tls", b"keep")
        self.assertEqual(len(calls), 1)
        self.assertEqual(events[-1]["errorCode"], "network")
        self.assertEqual(partial, b"keep")

    def test_symlink_directory(self):
        def setup(root, archive):
            archive.parent.rmdir()
            archive.parent.symlink_to(root, target_is_directory=True)
        _, events, calls, _ = self.run_bootstrap("404", setup=setup)
        self.assertEqual(events[-1]["errorCode"], "disk")
        self.assertEqual(calls, [])

    def test_malformed_existing_runtime(self):
        def setup(root, archive):
            (root / "bootstrap/cpython-3.13.12-20260211").mkdir()
        _, events, calls, _ = self.run_bootstrap("404", setup=setup)
        self.assertEqual(events[-1]["errorCode"], "disk")
        self.assertIn("repair", events[-1]["error"])
        self.assertEqual(calls, [])

    def test_security_flags(self):
        _, _, calls, _ = self.run_bootstrap("404")
        self.assertIn("--disable", calls[0])
        self.assertIn("--proto-redir", calls[0])
        self.assertNotIn("--insecure", calls[0])
        self.assertNotIn("--retry", calls[0])


if __name__ == "__main__":
    unittest.main()
