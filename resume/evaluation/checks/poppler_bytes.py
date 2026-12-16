"""Run local Poppler with bounded in-memory input and output."""

from __future__ import annotations

import os
import selectors
import shutil
import subprocess
from time import monotonic
from typing import BinaryIO


_TIMEOUT = 15
_OUTPUT_LIMIT = 2 * 1024**2


def _transfer(process: subprocess.Popen[bytes], payload: bytes) -> bytes:
    assert process.stdin is not None and process.stdout is not None
    deadline = monotonic() + _TIMEOUT
    output = bytearray()
    sent = 0
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdin, selectors.EVENT_WRITE)
        selector.register(process.stdout, selectors.EVENT_READ)
        while selector.get_map():
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(process.args, _TIMEOUT)
            for event, flag in selector.select(remaining):
                if flag == selectors.EVENT_WRITE:
                    sent += _send(selector, event.fileobj, payload[sent:sent + 4096])
                else:
                    _receive(selector, event.fileobj, output)
    if process.wait(timeout=max(0, deadline - monotonic())):
        raise subprocess.CalledProcessError(process.returncode, process.args)
    return bytes(output)


def _send(selector: selectors.BaseSelector, stream: BinaryIO, chunk: bytes) -> int:
    if chunk:
        try:
            return os.write(stream.fileno(), chunk)
        except BrokenPipeError:
            pass
    selector.unregister(stream)
    stream.close()
    return 0


def _receive(selector: selectors.BaseSelector, stream: BinaryIO, output: bytearray) -> None:
    chunk = os.read(stream.fileno(), 65536)
    if not chunk:
        selector.unregister(stream)
        return
    output.extend(chunk)
    if len(output) > _OUTPUT_LIMIT:
        raise subprocess.SubprocessError("Poppler output limit exceeded.")


class PopplerBytes:
    """A Poppler adapter reading the fingerprinted bytes via stdin."""

    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    def run(self, program: str, *arguments: str) -> str | None:
        """Run an installed utility with bounded stdout, such as pdfinfo on stdin."""
        executable = shutil.which(program)
        if executable is None:
            return None
        with subprocess.Popen(
            [executable, *arguments], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, env={**os.environ, "LC_ALL": "C"},
        ) as process:
            try:
                return _transfer(process, self._payload).decode("utf-8")
            finally:
                if process.poll() is None:
                    process.kill()
