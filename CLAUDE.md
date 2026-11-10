# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

`rft` (rofi-tmux-ng) switches or kills tmux sessions and windows through rofi, with optional i3wm integration. It is a fork of viniarck/rofi-tmux. The architecture is different: the fork no longer uses `libtmux` and instead runs a long-lived **daemon** that keeps tmux state in memory through a tmux control-mode (`tmux -C`) client. A thin **client** CLI sends commands to that daemon.

## Commands

There is no linter config in the repo. Python >= 3.11 is required (the code uses `match`, `asyncio.TaskGroup`, `except*`).

```sh
pip install -e '.[test]'    # dev install; provides rft, rofi-tmux, rft-daemon entry points + pytest
pytest                      # full suite (tests/); integration tests need the tmux binary, else skipped
pytest -m 'not integration' # skip the real-tmux tests
pytest tests/test_tmux_parser.py::test_empty_block_clears_stale_state   # single test
rft-daemon --debug          # run daemon in foreground (needs a running tmux server, and i3 unless wm != "i3")
rft --debug sw --global_scope false   # client: ss | ks | sw | kw | v
killall -s SIGUSR1 rft-daemon         # signal-triggered window switch (SIGUSR2 = session switch)
python -m build             # build sdist/wheel
make -C docs html           # Sphinx docs (deps in docs/requirements.txt)
```

Releases are automated with GitHub Actions. `.github/workflows/build-release.yml` delegates to the shared `haridusministeerium/workflows` `py-build-publish-app.yml`. Every push gets build + `pytest`: the `test` extra is detected from `pyproject.toml` and installed. On `master` pushes it also runs `zest.releaser fullrelease`, and that zest run pushes its own release commits to `master`, so fetch/rebase before pushing. fullrelease bumps the version in `pyproject.toml` (the single source; `rft/version.py` reads it from the installed package's metadata, so an editable install reports the version from its last `pip install`), updates `CHANGELOG.md` and tags the release. The tag push (caught through the `create` event, since zest's commits carry `[skip ci]`) then triggers the build and the PyPI publish. Don't hand-edit the version or changelog headings.

## Architecture

**Request flow:** `rft <cmd>` (`rft/bin/main_client.py` → `client.Client`) opens the unix socket at `config['socket_path']`, writes one plaintext line (e.g. `sw 1 <session_name>`), and closes the socket. The client gets no response. `daemon.Daemon.handle_client` parses the line with a `match` statement and calls `RFT` methods. To add a command, update both sides: the click command in `main_client.py` and the `match` case in `daemon.py`.

**Daemon (`daemon.py`):** this is a single-instance process (`tendo.singleton`). One `asyncio.TaskGroup` runs these tasks concurrently:
- `Tmux.run_tmux_cc()`: the control-mode subprocess and its stdout parser
- `i3WM.start()`: the i3ipc event loop, only when `wm == "i3"`
- the unix socket server
- signal handlers from `sw_signals` / `ss_signals` that spawn `switch_window` / `switch_session`

Raise `TerminateTaskGroup(exit_code, store_state)` (`exceptions.py`) to shut the daemon down. If `store_state=True`, the last-window and last-session history is persisted to `state_f_path`.

**Tmux state (`tmux.py`):** the core of the project.
- Queries go out as tmux commands over the control client's stdin. Each one uses a `-F` format that prefixes every line with a marker such as `!list-sessions` followed by space-separated fields (`*_FIELDS` tuples, parsed by `parse_record`). The free-form name field must stay last, because the rest of the line is taken as the name verbatim.
- `process_tmux_cc` reads stdout. It collects lines between `%begin`/`%end` and dispatches them to `_block_cmd_to_processor`, keyed by the `!marker`.
- Async notifications (`%session-window-changed`, `%unlinked-window-add`, `%sessions-changed`, ...) go to `_single_cmd_to_processor`. Many of these handlers just re-run `list-windows`/`list-sessions` to stay in sync.
- `send_tmux_command` returns a future that resolves (`True`, or `False` on `%error`) once the command's output block has been processed. Each sent command is queued and matched, in order, to the next `%begin` flagged `1`; flag `0` blocks, such as the initial attach, aren't ours. `init()` awaits these futures. Never await them from notification handlers, because those run inside `process_tmux_cc`, which is what resolves them.
- `self.client` is the "main" tmux client: `process_list_clients` keeps it while it's still attached, otherwise picks the last non-control-mode client listed, or `None` if there are none. `_last_window` / `_last_session` are `deque(maxlen=2)` histories that drive rofi's preselection. They record changes made both through rft and directly in the terminal, but only for the main client's current session (a deliberate choice, so that scripts or other clients changing windows elsewhere don't affect it).

**RFT (`rft.py`):** this layer builds rofi menus (`python-rofi`) from `Tmux` getters, picks the preselected entry from the history and the WM visibility check, then calls `Tmux` switch/kill methods. Rofi runs in a thread (`asyncio.to_thread`) so it doesn't block the event loop, and `_single_menu` ignores menu requests while one is already open. The tmuxinator code is a leftover from the libtmux era and doesn't work: it references `self._libts`, `libtmux` and `self._cache`. It's kept on purpose, because tmuxinator support may come back.

**Window manager (`window_manager.py`, `i3wm.py`):** the `WindowManager` ABC defines `focus_tmux_window` and `is_tmux_win_visible`. The i3 implementation finds the terminal window by matching its title against `tmux_title_rgx`, where `{session}` and `{window}` are placeholders. To support another WM, add a subclass and wire it up in `Daemon.__init__`.

**Tests:** async code is tested with plain `asyncio.run()` (no pytest-asyncio). `tests/conftest.py` has a `FakeProc` that stands in for `tmux -C`, plus `run_cc()`, which sends commands, feeds canned control-mode output and parses it until EOF. `test_tmux_integration.py` runs a real tmux server on its own `-L` socket with `-f /dev/null`, so it never touches the user's server.

**Config and state (`common.py`):** config is read from `$XDG_CONFIG_HOME/rofi-tmux/config.json` and merged over the defaults in `load_config()`. The defaults list is the authoritative set of keys; docs are in `docs/configuration.rst`. Persisted state is only loaded if it was written within `TIME_DIFF_DELTA_THRESHOLD_S` (10s) and matches `STATE_VER`. Bump `STATE_VER` whenever the persisted structure changes.
