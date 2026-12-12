import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import windows_computer_use as cua
from install_windows_computer_use import install


class WindowsComputerUseTest(unittest.TestCase):
    def test_registration_preserves_settings_and_opt_in(self):
        with tempfile.TemporaryDirectory() as root:
            config = Path(root) / 'config.json'
            original = {'plugins': {}, 'mcp': {'servers': {'existing': {'enabled': True}}}}
            config.write_text(json.dumps(original))
            install(config)
            data = json.loads(config.read_bytes())
            entry = data['mcp']['servers']['windows-computer-use']
            self.assertFalse(entry['enabled'])
            entry['enabled'] = True
            config.write_text(json.dumps(data))
            install(config)
            self.assertEqual(json.loads(config.read_bytes()), data)
            self.assertEqual(json.loads(config.with_suffix('.before-windows-cua.json').read_bytes()), original)

    @patch.object(cua.gui, 'click')
    def test_click(self, click):
        with self.assertRaises(ValueError):
            cua.pointer(-1, 20, 'click')
        click.assert_not_called()
        cua.pointer(20, 20, 'double')
        self.assertEqual(click.call_args.kwargs['clicks'], 2)

    @patch.object(cua.gui, 'failSafeCheck')
    @patch('ctypes.windll.user32.SendInput', return_value=6)
    def test_unicode(self, send, check):
        cua.type_text('Я🙂')
        check.assert_called_once()
        count, events, size = send.call_args.args
        self.assertEqual(count, 6)
        self.assertIn(size, (28, 40))
        self.assertEqual([e.payload.key.scan for e in events[::2]], [1071, 0xd83d, 0xde42])
        self.assertEqual([e.payload.key.flags for e in events], [4, 6] * 3)
        send.return_value = 0
        with self.assertRaises(RuntimeError):
            cua.type_text('x')


if __name__ == '__main__':
    unittest.main()
