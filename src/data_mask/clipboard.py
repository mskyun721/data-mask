"""클립보드 읽기·쓰기. 지원 환경이 아니면 ClipboardUnavailable."""
import shutil
import subprocess
import sys


class ClipboardUnavailable(Exception):
    pass


def _commands():
    if sys.platform == "darwin":
        return ["pbpaste"], ["pbcopy"]
    if sys.platform == "win32":
        return ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"], ["clip"]
    if shutil.which("wl-paste"):
        return ["wl-paste", "-n"], ["wl-copy"]
    return ["xclip", "-selection", "clipboard", "-o"], ["xclip", "-selection", "clipboard"]


def read() -> str:
    command = _commands()[0]
    if not shutil.which(command[0]):
        raise ClipboardUnavailable(command[0])
    return subprocess.run(command, capture_output=True, check=True, timeout=10).stdout.decode("utf-8", "replace")


def write(text: str) -> None:
    command = _commands()[1]
    if not shutil.which(command[0]):
        raise ClipboardUnavailable(command[0])
    encoding = "utf-16" if sys.platform == "win32" else "utf-8"
    subprocess.run(command, input=text.encode(encoding), check=True, timeout=10)
