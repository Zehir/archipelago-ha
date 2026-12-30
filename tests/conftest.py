"""Fixtures: a fake Archipelago server on a local port."""

from aiohttp import web
import pytest

from fake_server import FakeServer


@pytest.fixture(autouse=True)
def _integration(enable_custom_integrations, socket_enabled):
    """Load the custom integration; the fake server listens on 127.0.0.1."""


@pytest.fixture
async def server(unused_tcp_port):
    fake = FakeServer(password="secret")
    runner = web.AppRunner(fake.app())
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", unused_tcp_port).start()
    fake.address = f"127.0.0.1:{unused_tcp_port}"
    yield fake
    for ws in list(fake.clients):  # a test may leave its room loaded
        await ws.close()
    await runner.cleanup()
