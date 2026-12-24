"""What the controller's parts share: its Stop, constants and small helpers."""

import os

LOOP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # devloop/, beside ticket_controller.py
LOST = "lost"   # merge_no_reverify: the branch moved under the compare-and-swap
FIX_GROUP_LINE = ("Group: put the fix ticket into an open group of the chain (one that has not started its "
                  "regression; `## Groups` marks it \"open, takes new tickets\"), the earliest one whose "
                  "tickets it does not conflict with; open a new group only when no open group fits, since "
                  "every group costs one full regression.")
GIB = 2 ** 30


class Stop(Exception):
    def __init__(self, code, why):
        super().__init__(why)
        self.code = code


def _first_line(text):
    lines = str(text or "").strip().splitlines()
    return lines[0].strip() if lines else ""
