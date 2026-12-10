## 0.0.5 (unreleased)


- Nothing changed yet.


## 0.0.4 (2026-12-10)

- implement kill session (`ks`)
- don't block the daemon's event loop while a rofi menu is open
- tmux state tracking fixes:
  - track window changes in the control client's own session
  - only record window/session history for the main client's session,
    and keep ignored sessions out of it
  - reset the main client when it detaches
  - process empty output blocks so stale state gets cleared
  - don't crash on tmux names containing quotes
  - await tmux responses on startup instead of sleeping
  - log tmux error messages on `%error`
- terminate the daemon when the tmux control client dies (EOF or broken pipe)
- don't let a failing signal-triggered menu kill the daemon
- parse `sw`/`kw` requests leniently
- don't crash switching session when there is no main tmux client, or when
  a session's active window is unknown
- i3: don't mangle regex quantifiers in `tmux_title_rgx`
- client: report daemon not running when a stale socket file exists
- log unreadable config/state files instead of printing them
- migrate packaging from setup.py/setup.cfg to pyproject.toml
- add pytest suite and type annotations


## 0.0.3 (2026-04-01)


- change config file location to `$XDG_CONFIG_HOME/rofi-tmux/config.json`


## 0.0.2 (2024-11-26)


- fix daemon.handle_client()
  - cannot convert str direct to bool, need to go via int cast first
- update documentation:
  - remove tmuxinator-related bits;
  - add instructions for starting daemon via systemd service


## 0.0.1 (2024-11-18)
