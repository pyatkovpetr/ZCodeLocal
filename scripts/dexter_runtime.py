#!/usr/bin/env python3
"""Trusted managed Dexter installer/runtime. Bootstrap requires only Python 3.9 stdlib.

Main owns admission and the process group. This script never detaches descendants,
changes OS permissions, registers MCP, or imports desktop capture/input code for probes.
"""
import argparse
import asyncio
import contextlib
import hashlib
import importlib.util
import math
import queue
import threading
import http.client
from email.utils import parsedate_to_datetime
import random
import re
import io
import json
import os
from pathlib import Path, PurePosixPath
import platform
import secrets
import shlex
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import uuid

CONTRACT_VERSION = 1
SOURCE_REVISION = "959f53a545d23359ad28ee374ba9b7fcd1718692"
MODEL_REVISION = "145b45ae6225c1623f0da38c93705b7cb0a6a4c6"
PYTHON_VERSION = "3.13.12"
UV_VERSION = "0.10.4"
SOURCE_URL = "https://codeload.github.com/Steelman-Labs/dexter/tar.gz/" + SOURCE_REVISION
SOURCE_HASH = "0d75b64456c06fb8e465d9c90a840b7c1869eb41fb79bd5baecbb7e61952e255"
UV_URL = "https://github.com/astral-sh/uv/releases/download/0.10.4/uv-aarch64-apple-darwin.tar.gz"
UV_HASH = "a6852e4dc565c8fedcf5adcdf09fca7caf5347739bed512bd95b15dada36db51"
PYTHON_URL = "https://github.com/astral-sh/python-build-standalone/releases/download/20260211/cpython-3.13.12%2B20260211-aarch64-apple-darwin-install_only_stripped.tar.gz"
PYTHON_HASH = "fdf98aad59d6fb99a0fc42a0392956bd7f246793003c1789b798f20e38b8ae75"
MODEL_BASE = "https://huggingface.co/SteelmanLabs/Dexter-1-0.8B/resolve/" + MODEL_REVISION + "/"
BUILD_REQUIREMENTS = """editables==0.5 --hash=sha256:61e5ffa82629e0d8bfe09bc44a07db3c1ab8ed1ce78a6980732870f19b5e7d4c
hatchling==1.27.0 --hash=sha256:d3a2f3567c4f926ea39849cdf924c7e99e6686c9c8e288ae1037c8fa2a5d937b
packaging==25.0 --hash=sha256:29572ef2b1f17581046b3a2227d5c611fb25ec70ca1ba8554b24b0e69331a484
pathspec==0.12.1 --hash=sha256:a0d503e138a4c123b27490a4f7beda6a01c6f288df0e4a8b79c7eb0dc7b4cc08
pluggy==1.6.0 --hash=sha256:e920276dd6813095e9377c0bc5566d94c932c33b27a3e3945d8389c374dd4746
trove-classifiers==2025.9.11.17 --hash=sha256:5d392f2d244deb1866556457d6f3516792124a23d1c3a463a2e8668a5d1c15dd
"""
MODEL_HASHES = {
    "config.json": "8adea425017f5883b9a8ea1471edf623332891faf003e018a4356bdaed88d53f",
    "model_settings.json": "a8abcd35b70e40b2e25e99161fe21b9371439e6bf3884f3da1583630d0384d09",
    "pretrained_model/model.safetensors": "55ba0e092d13f1369c4c2966d5d9c35be05011b38d0451a3bd19b5839fa13639",
    "pretrained_model/config.json": "95caed4e8ce6f4f0ffd008975ebe009c558ef317a85d4a817bb670e5d35fa63e",
    "pretrained_model/policy_preprocessor_step_5_normalizer_processor.safetensors": "3f72decee9d0bb0ae2d22153de5542b74efdc28b8c1eadd04c51876bf231101c",
    "processor/tokenizer_config.json": "49e2b6e395f959f077f1e992b338919c0d4a9732fc6e613995e06557f843500c",
    "processor/config.json": "84670ee6ab7185bc4b4fe7a65a9d4fc86ea7196ec994b26fc6102b19887cca93",
    "processor/tokenizer.json": "5f9e4d4901a92b997e463c1f46055088b6cca5ca61a6522d1b9f64c4bb81cb42",
    "processor/merges.txt": "a9d356d7bdf1ef4949e3e748e95b8e10ad9d4e2e838eddc38a0a7b6b94d1db8d",
    "processor/chat_template.jinja": "273d8e0e683b885071fb17e08d71e5f2a5ddfb5309756181681de4f5a1822d80",
    "processor/vocab.json": "ce99b4cb2983d118806ce0a8b777a35b093e2000a503ebde25853284c9dfa003",
    "processor/video_preprocessor_config.json": "7768af27c1fafa9cc9011c1dc20067e03f8915e03b63504550e11d5066986d13",
    "processor/preprocessor_config.json": "27225450ac9c6529872ee1924fcb0962ff5634834f817040f444118116f4e516",
}


def emit(kind, **fields):
    print(json.dumps(dict(type=kind, **fields)), flush=True)


