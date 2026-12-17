"""What a ticket's change touched, as text an existing test could name (issue #58): the tokens the
issuer greps the test files for before merging, so the old tests that reference a changed string or
function run in the ticket instead of first at the group regression. Pure: no git here; the issuer
hands in `git diff -U0` text."""

import re

MIN_LEN = 4
GENERIC_FILES = 20    # #59: a token more test files than this name is too generic to point at a test
MAX_IDS = 200         # #59: the affected run takes files (most hits first) while their ids stay within this

# a definition on a source line: Python def / class, JS function / class, Go func, Rust fn, Perl sub
DEF_RE = re.compile(r"\b(?:def|class|function|func|fn|sub)\s+(?:\([^)]*\)\s*)?([A-Za-z_$][\w$]*)")
# a string literal on one line: '...', "..." or `...` with backslash escapes
STRING_RE = re.compile(r"""'((?:[^'\\\n]|\\.)*)'|"((?:[^"\\\n]|\\.)*)"|`((?:[^`\\\n]|\\.)*)`""")
HUNK_RE = re.compile(r"^@@ [^@]* @@ ?(.*)$")
WORDY = re.compile(r"[\w]")
# #94: JS definitions DEF_RE does not see: a `const` / `let` / `var` binding (also after `export`),
# and a method or object-method head `name(params) {` opening a line; JS_KEYWORDS are not methods
JS_DEF_RE = re.compile(r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*="
                       r"|^\s*(?:(?:async|static|get|set)\s+|\*\s*)*([A-Za-z_$][\w$]*)\s*\([^()]*\)\s*\{")
JS_KEYWORDS = {"if", "for", "while", "switch", "catch", "with", "function", "return"}
# #94: on a CSS line: the class and id names (`.name`, `#name`) and the custom properties (`--name`,
# declared or used in `var(--name)`), outside url(...) and string literals (CSS_SKIP_RE)
CSS_NAME_RE = re.compile(r"(?<![\w-])(--[\w-]+)|[.#](-?[A-Za-z_][\w-]*)")
CSS_SKIP_RE = re.compile(r"""url\([^)]*\)|'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*\"""")
HEX_RE = re.compile(r"[0-9A-Fa-f]+")

# git's diff drivers with a hunk-header (funcname) rule for a file extension; the issuer passes them
# through a temporary attributes file so the hunk header names the enclosing function or method
DIFF_DRIVERS = {
    "py": "python", "go": "golang", "rb": "ruby", "rs": "rust", "java": "java", "kt": "kotlin",
    "c": "cpp", "h": "cpp", "cc": "cpp", "cpp": "cpp", "hpp": "cpp", "cs": "csharp", "php": "php",
    "sh": "bash", "pl": "perl", "m": "objc", "ex": "elixir", "exs": "elixir", "css": "css",
    "js": "javascript", "mjs": "javascript",
}
# the hunk-header rules of the drivers git does not build in (#94), as `diff.<driver>.xfuncname`
# (git: the first rule matching a line wins, a `!` rule rejects the line, group 1 is the header)
FUNCNAMES = {
    "javascript": "\n".join([
        r"!^[ \t]*(if|for|while|switch|catch|with|return|else|do)([^A-Za-z0-9_$]|$)",
        r"^([ \t]*((export|default|async|static)[ \t]+)*(function|class)([^A-Za-z0-9_$].*)?)$",
        r"^([ \t]*(export[ \t]+)?(const|let|var)[ \t]+[A-Za-z_$][A-Za-z0-9_$]*[ \t]*=.*(=>|function).*)$",
        r"^([ \t]*((async|static|get|set)[ \t]+|\*[ \t]*)*[A-Za-z_$][A-Za-z0-9_$]*[ \t]*\([^()]*\)[ \t]*\{.*)$",
    ]),
}


def attributes():
    """The text of a gitattributes file that sets DIFF_DRIVERS."""
    return "".join("*.%s diff=%s\n" % (ext, drv) for ext, drv in sorted(DIFF_DRIVERS.items()))


def config():
    """The `git -c` values (`diff.<driver>.xfuncname=...`) that define the FUNCNAMES drivers."""
    return ["diff.%s.xfuncname=%s" % (drv, rule) for drv, rule in sorted(FUNCNAMES.items())]


def _name_ok(name):
    return len(name) >= MIN_LEN and not (name.startswith("__") and name.endswith("__"))


def definitions(line):
    """The names defined on one source line (DEF_RE), dunder names and names shorter than MIN_LEN
    left out."""
    return [m.group(1) for m in DEF_RE.finditer(line) if _name_ok(m.group(1))]


def js_definitions(line):
    """The bindings and methods defined on one JS line (JS_DEF_RE) that DEF_RE does not see, control
    keywords, dunder names and names shorter than MIN_LEN left out."""
    names = (m.group(1) or m.group(2) for m in JS_DEF_RE.finditer(line))
    return [n for n in names if n not in JS_KEYWORDS and _name_ok(n)]


