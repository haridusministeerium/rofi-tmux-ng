#!/usr/bin/env python
# -*- coding: utf-8 -*-

# from .window_manager import WindowManager
import logging
# import re
from subprocess import call
import asyncio
from collections import deque
import re
from typing import Any, Awaitable, Callable, NoReturn, TypeAlias
from .exceptions import TerminateTaskGroup

# records as produced by parse_record(), keyed by the *_FIELDS keys:
TmuxClient: TypeAlias = dict[str, Any]
Session: TypeAlias = dict[str, Any]
Window: TypeAlias = dict[str, Any]
Field: TypeAlias = tuple[str, str, Callable[[str], Any]]

# Our list-* commands output one record per line: a !marker, then space-separated
# fields. The only free-form field (the name) goes last, so it may contain anything,
# spaces & quotes included; ids and numbers never contain spaces. Each field is
# (key, tmux format variable, converter).
CLIENT_FIELDS: tuple[Field, ...] = (('is_ctrl', '#{client_control_mode}', int),
                                    ('active_session_id', '#{session_id}', str),
                                    ('name', '#{client_name}', str))
SESSION_FIELDS: tuple[Field, ...] = (('id', '#{session_id}', str),
                                     ('active_window_id', '#{window_id}', str),
                                     ('name', '#{session_name}', str))
WINDOW_FIELDS: tuple[Field, ...] = (('id', '#{window_id}', str),
                                    ('is_active', '#{window_active}', int),
                                    ('index', '#{window_index}', int),
                                    ('session_id', '#{session_id}', str),
                                    ('name', '#{window_name}', str))


def _format(marker: str, fields: tuple[Field, ...]) -> str:
    return f"-F '{marker} " + ' '.join(f[1] for f in fields) + "'"


def parse_record(line: str, fields: tuple[Field, ...]) -> dict[str, Any]:
    """Parse a record line (sans !marker) produced by _format(); raises ValueError if malformed."""
    parts = line.split(' ', len(fields) - 1)
    if len(parts) != len(fields):
        raise ValueError(f'expected {len(fields)} fields, got {len(parts)}')
    return {key: conv(val) for (key, _, conv), val in zip(fields, parts)}


LIST_CLIENTS_CMD: str = 'list-clients ' + _format('!list-clients', CLIENT_FIELDS)
LIST_SESSIONS_CMD: str = 'list-sessions ' + _format('!list-sessions', SESSION_FIELDS)
LIST_ALL_WINDOWS_CMD: str = 'list-windows -a ' + _format('!list-all-windows', WINDOW_FIELDS)


def list_session_windows_cmd(session_id: str) -> str:
    return f"list-windows -t {session_id} {_format('!list-session-windows', WINDOW_FIELDS)}"

MARKER_RGX: re.Pattern[str] = re.compile(r"'(![\w-]+) ")  # extracts !marker from our -F formats

SWITCH_TO_CLIENT_CMD: str = """switch-client -c {0} -t {1}"""
KILL_WINDOW_CMD: str = """kill-window -t {0}"""
KILL_SESSION_CMD: str = """kill-session -t {0}"""
# notes:
# - session killing seems to produce: (note at least for me this causes client detach as well)
#     %sessions-changed
#     %unlinked-window-close @28
#     %client-detached /dev/pts/1
# - new session (:new) causes following events:
#     %unlinked-window-add @24
#     %sessions-changed
#     %client-session-changed /dev/pts/1 $10 10
# - attaching a new client (tmux attach) causes only this msg:
#     %client-session-changed /dev/pts/14 $1 lean


def _resolve(future: asyncio.Future[bool] | None, result: bool) -> None:
    if future is not None and not future.done():
        future.set_result(result)


