"""CLI engineering regressions; no model downloads, screen capture or input APIs."""
import asyncio
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("dexter_runtime", Path(__file__).with_name("dexter_runtime.py"))
runtime = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runtime)


class ManagedRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def archive(self, members):
        path = self.root / "archive.tar.gz"
        with tarfile.open(path, "w:gz") as archive:
            for name, kind, value in members:
                info = tarfile.TarInfo(name)
                info.type = kind
                if kind == tarfile.SYMTYPE:
                    info.linkname = value
                    archive.addfile(info)
                else:
                    data = value.encode()
                    info.size = len(data)
                    archive.addfile(info, io.BytesIO(data))
        return path

    def test_safe_extraction_and_executable_permissions(self):
        archive = self.archive([("bin/tool", tarfile.REGTYPE, "trusted")])
        target = self.root / "unpack"
        runtime.extract(archive, target)
        self.assertEqual((target / "bin/tool").read_text(), "trusted")
        self.assertEqual((target / "bin/tool").stat().st_mode & 0o077, 0o044)

    def test_rejects_traversal_absolute_special_and_symlink_paths(self):
        cases = [[("../outside", tarfile.REGTYPE, "bad")], [("/absolute", tarfile.REGTYPE, "bad")],
                 [("device", tarfile.CHRTYPE, "")], [("link", tarfile.SYMTYPE, "../escape")],
                 [("link", tarfile.SYMTYPE, "directory"), ("link/file", tarfile.REGTYPE, "bad")]]
        for index, members in enumerate(cases):
            with self.subTest(members=members), self.assertRaises(RuntimeError):
                runtime.extract(self.archive(members), self.root / str(index))

    def test_download_checksum_mismatch_never_replaces_existing(self):
        target = self.root / "artifact"
        target.write_bytes(b"previous")
        response = io.BytesIO(b"corrupt")
        response.url = "https://example.test/asset"
        with patch.object(runtime.urllib.request, "urlopen", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "checksum"):
                runtime.download("https://example.test/asset", target, "0" * 64)
        self.assertEqual(target.read_bytes(), b"previous")
        self.assertFalse(target.with_name("artifact.partial").exists())

    def test_download_verified_atomic_promotion(self):
        target = self.root / "artifact"
        response = io.BytesIO(b"verified")
        response.url = "https://example.test/asset"
        with patch.object(runtime.urllib.request, "urlopen", return_value=response):
            runtime.download("https://example.test/asset", target, runtime.hashlib.sha256(b"verified").hexdigest())
        self.assertEqual(target.read_bytes(), b"verified")

    def test_atomic_manifest_failure_preserves_previous(self):
        manifest = self.root / "manifest.json"
        runtime.atomic_json(manifest, {"previous": True})
        with patch.object(runtime.os, "replace", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                runtime.atomic_json(manifest, {"previous": False})
        self.assertEqual(json.loads(manifest.read_text()), {"previous": True})
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_manifest_paths_cannot_escape(self):
        for path in ("../escape", "/tmp/escape"):
            with self.assertRaises(RuntimeError):
                runtime.managed_path(self.root, path)
        (self.root / "link").symlink_to(self.root.parent)
        with self.assertRaises(RuntimeError):
            runtime.managed_path(self.root, "link/escape")

    def test_private_key_never_in_result(self):
        key = self.root / "server.key"
        key.write_text("x" * 48)
        key.chmod(0o600)
        self.assertEqual(runtime.read_key(self.root), "x" * 48)
        key.chmod(0o644)
        with self.assertRaisesRegex(RuntimeError, "owner-only"):
            runtime.read_key(self.root)
        key.unlink()
        (self.root / "other").write_text("x" * 48)
        key.symlink_to(self.root / "other")
        with self.assertRaises(RuntimeError):
            runtime.read_key(self.root)

    def test_m5_workaround_is_exact_and_clears_inherited_override(self):
        for version, chip, expected in (("26.1", "Apple M5", True), ("26.1.1", "Apple M5 Pro", True),
                                        ("26.1", "Apple M4", False), ("26.2", "Apple M5", False),
                                        ("26.10", "Apple M5", False)):
            with self.subTest(version=version, chip=chip), patch.dict(os.environ, {"MLX_METAL_GPU_ARCH": "unsafe"}), patch.object(runtime.platform, "system", return_value="Darwin"), patch.object(runtime.platform, "mac_ver", return_value=(version, (), "")), patch.object(runtime.subprocess, "check_output", return_value=chip):
                runtime.gpu_workaround()
                self.assertEqual(os.environ.get("MLX_METAL_GPU_ARCH"), "applegpu_g16g" if expected else None)

    def test_cli_status_json_contract_and_no_config_changes(self):
        config = self.root / ".mcp.json"
        config.write_text('{"unrelated": true}')
        completed = subprocess.run([sys.executable, "-I", str(Path(runtime.__file__)), "--root", str(self.root), "status"], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(completed.stdout), dict(type="result", version=1, action="status", ok=True, installed=False))
        self.assertEqual(config.read_text(), '{"unrelated": true}')

    def test_frozen_install_commands_and_failed_repair_preserves_manifest(self):
        previous = {"old": True}
        runtime.atomic_json(self.root / "manifest.json", previous)
        with patch.object(runtime, "supported", return_value=True), patch.object(runtime, "load_manifest", return_value=previous), patch.object(runtime, "verify", side_effect=RuntimeError("repair")), patch.object(runtime, "download", side_effect=KeyboardInterrupt()):
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(KeyboardInterrupt):
                runtime.install(self.root)
        self.assertEqual(json.loads((self.root / "manifest.json").read_text()), previous)
        self.assertEqual(list(self.root.glob(".staging-*")), [])

    def test_reuse_verified_install_does_not_download(self):
        manifest = {"test": "current", "scriptPath": "script.py"}
        (self.root / "manifest.json").write_text("{}")
        with patch.object(runtime, "supported", return_value=True), patch.object(runtime, "load_manifest", return_value=manifest), patch.object(runtime, "verify"), patch.object(runtime, "managed_path", return_value=Path(runtime.__file__)), patch.object(runtime, "download") as download, contextlib.redirect_stdout(io.StringIO()):
            result = runtime.install(self.root)
        self.assertTrue(result["reused"])
        download.assert_not_called()

    def test_probe_independent_checks_no_action_calls(self):
        async def handshake(*args, **kwargs):
            raise RuntimeError("Wrong key")
        async def catalog(*args, **kwargs):
            return ["act", "close"]
        with patch.object(runtime, "verify", return_value=self.root), patch.object(runtime, "read_key", return_value="private"), patch.object(runtime, "handshake", side_effect=handshake) as ws, patch.object(runtime, "mcp_catalog", side_effect=catalog), contextlib.redirect_stdout(io.StringIO()):
            result = asyncio.run(runtime.probe(self.root, {}))
        self.assertFalse(result["ok"])
        self.assertEqual([x["status"] for x in result["checks"]], ["passed", "failed", "passed"])
        self.assertFalse(result["permissionsVerified"])
        ws.assert_called_once_with("private", inference=True)
        self.assertNotIn("private", json.dumps(result))

    def test_source_integrity_tampering_is_detected(self):
        version = self.root / "versions" / "test"
        version.mkdir(parents=True)
        source = version / "source.py"
        source.write_text("original")
        manifest = dict(sourceRevision=runtime.SOURCE_REVISION, modelRevision=runtime.MODEL_REVISION,
                        versionPath="versions/test", integrity={"source.py": runtime.digest(source)})
        manifest.update({key: "versions/test/source.py" for key in ("launchPath", "mcpPath", "pythonPath", "scriptPath")})
        self.assertEqual(runtime.verify(self.root, manifest), version)
        source.write_text("tampered")
        with self.assertRaisesRegex(RuntimeError, "integrity"):
            runtime.verify(self.root, manifest)

    def test_candidate_rejects_empty_inference_before_activation(self):
        class Empty:
            size = 0
        class Result:
            actions = Empty()
        class Runner:
            executor = unittest.mock.Mock()
            async def fire(self, _):
                return Result()
        fake = type(sys)("dexter_server.server")
        fake.load_runner = lambda *_: Runner()
        runner = type(sys)("dexter_server.runner")
        runner.Fire = lambda *args: args
        with patch.dict(sys.modules, {"dexter_server.server": fake, "dexter_server.runner": runner}), patch.object(runtime, "gpu_workaround"), patch.object(runtime, "synthetic_jpeg", return_value=b"synthetic"):
            with self.assertRaisesRegex(RuntimeError, "no synthetic actions"):
                asyncio.run(runtime.validate_candidate(self.root, self.root))

    def test_failed_candidate_validation_retains_previous_and_uses_frozen_locks(self):
        previous = {"old": True}
        runtime.atomic_json(self.root / "manifest.json", previous)
        content_hash = runtime.hashlib.sha256(b"pinned").hexdigest()
        commands = []
        def download(url, target, _):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"pinned")
        def extract(archive, target):
            target.mkdir()
            if target.name == "python":
                file = target / "python/bin/python3.13"
            elif target.name == "uv":
                file = target / "uv-aarch64-apple-darwin/uv"
            else:
                file = target / ("dexter-" + runtime.SOURCE_REVISION) / "server/uv.lock"
            file.parent.mkdir(parents=True)
            file.write_bytes(b"pinned")
        def run(command, *_):
            command = [str(x) for x in command]
            commands.append(command)
            if "validate-candidate" in command:
                raise subprocess.CalledProcessError(1, command)
        with patch.object(runtime, "supported", return_value=True), patch.object(runtime, "load_manifest", return_value=previous), patch.object(runtime, "verify", side_effect=[RuntimeError("repair"), None]), patch.object(runtime, "download", side_effect=download), patch.object(runtime, "extract", side_effect=extract), patch.object(runtime, "run", side_effect=run), patch.object(runtime, "MODEL_HASHES", {"config.json": content_hash}), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(subprocess.CalledProcessError):
                runtime.install(self.root)
        self.assertEqual(json.loads((self.root / "manifest.json").read_text()), previous)
        self.assertEqual(list((self.root / "versions").iterdir()), [])
        syncs = [command for command in commands if "sync" in command]
        self.assertEqual(len(syncs), 2)
        for command in syncs:
            self.assertIn("--frozen", command)
            self.assertIn("--no-build-isolation", command)
        installs = [command for command in commands if "pip" in command]
        self.assertTrue(all("--require-hashes" in command for command in installs))

    def test_port_preflight_reuses_real_time_wait(self):
        import socket
        with socket.socket() as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            listener.listen(1)
            with socket.create_connection(("127.0.0.1", port)) as client:
                connection, _ = listener.accept()
                # Server actively closes first, leaving its ephemeral listening port in TIME_WAIT.
                connection.close()
                self.assertEqual(client.recv(1), b"")
        with socket.socket() as plain:
            with self.assertRaises(OSError):
                plain.bind(("127.0.0.1", port))
        runtime.check_port_available(port=port)

    def test_port_preflight_rejects_active_listener(self):
        import socket
        with socket.socket() as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            with self.assertRaises(OSError):
                runtime.check_port_available(port=listener.getsockname()[1])

    def test_subprocesses_inherit_process_group(self):
        with patch.object(runtime.subprocess, "run") as run:
            runtime.run(["uv", "sync", "--frozen"], self.root, {})
        self.assertNotIn("start_new_session", run.call_args.kwargs)
        self.assertNotIn("process_group", run.call_args.kwargs)


if __name__ == "__main__":
    unittest.main()
