import socket
import sys
import textwrap

import pytest

from hiphop_studio.engines import EngineError, ManagedProcess

SERVER = textwrap.dedent(
    """
    import sys
    from http.server import BaseHTTPRequestHandler, HTTPServer
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
        def log_message(self, *a): pass
    print("starting", flush=True)
    HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
    """
)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def script(tmp_path):
    p = tmp_path / "server.py"
    p.write_text(SERVER)
    return p


def make(tmp_path, script, port, **kw):
    return ManagedProcess(
        "fake",
        [sys.executable, str(script), str(port)],
        tmp_path,
        f"http://127.0.0.1:{port}/",
        tmp_path / "logs" / "fake.log",
        startup_timeout_s=kw.pop("timeout", 20),
        poll_s=0.1,
        **kw,
    )


def test_start_and_stop(tmp_path, script):
    port = free_port()
    p = make(tmp_path, script, port)
    p.start()
    assert p.is_ready() and p.running and not p.attached
    p.stop()
    assert not p.is_ready()
    assert "starting" in p.log_tail()


def test_attaches_to_running_server_and_leaves_it(tmp_path, script):
    port = free_port()
    owner = make(tmp_path, script, port)
    owner.start()
    try:
        other = make(tmp_path, script, port)
        other.start()
        assert other.attached
        other.stop()
        assert owner.is_ready()  # not ours to stop
    finally:
        owner.stop()


def test_early_exit_includes_log_tail(tmp_path):
    port = free_port()
    p = ManagedProcess(
        "crashy",
        [sys.executable, "-c", "print('boom: missing model'); raise SystemExit(3)"],
        tmp_path,
        f"http://127.0.0.1:{port}/",
        tmp_path / "crash.log",
        10,
        poll_s=0.1,
    )
    with pytest.raises(EngineError, match="(?s)code 3.*boom: missing model"):
        p.start()


def test_timeout_stops_process(tmp_path, script):
    port = free_port()
    p = ManagedProcess(
        "slow",
        [sys.executable, "-c", "import time; time.sleep(60)"],
        tmp_path,
        f"http://127.0.0.1:{port}/",
        tmp_path / "slow.log",
        1,
        poll_s=0.1,
    )
    with pytest.raises(EngineError, match="not ready"):
        p.start()
    assert not p.running


def test_bad_command(tmp_path):
    p = ManagedProcess(
        "x",
        ["definitely-not-a-program-xyz"],
        tmp_path,
        "http://127.0.0.1:1/",
        tmp_path / "x.log",
        1,
    )
    with pytest.raises(EngineError, match="could not start"):
        p.start()
