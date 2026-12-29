"""Tools for the owned mobile browser fixture; native SendInput is overridden."""
import asyncio
import json
import os
import subprocess
from pathlib import Path
from aiohttp import web
from remmie.windows import WindowsInput

EDGE = Path(r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe')


class RecordingInput(WindowsInput):
    def __init__(self):
        super().__init__()
        self.events = []

    def _send(self, packet):
        if packet.type == 0:
            self.events.append(('mouse', packet.mouse.dwFlags, packet.mouse.dx, packet.mouse.dy, packet.mouse.mouseData))
        else:
            self.events.append(('key', packet.key.wScan, packet.key.dwFlags))


class Browser:
    def __init__(self, socket):
        self.socket, self.request_id = socket, 0

    async def call(self, method, **params):
        self.request_id += 1
        await self.socket.send_json({'id': self.request_id, 'method': method, 'params': params})
        while True:
            reply = await self.socket.receive_json(timeout=10)
            if reply.get('id') == self.request_id:
                if 'error' in reply:
                    raise AssertionError(reply['error'])
                return reply.get('result', {})

    async def eval(self, expression):
        result = await self.call('Runtime.evaluate', expression=expression, returnByValue=True,awaitPromise=True)
        if 'exceptionDetails' in result:
            raise AssertionError(result['exceptionDetails'])
        return result['result'].get('value')

    async def wait(self, expression, timeout=16):
        async with asyncio.timeout(timeout):
            while True:
                value = await self.eval(expression)
                if value:
                    return value
                await asyncio.sleep(.1)

    async def enter_password(self, password):
        await self.eval("document.querySelector('#server').value=location.origin;"
                        f"document.querySelector('#password').value={json.dumps(password)};"
                        "document.querySelector('#connect-form').requestSubmit()")

    async def press(self, kind, **fields):
        await self.call('Input.dispatchKeyEvent', type=kind, **fields)


async def listen(app):
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, '127.0.0.1', 0).start()
    return runner, f'http://127.0.0.1:{runner.addresses[0][1]}'


async def browser_socket(client, profile):
    port_path = profile / 'DevToolsActivePort'
    async with asyncio.timeout(15):
        while not port_path.exists():
            await asyncio.sleep(.1)
        port = port_path.read_text().splitlines()[0]
        async with client.get(f'http://127.0.0.1:{port}/json/list') as response:
            targets = await response.json()
    url = next(target['webSocketDebuggerUrl'] for target in targets if target['type'] == 'page')
    return client.ws_connect(url)


async def close_owned_browser(work, profile, process):
    work, profile = work.resolve(), profile.resolve()
    if profile.parent.parent != work or profile.name != 'browser' or not profile.parent.name.startswith('remmie-'):
        raise ValueError('Refusing cleanup outside an owned fixture profile')
    shell = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    script = Path(__file__).resolve().parent / 'Close-OwnedBrowser.ps1'
    result = await asyncio.to_thread(subprocess.run, [str(shell), '-NoProfile', '-ExecutionPolicy', 'Bypass',
        '-File', str(script), '-WorkRoot', str(work), '-FixtureProfile', str(profile)],
        capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError('Owned browser cleanup failed: ' + result.stderr.strip())
    if process and process.poll() is None:
        process.terminate()
        process.wait(timeout=5)


async def check_input(browser, recorder):
    x, y = await browser.eval("(()=>{const r=document.querySelector('video').getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2]})()")
    await browser.call('Input.dispatchMouseEvent', type='mousePressed', x=x, y=y, button='left', clickCount=1)
    await browser.call('Input.dispatchMouseEvent', type='mouseReleased', x=x, y=y, button='left', clickCount=1)
    await browser.call('Input.dispatchMouseEvent', type='mouseWheel', x=x, y=y, deltaX=0, deltaY=120)
    await browser.press('rawKeyDown', key='a', code='KeyA', windowsVirtualKeyCode=65)
    await browser.press('keyUp', key='a', code='KeyA', windowsVirtualKeyCode=65)
    await browser.press('rawKeyDown', key='Shift', code='ShiftLeft', windowsVirtualKeyCode=16, modifiers=8)
    await browser.eval("document.querySelector('#session-toggle').focus()")
    await browser.press('keyUp', key='Shift', code='ShiftLeft', windowsVirtualKeyCode=16)
    async with asyncio.timeout(6):
        while ('key', 0x2A, 0x000A) not in recorder.events:
            await asyncio.sleep(.05)
    assert ('key', 0x1E, 0x0008) in recorder.events
    assert ('key', 0x1E, 0x000A) in recorder.events
    flags = [event[1] for event in recorder.events if event[0] == 'mouse']
    assert all(flag in flags for flag in (0xC001, 0x0002, 0x0004, 0x0800)), flags
    assert not recorder.keys and not recorder.buttons
