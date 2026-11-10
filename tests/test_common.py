"""Config loading and state persistence (rft/common.py)."""
import json

import pytest

import rft.common as common


@pytest.fixture
def conf_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(common, 'CONF_DIR', str(tmp_path))
    (tmp_path / 'rofi-tmux').mkdir()
    return tmp_path / 'rofi-tmux'


def test_defaults_without_config_file(conf_dir):
    conf = common.load_config()
    assert conf['wm'] == 'i3'
    assert conf['sw_signals'] == ['SIGUSR1']
    assert conf['ss_signals'] == ['SIGUSR2']
    assert conf['state'] is None


def test_config_file_overrides_defaults(conf_dir):
    (conf_dir / 'config.json').write_text(json.dumps({'wm': None, 'ignored_sessions': ['x']}))
    conf = common.load_config()
    assert conf['wm'] is None
    assert conf['ignored_sessions'] == ['x']
    assert conf['tmux_title_rgx'] == '{session}'


@pytest.mark.parametrize('content', ['{not json', '["a list"]'])
def test_invalid_config_file_is_ignored_and_logged(conf_dir, caplog, content):
    (conf_dir / 'config.json').write_text(content)
    assert common.load_config()['wm'] == 'i3'
    assert 'config.json' in caplog.text


def _write_conf_with_state_path(conf_dir, tmp_path):
    state_f = tmp_path / 'state.json'
    (conf_dir / 'config.json').write_text(json.dumps({'state_f_path': str(state_f)}))
    return state_f


def test_state_roundtrip(conf_dir, tmp_path):
    _write_conf_with_state_path(conf_dir, tmp_path)
    tmux_state = {'last_window': ['@1', '@2'], 'last_session': ['$0']}
    common.write_state(common.load_config(), tmux_state)
    assert common.load_config(load_state=True)['state']['tmux'] == tmux_state


@pytest.mark.parametrize('age_s, ver', [
    (common.TIME_DIFF_DELTA_THRESHOLD_S + 5, common.STATE_VER),  # stale
    (0, common.STATE_VER - 1),  # old format
])
def test_stale_or_outdated_state_is_discarded(conf_dir, tmp_path, age_s, ver):
    state_f = _write_conf_with_state_path(conf_dir, tmp_path)
    state_f.write_text(json.dumps({
        'timestamp': common._unix_time_now() - age_s,
        'ver': ver,
        'tmux': {'last_window': ['@1']},
    }))
    assert common.load_config(load_state=True)['state'] == common.EMPTY_STATE


def test_missing_state_file_gives_empty_state(conf_dir, tmp_path):
    _write_conf_with_state_path(conf_dir, tmp_path)
    assert common.load_config(load_state=True)['state'] == common.EMPTY_STATE
