"""Local desktop MCP launcher. Python 3.12+, no dependencies."""
import argparse
import hashlib
import json
import os
import platform
import queue
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import urllib.request
import zipfile
from pathlib import Path

HOME = Path.home() / '.zcode' / 'cli'
ROOT = HOME / 'computer-use'
NAME = 'zcode-desktop'
AI = 'zcode-dexter'
MODE = 'ZCODE_DESKTOP_ENGINE'
CUA = '0.73.7'
MUNIM = '0.17.1'
# Pin release assets, not latest or a checksum fetched alongside the download.
HASHES = {
    'windows-x86_64': 'd8a984cfad3207abab60fdf80e14b9aeefb81f7676d6f71941611efa264abf7c',
    'windows-arm64': '7f69ba4c47dfbd23951e7fb568b865aad355e9235172a1557a8b703a0319dfe0',
    'linux-x86_64': '9c230aceef1a27315c631ff93f22dfabf74ba2c063a64df6306bf0d037d35c34',
    'linux-arm64': '69f97bf0417e0582787928892cdae0ceeda098bf2dd12b77992c04bf12e93c9b',
    'windows-x64': '0fcd8aac9f5f661a0b6b73f02ae053884e892bc1a9d44890c9448cfda86b8619',
    'linux-x64': '1f619d7c574400c66bebcfa7352e3545d48489391aa75b64351567827b9eadbc',
    'munim-linux-arm64': '94ec386ab6f2e1e2ac7352170994611392adfe5fccd0c021ac590b784a1e667d',
    'macos-universal': '5ca8e3742b828700ba570e7975860ddad5989cf590e83f4a4329543bf16f9261',
}


def packages(system, machine):
    arch = {'amd64': 'x86_64', 'aarch64': 'arm64'}.get(machine.lower(), machine.lower())
    if arch not in ('x86_64', 'arm64') or system not in ('Windows', 'Linux', 'Darwin'):
        raise RuntimeError(f'Unsupported: {system}/{machine}')
    suffix = '.exe' if system == 'Windows' else ''
    ext = '.tar.gz' if system == 'Linux' else '.zip'
    if system == 'Darwin':
        yield ('cua', f'trycua/cua/releases/download/cua-driver-rs-v{CUA}',
               f'cua-driver-rs-{CUA}-darwin-universal.tar.gz',
               'fddbfc2f633e6d9309bc75ef7fd4211368f4ca732cf0dcaccd5c4d5e49b0551c',
               'CuaDriver.app/Contents/MacOS/cua-driver')
    else:
        target = f'{system.lower()}-{arch}'
        yield ('cua', f'trycua/cua/releases/download/cua-driver-rs-v{CUA}',
               f'cua-driver-rs-{CUA}-{target}{ext}', HASHES[target], 'cua-driver' + suffix)
    if system == 'Windows' and arch == 'arm64':
        return
    target = 'macos-universal' if system == 'Darwin' else f'{system.lower()}-{arch.replace("x86_64", "x64")}'
    key = 'munim-linux-arm64' if target == 'linux-arm64' else target
    yield ('munim', f'munimtechnologies/munim-computer-use/releases/download/v{MUNIM}',
           f'munim-computer-use-{target}{ext}', HASHES[key], 'munim-computer-use' + suffix)


def unpack(repo, asset, digest, binary, cache):
    target = ROOT / asset.split('.')[0] / digest
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            archive = Path(folder) / asset
            if cache:
                shutil.copyfile(cache / asset, archive)
            else:
                with urllib.request.urlopen(f'https://github.com/{repo}/{asset}', timeout=60) as res:
                    with archive.open('wb') as out:
                        shutil.copyfileobj(res, out)
            with archive.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != digest:
                    raise RuntimeError(f'Invalid SHA256: {asset}')
            stage = Path(folder) / 'stage'
            if asset.endswith('.zip'):
                with zipfile.ZipFile(archive) as z:
                    z.extractall(stage)
            else:
                with tarfile.open(archive) as tar:
                    tar.extractall(stage, filter='data')
            exe, = stage.rglob(binary)
            exe.chmod(0o755)
            stage.rename(target)
    exe, = target.rglob(binary)
    return str(exe)


