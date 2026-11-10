"""Control-mode output parsing in Tmux.process_tmux_cc / send_tmux_command."""
import asyncio
import logging

import pytest

from rft.exceptions import TerminateTaskGroup
from rft.tmux import (LIST_ALL_WINDOWS_CMD, LIST_CLIENTS_CMD, LIST_SESSIONS_CMD,
                      list_session_windows_cmd)

from conftest import FakeProc, block, client_line, run_cc, session_line, window_line


def test_block_dispatched_to_processor_of_sent_command(tmux):
    lines = block(session_line('$0', 'main', '@0'), session_line('$1', 'work', '@2'))
    asyncio.run(run_cc(tmux, lines, sent=[LIST_SESSIONS_CMD]))
    assert [s['name'] for s in tmux._sessions] == ['main', 'work']


def test_multiple_blocks_matched_in_send_order(tmux):
    lines = [
        *block(client_line('/dev/pts/1', 0, '$0'), num=1),
        *block(session_line('$0', 'main', '@0'), num=2),
        *block(window_line('@0', 'shell', '$0'), num=3),
    ]
    asyncio.run(run_cc(tmux, lines, sent=[LIST_CLIENTS_CMD, LIST_SESSIONS_CMD, LIST_ALL_WINDOWS_CMD]))
    assert list(tmux._clients) == ['/dev/pts/1']
    assert [s['id'] for s in tmux._sessions] == ['$0']
    assert [w['id'] for w in tmux._windows] == ['@0']
    assert not tmux._pending_blocks


def test_initial_attach_block_does_not_consume_pending_command(tmux):
    # tmux emits an empty flags=0 block for the attach command itself
    lines = [*block(flags=0), *block(session_line('$0', 'main', '@0'))]
    asyncio.run(run_cc(tmux, lines, sent=[LIST_SESSIONS_CMD]))
    assert [s['name'] for s in tmux._sessions] == ['main']


def test_empty_block_clears_stale_state(tmux):
    tmux._sessions = [{'id': '$9', 'name': 'gone', 'active_window_id': '@9'}]
    asyncio.run(run_cc(tmux, block(), sent=[LIST_SESSIONS_CMD]))
    assert tmux._sessions == []


def test_block_of_command_without_marker_is_ignored(tmux, populated):
    before = list(populated._sessions)
    asyncio.run(run_cc(populated, block(), sent=['kill-window -t $0:@1']))
    assert populated._sessions == before
    assert not populated._pending_blocks


def test_error_block_logs_tmux_message_and_keeps_queue_in_sync(tmux, caplog):
    lines = [
        *block("can't find session: nope", end='%error', num=1),
        *block(session_line('$0', 'main', '@0'), num=2),
    ]
    with caplog.at_level(logging.ERROR):
        asyncio.run(run_cc(tmux, lines, sent=['list-windows -t nope', LIST_SESSIONS_CMD]))
    assert "can't find session: nope" in caplog.text
    assert [s['name'] for s in tmux._sessions] == ['main']


def test_error_block_does_not_call_processor(tmux):
    tmux._sessions = [{'id': '$0', 'name': 'main', 'active_window_id': '@0'}]
    lines = block(session_line('$1', 'x', '@1'), 'boom', end='%error')
    asyncio.run(run_cc(tmux, lines, sent=[LIST_SESSIONS_CMD]))
    assert [s['name'] for s in tmux._sessions] == ['main']


def test_marker_line_without_payload_is_skipped(tmux):
    lines = block('!list-sessions', session_line('$0', 'main', '@0'))
    asyncio.run(run_cc(tmux, lines, sent=[LIST_SESSIONS_CMD]))
    assert [s['name'] for s in tmux._sessions] == ['main']


def test_eof_without_exit_terminates(tmux):
    _, exc = asyncio.run(run_cc(tmux, []))
    assert exc.exit_code == 3


def test_exit_terminates_before_reading_further(tmux):
    lines = ['%exit', *block(session_line('$0', 'main', '@0'))]
    _, exc = asyncio.run(run_cc(tmux, lines, sent=[LIST_SESSIONS_CMD]))
    assert exc.exit_code == 3
    assert tmux._sessions == []


@pytest.mark.parametrize('notification, expected_cmd', [
    ('%sessions-changed', LIST_SESSIONS_CMD),
    ('%unlinked-window-add @5', LIST_ALL_WINDOWS_CMD),
    ('%window-add @5', LIST_ALL_WINDOWS_CMD),
    ('%unlinked-window-close @5', LIST_ALL_WINDOWS_CMD),
    ('%window-close @5', LIST_ALL_WINDOWS_CMD),
    ('%session-window-changed $0 @1', LIST_ALL_WINDOWS_CMD),
    ('%client-session-changed /dev/pts/9 $0 main', LIST_CLIENTS_CMD),  # unknown client
    ('%client-detached /dev/pts/1', LIST_CLIENTS_CMD),
])
def test_notifications_trigger_refresh(tmux, notification, expected_cmd):
    proc, _ = asyncio.run(run_cc(tmux, [notification]))
    assert proc.stdin.written == [expected_cmd]


def test_send_command_tracks_marker(tmux):
    async def go():
        tmux._tmux_proc = FakeProc()
        await tmux.send_tmux_command(LIST_CLIENTS_CMD)
        await tmux.send_tmux_command('kill-window -t $0:@1')
        await tmux.send_tmux_command(list_session_windows_cmd('$0'))
    asyncio.run(go())
    assert list(tmux._pending_blocks) == ['!list-clients', None, '!list-session-windows']


def test_send_command_without_proc_terminates(tmux):
    with pytest.raises(TerminateTaskGroup) as exc:
        asyncio.run(tmux.send_tmux_command(LIST_SESSIONS_CMD))
    assert exc.value.exit_code == 4


def test_send_command_to_dead_proc_terminates(tmux):
    async def go():
        tmux._tmux_proc = FakeProc()
        tmux._tmux_proc.stdin.broken = True
        await tmux.send_tmux_command(LIST_SESSIONS_CMD)
    with pytest.raises(TerminateTaskGroup) as exc:
        asyncio.run(go())
    assert exc.value.exit_code == 3


def test_init_without_proc_terminates(tmux):
    with pytest.raises(TerminateTaskGroup) as exc:
        asyncio.run(tmux.init())
    assert exc.value.exit_code == 4


@pytest.mark.parametrize('notification', ['%window-renamed', '%unlinked-window-renamed'])
def test_window_rename_notifications(populated, notification):
    asyncio.run(run_cc(populated, [f'{notification} @1 my "logs"']))
    assert populated.get_window('@1')['name'] == 'my "logs"'