def css_names(line):
    """The class and id names (without `.` / `#`) and the custom properties (with `--`) on one CSS
    line (CSS_NAME_RE), hex colours, dunder names and names shorter than MIN_LEN left out."""
    out = []
    for m in CSS_NAME_RE.finditer(CSS_SKIP_RE.sub(" ", line)):
        name = m.group(1) or m.group(2)
        if _name_ok(name) and not (m.group(0)[0] == "#" and HEX_RE.fullmatch(name)):
            out.append(name)
    return out


def _finders(path):
    """The functions that take the names out of a changed line or a hunk header of `path`: always
    definitions, and js_definitions / css_names for the files of the javascript / css driver."""
    extra = {"javascript": js_definitions, "css": css_names}.get(DIFF_DRIVERS.get(path.rsplit(".", 1)[-1]))
    return (definitions, extra) if extra else (definitions,)


def strings(line):
    """The string literals on one source line, stripped, at least MIN_LEN characters long and
    holding a letter, digit or underscore (pure whitespace or punctuation is no token)."""
    out = []
    for m in STRING_RE.finditer(line):
        text = next(g for g in m.groups() if g is not None).strip()
        if len(text) >= MIN_LEN and WORDY.search(text):
            out.append(text)
    return out


def tokens(diff_text, keep=None):
    """(names, texts) a `git diff -U0` text touched, each sorted and without repeats, over the files
    `keep(path)` takes (every file when keep is None): `names` are the functions / classes / methods
    defined on a changed (+ or -) line and the enclosing definitions git names in the hunk headers
    (in JS files also bindings and methods, js_definitions; in CSS files the class, id and
    custom-property names, css_names); `texts` are the string literals of the removed (-) lines that
    are not also a literal of an added line of the same file (the old values an existing test may
    assert)."""
    names, texts = set(), set()
    per_file = []                      # (removed literals, added literals) per kept file
    path, take, in_hunk, removed, added, finders = None, False, False, [], [], ()

    def close():
        if take:
            per_file.append((removed, set(added)))

    for line in diff_text.split("\n"):
        if line.startswith("diff --git "):
            close()
            path, take, in_hunk, removed, added, finders = None, False, False, [], [], ()
            continue
        if not in_hunk and (line.startswith("+++ ") or line.startswith("--- ")):
            rest = line[4:].strip()
            if rest != "/dev/null":
                rest = rest[2:] if rest[:2] in ("a/", "b/") else rest
                if line.startswith("+++ ") or path is None:
                    path = rest
            take = path is not None and (keep is None or keep(path))
            finders = _finders(path) if take else ()
            continue
        hunk = HUNK_RE.match(line)
        if hunk:
            in_hunk = True
            for find in finders:
                names.update(find(hunk.group(1)))
            continue
        if not take:
            continue
        if line[:1] in ("+", "-"):
            body = line[1:]
            for find in finders:
                names.update(find(body))
            if line[0] == "-":
                removed.extend(strings(body))
            else:
                added.extend(strings(body))
    close()
    for gone, now in per_file:
        texts.update(s for s in gone if s not in now)
    return sorted(names), sorted(texts)


def matches(grep_out):
    """{token: {path: count}} from `git grep -o -z` output (one `path\\0match` line per match)."""
    out = {}
    for line in grep_out.split("\n"):
        path, sep, token = line.partition("\0")
        if sep and path and token:
            per = out.setdefault(token, {})
            per[path] = per.get(path, 0) + 1
    return out


def narrow(per_token, keep=None, generic=GENERIC_FILES):
    """(hits, dropped): hits = {path: matches} over the paths `keep(path)` takes (all when None),
    counting only the tokens that at most `generic` of those paths name; dropped = the other tokens,
    sorted (#59: a string every test names points at no test in particular)."""
    hits, dropped = {}, []
    for token in sorted(per_token):
        paths = {p: n for p, n in per_token[token].items() if keep is None or keep(p)}
        if len(paths) > generic:
            dropped.append(token)
            continue
        for p, n in paths.items():
            hits[p] = hits.get(p, 0) + n
    return hits, dropped


def cap_ids(per_file, most=MAX_IDS):
    """(ids, kept, rest) over [(path, ids)] in hit order: whole files are taken in that order while
    the ids taken (without repeats) stay at most `most`; the first file that would pass it stops
    the taking (it and every later file are `rest`)."""
    ids, kept = [], []
    for at, (path, mine) in enumerate(per_file):
        new = [i for i in mine if i not in ids]
        if len(ids) + len(new) > most:
            return ids, kept, [p for p, _ in per_file[at:]]
        ids += new
        kept.append(path)
    return ids, kept, []
