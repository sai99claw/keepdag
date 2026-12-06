"""Test ids as runners name them: dotted (unittest `module.Class.method`) and pytest
(`path::Class::test[param]`). The one rule for "this id covers that one", shared by the test
interface (`run`'s result check), the built-in unittest adapter (rows for ids nothing ran for) and
devloop's pre-merge gates (core/testrun.py loads this file by path); and `parent`, the id one level
up, by which the merger prompt names many ids at once (#82)."""

NESTING = (".", "::", "[")   # what may follow an id inside a longer id nested under it
# a dotted id ending so names a file (`test_x.py`), not a module's member: parent() stops there
FILE_EXTS = (".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".rb", ".go", ".rs", ".java", ".kt", ".sh")


def nested(inner, outer):
    """True when `inner` is `outer` or an id under it (`outer.x`, `outer::x`, `outer[x]`)."""
    return inner == outer or (inner.startswith(outer) and inner[len(outer):].startswith(NESTING))


def ids_overlap(a, b):
    """True when one id is the other or nested under it: running either runs some of the other."""
    return nested(a, b) or nested(b, a)


def parent(ident):
    """The id `ident` is nested under one level up (nested(ident, parent(ident)) holds), or None at
    the top: a trailing `[param]` goes first (`path::test[a.b]` -> `path::test`), then the last
    `::` part (`path::Class::test` -> `path::Class`; a file path - an id with a `/`, or ending in a
    source file's extension (FILE_EXTS), and no `::` - is a top), then the last dotted part
    (`mod.Class.test` -> `mod.Class`); an id with none of these is a top."""
    ident = str(ident)
    head = ident.rfind("::") + 2 if "::" in ident else 0
    if ident.endswith("]") and "[" in ident[head:]:
        cut = ident.index("[", head)
        return ident[:cut] if cut > 0 else None
    if "::" in ident:
        cut = ident.rfind("::")
        return ident[:cut] if cut > 0 else None
    if "/" in ident or "\\" in ident or ident.lower().endswith(FILE_EXTS):
        return None
    cut = ident.rfind(".")
    return ident[:cut] if cut > 0 else None
