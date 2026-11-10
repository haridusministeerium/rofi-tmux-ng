"""i3 window lookup and shutdown handling (rft/i3wm.py)."""
import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from rft.exceptions import TerminateTaskGroup
from rft.i3wm import i3WM


def fake_tree(*types):
    tree = Mock()
    tree.find_named.return_value = [SimpleNamespace(type=t, id=i) for i, t in enumerate(types)]
    return tree


@pytest.mark.parametrize('title_rgx, expected', [
    ('{session}', 'main'),
    ('^{session} / {window} / ', '^main / shell / '),
    ('^{session} [a-z]{2,3}', '^main [a-z]{2,3}'),  # regex quantifiers are left alone
    ('^{session}\\d{2}', '^main\\d{2}'),
])
def test_title_regex_expansion(conf, populated, title_rgx, expected):
    conf['tmux_title_rgx'] = title_rgx
    tree = fake_tree('con')
    i3WM(conf, populated)._find_tmux_window(populated.get_session('$0'), tree)
    tree.find_named.assert_called_once_with(expected)


def test_names_are_regex_escaped(conf, populated):
    populated.get_session('$0')['name'] = 'a.b'
    populated.get_window('@0')['name'] = 'x(y)'
    conf['tmux_title_rgx'] = '{session}:{window}'
    tree = fake_tree('con')
    i3WM(conf, populated)._find_tmux_window(populated.get_session('$0'), tree)
    tree.find_named.assert_called_once_with(r'a\.b:x\(y\)')


def test_only_window_containers_match(conf, populated):
    tree = fake_tree('workspace', 'floating_con', 'con')
    win = i3WM(conf, populated)._find_tmux_window(populated.get_session('$0'), tree)
    assert win.type == 'floating_con'


def test_no_match_returns_none(conf, populated):
    tree = fake_tree('workspace')
    assert i3WM(conf, populated)._find_tmux_window(populated.get_session('$0'), tree) is None


def test_no_session_is_not_visible(conf, tmux):
    assert asyncio.run(i3WM(conf, tmux).is_tmux_win_visible(None)) is False


@pytest.mark.parametrize('change, store_state', [('restart', True), ('exit', False)])
def test_shutdown_terminates(conf, tmux, change, store_state):
    with pytest.raises(TerminateTaskGroup) as exc:
        i3WM(conf, tmux).on_shutdown(None, SimpleNamespace(change=change))
    assert exc.value.exit_code == 5
    assert exc.value.store_state is store_state


@pytest.mark.parametrize('title_rgx, expected_lookup', [
    ('^{session} / {window}', None),  # can't build regex, no lookup
    ('^{session}', '^main'),
])
def test_unknown_active_window(conf, populated, title_rgx, expected_lookup):
    conf['tmux_title_rgx'] = title_rgx
    session = populated.get_session('$0')
    session['active_window_id'] = '@99'
    tree = fake_tree('con')
    win = i3WM(conf, populated)._find_tmux_window(session, tree)
    if expected_lookup is None:
        assert win is None
        tree.find_named.assert_not_called()
    else:
        tree.find_named.assert_called_once_with(expected_lookup)
