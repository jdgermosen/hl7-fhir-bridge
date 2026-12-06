import asyncio
import threading

import pytest

from hl7_fhir_bridge import mllp
from hl7_fhir_bridge.mllp import FrameReader, FrameTooLarge, frame

from .conftest import sample


def test_frame_wraps_the_message():
    assert frame("MSH|x") == b"\x0bMSH|x\x1c\r"


def test_reader_handles_split_and_joined_messages():
    reader = FrameReader()
    data = frame("ONE") + frame("TWO") + frame("THREE")
    assert reader.feed(data[:3]) == []
    assert reader.feed(data[3:10]) == [b"ONE"]  # ONE is bytes 0-5; TWO is cut off
    assert reader.feed(data[10:]) == [b"TWO", b"THREE"]


def test_reader_drops_noise_before_a_start_block():
    assert FrameReader().feed(b"noise" + frame("MSG")) == [b"MSG"]


def test_reader_limits_message_size():
    reader = FrameReader()
    with pytest.raises(FrameTooLarge):
        reader.feed(b"\x0b" + b"x" * (mllp.MAX_MESSAGE_BYTES + 1))


@pytest.fixture
def server():
    """An MLLP server on a free port whose handler records messages and answers 'ACK n'."""
    received: list[str] = []

    def handle(text: str) -> str | None:
        received.append(text)
        return None if text == "NO ACK" else f"ACK {len(received)}"

    loop = asyncio.new_event_loop()
    srv = loop.run_until_complete(mllp.start_server(handle, "127.0.0.1", 0))
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    yield srv.sockets[0].getsockname()[1], received

    async def stop() -> None:
        srv.close()
        await srv.wait_closed()  # waits for open connections to finish

    asyncio.run_coroutine_threadsafe(stop(), loop).result(timeout=5)
    loop.call_soon_threadsafe(loop.stop)
    thread.join(timeout=5)
    loop.close()


def test_send_and_receive(server):
    port, received = server
    message = sample("adt_a01_admit")
    assert mllp.send("127.0.0.1", port, message) == "ACK 1"
    assert received == [message]


def test_no_ack_closes_the_connection(server):
    port, _ = server
    with pytest.raises(ConnectionError):
        mllp.send("127.0.0.1", port, "NO ACK")