class Tmux(object):
    """tmux client"""

    START_TIMEOUT_S: int = 5

    def __init__(self, conf: dict[str, Any]) -> None:
        """Constructor

        """
        self._conf = conf
        self._clients: dict[str, TmuxClient] = {}
        self._sessions: list[Session] = []
        self._windows: list[Window] = []
        self._current_session: Session | None = None
        self.client: TmuxClient | None = None   # client we assume corresponds to our main one
        self._tmux_proc: asyncio.subprocess.Process | None = None
        self._started = asyncio.Event()  # set once the control client process is running
        # (!marker or None, future) per command sent, in send order:
        self._pending_blocks: deque[tuple[str | None, asyncio.Future[bool]]] = deque()
        self._last_window: deque[str] = deque(maxlen=2)  # holds win id of previous tmux window
        self._last_session: deque[str] = deque(maxlen=2)  # holds session id of previous tmux session
        self.logger = logging.getLogger(__name__)
        self._block_cmd_to_processor: dict[str, Callable[[list[str]], None]] = {
            '!list-clients': self.process_list_clients,
            '!list-sessions': self.process_list_sessions,
            '!list-all-windows': self.process_list_all_windows,
            '!list-session-windows': self.process_list_session_windows,
        }
        # note following are all async:
        self._single_cmd_to_processor: dict[str, Callable[..., Awaitable[None]]] = {
            '%client-session-changed': self.process_client_session_changed,
            '%client-detached': self.process_client_detached,
            '%session-window-changed': self.process_session_window_changed,
            # %window-* are for windows in the session our control client is attached to,
            # %unlinked-window-* for windows in all other sessions:
            '%window-renamed': self.process_window_renamed,
            '%unlinked-window-renamed': self.process_window_renamed,
            '%window-add': self.process_add_window,
            '%unlinked-window-add': self.process_add_window,
            '%window-close': self.process_close_window,
            '%unlinked-window-close': self.process_close_window,
            '%session-renamed': self.process_rename_session,
            '%sessions-changed': self.process_sessions_changed,
        }

    def _parse_records(self, lines: list[str], fields: tuple[Field, ...]) -> list[dict[str, Any]]:
        records = []
        for line in lines:
            try:
                records.append(parse_record(line, fields))
            except ValueError as e:
                self.logger.error('skipping malformed record [%s]: %s', line, e)
        return records

    # note lines are defined by LIST_CLIENTS_CMD above, sans !command prefix
    def process_list_clients(self, lines: list[str]) -> None:
        """
        events like:
        !list-clients 0 $0 /dev/pts/1
        !list-clients 1 $1 /dev/pts/26

        """
        clients: dict[str, TmuxClient] = {}
        candidates: list[TmuxClient] = []  # non-control clients, i.e. actual terminals
        for client in self._parse_records(lines, CLIENT_FIELDS):
            clients[client['name']] = client
            if client['is_ctrl'] == 0:
                candidates.append(client)
        self._clients = clients

        # keep our main client while it's still attached, otherwise pick the last
        # listed one. TODO what to do in case of multiple clients?
        prev_name = self.client['name'] if self.client else None
        self.client = next((c for c in candidates if c['name'] == prev_name),
                           candidates[-1] if candidates else None)


    def process_list_sessions(self, lines: list[str]) -> None:
        """
        events like:
        !list-sessions $1 @4 lean
        !list-sessions $0 @0 main
        """
        # do not filter out ignored sessions here; it's easier to keep tracking
        # its state and filter it out when rft actually queries state
        self._sessions = self._parse_records(lines, SESSION_FIELDS)


    def process_list_all_windows(self, lines: list[str]) -> None:
        """
        events like:
        !list-all-windows @1 0 1 $1 web
        !list-all-windows @2 0 1 $2 my api
        """
        self._windows = self._parse_records(lines, WINDOW_FIELDS)
        # print(f'ALL private windows: {self._windows}')


    def process_list_session_windows(self, lines: list[str]) -> None:
        """
        events like:
        !list-session-windows @1 0 1 $1 web
        !list-session-windows @2 0 2 $1 api
        """
        windows = self._parse_records(lines, WINDOW_FIELDS)
        if not windows:
            return  # can't tell which session it was for
        session_id = windows[0]['session_id']
        self._windows = [w for w in self._windows if w['session_id'] != session_id] + windows


    async def process_client_session_changed(self, line: str) -> None:
        """
        fired for:
        - changing session in client
        - note this is also the only event we get when launching a new client!

        events like:
        %client-session-changed /dev/pts/1 $2 work
        %client-session-changed /dev/pts/1 $0 main
        """
        line_split = line.split()
        client_id = line_split[0]

        if client_id in self._clients:
            client = self._clients[client_id]
            session_id = line_split[1]
            client['active_session_id'] = session_id

            if self.client and self.client['name'] == client_id:
                if (session := self.get_session(session_id)):  # TODO: likely null e.g. when launching new session, meaning state lags when new session is created
                    self._handle_last_win(session['active_window_id'], session['id'])
                    self._handle_last_sess(session['id'])
        else:
            # likely new client, gotta add:
            await self._register_clients()


    async def process_client_detached(self, line: str) -> None:
        """
        events like:
        %client-detached /dev/pts/1
        """
        await self._register_clients()


    async def process_session_window_changed(self, line: str) -> None:
        """
        fired for:
        - changing window within session
        - moving window order, e.g. when firing [swap-window -d -t +1] - note we lose the ordering in our state!
                                                                         this is why we re-regsiter windows
          - note without the -d flag _no_ events are fired
          - see https://github.com/orgs/tmux/discussions/4230 on the subject

        events like:
        %session-window-changed $0 @8
        """
        line_split = line.split()
        session_id = line_split[0]
        window_id = line_split[1]
        if (session := self.get_session(session_id)):
            session['active_window_id'] = window_id

        # only record history for the session our main client is looking at; this event
        # fires for active window changes in _any_ session, e.g. by scripts or other clients:
        if self.client and self.client['active_session_id'] == session_id:
            self._handle_last_win(window_id, session_id)
        # note this window query is to make sure we have latest index info:
        # await self.send_tmux_command(LIST_SESSIONS_CMD.format(session_id))
        await self._register_windows()  # just get all windows, should be nonexistent overhead


    async def process_window_renamed(self, line: str) -> None:
        """
        events like:
        %window-renamed @6 i3-new
        %unlinked-window-renamed @6 i3-new
        """
        line_split = line.split(' ', 1)
        if (window := self.get_window(line_split[0])):
            window['name'] = line_split[1]

    async def process_add_window(self, line: str) -> None:
        """
        events like:
        %unlinked-window-add @11
        """
        await self._register_windows()


    async def process_close_window(self, window_id: str) -> None:
        """
        events like:
        %unlinked-window-close @12
        """
        await self._register_windows()

        #  note we don't do the following anymore, as we need updated window_ids!:
        # window = next((w for w in self._windows if w['id'] == window_id), None)
        # self._windows.remove(window)

        # or alternatively:
        # self._windows = [w for w in self._windows if w['id'] != window_id]


    async def process_rename_session(self, line: str) -> None:
        """
        events like:
        %session-renamed $0 main-new
        """
        line_split = line.split(' ', 1)
        if (session := self.get_session(line_split[0])):
            session['name'] = line_split[1]


    # this seems to be invoked both with session creation & killing
    async def process_sessions_changed(self) -> None:
        """
        %sessions-changed
        """
        await self._register_sessions()


    def _is_ignored_session(self, session_id: str) -> bool:
        session = self.get_session(session_id)
        return session is not None and session['name'] in self._conf['ignored_sessions']


    # windows & sessions of ignored_sessions are kept out of history, as they're
    # never offered in the menus; recording them would only push out entries that are
    def _handle_last_win(self, window_id: str, session_id: str) -> None:
        if self._is_ignored_session(session_id):
            return
        if not self._last_window or self._last_window[-1] != window_id:
            self._last_window.extend([window_id])


    def _handle_last_sess(self, session_id: str) -> None:
        if self._is_ignored_session(session_id):
            return
        if not self._last_session or self._last_session[-1] != session_id:
            self._last_session.extend([session_id])


    async def init(self) -> None:
        try:
            await asyncio.wait_for(self._started.wait(), self.START_TIMEOUT_S)
        except TimeoutError:
            self.logger.error('tmux control client has not been started, cannot init(); terminating...')
            raise TerminateTaskGroup(4)

        responses: list[asyncio.Future[bool]] = [await self._register_clients(),
                     await self._register_sessions(),
                     await self._register_windows()]
        try:
            await asyncio.wait_for(asyncio.gather(*responses), self.START_TIMEOUT_S)
        except TimeoutError:
            self.logger.warning('no response from tmux to initial queries, state may be incomplete')

        self._hydrate_state(self._conf.get('state', {}).get('tmux'))
        self._init_last_window_session()


    def _hydrate_state(self, state: dict[str, Any] | None) -> None:
        if state and type(state) == dict:
            self._last_window.extend(state.get('last_window', []))
            self._last_session.extend(state.get('last_session', []))


    def get_state(self) -> dict[str, list[str]]:
        return {
                'last_window': list(self._last_window),
                'last_session': list(self._last_session)
                }


    def _init_last_window_session(self) -> None:
        if (session := self.get_current_session()):
            self._handle_last_sess(session['id'])
            self._handle_last_win(session['active_window_id'], session['id'])


    async def run_tmux_cc(self) -> NoReturn:
        self._tmux_proc = await asyncio.create_subprocess_exec(
            *self._conf['tmux_cc_cmd'],
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        self._started.set()
        await self.process_tmux_cc()


    async def process_tmux_cc(self) -> NoReturn:
        assert self._tmux_proc is not None and self._tmux_proc.stdout is not None
        stdout = self._tmux_proc.stdout
        in_block = False
        current_cmd: str | None = None
        block_marker: str | None = None  # !marker of the command whose output block we're in
        block_done: asyncio.Future[bool] | None = None  # future of the command whose output block we're in
        cmd_lines: list[str] = []
        other_lines: list[str] = []  # non-!marker output within a block, e.g. tmux error messages
        raw_line = await stdout.readline()

        # TODO: perhapse while True?
        while raw_line:
            line = raw_line.decode().rstrip('\n')
            # print(f'TMUX_OUT: [{line}]')
            line_split = line.split(' ', 1)
            current_cmd = line_split[0]

            # print(f'current cmd [{current_cmd}]')
            if current_cmd in self._single_cmd_to_processor:
                await self._single_cmd_to_processor[current_cmd](*line_split[1:])
            elif in_block:
                if current_cmd in self._block_cmd_to_processor:
                    if len(line_split) > 1:
                        cmd_lines.append(line_split[1])
                    else:
                        self.logger.warning('ignoring [%s] line without payload', current_cmd)
                    # alternatively: line.removeprefix('prfx')
                    #                re.sub(r'^{0}\s*'.format(re.escape('%list-clients')), '', line)
                elif current_cmd == '%end':
                    # call processor even if output was empty, so stale state gets cleared:
                    if block_marker in self._block_cmd_to_processor:
                        self._block_cmd_to_processor[block_marker](cmd_lines)
                    _resolve(block_done, True)
                    cmd_lines = []
                    other_lines = []
                    in_block = False
                elif current_cmd == '%error':
                    # e.g. previous line would be 'no sessions' if server is not running
                    self.logger.error('%s received; tmux output: %s', line, ' / '.join(other_lines))
                    self.logger.debug('cmd-lines preceding error: %s', cmd_lines)
                    _resolve(block_done, False)
                    cmd_lines = []  # just in case
                    other_lines = []
                    in_block = False
                else:
                    other_lines.append(line)
            elif current_cmd == '%begin':
                in_block = True
                # flags field is 1 for commands sent by us, 0 e.g. for the initial attach block:
                if line.endswith(' 1') and self._pending_blocks:
                    block_marker, block_done = self._pending_blocks.popleft()
                else:
                    block_marker, block_done = None, None
            elif current_cmd == '%exit':
                self.logger.warning('%exit received, terminating...')
                raise TerminateTaskGroup(3)

            raw_line = await stdout.readline()

        # EOF w/o %exit, e.g. tmux server got killed; don't keep running w/ a dead control client:
        self.logger.warning('tmux control client output closed, terminating...')
        raise TerminateTaskGroup(3)


    async def send_tmux_command(self, cmd: str) -> asyncio.Future[bool]:
        """Send a command to tmux.

        Returns a future that resolves once tmux's response has been processed: to
        True on success, False on %error. Never await it from within process_tmux_cc()
        (i.e. from notification handlers), as that's what resolves it.
        """
        if self._tmux_proc is None:
            self.logger.error('tmux control client has not been started, cannot send command; terminating...')
            raise TerminateTaskGroup(4)

        m = MARKER_RGX.search(cmd)
        done: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self._pending_blocks.append((m.group(1) if m else None, done))
        command = f'{ cmd }\n'.encode()
        assert self._tmux_proc.stdin is not None
        try:
            self._tmux_proc.stdin.write(command)
            await self._tmux_proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            self.logger.warning('tmux control client went away, terminating...')
            raise TerminateTaskGroup(3)
        return done


    async def _register_clients(self) -> asyncio.Future[bool]:
        return await self.send_tmux_command(LIST_CLIENTS_CMD)

    async def _register_sessions(self) -> asyncio.Future[bool]:
        return await self.send_tmux_command(LIST_SESSIONS_CMD)

    async def _register_windows(self) -> asyncio.Future[bool]:
        return await self.send_tmux_command(LIST_ALL_WINDOWS_CMD)


    def get_sessions(self) -> list[Session]:
        return [s for s in self._sessions if s['name'] not in self._conf['ignored_sessions']]

    def get_windows_for_session_name(self, session_name: str) -> list[Window]:
        session_id = next((s['id'] for s in self._sessions if s['name'] == session_name), None)
        return self.get_windows_for_session_id(session_id)

    def get_windows_for_session_id(self, session_id: str | None) -> list[Window]:
        return [w for w in self._windows if w['session_id'] == session_id]

    def get_windows(self) -> list[Window]:
        whitelisted_sess_ids = [s['id'] for s in self._sessions if s['name'] not in self._conf['ignored_sessions']]
        return [w for w in self._windows if w['session_id'] in whitelisted_sess_ids]

    def get_session(self, session_id: str) -> Session | None:
        return next((s for s in self._sessions if s['id'] == session_id), None)

    def get_last_window(self) -> Window | None:
        if self._last_window:
            return self.get_window(self._last_window[0])
        return None

    def get_last_session(self) -> Session | None:
        if self._last_session:
            return self.get_session(self._last_session[0])
        return None

    def get_window(self, window_id: str) -> Window | None:
        return next((w for w in self._windows if w['id'] == window_id), None)

    async def switch_to_window(self, window: Window | None) -> None:
        if self.client and window:
            await self.send_tmux_command(SWITCH_TO_CLIENT_CMD.format(self.client['name'], f'{window["session_id"]}:{window["id"]}'))

    async def switch_to_session(self, session: Session | None) -> None:
        if self.client and session:
            await self.send_tmux_command(SWITCH_TO_CLIENT_CMD.format(self.client['name'], session['id']))

    # TODO: deprecated
    def select_window(self, win_name: str) -> None:
        cmd = ['tmux', 'select-window', '-t', win_name]
        call(cmd)

    async def kill_window(self, window: Window | None) -> None:
        if window:
            await self.send_tmux_command(KILL_WINDOW_CMD.format(f'{window["session_id"]}:{window["id"]}'))

    async def kill_session(self, session: Session | None) -> None:
        if session:
            await self.send_tmux_command(KILL_SESSION_CMD.format(session['id']))

    def attach_session(self, session_name: str) -> None:
        cmd = ['tmux', 'attach-session', '-t', session_name]
        call(cmd)

    # current session as in attached to _a_ client.
    # # TODO: what if current session is blacklisted/ignored? does it even matter here?
    def get_current_session(self) -> Session | None:
        return None if self.client is None else self.get_session(self.client['active_session_id'])

        # for client in self._clients.values():
            # if client['is_ctrl'] == 1: continue
            # session = (None if client is None else
                    # next((s for s in self._sessions if s['id'] == client['active_session_id']), None))
            # if session is not None: return session

        # note we get first random client:
        # client = next(iter(self._clients.values()), None)
        # return (None if client is None else
                # next((s for s in self._sessions if s['id'] == client['active_session_id']), None))