def progress(stage, message):
    emit("progress", stage=stage, message=message)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class DownloadError(RuntimeError):
    CODES = frozenset(("network", "timeout", "http", "checksum", "disk", "cancelled", "exhausted"))

    def __init__(self, code, artifact=None, httpStatus=None):
        if code not in self.CODES:
            raise ValueError("Invalid download error code")
        self.code, self.artifact, self.httpStatus = code, artifact, httpStatus
        super().__init__("Download " + code + (": " + artifact if artifact else ""))


def safe_download_path(path, directory=False):
    # 中文：缓存跨候选版本持久化；逐级拒绝符号链接，不能 resolve 后丢失链接证据。
    path = Path(path).absolute()
    for component in reversed((path, *path.parents)):
        if component.is_symlink():
            raise DownloadError("disk")
    if path.exists() and not (path.is_dir() if directory else path.is_file()):
        raise DownloadError("disk")
    return path


class HTTPSRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith("https://"):
            raise DownloadError("http")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def cleanup_downloads(cache, pinned):
    """Bounded obsolete-only maintenance; never follow links or touch pinned entries."""
    if not cache.exists():
        return
    safe_download_path(cache, directory=True)
    removed = 0
    with os.scandir(cache) as entries:
        for index, entry in enumerate(entries):
            if index >= 256 or removed >= 16:
                break
            if entry.name in pinned or not re.fullmatch(r"[a-f0-9]{64}", entry.name) or not entry.is_dir(follow_symlinks=False):
                continue
            info = entry.stat(follow_symlinks=False)
            if time.time() - info.st_mtime < 7 * 86400:
                continue
            directory = Path(entry.path)
            children = list(directory.iterdir())
            if len(children) > 3 or any(p.name not in ("data.part", "metadata.json", "verified") or p.is_symlink() or not p.is_file() for p in children):
                continue
            for child in children:
                child.unlink()
            directory.rmdir()
            removed += 1


