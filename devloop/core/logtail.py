"""logtail : read the end of a log the way the board and the release-failed pages do.

lines() reads at most the last TAIL_BYTES of a file; tail() is its last lines as one text;
stages() is the text after each 'devloop-stage:' line of the whole file in the order printed; stage()
is the last of them and has_stage() says whether any of them is a given stage.
"""

import os

TAIL_BYTES = 1 << 20            # a log is read from at most this far before its end
STAGE_MARK = "devloop-stage:"


def lines(path):
    """The lines of a log's last TAIL_BYTES; None when it cannot be read."""
    if not isinstance(path, str) or not path:
        return None
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - TAIL_BYTES))
            data = fh.read()
    except OSError:
        return None
    out = data.decode("utf-8", "replace").splitlines()
    return out[1:] if size > TAIL_BYTES and out else out


def tail(path, count):
    """The last `count` lines of a log as one text; '' when it cannot be read."""
    got = lines(path)
    return "\n".join(got[-count:]) if got else ""


def stages(path):
    """The text after 'devloop-stage:', stripped, of every line of the whole file that starts with it,
    in file order; None when the file cannot be read."""
    if not isinstance(path, str) or not path:
        return None
    out = []
    try:
        with open(path, "rb") as fh:
            for raw in fh:
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                if line.startswith(STAGE_MARK):
                    out.append(line[len(STAGE_MARK):].strip())
    except OSError:
        return None
    return out


def stage(path):
    """The last of stages(); None when there is none or the file cannot be read."""
    got = stages(path)
    return got[-1] if got else None


def has_stage(path, text):
    """True when stages() has `text`; False when it does not or the file cannot be read."""
    return text in (stages(path) or [])
