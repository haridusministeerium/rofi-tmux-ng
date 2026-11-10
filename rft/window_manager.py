#!/usr/bin/env python
# -*- coding: utf-8 -*-

from abc import ABC, abstractmethod
from typing import Any


class WindowManager(ABC):
    """Window Manager Abstract Class"""

    def __init__(self) -> None:
        """Constructor

        """
        super(WindowManager, self).__init__()

    @abstractmethod
    async def focus_tmux_window(self, session: dict[str, Any] | None) -> None:

        """Focuses window where given tmux session is running in

        """
        pass

    @abstractmethod
    async def is_tmux_win_visible(self, session: dict[str, Any] | None) -> bool:
        """Verifies if window where given tmux session is running in is visible

        """
        pass
