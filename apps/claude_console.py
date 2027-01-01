"""Narrow Windows console adapter. Only the literal /clear in a bound, idle game tab."""

import subprocess
import sys
import time

import psutil

from apps.claude_control import Binding
from apps.claude_owner import verified_owner
from apps.claude_sessions import CHANNEL_TITLES as TITLES
from apps.growth import read


def target(game):
    """Pin CLI, wrapper and MCP together. Never select a tab by its title or foreground."""
    from scripts.claude_channel_host import active_root, status

    if game not in TITLES:
        raise ValueError("Expected a dedicated game")
    cfg = Binding.load(game, "replay")
    if cfg.scope_game != game:
        raise ValueError("Only dedicated game sessions support clear")
    root = active_root(game)
    host = read(root / "host.json")
    if status(root, cfg) != "ready" or (root / "pending.json").exists():
        raise BlockingIOError("Channel busy or not ready")
    cli = verified_owner(root, host, read(root / "mcp.json"), executable=cfg.claude)
    if not cli:
        raise ValueError("Unverified Claude process")
    return cfg, root, cli


def prompt_state(lines, cursor_x, cursor_index):
    """Match only the CLI's framed, single-line input. Never return terminal content."""
    if not (0 < cursor_index < len(lines) - 1):
        return None
    footer = " ".join(lines[cursor_index + 2 :]).lower()
    if any(
        label in footer for label in ("esc to interrupt", "esc to cancel", "esc to stop", "queued")
    ):
        return None
    # Claude Code uses a non-breaking space between its chevron and typed text.
    line = lines[cursor_index].strip().replace("\u00a0", " ")
    if not all(lines[i].strip().startswith("────") for i in (cursor_index - 1, cursor_index + 1)):
        return None
    if line == "❯" and cursor_x == 2:
        return "empty"
    if line == "❯ /clear" and cursor_x == 8:
        return "clear"
    return None


def inspect_console(cli):
    """Only inspect the target's prompt. Never read queued input records."""
    import win32console as console
    import win32file

    def handle(name, access):
        file = win32file.CreateFile(name, access, 3, None, 3, 0, None)
        return console.PyConsoleScreenBufferType(file.Detach())

    inp = handle("CONIN$", win32file.GENERIC_READ | win32file.GENERIC_WRITE)
    out = handle("CONOUT$", win32file.GENERIC_READ)
    members = console.GetConsoleProcessList()
    if cli.pid not in members or not cli.is_running():
        raise ValueError("Target no longer owns this console")
    info = out.GetConsoleScreenBufferInfo()
    window = info["Window"]
    width = info["Size"].X
    pos = info["CursorPosition"]
    if not window.Top < pos.Y < window.Bottom:
        return inp, None
    lines = [
        out.ReadConsoleOutputCharacter(width, console.PyCOORDType(0, y))
        for y in range(pos.Y - 1, min(window.Bottom, pos.Y + 4) + 1)
    ]
    mode = inp.GetConsoleMode()
    if (
        mode & (console.ENABLE_LINE_INPUT | console.ENABLE_ECHO_INPUT)
        or inp.GetNumberOfConsoleInputEvents()
        or sum(psutil.Process(pid).name().lower() == "claude.exe" for pid in members) != 1
    ):
        return inp, None
    return inp, prompt_state(lines, pos.X, 1)


def _write(inp, *, submit):
    import win32api
    import win32console as console

    records = []
    for char in "\r" if submit else "/clear":
        vk = {"/": 0xBF, "\r": 13}.get(char, ord(char.upper()))
        for down in (True, False):
            record = console.PyINPUT_RECORDType(console.KEY_EVENT)
            record.KeyDown = down
            record.RepeatCount = 1
            record.VirtualKeyCode = vk
            record.VirtualScanCode = win32api.MapVirtualKey(vk, 0)
            record.Char = char
            records.append(record)
    if inp.WriteConsoleInput(records) != len(records):
        raise OSError("Partial console input, no retry")


def worker(game, nonce):
    import win32console as console

    cfg, root, cli = target(game)
    request = read(root / "clear-request.json")
    if (
        request.get("id") != nonce
        or request.get("old") != cfg.resume
        or request.get("game") != game
        or request.get("pid") != cli.pid
        or request.get("created") != cli.create_time()
        or request["until"] <= time.time()
    ):
        raise ValueError("No matching clear request")

    def verify():
        if (
            not cli.is_running()
            or time.time() >= request["until"]
            or read(root / "clear-request.json") != request
            or (root / "pending.json").exists()
        ):
            raise BlockingIOError("Channel changed, no input")

    try:
        console.FreeConsole()
    except console.error:
        pass
    console.AttachConsole(cli.pid)
    try:
        for sample in range(2):
            verify()
            inp, state = inspect_console(cli)
            if state != "empty":
                raise BlockingIOError("请等空闲并保持 Claude 输入框为空。未写入命令。")
            if sample == 0:
                time.sleep(0.08)
        # No global key events, paste, arbitrary strings, or blind Enter.
        verify()
        (root / (nonce + ".clear-attempt")).touch(exist_ok=False)
        _write(inp, submit=False)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            time.sleep(0.08)
            verify()
            inp, state = inspect_console(cli)
            if state == "clear":
                verify()
                _write(inp, submit=True)
                return
        raise BlockingIOError("未能确认输入框里只有 /clear，未发送回车。")
    finally:
        console.FreeConsole()


def submit_clear(game, nonce):
    """A detached helper keeps the calling terminal attached to its own shell."""
    try:
        proc = subprocess.run(
            [
                sys.executable,
                "-E",
                "-s",
                "-B",
                "-X",
                "utf8",
                "-m",
                "apps.claude_console",
                game,
                nonce,
            ],
            creationflags=subprocess.DETACHED_PROCESS,
            capture_output=True,
            encoding="utf8",
            timeout=10,
        )
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError("控制台超时，未自动重试。请检查当前标签页。") from exc
    if proc.returncode:
        if "Access is denied" in proc.stderr or "拒绝访问" in proc.stderr:
            raise PermissionError("请从与对应游戏终端相同权限的 PowerShell 执行。")
        raise RuntimeError(
            proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else "Console unavailable"
        )


if __name__ == "__main__":
    game, nonce = sys.argv[1:]
    worker(game, nonce)
