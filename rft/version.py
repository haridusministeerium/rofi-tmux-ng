#!/usr/bin/env python
# -*- coding: utf-8 -*-

# single source of truth for the version is pyproject.toml (bumped by zest.releaser)
from importlib.metadata import PackageNotFoundError, version

__version__: str

try:
    __version__ = version('rofi-tmux-ng')
except PackageNotFoundError:  # e.g. running from a source checkout that isn't installed
    __version__ = 'unknown'
