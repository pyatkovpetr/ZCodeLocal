import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import computer_use as cua

HELLO = b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","clientInfo":{"name":"ZCodeLocal","version":"1"},"capabilities":{}}}\n'


class DesktopTest(unittest.TestCase):
    def test_platforms(self):
        for system, machine, expected in [('Windows', 'AMD64', ['cua', 'munim']),
                                           ('Windows', 'ARM64', ['cua']),
                                           ('Linux', 'aarch64', ['cua', 'munim']),
                                           ('Linux', 'x86_64', ['cua', 'munim']),
                                           ('Darwin', 'arm64', ['cua', 'munim'])]:
            self.assertEqual([x[0] for x in cua.packages(system, machine)], expected)

    def test_config(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(cua, 'HOME', Path(directory)):
            config = cua.HOME / 'config.json'
            config.write_text('{"other":5}')
            cua.register(cua.NAME, 'python', [], {})
            data = json.loads(config.read_bytes())
            entry = data['mcp']['servers'][cua.NAME]
            self.assertFalse(entry['enabled'])
            entry['enabled'] = True
            entry['env'][cua.MODE] = 'munim'
            config.write_text(json.dumps(data))
            cua.register(cua.NAME, 'python', [], {})
            self.assertEqual(json.loads(config.read_bytes()), data)
            with patch.object(sys, 'platform', 'darwin'), patch.object(cua, 'ROOT', Path(directory)):
                (cua.ROOT / 'computer_use.py').touch()
                cua.dexter(Path(sys.executable))
            ai = json.loads(config.read_bytes())['mcp']['servers'][cua.AI]
            self.assertFalse(ai['enabled'])
            self.assertEqual(ai['env']['DEXTER_SERVER_URL'], 'ws://127.0.0.1:8765/ws')

    def test_dexter_catalog(self):
        schema = {'$defs': {'Wait': {'required': ['tool', 'seconds'],
                                    'properties': {'tool': {'const': 'wait'}}}},
                  'properties': {'actions': {'items': {'oneOf': [{'$ref': '#/$defs/Wait'}]}}}}
        tool = {'name': 'act', 'inputSchema': schema}
        line = json.dumps({'result': {'tools': [tool]}}).encode() + b'\n'
        result = json.loads(cua.dexter_catalog(line))['result']['tools'][0]['inputSchema']
        self.assertEqual(result['properties']['actions']['items']['oneOf'], [schema['$defs']['Wait']])
        self.assertNotIn('$defs', result)
        schema['$defs']['Wait'] = {'$ref': '#/$defs/Wait'}
        recursive = json.dumps({'result': {'tools': [tool]}}).encode() + b'\n'
        self.assertEqual(cua.dexter_catalog(recursive), recursive)
        response = b'{"result":{"content":[{"text":"tools"}]}}\n'
        self.assertEqual(cua.dexter_catalog(response), response)

    def test_fallback(self):
        fake = [sys.executable, '-c', 'import json; input(); print(json.dumps(dict(id=1,result=dict(capabilities=dict(tools={})))))']
        for bad in [['no-such-zcode-driver'], [sys.executable, '-c', 'print(123)'],
                    [sys.executable, '-c', 'import time;time.sleep(10)']]:
            commands = {'cua': bad, 'munim': fake}
            child, _ = cua.start(commands, 'auto', HELLO, timeout=1)
            self.assertEqual(child.args, fake)
            cua.stop(child)
        with self.assertRaises(RuntimeError):
            cua.start({'munim': fake}, 'cua', HELLO)
        with self.assertRaises(ValueError):
            cua.start({'munim': fake}, 'auto', b'{"method":"tools/call"}')

    @unittest.skipUnless(os.getenv('ZCODE_TEST_DRIVERS'), 'Requires installed drivers')
    def test_live_catalog(self):
        config = json.loads((cua.HOME / 'config.json').read_bytes())['mcp']['servers'][cua.NAME]
        commands = json.loads((cua.ROOT / 'engines.json').read_bytes())
        for mode in ['auto', *commands]:
            request = HELLO + b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n'
            result = subprocess.run([config['command'], *config['args']], input=request,
                                    capture_output=True, timeout=30, env={**os.environ, cua.MODE: mode})
            self.assertEqual(result.returncode, 0, result.stderr[:500])
            replies = [json.loads(line) for line in result.stdout.splitlines()]
            tools = next(reply for reply in replies if reply.get('id') == 2)['result']['tools']
            self.assertTrue(tools)
            print(mode, replies[0]['result']['serverInfo']['name'], len(tools))


if __name__ == '__main__':
    unittest.main()
