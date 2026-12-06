"""MLLP: how hospital interface engines usually send HL7 v2.

MLLP (Minimal Lower Layer Protocol) is a long-lived TCP connection. Each message is wrapped in a
start byte (0x0B) and two end bytes (0x1C 0x0D):

    <VT> MSH|^~\\&|... <FS><CR>

The sender waits for the ACK of each message before sending the next one, so messages on one
connection are processed strictly in order. This server keeps that order: it handles one message
per connection at a time.

This runs locally (Docker Compose). It cannot run on Lambda, which handles requests, not long-
lived connections; on AWS, messages arrive over HTTPS instead (see the README).
"""

from __future__ import annotations

import asyncio
import logging
import socket
from collections.abc import Callable

from .hl7.parser import decode

log = logging.getLogger(__name__)

START_BLOCK = b"\x0b"
END_BLOCK = b"\x1c\r"
MAX_MESSAGE_BYTES = 1_000_000


class FrameTooLarge(Exception):
    pass


def frame(text: str) -> bytes:
    return START_BLOCK + text.encode() + END_BLOCK


class FrameReader:
    """Collects bytes from the socket and returns each complete message.

    TCP is a stream: one read can hold half a message, or two and a half. Bytes before a start
    block are noise and are dropped.
    """

    def __init__(self) -> None:
        self._buffer = bytearray()

    def feed(self, data: bytes) -> list[bytes]:
        self._buffer += data
        messages = []
        while True:
            start = self._buffer.find(START_BLOCK)
            if start == -1:
                self._buffer.clear()
                break
            end = self._buffer.find(END_BLOCK, start + 1)
            if end == -1:
                del self._buffer[:start]
                if len(self._buffer) > MAX_MESSAGE_BYTES:
                    raise FrameTooLarge(f"message over {MAX_MESSAGE_BYTES} bytes")
                break
            messages.append(bytes(self._buffer[start + 1 : end]))
            del self._buffer[: end + len(END_BLOCK)]
        return messages


Handler = Callable[[str], str | None]  # message text -> ACK text, or None to send no ACK


async def start_server(handle: Handler, host: str, port: int) -> asyncio.Server:
    async def on_connection(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        peer = writer.get_extra_info("peername")
        log.info("MLLP connection from %s", peer)
        frames = FrameReader()
        try:
            while data := await reader.read(65536):
                for payload in frames.feed(data):
                    # The handler talks to the database; run it in a thread so other
                    # connections are not blocked meanwhile.
                    ack = await asyncio.to_thread(handle, decode(payload))
                    if ack is None:
                        # No ACK and close: the sender keeps the message and resends it later.
                        return
                    writer.write(frame(ack))
                    await writer.drain()
        except FrameTooLarge as error:
            log.warning("closing MLLP connection from %s: %s", peer, error)
        except ConnectionResetError:
            log.info("MLLP connection from %s reset by the sender", peer)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except ConnectionResetError:
                pass

    return await asyncio.start_server(on_connection, host, port)


def send(host: str, port: int, text: str, timeout: float = 30) -> str:
    """Send one message over MLLP and wait for its ACK."""
    with socket.create_connection((host, port), timeout=timeout) as sock:
        sock.sendall(frame(text))
        frames = FrameReader()
        while True:
            data = sock.recv(65536)
            if not data:
                raise ConnectionError("connection closed before an ACK arrived")
            replies = frames.feed(data)
            if replies:
                return decode(replies[0])