def install(cache, mac_driver):
    ROOT.mkdir(parents=True, exist_ok=True)
    commands = {}
    for engine, *args in packages(platform.system(), platform.machine()):
        if sys.platform == 'darwin' and engine == 'cua' and mac_driver:
            commands[engine] = [str(mac_driver.resolve(strict=True)), 'mcp']
            continue
        exe = unpack(*args, cache)
        if sys.platform == 'darwin' and engine == 'cua':
            bundle = Path(exe).parents[2]
            subprocess.run(['/usr/bin/codesign', '--verify', '--deep', '--strict', str(bundle)], check=True)
        commands[engine] = [exe] + (['mcp'] if engine == 'cua' else [])
    launcher = ROOT / 'computer_use.py'
    if Path(__file__).resolve() != launcher.resolve():
        shutil.copyfile(__file__, launcher.with_suffix('.tmp'))
        launcher.with_suffix('.tmp').replace(launcher)
    atomic_json(ROOT / 'engines.json', commands)
    register(NAME, sys.executable, ['-I', str(launcher), 'serve'], {MODE: 'auto'})
    print('Installed:', ', '.join(commands))


def atomic_json(path, data, original=None):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        out.write((json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode())
    tmp = Path(out.name)
    try:
        if original is not None and path.read_bytes() != original:
            raise RuntimeError('Configuration changed; retry')
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def register(name, command, args, env):
    HOME.mkdir(parents=True, exist_ok=True)
    config = HOME / 'config.json'
    original = config.read_bytes() if config.exists() else None
    data = json.loads(original) if original is not None else {}
    servers = data.setdefault('mcp', {}).setdefault('servers', {})
    old = servers.get(name, {})
    if name in servers and old.get('env', {}).get('ZCODE_LOCAL_CUA') != name:
        raise RuntimeError(f'Unmanaged MCP server already exists: {name}')
    env['ZCODE_LOCAL_CUA'] = name
    if name == NAME:
        env[MODE] = old.get('env', {}).get(MODE, 'auto')
    servers[name] = {'type': 'stdio', 'command': command, 'args': args, 'env': env,
                     'enabled': old.get('enabled', name in servers), 'timeoutMs': 180000 if name == AI else 60000}
    backup = HOME / 'config.before-desktop-engines.json'
    if original is not None and not backup.exists():
        shutil.copy2(config, backup)
    atomic_json(config, data, original)


def dexter(path):
    exe = str(path.resolve(strict=True))
    if sys.platform == 'win32':
        launcher = ROOT / 'computer_use.py'
        if not launcher.exists():
            raise RuntimeError('Install desktop engines first')
        register(AI, sys.executable, ['-I', str(launcher), 'local-dexter', exe], {'DEXTER_IDLE_S': '300'})
    elif sys.platform == 'darwin':
        launcher = ROOT / 'computer_use.py'
        if not launcher.exists():
            raise RuntimeError('Install desktop engines first')
        register(AI, sys.executable, ['-I', str(launcher), 'local-dexter', exe],
                 {'DEXTER_SERVER_URL': 'ws://127.0.0.1:8765/ws'})
    else:
        raise RuntimeError('No stable Dexter desktop client for Linux')


def stop(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    proc.stdin.close()
    proc.stdout.close()


def start(commands, mode, request, timeout=12):
    # Never retry a tools/call, even when the child exits without responding.
    hello = json.loads(request)
    if hello.get('method') != 'initialize' or 'id' not in hello:
        raise ValueError('Expected MCP initialize')
    if mode not in ('auto', 'cua', 'munim'):
        raise ValueError('Unknown engine')
    for name in (('cua', 'munim') if mode == 'auto' else (mode,)):
        if name not in commands:
            continue
        proc = None
        try:
            proc = subprocess.Popen(commands[name], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    env={**os.environ, 'CUA_DRIVER_RS_TELEMETRY_ENABLED': 'false'})
            proc.stdin.write(request)
            proc.stdin.flush()
            replies = queue.Queue()
            threading.Thread(target=lambda p, q: q.put(p.stdout.readline()),
                             args=(proc, replies), daemon=True).start()
            line = replies.get(timeout=timeout)
            reply = json.loads(line)
            if (not isinstance(reply, dict) or reply.get('id') != hello['id']
                    or not isinstance(reply['result']['capabilities']['tools'], dict)):
                raise ValueError('Invalid initialize response')
            return proc, line
        except (OSError, ValueError, KeyError, TypeError, queue.Empty) as exc:
            print(f'{name}: initialization failed ({type(exc).__name__})', file=sys.stderr)
            if proc:
                stop(proc)
    raise RuntimeError('No available desktop engine')


def serve():
    commands = json.loads((ROOT / 'engines.json').read_bytes())
    proc, first = start(commands, os.getenv(MODE, 'auto'), sys.stdin.buffer.readline())

    relay(proc, first)


def dexter_catalog(line):
    # ZCode validates oneOf locally but treats bare $ref nodes as unconstrained.
    # Inline only Dexter's small, non-recursive ActArgs schema, never tool calls.
    if b'"tools"' not in line:
        return line
    message = json.loads(line)
    result = message.get('result') if isinstance(message, dict) else None
    if not isinstance(result, dict) or not isinstance(result.get('tools'), list):
        return line
    for tool in result['tools']:
        if not isinstance(tool, dict) or tool.get('name') != 'act':
            continue
        schema = tool.get('inputSchema', {})
        definitions = schema.get('$defs')
        if not definitions:
            return line
        budget = 4096

        def expand(node, stack=()):
            nonlocal budget
            budget -= 1
            if budget < 0:
                raise ValueError('Dexter schema expansion limit')
            if isinstance(node, list):
                return [expand(item, stack) for item in node]
            if not isinstance(node, dict):
                return node
            ref = node.get('$ref')
            if ref is not None:
                if not ref.startswith('#/$defs/') or ref in stack or len(stack) > 12:
                    raise ValueError('Unsupported Dexter reference')
                return expand({**definitions[ref[8:]], **{k: v for k, v in node.items() if k != '$ref'}},
                              (*stack, ref))
            return {k: expand(v, stack) for k, v in node.items() if k not in ('$defs', 'discriminator')}

        try:
            tool['inputSchema'] = expand(schema)
        except (KeyError, ValueError, TypeError, AttributeError):
            return line
        return json.dumps(message, separators=(',', ':')).encode() + b'\n'
    return line


def relay(proc, first=None, transform=None):
    def output():
        try:
            for line in proc.stdout:
                sys.stdout.buffer.write(transform(line) if transform else line)
                sys.stdout.buffer.flush()
        except BrokenPipeError:
            proc.terminate()

    try:
        if first is not None:
            sys.stdout.buffer.write(first)
            sys.stdout.buffer.flush()
        reader = threading.Thread(target=output, daemon=True)
        reader.start()
        for line in sys.stdin.buffer:
            proc.stdin.write(line)
            proc.stdin.flush()
        proc.stdin.close()
        reader.join(timeout=3)
    finally:
        stop(proc)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='action', required=True)
    setup = sub.add_parser('install')
    setup.add_argument('--cache', type=Path)
    setup.add_argument('--mac-driver', type=Path)
    sub.add_parser('dexter').add_argument('path', type=Path)
    sub.add_parser('serve')
    sub.add_parser('local-dexter').add_argument('path', type=Path)
    options = parser.parse_args()
    if options.action == 'local-dexter':
        # Windows starts its own model only when no server URL is supplied.
        os.environ.pop('DEXTER_SERVER_URL', None)
        os.environ.pop('DEXTER_API_KEY', None)
        command = [str(options.path)]
        if sys.platform == 'win32':
            command.append('mcp')
        elif sys.platform == 'darwin':
            os.environ['DEXTER_SERVER_URL'] = 'ws://127.0.0.1:8765/ws'
        relay(subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE),
              transform=dexter_catalog)
    elif options.action == 'install':
        install(options.cache, options.mac_driver)
    elif options.action == 'dexter':
        dexter(options.path)
    else:
        serve()
