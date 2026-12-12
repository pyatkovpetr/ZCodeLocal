"""Local stdio fallback for Windows builds without the private CUA runtime.
Requires Python 3.13, mcp==2.3.0, PyAutoGUI==0.9.54 and Pillow.
"""
import io
from typing import Literal

import pyautogui as gui
from mcp.server.mcpserver import Image, MCPServer
from PIL import ImageGrab

server = MCPServer('Windows Computer Use')


@server.tool(structured_output=False)
def screenshot() -> Image:
    """Capture the primary display. Coordinates are native pixels from the top left."""
    frame = ImageGrab.grab()
    if frame.size != tuple(gui.size()):
        raise RuntimeError('Screen and input coordinate spaces differ')
    buffer = io.BytesIO()
    frame.convert('RGB').save(buffer, format='JPEG', quality=88)
    return Image(data=buffer.getvalue(), format='jpeg')


@server.tool()
def pointer(x: int, y: int, action: Literal['move', 'click', 'double', 'right'] = 'move') -> str:
    """Move or click on the primary display using screenshot coordinates."""
    if not gui.onScreen(x, y):
        raise ValueError('Point outside the primary display')
    if action == 'move':
        gui.moveTo(x, y)
    else:
        gui.click(x, y, clicks=2 if action == 'double' else 1, interval=0.12,
                  button='right' if action == 'right' else 'left')
    return f'{action} at {x}, {y}'


@server.tool()
def scroll(steps: int) -> str:
    """Scroll under the pointer. Positive is up, negative is down."""
    if not 1 <= abs(steps) <= 20:
        raise ValueError('Use 1 to 20 steps')
    gui.scroll(steps)
    return 'Scrolled'


@server.tool()
def shortcut(keys: list[str]) -> str:
    """Press one key or chord in the focused window, e.g. ['ctrl', 'a']."""
    if not 1 <= len(keys) <= 4 or not all(gui.isValidKey(k) for k in keys):
        raise ValueError('Expected 1 to 4 valid PyAutoGUI keys')
    gui.hotkey(*keys)
    return 'Pressed'


@server.tool()
def type_text(text: str) -> str:
    """Type Unicode text into the focused window without changing the clipboard."""
    import ctypes
    from ctypes import wintypes as w

    # INPUT's union must include the larger MOUSEINPUT layout on both Windows ABIs.
    class Mouse(ctypes.Structure):
        _fields_ = [('x', w.LONG), ('y', w.LONG), ('data', w.DWORD), ('flags', w.DWORD),
                    ('time', w.DWORD), ('extra', ctypes.c_size_t)]

    class Key(ctypes.Structure):
        _fields_ = [('vk', w.WORD), ('scan', w.WORD), ('flags', w.DWORD),
                    ('time', w.DWORD), ('extra', ctypes.c_size_t)]

    class Payload(ctypes.Union):
        _fields_ = [('mouse', Mouse), ('key', Key)]

    class Input(ctypes.Structure):
        _fields_ = [('kind', w.DWORD), ('payload', Payload)]

    if not 1 <= len(text) <= 2000:
        raise ValueError('Expected 1 to 2000 characters')
    gui.failSafeCheck()
    units = memoryview(text.encode('utf-16-le')).cast('H')
    events = (Input * (2 * len(units)))(*(
        Input(1, Payload(key=Key(0, unit, flags))) for unit in units for flags in (4, 6)
    ))
    if ctypes.windll.user32.SendInput(len(events), events, ctypes.sizeof(Input)) != len(events):
        raise RuntimeError('Windows blocked some or all input; check focus and privileges')
    return 'Typed'


if __name__ == '__main__':
    server.run(transport='stdio')
