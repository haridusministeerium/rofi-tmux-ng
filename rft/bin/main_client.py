#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# TODO: consider pyro5 for rpc

import click
import rft.client as client
import rft.version as version


@click.group
@click.pass_context
@click.option(
    '--debug',
    is_flag=True,
    help='Enables logging at debug level.')
def main(ctx: click.Context, debug: bool) -> None:
    """Client (rofi-tmux) switcher."""
    ctx.obj = client.Client(debug=debug)


@main.command
@click.pass_obj
def ss(ctx: client.Client) -> None:
    """Switch tmux session.

    :param ctx: context
    """
    ctx.send_cmd('ss')


@main.command
@click.pass_obj
def ks(ctx: client.Client) -> None:
    """Kill tmux session.

    :param ctx: context
    """
    ctx.send_cmd('ks')


@main.command
@click.option(
    '--session_name',
    default='',
    help='limit the scope to this this session')
@click.option(
    '--global_scope',
    default=True,
    type=bool,
    help='true, if you want to consider all windows')
@click.pass_obj
def sw(ctx: client.Client, session_name: str, global_scope: bool) -> None:
    """Switch tmux window.

    :param ctx: context
    :param session_name: tmux session name
    :param global_scope: True to consider all windows
    """
    ctx.send_cmd(f'sw {int(global_scope)} {session_name}')


@main.command
@click.option(
    '--session_name',
    default='',
    help='limit the scope to this this session')
@click.option(
    '--global_scope',
    default=True,
    type=bool,
    help='true, if you want to consider all windows')
@click.pass_obj
def kw(ctx: client.Client, session_name: str, global_scope: bool) -> None:
    """Kill tmux window.

    :param ctx: context
    :param session_name: tmux session name
    :param global_scope: True to consider all windows
    """
    ctx.send_cmd(f'kw {int(global_scope)} {session_name}')


# @main.command
# @click.pass_obj
# def lp(ctx):
    # """Load tmuxinator project.

    # :param ctx: context
    # """
    # ctx.load_tmuxinator()


@main.command
def v() -> None:
    """Print version."""
    print(version.__version__)


if __name__ == "__main__":
    main()
