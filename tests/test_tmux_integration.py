"""Tmux state tracking against a real, throwaway tmux server (own socket, no user config)."""
import asyncio
import shutil
import subprocess
import uuid

import pytest

from rft.exceptions import TerminateTaskGroup
from rft.tmux import Tmux

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(shutil.which('tmux') is None, reason='tmux not installed'),
]


@pytest.fixture
def server():
    name = f'rft-test-{uuid.uuid4().hex[:8]}'

    def tmux(*args):
        return subprocess.run(['tmux', '-L', name, '-f', '/dev/null', *args],
                              check=True, capture_output=True, text=True).stdout

    tmux('new-session', '-d', '-s', 'main')
    tmux('new-session', '-d', '-s', 'work')
    tmux('new-window', '-t', 'work')
    yield name, tmux
    subprocess.run(['tmux', '-L', name, 'kill-server'], capture_output=True)


async def wait_for(cond, timeout=3.0):
    for _ in range(int(timeout / 0.05)):
        if cond():
            return
        await asyncio.sleep(0.05)
    raise AssertionError('condition not met in time')


def test_tracks_server_state(conf, server):
    name, tmux_cli = server
    conf['tmux_cc_cmd'] = ['tmux', '-L', name, '-f', '/dev/null', '-C', 'attach', '-t', 'main',
                           '-f', 'no-output,no-detach-on-destroy,ignore-size,active-pane']
    t = Tmux(conf)

    async def go():
        async with asyncio.TaskGroup() as tg:
            tg.create_task(t.run_tmux_cc())
            await wait_for(lambda: t._tmux_proc is not None)
            await t.init()
            await wait_for(lambda: len(t._windows) == 3)
            assert sorted(s['name'] for s in t.get_sessions()) == ['main', 'work']

            tmux_cli('rename-session', '-t', 'work', 'my "job"')
            await wait_for(lambda: any(s['name'] == 'my "job"' for s in t._sessions))

            # window in the session our control client is attached to (main):
            tmux_cli('rename-window', '-t', 'main:0', 'editor')
            await wait_for(lambda: t.get_window(t.get_session('$0')['active_window_id'])['name'] == 'editor')
            tmux_cli('new-window', '-d', '-t', 'main')  # -d: no session-window-changed to piggyback on
            await wait_for(lambda: len(t._windows) == 4)
            tmux_cli('kill-window', '-t', 'main:1')
            await wait_for(lambda: len(t._windows) == 3)

            tmux_cli('kill-window', '-t', '$1:1')
            await wait_for(lambda: len(t._windows) == 2)

            # sessions get re-listed (& thus re-parsed) on creation:
            tmux_cli('new-session', '-d', '-s', 'extra')
            await wait_for(lambda: len(t._sessions) == 3)
            assert sorted(s['name'] for s in t._sessions) == ['extra', 'main', 'my "job"']

            tmux_cli('kill-server')
            await asyncio.sleep(3)
            raise AssertionError('daemon kept running after tmux server died')

    with pytest.raises(ExceptionGroup) as exc:
        asyncio.run(go())
    assert exc.group_contains(TerminateTaskGroup)
    assert exc.value.exceptions[0].exit_code == 3
