"""Tmux state processors, getters and command builders."""
import asyncio

import pytest

from rft.tmux import SESSION_FIELDS, WINDOW_FIELDS, Tmux, list_session_windows_cmd, parse_record

from conftest import FakeProc, client_record, session_record, window_record


def test_list_clients_keeps_main_client_while_attached(populated):
    populated.process_list_clients([
        client_record('/dev/pts/1', 0, '$0'),
        client_record('/dev/pts/7', 0, '$1'),
    ])
    assert populated.client['name'] == '/dev/pts/1'


def test_list_clients_resets_main_client_when_none_attached(populated):
    populated.process_list_clients([client_record('/dev/pts/2', 1, '$0')])
    assert populated.client is None


def test_list_clients_main_client_is_last_non_control_client(tmux):
    tmux.process_list_clients([
        client_record('/dev/pts/1', 0, '$0'),
        client_record('/dev/pts/2', 1, '$0'),
        client_record('/dev/pts/3', 0, '$1'),
    ])
    assert set(tmux._clients) == {'/dev/pts/1', '/dev/pts/2', '/dev/pts/3'}
    assert tmux.client['name'] == '/dev/pts/3'


def test_list_session_windows_replaces_only_that_session(populated):
    populated.process_list_session_windows([
        window_record('@5', 'new', '$0', is_active=1),
    ])
    assert [w['id'] for w in populated._windows] == ['@2', '@5']


def test_list_session_windows_empty_is_noop(populated):
    before = list(populated._windows)
    populated.process_list_session_windows([])
    assert populated._windows == before


def test_list_session_windows_cmd():
    cmd = list_session_windows_cmd('$3')
    assert cmd.startswith("list-windows -t $3 -F '!list-session-windows #{window_id} ")
    assert cmd.endswith(" #{window_name}'")


@pytest.mark.parametrize('name', ['say "hi"', 'with  spaces ', 'back\\slash', '{"json": 1}', ''])
def test_names_are_taken_verbatim(name):
    assert parse_record(window_record('@1', name, '$0', index=3), WINDOW_FIELDS) == {
        'id': '@1', 'is_active': 0, 'index': 3, 'session_id': '$0', 'name': name}
    assert parse_record(session_record('$0', name, '@1'), SESSION_FIELDS)['name'] == name


def test_malformed_records_are_skipped(tmux):
    tmux.process_list_all_windows([
        window_record('@1', 'ok', '$0'),
        '@2 0 notanint $0 bad',
        '@3 0',
    ])
    assert [w['id'] for w in tmux._windows] == ['@1']


def test_ignored_sessions_filtered_from_getters(populated, conf):
    conf['ignored_sessions'] = ['work']
    assert [s['name'] for s in populated.get_sessions()] == ['main']
    assert [w['id'] for w in populated.get_windows()] == ['@0', '@1']


def test_session_and_window_lookups(populated):
    assert populated.get_session('$1')['name'] == 'work'
    assert populated.get_session('$9') is None
    assert populated.get_window('@1')['name'] == 'logs'
    assert [w['id'] for w in populated.get_windows_for_session_name('work')] == ['@2']
    assert [w['id'] for w in populated.get_windows_for_session_id('$0')] == ['@0', '@1']
    assert populated.get_current_session()['name'] == 'main'


def test_current_session_none_without_client(tmux):
    assert tmux.get_current_session() is None


def test_last_window_and_session_are_the_previous_ones(populated):
    for w in ['@0', '@1', '@1', '@2']:  # repeats are de-duplicated
        populated._handle_last_win(w, populated.get_window(w)['session_id'])
    for s in ['$0', '$1']:
        populated._handle_last_sess(s)
    assert populated.get_last_window()['id'] == '@1'
    assert populated.get_last_session()['id'] == '$0'


def test_state_roundtrip(populated, conf):
    populated._handle_last_win('@0', '$0')
    populated._handle_last_win('@2', '$1')
    populated._handle_last_sess('$1')
    state = populated.get_state()
    assert state == {'last_window': ['@0', '@2'], 'last_session': ['$1']}

    fresh = Tmux(conf)
    fresh._hydrate_state(state)
    assert fresh.get_state() == state


def test_hydrate_ignores_invalid_state(tmux):
    tmux._hydrate_state(None)
    tmux._hydrate_state(['nope'])
    assert tmux.get_state() == {'last_window': [], 'last_session': []}


def test_client_session_changed_for_main_client_updates_history(populated):
    asyncio.run(populated.process_client_session_changed('/dev/pts/1 $1 work'))
    assert populated.client['active_session_id'] == '$1'
    assert list(populated._last_session) == ['$1']
    assert list(populated._last_window) == ['@2']


def test_session_window_changed_updates_active_window(populated):
    async def go():
        populated._tmux_proc = FakeProc()
        await populated.process_session_window_changed('$0 @1')
    asyncio.run(go())
    assert populated.get_session('$0')['active_window_id'] == '@1'
    assert list(populated._last_window) == ['@1']


def test_renames(populated):
    asyncio.run(populated.process_window_renamed('@1 my logs'))
    asyncio.run(populated.process_rename_session('$1 my work'))
    assert populated.get_window('@1')['name'] == 'my logs'
    assert populated.get_session('$1')['name'] == 'my work'


def test_switch_and_kill_commands(populated):
    async def go():
        populated._tmux_proc = FakeProc()
        await populated.switch_to_window(populated.get_window('@2'))
        await populated.switch_to_session(populated.get_session('$1'))
        await populated.kill_window(populated.get_window('@1'))
        await populated.switch_to_window(None)
        return populated._tmux_proc.stdin.written
    assert asyncio.run(go()) == [
        'switch-client -c /dev/pts/1 -t $1:@2',
        'switch-client -c /dev/pts/1 -t $1',
        'kill-window -t $0:@1',
    ]


def test_window_change_in_other_session_not_recorded_in_history(populated):
    async def go():
        populated._tmux_proc = FakeProc()
        await populated.process_session_window_changed('$1 @2')  # main client is in $0
    asyncio.run(go())
    assert populated.get_session('$1')['active_window_id'] == '@2'  # state still tracked
    assert list(populated._last_window) == []


def test_ignored_sessions_kept_out_of_history(populated, conf):
    conf['ignored_sessions'] = ['work']
    populated._handle_last_win('@0', '$0')
    populated._handle_last_win('@2', '$1')
    populated._handle_last_sess('$0')
    populated._handle_last_sess('$1')
    assert populated.get_state() == {'last_window': ['@0'], 'last_session': ['$0']}
