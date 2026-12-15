"""CLI engineering regressions; no model downloads, screen capture or input APIs."""
import asyncio
import contextlib
import importlib.util
import io
import hashlib
import http.client
import http.server
import threading
import urllib.error
import urllib.request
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


class PermissionGuideTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_access_returns_once_without_forms_or_system_prompts(self):
        from unittest.mock import Mock, AsyncMock
        permission = Mock(value="Screen Recording")
        permissions = Mock()
        permissions.missing.side_effect = [[permission], [permission], []]
        ask = AsyncMock()
        guide = runtime.ManagedPermissionGuide(permissions)
        for form in (ask, None):
            with self.assertRaisesRegex(PermissionError, "Screen Recording"):
                await guide.run(form)
        await guide.run(ask)
        self.assertEqual(permissions.missing.call_count, 3)
        permissions.request.assert_not_called()
        permissions.open_pane.assert_not_called()
        ask.assert_not_awaited()

    async def test_failed_probe_does_not_grant_access(self):
        from unittest.mock import Mock
        permissions = Mock()
        permissions.missing.side_effect = RuntimeError("probe failed")
        with self.assertRaisesRegex(RuntimeError, "probe failed"):
            await runtime.ManagedPermissionGuide(permissions).run(None)


class TelemetryTests(unittest.TestCase):
    def test_last_turn_summary_ignores_other_turns_and_missing_stages(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            logs = root / "telemetry"
            logs.mkdir()
            self.assertEqual(runtime.latest_metrics(root), {"available": False})
            (logs / "cli.jsonl").write_text(json.dumps(dict(started_at_ms=10, ts_ms=20, retry_count=0, prompt="private")) + "\n{")
            (logs / "client.jsonl.1").write_text('{"ts_ms":10,"image_bytes":20}\n')
            (logs / "client.jsonl").write_text('{"ts_ms":19,"image_bytes":40}\n{"ts_ms":21,"image_bytes":200}\n')
            report = runtime.latest_metrics(root)
            self.assertEqual(report["scenario"]["retry_count"], 0)
            self.assertEqual(report["samples"]["image_bytes"], dict(count=2, total=60, median=30, p95=40))
            self.assertIsNone(report["samples"]["ocr_ms"])
            self.assertNotIn("private", json.dumps(report))

    def test_numeric_only_and_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with runtime.MetricWriter(root, "client") as write:
                for invalid in ["private", -1, float("nan"), float("inf"), True]:
                    write("image_bytes", invalid)
                write("text", 3)
                write("image_bytes", 1024)
                write("queue_wait_ms", 0.125)
            path = root / "telemetry/client.jsonl"
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual(len(rows), 2)
            self.assertEqual(set(rows[0]), {"ts_ms", "image_bytes"})
            self.assertEqual(rows[1]["queue_wait_ms"], 0.125)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_rotation_and_io_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(runtime.MetricWriter, "LIMIT", 65):
                with runtime.MetricWriter(root, "server") as write:
                    for n in range(10):
                        write("dexter_inference_ms", n)
            path = root / "telemetry/server.jsonl"
            self.assertEqual(json.loads(path.read_text())["dexter_inference_ms"], 9)
            self.assertTrue(path.with_suffix(".jsonl.1").exists())
            with runtime.MetricWriter(path, "client") as write:
                write("image_bytes", 100)

    def test_disabled_does_not_load_instrumentation(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, ZCODE_DEXTER_TELEMETRY="0"):
            with runtime.instrumentation(Path(tmp), "client"):
                pass
            self.assertEqual(list(Path(tmp).iterdir()), [])


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.payload = b"pinned bytes" * 10000
        self.sha = hashlib.sha256(self.payload).hexdigest()
        self.target = self.root / "stage" / "model.bin"
        self.cache = self.root / "cache" / "downloads"
        self.requests = []
        self.sent = 0
        self.steps = []
        owner = self
        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def log_message(self, *_):
                pass
            def do_GET(self):
                owner.requests.append(dict(self.headers))
                status, headers, body = owner.steps.pop(0)
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, str(value))
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    self.wfile.write(body)
                    owner.sent += len(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                self.close_connection = True
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)
        self.events = []
        self.delays = []

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def transport(self, request, timeout):
        # Only this injected test transport routes pinned HTTPS to ephemeral localhost.
        local = urllib.request.Request("http://127.0.0.1:%s/asset" % self.server.server_port,
                                       headers=dict(request.header_items()))
        return urllib.request.urlopen(local, timeout=timeout)

    def fetch(self, **kwargs):
        return runtime.download("https://example.test/pinned", self.target, self.sha,
                                cacheRoot=self.cache, progress=self.events.append,
                                _transport=self.transport, _sleep=self.delays.append,
                                _random=lambda: 0.5, **kwargs)

    def full(self, body=None, **headers):
        body = self.payload if body is None else body
        return (200, dict({"Content-Length": len(body), "ETag": '"v1"'}, **headers), body)

    def seed(self, body, etag='"v1"'):
        entry = self.cache / self.sha
        entry.mkdir(parents=True)
        (entry / "data.part").write_bytes(body)
        (entry / "metadata.json").write_text(json.dumps(dict(sha256=self.sha, artifact="model.bin", etag=etag, totalBytes=len(self.payload), downloadedBytes=len(body))))
        return entry

    def test_disconnect_resume_and_reuse(self):
        cut = 12000
        self.steps = [(200, {"Content-Length": len(self.payload), "ETag": '"v1"'}, self.payload[:cut]),
                      (206, {"Content-Length": len(self.payload)-cut, "Content-Range": "bytes %s-%s/%s" % (cut, len(self.payload)-1, len(self.payload)), "ETag": '"v1"'}, self.payload[cut:])]
        self.fetch()
        self.assertEqual(self.target.read_bytes(), self.payload)
        self.assertEqual(self.requests[1]["Range"], "bytes=12000-")
        self.assertEqual(self.requests[1]["If-Range"], '"v1"')
        self.assertEqual(self.sent, len(self.payload))
        self.target.unlink()
        self.fetch()
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.events[-1]["download"]["mode"], "reuse")

    def test_persistent_resume_and_ignored_range(self):
        self.seed(self.payload[:100])
        self.steps = [self.full()]
        self.fetch()
        self.assertEqual(self.requests[0]["Range"], "bytes=100-")
        self.assertEqual(self.target.read_bytes(), self.payload)

    def test_bad_ranges_etag_encoding_and_oversize_never_append(self):
        for headers in ({"Content-Range": "bytes 99-109999/110000"},
                        {"Content-Range": "bytes 100-109998/110000"},
                        {"Content-Range": "bytes 100-109999/110000", "ETag": '"changed"'},
                        {"Content-Encoding": "gzip"},
                        {"Content-Range": "bytes 100-109999/110000", "Content-Length": 110001}):
            with self.subTest(headers=headers):
                import shutil
                shutil.rmtree(self.cache, ignore_errors=True)
                self.seed(self.payload[:100])
                self.steps = [(206, headers, b"bad"), self.full()]
                self.fetch()
                self.assertEqual(self.target.read_bytes(), self.payload)

    def test_416_verifies_or_restarts(self):
        self.seed(b"bad")
        self.steps = [(416, {}, b""), self.full()]
        self.fetch()
        self.assertEqual(len(self.requests), 2)
        self.assertNotIn("Range", self.requests[1])

    def test_transient_retry_after_bounded_and_original_url(self):
        self.steps = [(429, {"Retry-After": "99999"}, b""), (503, {}, b""), self.full()]
        self.fetch()
        self.assertEqual(self.delays[0], 60)
        self.assertEqual(len(self.requests), 3)
        self.assertTrue(all(x["Accept-Encoding"] == "identity" for x in self.requests))
        self.assertLessEqual(self.delays[1], 30)

    def test_404_is_terminal_and_safe(self):
        self.steps = [(404, {}, b"secret signed URL")]
        with self.assertRaises(runtime.DownloadError) as error:
            self.fetch()
        self.assertEqual(error.exception.code, "http")
        self.assertEqual(error.exception.httpStatus, 404)
        self.assertEqual(len(self.requests), 1)
        self.assertNotIn("secret", str(error.exception))

    def test_six_attempts_exhausted(self):
        self.steps = [(503, {}, b"")] * 6
        with self.assertRaises(runtime.DownloadError) as error:
            self.fetch()
        self.assertEqual(error.exception.code, "exhausted")
        self.assertEqual(len(self.requests), 6)
        self.assertEqual(len(self.delays), 5)

    def test_checksum_only_one_full_retry_preserves_target(self):
        self.target.parent.mkdir()
        self.target.write_bytes(b"previous")
        self.steps = [self.full(b"bad"), self.full(b"bad")]
        with self.assertRaises(runtime.DownloadError) as error:
            self.fetch()
        self.assertEqual(error.exception.code, "checksum")
        self.assertEqual(self.target.read_bytes(), b"previous")
        self.assertEqual(len(self.requests), 2)
        self.assertFalse((self.cache / self.sha / "data.part").exists())

    def test_cancellation_backoff_preserves_part(self):
        self.steps = [(200, {"Content-Length": len(self.payload), "ETag": '"v1"'}, self.payload[:10])]
        def cancel(_):
            raise KeyboardInterrupt()
        with patch.object(self, "delays", unittest.mock.Mock(append=cancel)):
            with self.assertRaises(KeyboardInterrupt):
                self.fetch()
        self.assertEqual((self.cache / self.sha / "data.part").read_bytes(), self.payload[:10])
        self.assertEqual(len(self.requests), 1)

    def test_symlink_cache_and_target_rejected(self):
        other = self.root / "other"
        other.mkdir()
        self.cache.parent.mkdir()
        self.cache.symlink_to(other, target_is_directory=True)
        with self.assertRaises(runtime.DownloadError) as error:
            self.fetch()
        self.assertEqual(error.exception.code, "disk")
        self.assertEqual(self.requests, [])

    def test_unknown_total_and_protocol_fields(self):
        self.steps = [(200, {}, self.payload)]
        self.fetch()
        for event in self.events:
            self.assertEqual(set(event), {"stage", "message", "download"})
            value = event["download"]
            self.assertEqual(set(value), {"artifact", "downloadedBytes", "totalBytes", "attempt", "maxAttempts", "retryAfterMs", "mode"})
            self.assertIsNone(value["totalBytes"])
            self.assertLessEqual(value["downloadedBytes"], 9007199254740991)

    def test_incomplete_read_partial_bytes_are_preserved(self):
        class Incomplete(io.BytesIO):
            status = 200
            headers = {"Content-Length": str(len(self.payload)), "ETag": '"v1"'}
            def read(inner, _):
                raise http.client.IncompleteRead(self.payload[:321], 109679)
        seen = []
        def transport(request, **kwargs):
            seen.append(request)
            if len(seen) == 1:
                return Incomplete()
            self.assertEqual(request.get_header("Range"), "bytes=321-")
            self.assertEqual(request.full_url, "https://example.test/pinned")
            response = io.BytesIO(self.payload[321:])
            response.status = 206
            response.headers = {"Content-Range": "bytes 321-%s/%s" % (len(self.payload)-1, len(self.payload)), "ETag": '"v1"'}
            return response
        runtime.download("https://example.test/pinned", self.target, self.sha, cacheRoot=self.cache,
                         _transport=transport, _sleep=lambda _: None, progress=self.events.append)
        self.assertEqual(len(seen), 2)
        self.assertEqual(self.target.read_bytes(), self.payload)

    def test_signed_403_refresh_once_never_store_url(self):
        calls = []
        def transport(request, **kwargs):
            calls.append(request.full_url)
            raise urllib.error.HTTPError("https://signed.test/asset?secret=token", 403, "secret", {}, io.BytesIO())
        with self.assertRaises(runtime.DownloadError) as error:
            runtime.download("https://example.test/pinned", self.target, self.sha, cacheRoot=self.cache,
                             _transport=transport, _sleep=lambda _: None, progress=self.events.append)
        self.assertEqual(error.exception.code, "http")
        self.assertEqual(calls, ["https://example.test/pinned"] * 2)
        self.assertNotIn("secret", json.dumps(self.events))

    def test_total_deadline_and_disk_failure_no_request(self):
        with self.assertRaises(runtime.DownloadError) as error:
            self.fetch(_deadline=0)
        self.assertEqual(error.exception.code, "timeout")
        self.assertEqual(self.requests, [])
        self.target.parent.mkdir(exist_ok=True)
        self.target.symlink_to(self.root / "missing")
        with self.assertRaises(runtime.DownloadError) as error:
            self.fetch()
        self.assertEqual(error.exception.code, "disk")
        self.assertEqual(self.requests, [])

    def test_cache_cleanup_keeps_pinned_and_bounds_obsolete(self):
        import time
        self.seed(self.payload[:10])
        for index in range(20):
            entry = self.cache / ("%064x" % index)
            entry.mkdir()
            (entry / "data.part").write_bytes(b"old")
            os.utime(entry, (0, 0))
        runtime.cleanup_downloads(self.cache, {self.sha})
        self.assertTrue((self.cache / self.sha / "data.part").exists())
        self.assertEqual(len(list(self.cache.iterdir())), 5)

    def test_no_strong_etag_resume_still_requires_pinned_hash(self):
        self.seed(self.payload[:100], etag=None)
        self.steps = [(206, {"Content-Range": "bytes 100-%s/%s" % (len(self.payload)-1, len(self.payload))}, self.payload[100:])]
        self.fetch()
        self.assertNotIn("If-Range", self.requests[0])
        self.assertEqual(self.target.read_bytes(), self.payload)

    def test_production_requires_https(self):
        with self.assertRaises(runtime.DownloadError):
            runtime.download("http://localhost/asset", self.target, self.sha, cacheRoot=self.cache)


class ManagedRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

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
        def transport(*args, **kwargs):
            response = io.BytesIO(b"corrupt")
            response.status, response.headers = 200, {}
            return response
        with self.assertRaisesRegex(RuntimeError, "checksum"):
            runtime.download("https://example.test/asset", target, "0" * 64,
                             _transport=transport, _sleep=lambda _: None)
        self.assertEqual(target.read_bytes(), b"previous")
        self.assertFalse(target.with_name("artifact.partial").exists())

    def test_download_verified_atomic_promotion(self):
        target = self.root / "artifact"
        response = io.BytesIO(b"verified")
        response.status, response.headers = 200, {}
        runtime.download("https://example.test/asset", target, runtime.hashlib.sha256(b"verified").hexdigest(),
                         _transport=lambda *args, **kwargs: response)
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
        def download(url, target, _, **kwargs):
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