def download(url, target, expected, *, cacheRoot=None, progress=None,
             _transport=None, _sleep=time.sleep, _random=random.random, _deadline=7200):
    """Six original-URL requests, persistent digest-keyed bytes, verified atomic delivery.

    Main serializes installers. Private injectable transport/clock edges are test-only;
    production always verifies HTTPS before requesting and before following redirects.
    """
    target = Path(target)
    artifact = target.name
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", artifact) or ".." in artifact:
        raise DownloadError("disk")
    if not url.startswith("https://") or not re.fullmatch(r"[a-f0-9]{64}", expected):
        raise DownloadError("http", artifact)
    transport = _transport or urllib.request.build_opener(HTTPSRedirect()).open
    notify = progress or (lambda event: emit("progress", **event))
    start = time.monotonic()
    total, etag, offset = None, None, 0
    attempt, checksums, refreshed = 1, 0, False
    http_status = None
    last_event, last_bytes = 0.0, -1

    def event(mode, delay=0):
        nonlocal last_event, last_bytes
        now = time.monotonic()
        if mode in ("download", "resume") and offset != 0 and offset != total and last_bytes >= 0 and offset - last_bytes < 8 * 1024 * 1024 and now - last_event < 0.5:
            return
        last_event, last_bytes = now, offset
        notify(dict(stage="download", message="Downloading pinned " + artifact,
                    download=dict(artifact=artifact, downloadedBytes=offset, totalBytes=total,
                                  attempt=attempt, maxAttempts=6, retryAfterMs=round(delay * 1000), mode=mode)))

    def remaining():
        value = _deadline - (time.monotonic() - start)
        if value <= 0:
            raise DownloadError("timeout", artifact)
        return value

    try:
        safe_download_path(target)
        safe_download_path(target.parent, directory=True).mkdir(parents=True, exist_ok=True)
        cache = safe_download_path(cacheRoot or target.parent / "cache" / "downloads", directory=True)
        cache.mkdir(parents=True, exist_ok=True, mode=0o700)
        entry = safe_download_path(cache / expected, directory=True)
        entry.mkdir(exist_ok=True, mode=0o700)
        part, meta, verified = [safe_download_path(entry / name) for name in ("data.part", "metadata.json", "verified")]

        def save():
            atomic_json(meta, dict(sha256=expected, artifact=artifact, etag=etag,
                                  totalBytes=total, downloadedBytes=offset))

        def reset():
            nonlocal offset, total, etag
            part.unlink(missing_ok=True)
            meta.unlink(missing_ok=True)
            offset, total, etag = 0, None, None

        def deliver():
            # 中文：先在目标目录复制并校验，避免跨文件系统 replace 失败或破坏已有安装。
            temporary = target.with_name("." + target.name + "." + uuid.uuid4().hex + ".tmp")
            try:
                with verified.open("rb") as source, temporary.open("xb") as out:
                    shutil.copyfileobj(source, out, 1024 * 1024)
                    out.flush()
                    os.fsync(out.fileno())
                if digest(temporary) != expected:
                    raise DownloadError("checksum", artifact)
                safe_download_path(target)
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)

        if verified.exists():
            if digest(verified) == expected:
                offset = total = verified.stat().st_size
                event("reuse")
                deliver()
                return
            verified.unlink()
        if part.exists() and meta.exists():
            try:
                if meta.stat().st_size > 16384:
                    raise ValueError()
                data = json.loads(meta.read_text())
                total, etag = data["totalBytes"], data.get("etag")
                offset = part.stat().st_size
                if data["sha256"] != expected or data["artifact"] != artifact or not (
                    total is None or type(total) is int and offset <= total <= 9007199254740991
                ) or etag is not None and not re.fullmatch(r'"[\x21\x23-\x7e]*"', etag):
                    raise ValueError()
            except (ValueError, KeyError, TypeError):
                reset()
        else:
            reset()
        for attempt in range(1, 7):
            remaining()
            headers = {"User-Agent": "ZCode-Dexter/1", "Accept-Encoding": "identity"}
            if offset:
                headers["Range"] = "bytes=%s-" % offset
                if etag:
                    headers["If-Range"] = etag
            event("resume" if offset else "download")
            delay = min(30, 2 ** (attempt - 1) * (0.5 + _random()))
            try:
                with transport(urllib.request.Request(url, headers=headers), timeout=min(60, remaining())) as response:
                    if _transport is None and not response.url.startswith("https://"):
                        raise DownloadError("http", artifact)
                    status = response.status
                    new_etag = response.headers.get("ETag")
                    new_etag = new_etag if new_etag and re.fullmatch(r'"[\x21\x23-\x7e]*"', new_etag) else None
                    length = response.headers.get("Content-Length")
                    length = int(length) if length is not None and re.fullmatch(r"[0-9]+", length) else None
                    invalid = response.headers.get("Content-Encoding", "identity").lower() != "identity"
                    if status == 206:
                        match = re.fullmatch(r"bytes ([0-9]+)-([0-9]+)/([0-9]+)", response.headers.get("Content-Range", ""))
                        bounds = tuple(map(int, match.groups())) if match else (0, 0, 0)
                        begin, end, size = bounds
                        invalid |= not (begin == offset and end == size - 1 and 0 <= begin <= end < 9007199254740991)
                        invalid |= length is not None and length != end - begin + 1
                        invalid |= total is not None and total != size
                        invalid |= etag is not None and new_etag != etag
                        if not invalid:
                            total = size
                    elif status == 200:
                        reset()
                        total = length
                        invalid |= length is not None and length > 9007199254740991
                    else:
                        raise DownloadError("http", artifact, status)
                    if invalid:
                        reset()
                        raise urllib.error.URLError("invalid response framing")
                    etag = new_etag
                    save()
                    event("resume" if offset else "download")
                    with part.open("ab") as out:
                        while True:
                            remaining()
                            incomplete = False
                            try:
                                chunk = response.read(1024 * 1024)
                            except http.client.IncompleteRead as error:
                                # 中文：IncompleteRead.partial 是已接收数据，丢弃它会让恢复重复下载。
                                chunk, incomplete = error.partial, True
                            if total is not None and offset + len(chunk) > total or offset + len(chunk) > 9007199254740991:
                                out.close()
                                reset()
                                raise urllib.error.URLError("oversize response")
                            if chunk:
                                out.write(chunk)
                                out.flush()
                                offset += len(chunk)
                                event("resume" if headers.get("Range") and status == 206 else "download")
                            if incomplete:
                                raise urllib.error.URLError("incomplete response")
                            if not chunk:
                                break
                        out.flush()
                        os.fsync(out.fileno())
                    if total is not None and offset != total:
                        raise urllib.error.URLError("truncated response")
                if digest(part) != expected:
                    reset()
                    checksums += 1
                    if checksums >= 2:
                        raise DownloadError("checksum", artifact)
                    raise urllib.error.URLError("retry checksum")
                os.replace(part, verified)
                meta.unlink(missing_ok=True)
                deliver()
                return
            except urllib.error.HTTPError as error:
                http_status = error.code
                redirected_403 = error.code == 403 and error.url != url and not refreshed
                if error.code == 416:
                    if part.exists() and digest(part) == expected:
                        os.replace(part, verified)
                        meta.unlink(missing_ok=True)
                        deliver()
                        return
                    reset()
                elif redirected_403:
                    refreshed = True
                elif error.code not in (408, 429) and not 500 <= error.code <= 599:
                    error.close()
                    raise DownloadError("http", artifact, error.code) from None
                retry_after = error.headers.get("Retry-After", "")
                try:
                    seconds = float(retry_after) if retry_after.isdigit() else parsedate_to_datetime(retry_after).timestamp() - time.time()
                    delay = max(delay, min(60, max(0, seconds)))
                except (ValueError, TypeError, OverflowError):
                    pass
                finally:
                    error.close()
            except (urllib.error.URLError, http.client.HTTPException, ConnectionError, TimeoutError, socket.timeout):
                pass
            if attempt == 6:
                raise DownloadError("exhausted", artifact, http_status)
            if delay >= remaining():
                raise DownloadError("timeout", artifact)
            event("wait", delay)
            _sleep(delay)
    except OSError:
        raise DownloadError("disk", artifact) from None


