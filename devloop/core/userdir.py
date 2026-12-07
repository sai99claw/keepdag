"""The per-user folder ~/.keepdag, shared by every project on the machine: the accounts registry
(core/accounts), the cooldown file (core/cooldown) and the machine folder (core/machine) default to
places in it. ~ is the user's home from the user database (pwd), never $HOME, so an agent or adapter
started under a swapped HOME still finds the same folder. folder() is the one place that names it.

D-128 renamed the project, with no fallback to the old names. This module and its test are the only
code that still names the folder the project used before, ~/.agent-control: the first folder() call
in a process moves it once. When ~/.keepdag is missing and ~/.agent-control exists, the old folder is
renamed to the new one (one os.rename: same parent, same filesystem) and one stderr line says so.
When both exist, the new one is used and one stderr line names the old one, which nothing reads;
that line is printed once, not by every command (T-j): the marker WARNED_MARKER in ~/.keepdag says it
was given, and `actl doctor` keeps reporting the old folder (stale_old_folder). Nothing else is
created or written.
"""

import os
import pwd
import re
import sys

NAME = ".keepdag"
OLD_NAME = ".agent-control"     # D-128: the folder of the old project name, read only by migrate()

OLD_VAR_PREFIX = "AC_"          # D-128: the environment variables of the old project name (doctor, testiface)
NEW_VAR_PREFIX = "KEEPDAG_"     # what they are called now; no fallback
OLD_VAR_RE = re.compile(r"\b" + OLD_VAR_PREFIX + r"[A-Z][A-Z0-9_]*\b")


def renamed_var(name):
    """The KEEPDAG_* name of an old variable name."""
    return NEW_VAR_PREFIX + name[len(OLD_VAR_PREFIX):]


WARNED_MARKER = ".old-folder-warned"    # T-j: the both-folders warning was printed; not printed again

_checked = set()                # homes migrate() already ran for in this process


def real_home():
    """The user's home from the user database, whatever $HOME holds."""
    return pwd.getpwuid(os.getuid()).pw_dir


def migrate(home):
    """Move <home>/.agent-control to <home>/.keepdag when only the old one exists (one stderr line);
    when both exist, leave both and print one stderr line naming the old one. Never raises."""
    new, old = os.path.join(home, NAME), os.path.join(home, OLD_NAME)
    if not os.path.lexists(old):
        return
    if os.path.lexists(new):
        marker = os.path.join(new, WARNED_MARKER)
        if os.path.lexists(marker):
            return
        print("keepdag: warning: %s is not read any more; %s is used (D-128 renamed the folder; "
              "this is said once, `actl doctor` keeps reporting it)" % (old, new), file=sys.stderr)
        try:
            with open(marker, "w") as fh:
                fh.write("%s\n" % old)
        except OSError:
            pass                    # a folder that cannot be written warns again next time
        return
    try:
        os.rename(old, new)
    except OSError as exc:
        if os.path.lexists(new) and not os.path.lexists(old):
            return                  # another process moved it first
        print("keepdag: warning: cannot move %s to %s (%s); %s is used"
              % (old, new, exc.strerror or exc, new), file=sys.stderr)
        return
    print("keepdag: moved %s to %s (D-128 renamed the folder)" % (old, new), file=sys.stderr)


def folder():
    """<real home>/.keepdag, absolute; the first call per home in a process runs migrate()."""
    home = real_home()
    if home not in _checked:
        _checked.add(home)
        migrate(home)
    return os.path.join(home, NAME)


def stale_old_folder():
    """The old folder (~/.agent-control) when it still exists beside ~/.keepdag, else None; whether the
    warning was given or not (doctor reports it every time)."""
    home = real_home()
    old, new = os.path.join(home, OLD_NAME), os.path.join(home, NAME)
    return old if os.path.lexists(old) and os.path.lexists(new) else None
