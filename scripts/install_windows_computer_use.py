"""Register the Windows fallback in ZCode settings; activation is opt-in."""
import json
import shutil
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile


def install(config: Path) -> None:
    if sys.platform != 'win32':
        raise SystemExit('Windows required')
    server = Path(__file__).with_name('windows_computer_use.py').resolve(strict=True)
    config.parent.mkdir(parents=True, exist_ok=True)
    original = config.read_bytes() if config.exists() else None
    data = json.loads(original) if original is not None else {}
    servers = data.setdefault('mcp', {}).setdefault('servers', {})
    name = 'windows-computer-use'
    entry = {'command': sys.executable, 'args': ['-I', str(server)], 'enabled': False}
    if name in servers:
        if servers[name].get('args') != entry['args']:
            raise SystemExit('Existing MCP entry points elsewhere; check settings')
        entry['enabled'] = servers[name].get('enabled', False)
        entry = {**servers[name], **entry}
    servers[name] = entry
    with NamedTemporaryFile(dir=config.parent, delete=False) as out:
        out.write((json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode())
    temp = Path(out.name)
    try:
        if (config.read_bytes() if config.exists() else None) != original:
            raise SystemExit('Config changed during setup; try again')
        backup = config.with_suffix('.before-windows-cua.json')
        if original is not None and not backup.exists():
            shutil.copy2(config, backup)
        temp.replace(config)
    finally:
        temp.unlink(missing_ok=True)
    print('Registered windows-computer-use. Enable it in Settings > MCP.')


if __name__ == '__main__':
    install(Path.home() / '.zcode' / 'cli' / 'config.json')