def extract(archive, destination):
    """Reject traversal, special files and escaping symlinks before extracting anything."""
    destination.mkdir(parents=True, exist_ok=False)
    with tarfile.open(archive, "r:gz") as tar:
        members = tar.getmembers()
        for member in members:
            name = PurePosixPath(member.name)
            if name.is_absolute() or ".." in name.parts:
                raise RuntimeError("Unsafe archive path")
            if not (member.isfile() or member.isdir() or member.issym()):
                raise RuntimeError("Unsafe archive member")
            if member.issym():
                link = PurePosixPath(member.linkname)
                if link.is_absolute() or ".." in link.parts:
                    raise RuntimeError("Unsafe archive symlink")
            # 中文：拒绝穿过归档内符号链接写文件，避免先校验路径后被链接重定向。
            parents = set(name.parents)
            if any(PurePosixPath(other.name) in parents and other.issym() for other in members):
                raise RuntimeError("Archive member traverses symlink")
        for member in members:
            tar.extract(member, destination)
            if not member.issym():
                path = destination / member.name
                path.chmod((member.mode & 0o755) | (0o600 if member.isfile() else 0o700))


def atomic_json(path, value):
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temp.open("x") as out:
            os.chmod(temp, 0o600)
            json.dump(value, out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def managed_path(root, relative):
    path = root / relative
    if Path(relative).is_absolute() or ".." in Path(relative).parts or not path.resolve().is_relative_to(root.resolve()):
        raise RuntimeError("Invalid managed manifest path")
    return path


def load_manifest(root):
    manifest = json.loads((root / "manifest.json").read_text())
    if manifest.get("schemaVersion") != 1:
        raise RuntimeError("Unsupported manifest")
    for key in ("launchPath", "mcpPath", "pythonPath", "scriptPath", "versionPath"):
        managed_path(root, manifest[key])
    return manifest


def verify(root, manifest):
    if manifest.get("sourceRevision") != SOURCE_REVISION or manifest.get("modelRevision") != MODEL_REVISION:
        raise RuntimeError("Installed revision differs from pinned release; repair required")
    version = managed_path(root, manifest["versionPath"])
    expected = manifest.get("integrity", {})
    if not expected:
        raise RuntimeError("Missing installation integrity inventory")
    for relative, checksum in expected.items():
        path = managed_path(version, relative)
        if not path.is_file() or digest(path) != checksum:
            raise RuntimeError("Installation integrity failure: " + relative)
    for key in ("launchPath", "mcpPath", "pythonPath", "scriptPath"):
        if not managed_path(root, manifest[key]).is_file():
            raise RuntimeError("Missing managed launcher; repair required")
    return version


def run(command, cwd, env):
    # Children deliberately inherit Main's process group so cancellation reaches all of them.
    subprocess.run([str(x) for x in command], cwd=cwd, env=env,
                   stdout=sys.stderr, stderr=sys.stderr, check=True, timeout=1800)


def supported():
    return platform.system() == "Darwin" and platform.machine() == "arm64"


def install(root, model_cache=None):
    if not supported():
        raise RuntimeError("Managed Dexter requires macOS Apple Silicon (arm64)")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if (root / "manifest.json").exists():
        previous = load_manifest(root)
        try:
            verify(root, previous)
            installed = managed_path(root, previous["scriptPath"])
            hooks = installed.with_name("dexter_metrics.py")
            if (digest(installed) != digest(Path(__file__).resolve()) or not hooks.is_file()
                    or digest(hooks) != digest(Path(__file__).with_name(hooks.name))):
                raise RuntimeError("Managed installer version changed; repair required")
            progress("reuse", "Verified current pinned installation")
            return dict(manifest=previous, reused=True)
        except RuntimeError:
            progress("repair", "Preparing independent replacement; previous version retained")
    cache = root / "cache" / "downloads"
    cleanup_downloads(cache, {UV_HASH, PYTHON_HASH, SOURCE_HASH, *MODEL_HASHES.values()})
    with tempfile.TemporaryDirectory(prefix=".staging-", dir=root) as staging:
        stage = Path(staging)
        for name, url, checksum in (("uv", UV_URL, UV_HASH), ("python", PYTHON_URL, PYTHON_HASH), ("source", SOURCE_URL, SOURCE_HASH)):
            progress(name, "Downloading and verifying pinned " + name)
            download(url, stage / (name + ".tar.gz"), checksum, cacheRoot=cache)
            extract(stage / (name + ".tar.gz"), stage / name)
        version_id = SOURCE_REVISION[:12] + "-" + uuid.uuid4().hex[:12]
        version = root / "versions" / version_id
        version.parent.mkdir(exist_ok=True)
        candidate = stage / "candidate"
        candidate.mkdir()
        shutil.move(str(stage / "python" / "python"), candidate / "python")
        shutil.move(str(stage / "source" / ("dexter-" + SOURCE_REVISION)), candidate / "source")
        (candidate / "bin").mkdir()
        shutil.copy2(stage / "uv" / "uv-aarch64-apple-darwin" / "uv", candidate / "bin" / "uv")
        for script in ("dexter_runtime.py", "dexter_metrics.py"):
            shutil.copy2(Path(__file__).resolve().with_name(script), candidate / script)
        # 中文：venv 含绝对路径；先放在最终候选路径构建，只有 manifest 原子提交后才成为当前版本。
        os.replace(candidate, version)
        committed = False
        try:
            env = dict(os.environ, UV_PYTHON_DOWNLOADS="never", UV_NO_CONFIG="1", UV_CACHE_DIR=str(root / "cache"), UV_HTTP_RETRIES="5", UV_HTTP_TIMEOUT="60", PYTHONNOUSERSITE="1")
            for variable in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT"):
                env.pop(variable, None)
            python = version / "python" / "bin" / "python3.13"
            uv = version / "bin" / "uv"
            source = version / "source"
            progress("dependencies", "Installing both upstream frozen dependency locks")
            build_requirements = version / "build-requirements.txt"
            build_requirements.write_text(BUILD_REQUIREMENTS)
            for project, selection in ((source / "server", []), (source, ["--package", "dexter-mcp"])):
                interpreter = project / ".venv" / "bin" / "python"
                run([uv, "venv", "--python", python, project / ".venv"], root, env)
                run([uv, "pip", "install", "--python", interpreter, "--require-hashes", "--only-binary", ":all:", "-r", build_requirements], root, env)
                run([uv, "sync", "--frozen", "--no-dev", "--no-build-isolation", "--inexact", "--python", python, "--project", project, *selection], root, env)
            model = version / "model"
            for relative, checksum in MODEL_HASHES.items():
                progress("model", "Downloading and verifying " + relative)
                cached = model_cache / relative if model_cache else None
                if cached and cached.is_file() and digest(cached) == checksum:
                    (model / relative).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(cached, model / relative)
                    if digest(model / relative) != checksum:
                        raise RuntimeError("Cached model changed while copying")
                else:
                    download(MODEL_BASE + relative, model / relative, checksum, cacheRoot=cache)
            key_path = root / "server.key"
            if not key_path.exists():
                with key_path.open("x") as key:
                    os.chmod(key_path, 0o600)
                    key.write(secrets.token_urlsafe(48))
            read_key(root)
            for name, action, interpreter in (("dexter-server", "serve", source / "server" / ".venv" / "bin" / "python"), ("dexter-mcp", "mcp", source / ".venv" / "bin" / "python")):
                launcher = version / "bin" / name
                launcher.write_text("#!/bin/sh\nexec " + " ".join(shlex.quote(str(x)) for x in (interpreter, "-I", version / "dexter_runtime.py", "--root", root, "--version-path", version, action)) + '\n')
                launcher.chmod(0o700)
            relative = version.relative_to(root).as_posix()
            manifest = dict(schemaVersion=1, sourceRevision=SOURCE_REVISION, modelRevision=MODEL_REVISION,
                            pythonVersion=PYTHON_VERSION, uvVersion=UV_VERSION, versionPath=relative,
                            launchPath=relative + "/bin/dexter-server", mcpPath=relative + "/bin/dexter-mcp",
                            pythonPath=relative + "/source/server/.venv/bin/python", scriptPath=relative + "/dexter_runtime.py")
            inventory = [version / "dexter_runtime.py", version / "dexter_metrics.py", version / "build-requirements.txt", python, version / "bin" / "uv", *[version / "bin" / n for n in ("dexter-server", "dexter-mcp")]]
            inventory += [p for p in source.rglob("*") if p.is_file() and ".venv" not in p.parts]
            inventory += [model / relative for relative in MODEL_HASHES]
            manifest["integrity"] = {p.relative_to(version).as_posix(): digest(p) for p in inventory}
            progress("validate", "Validating candidate model inference and MCP catalog before activation")
            verify(root, manifest)
            run([source / "server" / ".venv" / "bin" / "python", "-I", version / "dexter_runtime.py", "--root", root, "--version-path", version, "validate-candidate"], root, env)
            atomic_json(root / "manifest.json", manifest)
            committed = True
            return dict(manifest=manifest, reused=False)
        finally:
            if not committed:
                shutil.rmtree(version, ignore_errors=True)


def read_key(root):
    path = root / "server.key"
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
        raise RuntimeError("Managed server key must be owner-only regular file (0600)")
    key = path.read_text().strip()
    if len(key) < 32:
        raise RuntimeError("Invalid managed server key")
    return key


def gpu_workaround():
    # 中文：实验只证实 M5 + macOS 26.1 编译需 g16g；不能影响其他芯片或系统版本。
    os.environ.pop("MLX_METAL_GPU_ARCH", None)
    if platform.system() != "Darwin" or platform.mac_ver()[0].split(".")[:2] != ["26", "1"]:
        return
    chip = subprocess.check_output(["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"], text=True, timeout=5).strip()
    if chip == "Apple M5" or chip.startswith("Apple M5 "):
        os.environ["MLX_METAL_GPU_ARCH"] = "applegpu_g16g"


def synthetic_jpeg(width=1280, height=800):
    from PIL import Image, ImageDraw
    image = Image.new("RGB", (width, height), "#f5f6fa")
    draw = ImageDraw.Draw(image)
    draw.rectangle((width // 3, height // 3, width * 2 // 3, height * 2 // 3), fill="#dae1ee")
    draw.text((width // 2, height // 2), "Save", fill="black")
    data = io.BytesIO()
    image.save(data, "JPEG", quality=90)
    return data.getvalue()


async def handshake(key, inference=False):
    from websockets.asyncio.client import connect
    from vla_protocol import messages as thin
    async with connect("ws://127.0.0.1:8765/ws", additional_headers={"Authorization": "Bearer " + key}, proxy=None, open_timeout=10, close_timeout=3) as ws:
        async def receive(kind):
            message = thin.decode(await asyncio.wait_for(ws.recv(), 120))
            if not isinstance(message, kind):
                raise RuntimeError("Unexpected Dexter protocol response")
            return message
        await ws.send(thin.encode(thin.ConfigMessage("0.1.0", thin.Platform.MACOS)))
        await receive(thin.ServerConfigMessage)
        if not inference:
            return
        rect = thin.Rect(0, 0, 1280, 800)
        await ws.send(thin.encode(thin.ViewMessage(rect, rect)))
        capture = (await receive(thin.ViewSetMessage)).capture
        await ws.send(thin.encode(thin.WarmupMessage(synthetic_jpeg(capture.w, capture.h))))
        await receive(thin.SignalMessage)
        session = "managed-synthetic-probe"
        await ws.send(thin.encode(thin.SessionMessage(thin.MessageType.SESSION_BEGIN, session)))
        await receive(thin.SessionMessage)
        await ws.send(thin.encode(thin.InstructionMessage(session, "Click Save", 0)))
        await ws.send(thin.encode(thin.ObsMessage(session, synthetic_jpeg(capture.w, capture.h), [0.5, 0.5, 0., 0., 0.], 0, 0., True)))
        for _ in range(10):
            message = thin.decode(await asyncio.wait_for(ws.recv(), 120))
            if isinstance(message, thin.ActionsMessage):
                import math
                if len(message.rows) != 4 or any(len(row) != 5 or any(not math.isfinite(value) for value in row) for row in message.rows):
                    raise RuntimeError("Invalid synthetic inference action matrix")
                return
        raise RuntimeError("No synthetic inference result")


def check_port_available(host="127.0.0.1", port=8765):
    # 中文：与 websockets 的监听参数一致，允许重启复用 TIME_WAIT，但仍拒绝占用端口的活动监听器。
    with socket.socket() as check:
        check.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        check.bind((host, port))


class MetricWriter:
    LIMIT = 4 * 1024 * 1024
    FIELDS = frozenset(("dexter_inference_ms", "screen_capture_ms", "image_encode_ms",
                        "image_bytes", "action_execution_ms", "queue_wait_ms", "ocr_ms"))

    def __init__(self, root, role):
        self.path = root / "telemetry" / (role + ".jsonl")
        self.pending = queue.Queue(maxsize=2048)
        self.thread = threading.Thread(target=self._write, daemon=True, name="dexter-metrics")

    def __enter__(self):
        self.thread.start()
        return self.record

    def __exit__(self, *_):
        with contextlib.suppress(queue.Full):
            self.pending.put(None, timeout=0.1)
        self.thread.join(timeout=0.5)

    def record(self, name, value):
        if name not in self.FIELDS or type(value) not in (int, float) or not 0 <= value < math.inf:
            return
        with contextlib.suppress(queue.Full):
            self.pending.put_nowait((time.time_ns() // 1_000_000, name, round(value, 3)))

    def _write(self):
        # 多个 CLI 进程可共享同一个 MCP 日志；文件锁仅由写线程持有，不阻塞控制队列。
        import fcntl
        while True:
            sample = self.pending.get()
            if sample is None:
                return
            timestamp, name, value = sample
            data = (json.dumps({"ts_ms": timestamp, name: value}) + "\n").encode()
            try:
                self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
                flags = os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW
                with os.fdopen(os.open(self.path.with_suffix(".lock"), flags, 0o600), "wb") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    if self.path.exists() and self.path.stat().st_size + len(data) > self.LIMIT:
                        self.path.replace(self.path.with_suffix(".jsonl.1"))
                    with os.fdopen(os.open(self.path, flags | os.O_APPEND, 0o600), "ab") as out:
                        out.write(data)
            except OSError:
                continue


def metric_rows(directory, role):
    for suffix in (".jsonl.1", ".jsonl"):
        path = directory / (role + suffix)
        if not path.is_file() or path.is_symlink():
            continue
        with path.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue  # Concurrent append may not have finished yet.
                if isinstance(row, dict) and type(row.get("ts_ms")) is int:
                    yield row


def latest_metrics(root):
    from statistics import median
    directory = root / "telemetry"
    turns = (row for row in metric_rows(directory, "cli")
             if type(row.get("started_at_ms")) is int and row["started_at_ms"] <= row["ts_ms"])
    last = max(turns, key=lambda row: row["ts_ms"], default=None)
    if last is None:
        return {"available": False}
    keys = ("started_at_ms", "ts_ms", "scenario_duration_ms", "mcp_roundtrip_ms",
            "llm_inference_ms", "retry_count", "mcp_call_count")
    scenario = {k: last[k] for k in keys if type(last.get(k)) in (int, float) and 0 <= last[k] < math.inf}
    samples = {key: [] for key in sorted(MetricWriter.FIELDS)}
    for role in ("client", "server"):
        for row in metric_rows(directory, role):
            if last["started_at_ms"] <= row["ts_ms"] <= last["ts_ms"]:
                for name, value in row.items():
                    if name in samples and type(value) in (int, float) and 0 <= value < math.inf:
                        samples[name].append(value)
    summary = {}
    for name, values in samples.items():
        values.sort()
        size = len(values)
        summary[name] = dict(count=size, total=round(sum(values), 3), median=round(median(values), 3),
                            p95=values[math.ceil(0.95 * size) - 1]) if size else None
    return dict(available=True, scenario=scenario, samples=summary, alignment="time-window")


@contextlib.contextmanager
def instrumentation(root, role):
    with contextlib.ExitStack() as stack:
        if os.environ.get("ZCODE_DEXTER_TELEMETRY") != "0":
            try:
                path = Path(__file__).resolve().with_name("dexter_metrics.py")
                spec = importlib.util.spec_from_file_location("dexter_metrics", path)
                hooks = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(hooks)
                install_hooks = hooks.install_server if role == "server" else hooks.install_client
                install_hooks(stack.enter_context(MetricWriter(root, role)))
            except Exception:
                print("Dexter performance telemetry unavailable", file=sys.stderr)
        yield


async def serve(root, version):
    if not supported():
        raise RuntimeError("Managed Dexter requires macOS Apple Silicon")
    key = read_key(root)
    # Fail before loading the model; never attach to or terminate an existing listener.
    check_port_available()
    gpu_workaround()
    os.environ["HF_HUB_OFFLINE"] = "1"
    from dexter_server.server import load_runner
    from dexter_server.runner import Fire
    progress("load", "Loading pinned MLX model")
    start = time.monotonic()
    runner = load_runner(version / "model", "mlx")
    try:
        image = synthetic_jpeg()
        progress("warm", "Warming on generated synthetic image")
        await asyncio.wait_for(runner.fire(Fire([image] * 2, [[.5, .5, 0., 0., 0.]] * 60, [i / 30 for i in range(60)], 0., "Click Save")), 180)
        with instrumentation(root, "server"):
            await serve_ready(runner, key, start)
    finally:
        runner.executor.shutdown(wait=True, cancel_futures=True)


async def serve_ready(runner, key, start):
    from dexter_server.server import SessionServer, stop_on_signals
    server = SessionServer(runner, key)
    stop_on_signals(asyncio.get_running_loop(), server.stop)
    opened = asyncio.Event()
    task = asyncio.create_task(server.run("127.0.0.1", 8765, opened.set))
    wait = asyncio.create_task(opened.wait())
    try:
        await asyncio.wait((task, wait), return_when=asyncio.FIRST_COMPLETED)
        if task.done():
            await task
            raise RuntimeError("Server stopped before readiness")
        await asyncio.wait_for(handshake(key), 30)
        emit("ready", version=1, coldStartupMs=round((time.monotonic() - start) * 1000), host="127.0.0.1", port=8765)
        await task
    finally:
        wait.cancel()
        server.stop()
        await task


async def validate_candidate(root, version):
    gpu_workaround()
    os.environ["HF_HUB_OFFLINE"] = "1"
    from dexter_server.server import load_runner
    from dexter_server.runner import Fire
    runner = load_runner(version / "model", "mlx")
    try:
        image = synthetic_jpeg()
        result = await asyncio.wait_for(runner.fire(Fire([image] * 2, [[.5, .5, 0., 0., 0.]] * 60, [i / 30 for i in range(60)], 0., "Click Save")), 180)
        if result.actions.size == 0:
            raise RuntimeError("Candidate produced no synthetic actions")
        await asyncio.wait_for(mcp_catalog(root, version), 45)
    finally:
        runner.executor.shutdown(wait=True, cancel_futures=True)


def mcp_environment(root):
    home = root / "mcp-home"
    home.mkdir(mode=0o700, exist_ok=True)
    env = dict(os.environ, HOME=str(home), DEXTER_SERVER_URL="ws://127.0.0.1:8765/ws", DEXTER_API_KEY=read_key(root))
    for name in ("PYTHONPATH", "PYTHONHOME"):
        env.pop(name, None)
    return env


class ManagedPermissionGuide:
    def __init__(self, permissions, find_app=None):
        self.permissions = permissions

    async def run(self, ask):
        # 上游会重复弹出确认框；旧签名的授权无法靠反复确认修复。每次新会话只读检查一次。
        missing = await asyncio.to_thread(self.permissions.missing)
        if missing:
            names = ", ".join(permission.value for permission in missing)
            raise PermissionError(
                f"Dexter: macOS denied {names}. Check the current ZCodeLocal.app in "
                "System Settings > Privacy & Security, then reconnect Dexter. No settings were opened."
            )


def mcp_command(version):
    python = version / "source" / ".venv" / "bin" / "python"
    return [str(python), "-I", str(version / "dexter_runtime.py"), "--managed-mcp"]


def managed_mcp():
    # 仅在隔离的 MCP 子进程替换交互向导，保留原始权限探测和输入前的信任检查。
    from dexter_mcp import server
    from dexter_mcp.__main__ import main as start
    if not hasattr(server, "PermissionGuide"):
        raise RuntimeError("Unsupported Dexter permission guide")
    server.PermissionGuide = ManagedPermissionGuide
    with instrumentation(Path.cwd(), "client"):
        start()


async def mcp_catalog(root, version):
    """Only initialize/catalog requests; never invoke any action or permission tool."""
    process = await asyncio.create_subprocess_exec(*mcp_command(version), cwd=root, env=mcp_environment(root), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, limit=1024 * 1024)
    async def request(value, wanted=None):
        process.stdin.write((json.dumps(value) + "\n").encode())
        await process.stdin.drain()
        if wanted is None:
            return None
        for _ in range(50):
            line = await process.stdout.readline()
            if not line:
                raise RuntimeError("MCP exited before catalog response")
            message = json.loads(line)
            if message.get("id") == wanted:
                if "error" in message:
                    raise RuntimeError("MCP request rejected")
                return message["result"]
        raise RuntimeError("MCP response limit exceeded")
    try:
        initialized = await request(dict(jsonrpc="2.0", id=1, method="initialize", params=dict(protocolVersion="2025-06-18", capabilities={}, clientInfo=dict(name="ZCodeSyntheticProbe", version="1"))), 1)
        if "serverInfo" not in initialized:
            raise RuntimeError("Invalid MCP initialize response")
        await request(dict(jsonrpc="2.0", method="notifications/initialized"))
        catalog = await request(dict(jsonrpc="2.0", id=2, method="tools/list"), 2)
        names = [tool["name"] for tool in catalog["tools"]]
        if not names:
            raise RuntimeError("Empty MCP tool catalog")
        return names
    finally:
        if process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 5)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()


async def probe(root, manifest):
    checks = []
    version = None
    for name in ("integrity", "syntheticInference", "mcpCatalog"):
        start = time.monotonic()
        progress(name, "Checking " + name)
        try:
            if name == "integrity":
                version = verify(root, manifest)
                read_key(root)
                detail = None
            elif version is None:
                raise RuntimeError("Prerequisite integrity check failed")
            elif name == "syntheticInference":
                await asyncio.wait_for(handshake(read_key(root), inference=True), 180)
                detail = None
            else:
                detail = await asyncio.wait_for(mcp_catalog(root, version), 45)
            checks.append(dict(id=name, status="passed", message=("Catalog: " + ", ".join(detail)) if detail else "Verified " + name, latencyMs=round((time.monotonic() - start) * 1000)))
        except Exception as error:
            checks.append(dict(id=name, status="failed", message=type(error).__name__, latencyMs=round((time.monotonic() - start) * 1000)))
    return dict(ok=all(check["status"] == "passed" for check in checks), checks=checks, permissionsVerified=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--model-cache", type=Path, help="Optional existing model directory; every copied file is SHA-256 verified")
    parser.add_argument("--version-path", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("action", choices=("metrics", "install", "serve", "probe", "status", "mcp", "validate-candidate"))
    args = parser.parse_args(argv)
    root = args.root.expanduser().absolute()
    os.umask(0o077)
    try:
        if args.action == "metrics":
            result = latest_metrics(root)
        elif args.action == "install":
            # 中文：SIGTERM 触发 finally 清理候选版本；同组子进程由 Main 一并取消。
            def cancelled(*_):
                raise KeyboardInterrupt()
            signal.signal(signal.SIGTERM, cancelled)
            signal.signal(signal.SIGINT, cancelled)
            result = install(root, args.model_cache)
        elif args.action == "status":
            if not (root / "manifest.json").exists():
                result = dict(installed=False)
            else:
                manifest = load_manifest(root)
                verify(root, manifest)
                result = dict(installed=True, manifest=manifest)
        elif args.action == "validate-candidate":
            version = managed_path(root, str(args.version_path.relative_to(root)))
            asyncio.run(validate_candidate(root, version))
            result = dict(validated=True)
        elif args.action == "mcp":
            version = managed_path(root, str(args.version_path.relative_to(root)))
            os.chdir(root)
            command = mcp_command(version)
            os.execve(command[0], command, mcp_environment(root))
        else:
            manifest = load_manifest(root)
            if args.action == "serve":
                version = verify(root, manifest)
                asyncio.run(serve(root, version))
                result = dict(stopped=True)
            else:
                result = asyncio.run(probe(root, manifest))
        ok = result.pop("ok", True)
        emit("result", version=CONTRACT_VERSION, action=args.action, ok=ok, **result)
        return 0 if ok else 1
    except KeyboardInterrupt:
        emit("result", version=1, action=args.action, ok=False, cancelled=True, errorCode="cancelled")
        return 130
    except DownloadError as error:
        fields = dict(errorCode=error.code)
        if error.artifact is not None:
            fields["artifact"] = error.artifact
        if error.httpStatus is not None:
            fields["httpStatus"] = error.httpStatus
        emit("result", version=1, action=args.action, ok=False, error=str(error), **fields)
        return 1
    except Exception as error:
        # Avoid reflecting upstream messages/URLs that may contain credentials.
        message = str(error) if isinstance(error, RuntimeError) else type(error).__name__
        emit("result", version=1, action=args.action, ok=False, error=message)
        return 1


if __name__ == "__main__":
    if sys.argv[1:] == ["--managed-mcp"]:
        sys.exit(managed_mcp())
    sys.exit(main())
