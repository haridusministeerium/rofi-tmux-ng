#!/usr/bin/env python
# -*- coding: utf-8 -*-

from .rft import RFT
from .tmux import Tmux
from .exceptions import TerminateTaskGroup
from .common import load_config, write_state
import logging
import sys
import asyncio
import signal
from typing import TYPE_CHECKING, Awaitable, NoReturn
from tendo import singleton

if TYPE_CHECKING:
    from .i3wm import i3WM


class Daemon(object):

    def __init__(self, debug: bool = False) -> None:
        """Initialize ."""

        self.lock = singleton.SingleInstance()
        self.logger = logging.getLogger(__name__)
        log_lvl = logging.DEBUG if debug else logging.INFO
        logging.basicConfig(stream=sys.stdout, level=log_lvl)

        self._config = load_config(True)

        self.tmux = Tmux(self._config)
        if self._config.get('wm') == 'i3':
            from .i3wm import i3WM
            self.wm: i3WM | None = i3WM(self._config, self.tmux)
        else:
            self.wm = None
        self.rft = RFT(self._config, self.tmux, self.wm)


    def start(self) -> None:
        asyncio.run(self.main())


    async def listen_unix_sock(self) -> None:
        """Start listening on a UNIX socket accepting
           commands from client

        """
        server = await asyncio.start_unix_server(self.handle_client, path=self._config.get('socket_path'))
        async with server:
            await server.serve_forever()


    async def handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        req = (await reader.readline()).decode().rstrip('\n')
        self.logger.debug(f'received {req}')

        cmd, _, args = req.partition(' ')

        match(cmd):
            case 'sw' | 'kw':
                try:
                    global_scope, session_name = _parse_window_args(args)
                except ValueError:
                    self.logger.error(f'invalid arguments for [{cmd}]: [{args}]')
                else:
                    action = self.rft.switch_window if cmd == 'sw' else self.rft.kill_window
                    await action(global_scope=global_scope, session_name=session_name)
            case 'ss':
                await self.rft.switch_session()
            case 'ks':
                await self.rft.kill_session()
            case _:
                self.logger.error(f'unknown command [{cmd}]')

        # response = str(eval(request)) + '\n'
        # writer.write(response.encode('utf8'))
        # await writer.drain()
        writer.close()
        await writer.wait_closed()   # TODO: needed?


    async def _guarded(self, coro: Awaitable[None]) -> None:
        """Await a signal-triggered action, logging unexpected errors instead of
        letting them cancel the whole task group (i.e. kill the daemon)."""
        try:
            await coro
        except TerminateTaskGroup:
            raise
        except Exception:
            self.logger.exception('signal-triggered action failed')


    async def main(self) -> None:
        try:
            async with asyncio.TaskGroup() as tg:
                if self.wm:
                    tg.create_task(self.wm.start())
                tg.create_task(self.tmux.run_tmux_cc())
                tg.create_task(self.listen_unix_sock())

                for signame in self._config['sw_signals']:
                    asyncio.get_running_loop().add_signal_handler(getattr(signal, signame),
                                                                  lambda: tg.create_task(self._guarded(self.rft.switch_window())))
                for signame in self._config['ss_signals']:
                    asyncio.get_running_loop().add_signal_handler(getattr(signal, signame),
                                                                  lambda: tg.create_task(self._guarded(self.rft.switch_session())))

                await self.tmux.init()  # waits for the control client to start
        # see also https://stackoverflow.com/a/79336487/1803648 for global exception handling
        except* TerminateTaskGroup as exc_group:
            ttg = exc_group.exceptions[0]
            while isinstance(ttg, BaseExceptionGroup):  # nested groups, e.g. from inner TaskGroups
                ttg = ttg.exceptions[0]
            self.logger.debug(f'TerminateTaskGroup caught, exiting with code {ttg.exit_code}, store_state={ttg.store_state}...')
            if ttg.store_state:
                self.logger.debug('storing state...')
                write_state(self._config, self.tmux.get_state())
                self.logger.debug('state stored')

            sys.exit(ttg.exit_code)


def _parse_window_args(args: str) -> tuple[bool, str | None]:
    """Parse '[<global_scope 0|1> [<session_name>]]' as sent by the client.

    :raises ValueError: if global_scope is not 0/1
    """
    scope, _, session_name = args.partition(' ')
    if scope not in ('', '0', '1'):
        raise ValueError(scope)
    return scope != '0', session_name or None
