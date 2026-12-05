#!/usr/bin/env python3
"""Shared text-matching and colored-logging helpers."""
#
# Copyright (C) 2026  Fabsgb (https://github.com/Fabsgb, https://codeberg.org/Fabsgb)
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
#
from __future__ import annotations

from math import isfinite
from os import name as os_name
from select import select
from sys import stdin, stdout, exit as bye
from time import monotonic, sleep
from typing import Literal

from colorama import Fore
from fuzzy_match import match

from fabs_lib import log, normalize_text, now


def match_choice(wanted_choice: str, options: list[str]) -> str:
    """Match a wanted value to the best normalized option using fuzzy matching.

    Raises `ValueError` instead of silently guessing when nothing matches.
    """
    if not options:
        raise ValueError(f"{wanted_choice} is not a valid option!")

    normalized_wanted = normalize_text(wanted_choice)
    normalized_options = [normalize_text(option) for option in options]

    for index, normalized_option in enumerate(normalized_options):
        if normalized_wanted == normalized_option:
            return options[index]

    for index, normalized_option in enumerate(normalized_options):
        if normalized_wanted and normalized_wanted in normalized_option:
            return options[index]

    result = match.extractOne(
        normalized_wanted,
        normalized_options,
        score_cutoff=0.5,
    )
    if result is None:
        raise ValueError(f"{wanted_choice} is not a valid option!")

    choice, _score = result
    return options[normalized_options.index(choice)]


def log_event(msg: object, *, level: Literal["SUCCESS", "INFO", "WARNING", "ERROR"], end: str = "\n", flush: bool = False) -> None:
    """Log a message to stderr with a colored severity tag and timestamp.

    Requires `colorama.init()` to have been called once beforehand.
    """
    colors = {
        "SUCCESS": Fore.GREEN,
        "INFO": Fore.BLUE,
        "WARNING": Fore.YELLOW,
        "ERROR": Fore.RED,
    }
    if level not in colors:
        raise ValueError(f"{level} is not a valid status level!")

    log(msg=f"{colors[level]}[{level}]{Fore.RESET}[{now()}] {str(msg).strip()}", end=end, flush=flush)


def timed_input(prompt: str, timeout: float) -> str | None:
    """Read a line from an interactive terminal, or return None on timeout.

    Supports interactive terminals on Unix and Windows. Returns None when
    stdin is not connected to a terminal.
    """
    if not isfinite(timeout) or timeout < 0:
        raise ValueError("timeout must be a finite, non-negative number")
    if not stdin.isatty():
        return None

    stdout.write(prompt)
    stdout.flush()
    deadline = monotonic() + timeout

    if os_name == "nt":
        from msvcrt import getwch, kbhit

        chars = []
        while True:
            remaining = deadline - monotonic()
            if remaining <= 0:
                stdout.write("\n")
                return None

            if not kbhit():
                sleep(min(0.05, remaining))
                continue

            char = getwch()
            if char in ("\x00", "\xe0"):
                getwch()
            elif char in ("\r", "\n"):
                stdout.write("\n")
                return "".join(chars)
            elif char == "\x03":
                raise KeyboardInterrupt
            elif char == "\b":
                if chars:
                    chars.pop()
                    stdout.write("\b \b")
                    stdout.flush()
            elif char.isprintable():
                chars.append(char)
                stdout.write(char)
                stdout.flush()

    remaining = max(0, deadline - monotonic())
    readable, _, _ = select([stdin], [], [], remaining)
    if not readable:
        stdout.write("\n")
        return None

    return stdin.readline().rstrip("\r\n")


if __name__ == "__main__":
    print("This is a library and not intended for direct execution. Please use import if you want to use its functions.")
    bye(2)