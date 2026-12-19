#!/usr/bin/env python3
"""Compatibility launcher for existing ReelSubs installations."""

from reelsubs_core import *  # noqa: F403
from reelsubs_qt import ReelSubsApp, main


if __name__ == "__main__":
    main()
