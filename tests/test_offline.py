import socket
import pytest
from karton_motion.storage.offline import OfflineGuard


def test_offline_guard_blocks_external_and_restores_socket():
    original=socket.socket.connect
    with OfflineGuard(allow_loopback=False) as guard:
        with socket.socket() as sock:
            with pytest.raises(RuntimeError):sock.connect(("203.0.113.1",443))
        assert len(guard.blocked)==1
    assert socket.socket.connect is original
