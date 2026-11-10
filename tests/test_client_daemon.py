"""Client CLI -> socket -> daemon command protocol."""
import asyncio
import os
import socket
import tempfile
import threading
from unittest.mock import AsyncMock, Mock

import pytest
from click.testing import CliRunner

import rft.bin.main_client as main_client
import rft.client as client_mod
from rft.daemon import Daemon
from rft.exceptions import TerminateTaskGroup


class FakeWriter:
    def close(self):
        pass

    async def wait_closed(self):
        pass


@pytest.fixture
def daemon():
    """Daemon without __init__ side effects (singleton lock, i3, config)."""
    d = Daemon.__new__(Daemon)
    d.logger = Mock()
    d.rft = Mock(switch_window=AsyncMock(), kill_window=AsyncMock(), switch_session=AsyncMock(),
                  kill_session=AsyncMock())
    return d


def handle(daemon, request: str):
    async def go():
        reader = asyncio.StreamReader()
        reader.feed_data(f'{request}\n'.encode())
        reader.feed_eof()
        await daemon.handle_client(reader, FakeWriter())
    asyncio.run(go())


def cli_request(monkeypatch, *args) -> str:
    """Run the rft CLI and return the request line it would send to the daemon."""
    sent = []
    monkeypatch.setattr(client_mod, 'load_config', lambda: {'socket_path': '/nonexistent'})
    monkeypatch.setattr(client_mod.Client, 'send_cmd', lambda self, cmd: sent.append(cmd))
    result = CliRunner().invoke(main_client.main, list(args))
    assert result.exit_code == 0, result.output
    return sent[0]


@pytest.mark.parametrize('args, method, kwargs', [
    (['sw'], 'switch_window', {'global_scope': True, 'session_name': None}),
    (['sw', '--global_scope', 'false'], 'switch_window', {'global_scope': False, 'session_name': None}),
    (['sw', '--session_name', 'work'], 'switch_window', {'global_scope': True, 'session_name': 'work'}),
    (['kw', '--session_name', 'my work'], 'kill_window', {'global_scope': True, 'session_name': 'my work'}),
    (['ss'], 'switch_session', {}),
    (['ks'], 'kill_session', {}),
])
def test_cli_command_reaches_daemon_method(monkeypatch, daemon, args, method, kwargs):
    handle(daemon, cli_request(monkeypatch, *args))
    getattr(daemon.rft, method).assert_awaited_once_with(**kwargs)


@pytest.mark.parametrize('request_line', ['bogus', ''])
def test_unknown_command_logs_error(daemon, request_line):
    handle(daemon, request_line)
    daemon.logger.error.assert_called_once()
    daemon.rft.switch_window.assert_not_awaited()


def test_client_sends_line_over_unix_socket(monkeypatch):
    sock_dir = tempfile.mkdtemp(prefix='rft-test-')  # short path; AF_UNIX paths are length-limited
    sock_path = os.path.join(sock_dir, 's.sock')
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(sock_path)
    server.listen(1)
    received = []

    def accept():
        conn, _ = server.accept()
        with conn:
            received.append(conn.makefile().readline())

    t = threading.Thread(target=accept)
    t.start()
    try:
        monkeypatch.setattr(client_mod, 'load_config', lambda: {'socket_path': sock_path})
        client_mod.Client().send_cmd('sw 1 ')
        t.join(timeout=5)
    finally:
        server.close()
        os.unlink(sock_path)
        os.rmdir(sock_dir)
    assert received == ['sw 1 \n']


@pytest.mark.parametrize('stale_socket', [False, True])
def test_client_exits_1_when_daemon_not_running(monkeypatch, tmp_path, stale_socket):
    sock_path = str(tmp_path / 's.sock')
    if stale_socket:  # socket file left behind by a killed daemon
        s = socket.socket(socket.AF_UNIX)
        s.bind(sock_path)
        s.close()
    monkeypatch.setattr(client_mod, 'load_config', lambda: {'socket_path': sock_path})
    with pytest.raises(SystemExit) as exc:
        client_mod.Client().send_cmd('ss')
    assert exc.value.code == 1


def test_guarded_action_logs_unexpected_errors(daemon):
    async def boom():
        raise KeyError('x')
    asyncio.run(daemon._guarded(boom()))
    daemon.logger.exception.assert_called_once()


def test_guarded_action_propagates_termination(daemon):
    async def stop():
        raise TerminateTaskGroup(5)
    with pytest.raises(TerminateTaskGroup):
        asyncio.run(daemon._guarded(stop()))


@pytest.mark.parametrize('request_line, kwargs', [
    ('sw', {'global_scope': True, 'session_name': None}),
    ('sw 0', {'global_scope': False, 'session_name': None}),
    ('sw 1 ', {'global_scope': True, 'session_name': None}),
    ('sw 1 my session', {'global_scope': True, 'session_name': 'my session'}),
])
def test_lenient_window_request_parsing(daemon, request_line, kwargs):
    handle(daemon, request_line)
    daemon.rft.switch_window.assert_awaited_once_with(**kwargs)


@pytest.mark.parametrize('request_line', ['sw x', 'kw 2 main'])
def test_invalid_window_request_logs_error(daemon, request_line):
    handle(daemon, request_line)
    daemon.logger.error.assert_called_once()
    daemon.rft.switch_window.assert_not_awaited()
    daemon.rft.kill_window.assert_not_awaited()
