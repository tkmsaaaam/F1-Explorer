"""A small synchronous driver for Chrome pages over the DevTools protocol.

Kaleido needs Chrome and FastF1 needs websockets, so nothing else is installed.
Choreographer, Kaleido's driver, is not used to control pages: it waits for
Chrome's stderr to close, and an updater started by Chrome can hold that open.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
import time
from typing import Any

from choreographer.browsers.chromium import Chromium
from websockets.sync.client import ClientConnection, connect

WAIT_SECONDS = 15
# Installed before the page's own scripts, so failures inside Plotly callbacks count.
_ERROR_HOOK = """
window.pageErrors = [];
addEventListener("error", event => pageErrors.push(String(event.error?.stack || event.message)));
addEventListener("unhandledrejection", event => pageErrors.push(String(event.reason?.stack || event.reason)));
"""


def wait_for(read: Callable[[], Any], accept: Callable[[Any], bool], description: str) -> Any:
    """Poll, because Plotly redraws asynchronously; report the last value on timeout."""
    deadline = time.monotonic() + WAIT_SECONDS
    while not accept(value := read()):
        assert time.monotonic() < deadline, f"timed out waiting for {description}; last value: {value!r}"
        time.sleep(0.05)
    return value


class Chrome:
    """Send commands to a running browser."""

    def __init__(self, socket: ClientConnection, downloads: Path) -> None:
        self.downloads = downloads
        self._socket = socket
        self._last_id = 0

    def send(self, command: str, session: str | None = None, **params: Any) -> dict[str, Any]:
        self._last_id += 1
        message = {"id": self._last_id, "method": command, "params": params}
        self._socket.send(json.dumps(message | ({"sessionId": session} if session else {})))
        while (response := json.loads(self._socket.recv(WAIT_SECONDS))).get("id") != self._last_id:
            pass  # protocol events are not used
        assert "error" not in response, f"{command}: {response['error']}"
        return response["result"]

    def open(self, url: str) -> "Page":
        """Load ``url`` in a new tab, as opening a shared link does."""
        return Page(self, self.send("Target.createTarget", url="about:blank")["targetId"], url)


@contextmanager
def launch_chrome(folder: Path) -> Iterator[Chrome]:
    """Run a headless browser with an empty profile in ``folder``."""
    executable = Chromium.find_browser(skip_local=False)
    assert executable, "Chrome is required; install it or run choreo_get_chrome"
    profile = folder / "profile"
    process = subprocess.Popen([
        executable, "--headless", "--remote-debugging-port=0", f"--user-data-dir={profile}",
        "--no-first-run", "--disable-background-networking", "--disable-component-update", "about:blank",
    ], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        port_file = profile / "DevToolsActivePort"
        port, path = wait_for(lambda: port_file.read_text().split() if port_file.is_file() else [],
                              lambda lines: len(lines) == 2, "Chrome to start")
        with connect(f"ws://127.0.0.1:{port}{path}", max_size=None, proxy=None) as socket:
            chrome = Chrome(socket, folder / "downloads")
            chrome.send("Browser.setDownloadBehavior", behavior="allow", downloadPath=str(chrome.downloads))
            yield chrome
            chrome.send("Browser.close")
        process.wait(WAIT_SECONDS)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


class Page:
    """Real mouse input and rendered text of one report page."""

    def __init__(self, chrome: Chrome, target: str, url: str) -> None:
        self._chrome = chrome
        self._target = target
        self._session = chrome.send("Target.attachToTarget", targetId=target, flatten=True)["sessionId"]
        self.send("Page.enable")
        self.send("Emulation.setDeviceMetricsOverride", width=1400, height=1000, deviceScaleFactor=1, mobile=False)
        self.send("Page.addScriptToEvaluateOnNewDocument", source=_ERROR_HOOK)
        self.send("Page.navigate", url=url)
        self.wait("location.href !== 'about:blank' && document.readyState === 'complete'", "the page to load")

    def close(self) -> None:
        self._chrome.send("Target.closeTarget", targetId=self._target)

    def send(self, command: str, **params: Any) -> dict[str, Any]:
        return self._chrome.send(command, self._session, **params)

    def evaluate(self, expression: str) -> Any:
        result = self.send("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
        assert "exceptionDetails" not in result, result["exceptionDetails"]
        return result["result"].get("value")

    def call(self, function: str, *args: Any) -> Any:
        return self.evaluate(f"({function})({', '.join(json.dumps(arg) for arg in args)})")

    def wait(self, expression: str, description: str) -> None:
        wait_for(lambda: self.evaluate(expression), bool, description)

    def errors(self) -> list[str]:
        return self.evaluate("window.pageErrors")

    def click(self, find: str, *args: Any) -> None:
        """Press the element returned by the JS function ``find`` where a user would."""
        locate = f"""(...args) => {{
          const target = ({find})(...args);
          if (!target) return "missing";
          target.scrollIntoView({{block: "center", behavior: "instant"}});
          const box = target.getBoundingClientRect();
          const x = box.x + box.width / 2, y = box.y + box.height / 2;
          const hit = document.elementFromPoint(x, y);
          const label = `${{Math.round(x)}},${{Math.round(y)}} in ${{innerWidth}}x${{innerHeight}}`;
          return target.contains(hit) ? {{x, y}} : `covered or off screen at ${{label}}`;
        }}"""
        point = wait_for(lambda: self.call(locate, *args), lambda value: isinstance(value, dict),
                         f"a clickable element for {args}")
        for kind, buttons in (("mouseMoved", 0), ("mousePressed", 1), ("mouseReleased", 0)):
            self.send("Input.dispatchMouseEvent", type=kind, x=point["x"], y=point["y"], buttons=buttons,
                      button="none" if kind == "mouseMoved" else "left", clickCount=0 if kind == "mouseMoved" else 1)
