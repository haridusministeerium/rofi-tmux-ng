"""Rofi menu building, preselection and resulting tmux actions (rft/rft.py)."""
import asyncio
import threading
from unittest.mock import AsyncMock, Mock

import pytest

from rft.rft import RFT


@pytest.fixture
def wm():
    return Mock(is_tmux_win_visible=AsyncMock(return_value=True), focus_tmux_window=AsyncMock())


def make_rft(conf, tmux, wm=None, choice=0, key=0):
    tmux.send_tmux_command = AsyncMock()
    rft = RFT(conf, tmux, wm)
    rft._rofi = Mock(select=Mock(return_value=(choice, key)))
    return rft


def sent(tmux):
    return [c.args[0] for c in tmux.send_tmux_command.await_args_list]


def select_call(rft):
    args, kwargs = rft._rofi.select.call_args
    return args[1], kwargs['select']


def test_switch_window_lists_all_windows_and_switches(conf, populated):
    rft = make_rft(conf, populated, choice=2)
    asyncio.run(rft.switch_window())
    options, _ = select_call(rft)
    assert options == ['main:0:shell', 'main:1:logs', 'work:0:web']
    assert sent(populated) == ['switch-client -c /dev/pts/1 -t $1:@2']


def test_switch_window_local_scope_lists_current_session_only(conf, populated):
    rft = make_rft(conf, populated)
    asyncio.run(rft.switch_window(global_scope=False))
    options, _ = select_call(rft)
    assert options == ['main:0:shell', 'main:1:logs']


def test_switch_window_session_name_scope(conf, populated):
    rft = make_rft(conf, populated)
    asyncio.run(rft.switch_window(session_name='work'))
    options, _ = select_call(rft)
    assert options == ['work:0:web']


def test_preselects_last_window_when_tmux_visible(conf, populated, wm):
    populated._handle_last_win('@1', '$0')
    populated._handle_last_win('@0', '$0')
    rft = make_rft(conf, populated, wm)
    asyncio.run(rft.switch_window())
    assert select_call(rft)[1] == 1  # main:1:logs
    wm.focus_tmux_window.assert_awaited_once()


def test_preselects_current_window_when_tmux_not_visible(conf, populated, wm):
    wm.is_tmux_win_visible.return_value = False
    populated._handle_last_win('@1', '$0')
    populated._handle_last_win('@0', '$0')
    rft = make_rft(conf, populated, wm)
    asyncio.run(rft.switch_window())
    assert select_call(rft)[1] == 0  # main:0:shell


def test_switch_window_with_unknown_current_window(conf, populated):
    # e.g. state still catching up with a just-created window
    populated.get_current_session()['active_window_id'] = '@99'
    rft = make_rft(conf, populated, choice=2)
    asyncio.run(rft.switch_window())
    options, sel = select_call(rft)
    assert options == ['main:0:shell', 'main:1:logs', 'work:0:web']
    assert sel == 0
    assert sent(populated) == ['switch-client -c /dev/pts/1 -t $1:@2']


@pytest.mark.parametrize('choice, key', [(-1, 0), (0, 1)])
def test_cancelled_selection_does_nothing(conf, populated, choice, key):
    rft = make_rft(conf, populated, choice=choice, key=key)
    asyncio.run(rft.switch_window())
    assert sent(populated) == []


def test_kill_window(conf, populated):
    rft = make_rft(conf, populated, choice=1)
    asyncio.run(rft.kill_window())
    assert sent(populated) == ['kill-window -t $0:@1']


def test_no_windows_shows_no_menu(conf, tmux):
    rft = make_rft(conf, tmux)
    asyncio.run(rft.switch_window())
    rft._rofi.select.assert_not_called()


def test_switch_session(conf, populated, wm):
    populated._handle_last_sess('$1')
    populated._handle_last_sess('$0')
    rft = make_rft(conf, populated, wm, choice=1)
    asyncio.run(rft.switch_session())
    options, sel = select_call(rft)
    assert options == ['main', 'work']
    assert sel == 1  # last session, as tmux is visible
    assert sent(populated) == ['switch-client -c /dev/pts/1 -t $1']


def test_switch_session_skips_ignored(conf, populated):
    conf['ignored_sessions'] = ['main']
    rft = make_rft(conf, populated)
    asyncio.run(rft.switch_session())
    assert select_call(rft)[0] == ['work']


def test_switch_session_without_sessions_shows_error(conf, tmux):
    rft = make_rft(conf, tmux)
    asyncio.run(rft.switch_session())
    rft._rofi.error.assert_called_once()
    rft._rofi.select.assert_not_called()


def test_switch_session_without_main_client(conf, populated):
    populated.client = None
    rft = make_rft(conf, populated)
    asyncio.run(rft.switch_session())
    assert select_call(rft)[1] == 0


def test_menu_does_not_block_event_loop_and_ignores_concurrent_requests(conf, populated):
    rft = make_rft(conf, populated)
    menu_open, close_menu = threading.Event(), threading.Event()

    def blocking_select(*args, **kwargs):
        menu_open.set()
        close_menu.wait(timeout=5)
        return 0, 0
    rft._rofi.select.side_effect = blocking_select

    async def go():
        first = asyncio.create_task(rft.switch_window())
        while not menu_open.is_set():
            await asyncio.sleep(0.01)  # loop keeps running while the menu is open
        await rft.switch_session()  # ignored, a menu is already open
        close_menu.set()
        await first
        await rft.switch_window()  # lock released afterwards
    asyncio.run(go())
    assert rft._rofi.select.call_count == 2
    assert [c.args[0] for c in rft._rofi.select.call_args_list] == ['Switch window', 'Switch window']


def test_kill_session(conf, populated):
    rft = make_rft(conf, populated, choice=1)
    asyncio.run(rft.kill_session())
    assert select_call(rft)[0] == ['main', 'work']
    assert sent(populated) == ['kill-session -t $1']
