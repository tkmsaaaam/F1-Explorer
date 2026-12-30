"""Isolated, offline FastF1 cache for the local regression suites."""

from pathlib import Path
import shutil
import socket
from tempfile import TemporaryDirectory

import fastf1
import pytest


@pytest.fixture
def offline_cache():
    def blocked(*args, **kwargs):
        pytest.fail("Network access attempted during offline regression")

    with TemporaryDirectory() as tmp, pytest.MonkeyPatch.context() as patch:
        patch.setattr(socket.socket, "connect", blocked)
        patch.setattr(socket.socket, "connect_ex", blocked)
        patch.setattr(socket, "getaddrinfo", blocked)
        cache = Path(tmp)
        source = Path("cache")
        shutil.copyfile(source / "fastf1_http_cache.sqlite", cache / "fastf1_http_cache.sqlite")
        fastf1.Cache.configure(cache_dir=str(cache))
        fastf1.Cache.offline_mode(True)
        yield cache
