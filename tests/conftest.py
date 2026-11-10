import asyncio

import pytest

from rft.exceptions import TerminateTaskGroup
from rft.tmux import Tmux


class FakeStdin:
    """Stands in for the tmux control client's stdin; records sent commands."""

    def __init__(self):
        self.written = []
        self.broken = False

    def write(self, data: bytes):
        if self.broken:
            raise BrokenPipeError
        self.written.append(data.decode().rstrip('\n'))

    async def drain(self):
        pass


class FakeProc:
    """Stands in for the `tmux -C` subprocess. Must be created inside a running loop."""

    def __init__(self):
        self.stdin = FakeStdin()
        self.stdout = asyncio.StreamReader()

    def feed(self, lines, eof=True):
        self.stdout.feed_data(''.join(f'{line}\n' for line in lines).encode())
        if eof:
            self.stdout.feed_eof()


def block(*body, num=1, flags=1, end='%end'):
    """Control-mode output block, as produced by tmux for a single command."""
    return [f'%begin 1700000000 {num} {flags}', *body, f'{end} 1700000000 {num} {flags}']


def client_record(name, is_ctrl, session_id):
    return f'{is_ctrl} {session_id} {name}'


def session_record(id, name, active_window_id):
    return f'{id} {active_window_id} {name}'


def window_record(id, name, session_id, index=0, is_active=0):
    return f'{id} {is_active} {index} {session_id} {name}'


def client_line(*args):
    return '!list-clients ' + client_record(*args)


def session_line(*args):
    return '!list-sessions ' + session_record(*args)


def window_line(*args, marker='!list-all-windows', **kwargs):
    return f'{marker} ' + window_record(*args, **kwargs)


async def run_cc(tmux, lines, sent=()):
    """Send `sent` commands, feed `lines` as tmux output, and parse until EOF.

    Returns (fake proc, TerminateTaskGroup raised at EOF).
    """
    proc = FakeProc()
    tmux._tmux_proc = proc
    for cmd in sent:
        await tmux.send_tmux_command(cmd)
    proc.feed(lines)
    with pytest.raises(TerminateTaskGroup) as exc:
        await tmux.process_tmux_cc()
    return proc, exc.value


@pytest.fixture
def conf():
    return {
        'wm': None,
        'tmux_title_rgx': '{session}',
        'ignored_sessions': [],
        'state': {},
        'tmux_cc_cmd': ['tmux', '-C', 'attach'],
    }


@pytest.fixture
def tmux(conf):
    return Tmux(conf)


@pytest.fixture
def populated(tmux):
    """Tmux with 2 sessions (main, work), 3 windows, main client attached to 'main'."""
    tmux._sessions = [
        {'id': '$0', 'name': 'main', 'active_window_id': '@0'},
        {'id': '$1', 'name': 'work', 'active_window_id': '@2'},
    ]
    tmux._windows = [
        {'id': '@0', 'name': 'shell', 'is_active': 1, 'index': 0, 'session_id': '$0'},
        {'id': '@1', 'name': 'logs', 'is_active': 0, 'index': 1, 'session_id': '$0'},
        {'id': '@2', 'name': 'web', 'is_active': 1, 'index': 0, 'session_id': '$1'},
    ]
    tmux.client = {'name': '/dev/pts/1', 'is_ctrl': 0, 'active_session_id': '$0'}
    tmux._clients = {'/dev/pts/1': tmux.client}
    return tmux
