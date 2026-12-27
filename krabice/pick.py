"""A question in the terminal that is answered with the arrow keys."""

import os
import re
import sys
import termios
import tty

UP, DOWN = ("\x1b[A", "\x1bOA", "k"), ("\x1b[B", "\x1bOB", "j")


def tick(question: str, options: list[str]) -> list[int]:
    """Several options at once: Space ticks one, Enter continues. Returns the numbers of the ticked ones."""
    ticked: set[int] = set()
    pick(f"{question}\n\033[2m  Space ticks one, Enter continues\033[0m", options, ticked=ticked)
    return sorted(ticked)


def pick(question: str, options: list[str], start: int = 0, ticked: set[int] | None = None) -> int:
    """Returns the number of the chosen option. Its first letter chooses it directly."""
    keyboard, chosen, typed = sys.stdin.fileno(), start, []
    marks = (lambda number: "") if ticked is None else (lambda number: "[x] " if number in ticked else "[ ] ")
    before = termios.tcgetattr(keyboard)
    print(question)
    try:
        tty.setcbreak(keyboard, termios.TCSAFLUSH)  # forget keys that were typed before the question
        while True:
            sys.stdout.write("".join(
                f"\033[36m❯ {marks(number)}{option}\033[0m\n" if number == chosen else f"  {marks(number)}{option}\n" for number, option in enumerate(options)))
            sys.stdout.flush()
            if not typed:  # several keys can arrive at once
                typed = re.findall(r"\x1b[\[O].|.", os.read(keyboard, 64).decode(errors="replace"), re.S) or [""]
            key = typed.pop(0)
            letters = [option[0].lower() for option in options]
            done = key in ("\r", "\n")
            if key in UP:
                chosen = (chosen - 1) % len(options)
            elif key in DOWN:
                chosen = (chosen + 1) % len(options)
            elif ticked is not None and key == " ":
                ticked ^= {chosen}
            elif ticked is None and letters.count(key.lower()) == 1:
                chosen, done = letters.index(key.lower()), True
            elif key in ("\x1b", "\x04", ""):
                raise KeyboardInterrupt
            sys.stdout.write(f"\033[{len(options)}A\r\033[J")
            if done:
                for number in [chosen] if ticked is None else sorted(ticked):
                    print(f"\033[36m❯ {options[number]}\033[0m")
                return chosen
    finally:
        termios.tcsetattr(keyboard, termios.TCSADRAIN, before)
