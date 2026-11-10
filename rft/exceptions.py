#!/usr/bin/env python
# -*- coding: utf-8 -*-

class TerminateTaskGroup(Exception):
    """Exception raised to terminate a task group."""

    def __init__(self, exit_code: int = 1, store_state: bool = False) -> None:
        self.exit_code: int = exit_code
        self.store_state: bool = store_state

