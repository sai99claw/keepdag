#!/usr/bin/env python3
"""board : the dashboard. Reads the pool; never writes it.

    python3 devloop/board.py html [--out board.html] [--query tab=dag]   # one page, to a file or stdout
    python3 devloop/board.py serve [--port 8765] [--host 127.0.0.1] [--key-file F]

What it shows (VISION 「看板與統計」): the four numbers, every ticket (where it is, who works on
it, what it waits for), the integration branches, what waits for the user, and memory.
A number it cannot know is shown as 「未知」, never as 0.

With --key-file a browser opens the board once with `?key=`; the board trades it for an HttpOnly,
SameSite=Strict cookie and redirects to the same page without the key, so the key never appears in
a URL or a page. Scripts send header `X-Board-Key` instead. The page then gets inputs. They are another front-end to the main session's own entry, nothing more
(D-083): a new request runs `ticket_creator.py --request-file ... --via web`; each 要你判 card's buttons
(POST act) run the command the main session would (ticket_creator.py --revise N --from user --decision ...,
tickets.py ready|cancel|rerun gN, tickets.py ack PAGE; a question of the main session has only 照建議,
tickets.py ack PAGE, and 改成, tickets.py ack PAGE --answer=TEXT) with --by (the trusted user's name, else 'user'),
acknowledge the card's page, and the card shows how its last action ended. Only the opener's path writes
tickets; web text first passes the injection check of prompts/web-guard.md. Unsent text is kept in the
viewer's browser only.

Behind a local reverse proxy (board.trusted_user_header + board.allowed_users, D-091 item 4), a request
from a loopback peer to a board listening on loopback whose header names a listed user gets the
inputs without the key.

Every request's Host must be one the board serves (served_hosts: the listen address and loopback names
with the bound port, the host of board.public_url, board.allowed_hosts), and every POST needs an Origin
(or Referer) of one of those, or with neither header an X-Board-Key (scripts); else 403 before any other
check. That stops a web page acting through the board by DNS rebinding or a cross-site form.

The board is three modules: board_data.py reads the pool, runs/, the cooldown file and the accounts
registry into plain values; board_render.py builds the HTML and SVG from them; this file holds the
web inputs, the Host/Origin and key checks, the routes and the command line. Every name of the
other two is re-exported here, so `import board` keeps working as before.

Read-only JSON (GET, the same key/cookie and Host rules as the page): api/status (groups and a
summary of the tickets), api/inbox (unread pages), api/accounts (the accounts registry and the
cooldown records, never a key or a sign-in file) and api/usage (cost rows summed per window, per
account, role and model; and under "breakdown" per request, landed ticket and role, with turns and
peak context per run, #73). Like the page they look only at the last path segments.
"""

import argparse
import hashlib
import hmac
import json
import os
import re
import sys
import threading
import time
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, parse_qsl, quote, urlencode, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import home_version, osx  # noqa: E402
from core.config import Config, pool_for  # noqa: E402

# board_data and board_render are re-exported whole: tests and other scripts import their names from board.
from board_data import *  # noqa: E402,F401,F403
from board_data import _clip, _num_key, _number  # noqa: E402,F401
from board_data import (ACT_LABELS, JOB_STAMP, accounts_summary, act_draft, inbox_summary, jobs_dir,  # noqa: E402
                        status_summary, usage_summary)
from board_render import *  # noqa: E402,F401,F403
from board_render import _dl, _measure_cells, _measure_heads  # noqa: E402,F401
from board_render import e, render  # noqa: E402


ACTIONS = ("revise", "retry", "cancel", "group-ready", "group-cancel", "rerun", "release", "ack", "accept", "change")
PAGE_ACTIONS = ("ack", "accept", "change")      # answer one page; the subject may be a ticket, gN or a page ref
TICKET_ACTIONS = ("revise", "retry", "cancel")
GROUP_ACTIONS = ("group-ready", "group-cancel", "rerun", "release")
OPTION_VALUES = ("1", "2", "3", "4")
MAIN_AUDIENCE = "main"      # issue #67, F-15: a page for the main session; the web shows it but does not ack it
MAIN_ACK_REFUSED = "page %s is for the main session: it acks it there (actl tickets ack <page>), not the board"
NOT_ASKED = "page %s is not a question of the main session: 照建議 and 改成 answer only those"


def page_problem(page):
    """Why a POST request's optional `page` cannot be passed to ticket_creator; None when empty or valid."""
    if page and not re.fullmatch(r"[0-9A-Za-z_,.-]{1,120}", page):
        return "bad page"
    return None


def act_problem(action, subject, page, text, option=""):
    """Why a POST act cannot be run, one line; None when its shape is fine (the scripts judge the state).
    `option` is the 1-based index of the page option the form belongs to, '' for the free-text form."""
    if action not in ACTIONS:
        return "unknown action"
    if option and option not in OPTION_VALUES:
        return "option must be 1 to 4"
    if action in PAGE_ACTIONS:
        if (not re.fullmatch(r"[0-9A-Za-z_/,.-]{1,120}", subject)
                or not re.fullmatch(r"[0-9A-Za-z_/,.-]{0,120}", page)
                or ".." in subject or ".." in page
                or subject.startswith("/") or page.startswith("/")):
            return "bad subject or page"
    elif not re.fullmatch(r"[0-9A-Za-z_,.-]{1,120}", subject) or not re.fullmatch(r"[0-9A-Za-z_,.-]{0,120}", page):
        return "bad subject or page"
    if action in TICKET_ACTIONS and not re.fullmatch(r"[0-9]+", subject):
        return "%s is for a ticket id" % action
    if action in GROUP_ACTIONS and not re.fullmatch(r"g[0-9]+", subject):
        return "%s is for a group g<N>" % action
    if action in PAGE_ACTIONS and not page:
        return "%s needs a page" % action
    if action == "ack" and text:
        return "知道了 does not take words: use 照我的話改 or 帶著我的話重驗 to send them"
    if action == "accept" and text:
        return "照建議 does not take words: use 改成 to send them"
    if action == "change" and not text:
        return "write what the answer changes to"
    if action == "revise" and not text:
        return "write how the ticket should change"
    return None


def act_command(action, subject, page, text, by):
    """(script, argv after the script) one card button runs; '{input}' stands for the job's input.txt.
    Every command carries --by; text values ride in one element ('--why=<text>') so a leading '-' stays text."""
    who = ["--by", by]
    on_page = ["--page", page] if page else []
    if action in TICKET_ACTIONS:
        return "ticket_creator.py", ["--revise", subject, "--from", "user", "--decision", action, "--via", "web",
                                     "--reason-file", "{input}"] + who + on_page
    if action == "group-ready":
        note = ["--note=" + text, "--via", "web"] if text else []
        return "tickets.py", ["ready", subject] + note + who + on_page
    if action == "group-cancel":
        return "tickets.py", ["cancel", subject, "--why=" + text] + who + on_page
    if action == "rerun":
        return "tickets.py", ["rerun", subject, "--why=" + text] + who + on_page
    if action == "release":
        return "tickets.py", ["release", subject] + who + on_page
    if action in ("ack", "accept"):
        return "tickets.py", ["ack"] + who + ["--via", "web", "--", page]
    if action == "change":
        return "tickets.py", ["ack"] + who + ["--answer=" + text, "--via", "web", "--", page]
    raise ValueError("unknown action %r" % action)


def submit(cfg, what, argv_tail, text, by=None, script="ticket_creator.py", act=None, add_by=True):
    """Start one devloop script (ticket_creator.py or tickets.py) for one web input, detached; its
    output and rc stay in runs/web/. `act` (subject, page, action) goes into job.json for a card's
    button; `add_by` False when argv_tail already carries --by."""
    t = time.time()
    stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime(t)) + ".%06d" % int(t % 1 * 1e6)
    folder = osx.makedirs(os.path.join(jobs_dir(cfg), "%s-%s" % (stamp, os.urandom(3).hex())))
    text_path = os.path.join(folder, "input.txt")
    osx.atomic_write(text_path, text)
    meta = {"at": osx.now(), "what": what}
    if act:
        meta.update(zip(("subject", "page", "action"), act))
    if by:
        meta["by"] = by
    osx.write_json(os.path.join(folder, "job.json"), meta)
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), script)
    argv = ["sh", "-c", 'python3 "$@"; echo $? > "$DEVLOOP_JOB_RC"', "devloop-web", path] + \
        [text_path if a == "{input}" else a for a in argv_tail] + (["--by", by] if by and add_by else [])
    proc = osx.spawn(argv, cwd=cfg.root, env=cfg.env(DEVLOOP_JOB_RC=os.path.join(folder, "rc")),
                     log_path=os.path.join(folder, "creator.log" if script == "ticket_creator.py" else "job.log"))
    # who runs the job: job_state() reads a dead stamp without an rc as a job that died
    osx.write_json(os.path.join(folder, JOB_STAMP), dict(osx.stamp(), pid=proc.pid))
    return folder


LOOPBACK_BINDS = ("127.0.0.1", "::1", "localhost")
LOOPBACK_PEERS = ("127.0.0.1", "::1", "::ffff:127.0.0.1")


def trusted_user(settings, bind_host, peer_host, header_value):
    """The board.allowed_users entry a local reverse proxy vouches for, or None (D-091 item 4).

    Trust needs all of: board.trusted_user_header set, board.allowed_users non-empty, the board
    listening on a loopback address and the request coming from a loopback peer. The header value
    is compared with each entry ignoring case and surrounding spaces; the entry itself is returned."""
    settings = settings or {}
    name = settings.get("trusted_user_header")
    users = settings.get("allowed_users")
    if not isinstance(name, str) or not name.strip() or not isinstance(users, list) or not users:
        return None
    if bind_host not in LOOPBACK_BINDS or peer_host not in LOOPBACK_PEERS:
        return None
    if not isinstance(header_value, str) or not header_value.strip():
        return None
    wanted = header_value.strip().lower()
    for user in users:
        if isinstance(user, str) and user.strip() and user.strip().lower() == wanted:
            return user
    return None


def board_settings_errors(settings):
    """Why board.trusted_user_header / board.allowed_users cannot be used, one line each; [] when fine."""
    out = []
    if not isinstance(settings, dict):
        return out
    if "trusted_user_header" in settings:
        v = settings["trusted_user_header"]
        if not isinstance(v, str) or not v.strip():
            out.append("board.trusted_user_header must be a non-empty string, got %r" % (v,))
    if "allowed_users" in settings:
        v = settings["allowed_users"]
        if not isinstance(v, list) or not all(isinstance(u, str) and u.strip() for u in v):
            out.append("board.allowed_users must be a list of non-empty strings, got %r" % (v,))
    if "public_url" in settings:
        v = settings["public_url"]
        if not isinstance(v, str) or url_host(v) is None:
            out.append("board.public_url must be an http or https URL with a host, got %r" % (v,))
    if "allowed_hosts" in settings:
        v = settings["allowed_hosts"]
        if not isinstance(v, list) or not all(isinstance(h, str) and h.strip() for h in v):
            out.append("board.allowed_hosts must be a list of non-empty strings, got %r" % (v,))
    return out


DEFAULT_PORTS = {"http": 80, "https": 443}


def url_host(value):
    """The lowercase host[:port] of an http or https URL (':80' / ':443' dropped for its scheme), or None."""
    if not isinstance(value, str):
        return None
    try:
        parts = urlparse(value.strip())
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    name = parts.hostname
    if scheme not in DEFAULT_PORTS or not name:
        return None
    if ":" in name:
        name = "[%s]" % name
    if port is None or port == DEFAULT_PORTS[scheme]:
        return name
    return "%s:%d" % (name, port)


def served_hosts(settings, bind_host, port):
    """Every Host header value the board answers (lowercase): loopback names and the listen address with
    the port, the host of board.public_url and each board.allowed_hosts entry. Blocks DNS rebinding."""
    settings = settings if isinstance(settings, dict) else {}
    bind = str(bind_host).strip().lower()
    out = {"127.0.0.1:%d" % port, "localhost:%d" % port, "[::1]:%d" % port,
           ("[%s]:%d" if ":" in bind else "%s:%d") % (bind, port)}
    public = url_host(settings.get("public_url"))
    if public:
        out.add(public)
    extra = settings.get("allowed_hosts")
    if isinstance(extra, list):
        out.update(h.strip().lower() for h in extra if isinstance(h, str) and h.strip())
    return out


def host_allowed(served, headers):
    """True when the request's Host header (stripped, lowercased) is one the board serves."""
    value = headers.get("Host")
    return isinstance(value, str) and value.strip().lower() in served


def origin_allowed(served, headers):
    """True when a POST comes from the board's own pages: its Origin (or, without one, its Referer) is an
    http(s) URL whose host[:port] is served; with neither header only a script's X-Board-Key passes."""
    origin = headers.get("Origin")
    if origin is not None:
        return url_host(origin) in served
    referer = headers.get("Referer")
    if referer is not None:
        return url_host(referer) in served
    return headers.get("X-Board-Key") is not None


# ---------------------------------------------------------------- serving

COOKIE = "board_key"
COOKIE_AGE = 30 * 24 * 3600


def cookie_value(key):
    """What the browser keeps instead of the key itself."""
    return hmac.new(key.encode(), b"devloop-board", hashlib.sha256).hexdigest()


def authorized(key, headers):
    """True when the request carries header X-Board-Key or cookie board_key for this key."""
    given = headers.get("X-Board-Key")
    if given is not None:
        return hmac.compare_digest(given.encode(), key.encode())
    jar = SimpleCookie()
    try:
        jar.load(headers.get("Cookie") or "")
    except CookieError:
        return False
    morsel = jar.get(COOKIE)
    return morsel is not None and hmac.compare_digest(morsel.value.encode(), cookie_value(key).encode())


def key_redirect(url):
    """Where ?key= goes: the same last path segment and the other query pairs, relative, keyless."""
    rest = [(k, v) for k, v in parse_qsl(url.query, keep_blank_values=True) if k != "key"]
    return "./" + last_segment(url) + ("?" + urlencode(rest) if rest else "")


def last_segment(url):
    """Routing looks only at the last path segment, so the board works under any path prefix."""
    return url.path.rsplit("/", 1)[-1]


API_VIEWS = {
    "status": lambda cfg, snap, now: status_summary(cfg, snap, now),
    "inbox": lambda cfg, snap, now: inbox_summary(snap),
    "accounts": lambda cfg, snap, now: accounts_summary(cfg, now),
    "usage": lambda cfg, snap, now: usage_summary(snap, now),
}


def api_name(url):
    """The API_VIEWS name a GET of '.../api/<name>' asks for (the last two path segments), else None."""
    parts = url.path.rsplit("/", 2)
    if len(parts) == 3 and parts[1] == "api" and parts[2] in API_VIEWS:
        return parts[2]
    return None


def api_body(cfg, snap, name, now):
    """The JSON text of one read-only endpoint."""
    return json.dumps(API_VIEWS[name](cfg, snap, now), ensure_ascii=False, indent=1, sort_keys=True)


VIEW_WAIT_SECONDS = 20
BUSY_PAGE = """<!DOCTYPE html><html lang="zh-Hant"><meta charset="utf-8"><meta http-equiv="refresh" content="30">
<title>devloop · 還在讀</title><p>這一頁還在讀資料:上一次讀取還沒回來,所以這次沒有再讀一次。</p>
<p>可能是磁碟沒有回應,或 macOS 有一個權限視窗沒人按。30 秒後自動再試。</p></html>"""


def serve(cfg, pool, host, port, key):
    cache = {"at": 0.0, "snap": None}
    lock = threading.Lock()
    settings = cfg.raw.get("board") or {}
    if not isinstance(settings, dict):
        settings = {}
    header = settings.get("trusted_user_header")
    served = set()      # filled once the server has bound its port (--port 0 picks one)
    answering = {}      # U4: page name -> the folder of the web job that answers it
    jobs_lock = threading.Lock()
    # One read at a time per view: a read that hangs (a disk, a macOS permission nobody answers) must not
    # gather another one at every reload of an open page - 64 of them block the whole desktop.
    views = {name: threading.Lock() for name in [t[0] for t in TABS] + list(API_VIEWS) + [""]}

    def one_job(page, start):
        """Run start() (a submit) unless a web job for `page` still runs (job_state has no rc): one
        job per page, so a second press or a second tab shows the first job's card instead."""
        with jobs_lock:
            folder = answering.get(page) if page else None
            if folder is not None and job_state(folder)[1] is None:
                return None
            folder = start()
            if page:
                answering[page] = folder
            return folder

    class Handler(BaseHTTPRequestHandler):
        user = None     # the allowed_users entry a local proxy vouched for (who submits: next ticket)

        def _addressed(self, post):
            """Host (and for a POST, Origin/Referer) checks before anything else; False when refused."""
            if not host_allowed(served, self.headers):
                self._send(403, "unknown host: this board does not serve that Host header")
                return False
            if post and not origin_allowed(served, self.headers):
                self._send(403, "cross-site request: Origin or Referer is not this board")
                return False
            return True

        def _trust(self):
            value = self.headers.get(header) if isinstance(header, str) and header.strip() else None
            self.user = trusted_user(settings, host, self.client_address[0], value)
            return self.user is not None

        def do_GET(self):
            if not self._addressed(post=False):
                return
            url = urlparse(self.path)
            trusted = self._trust()
            if key and not trusted:
                given = parse_qs(url.query, keep_blank_values=True).get("key")
                if given is not None:
                    if not hmac.compare_digest(given[0].encode(), key.encode()):
                        self._send(403, "wrong key")
                        return
                    self.send_response(303)
                    self.send_header("Set-Cookie", "%s=%s; Path=/; HttpOnly; SameSite=Strict; Max-Age=%d"
                                     % (COOKIE, cookie_value(key), COOKIE_AGE))
                    self.send_header("Location", key_redirect(url))
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if not authorized(key, self.headers):
                    self._send(403, "key required")
                    return
            api = api_name(url)
            if api is None and last_segment(url) not in ("", "index.html"):
                self._send(404, "not found")
                return
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            view = views.get(api or query.get("tab"), views[""])
            if not view.acquire(timeout=VIEW_WAIT_SECONDS):
                if api is not None:
                    self._send(503, json.dumps({"error": "an earlier read has not returned"}),
                               "application/json; charset=utf-8")
                else:
                    self._send(503, BUSY_PAGE, "text/html; charset=utf-8")
                return
            try:
                self._view(api, query, trusted)
            finally:
                view.release()

        def _view(self, api, query, trusted):
            try:
                with lock:
                    if cache["snap"] is None or time.time() - cache["at"] > 5:
                        cache["snap"] = pool.snapshot()
                        cache["at"] = time.time()
                    snap = cache["snap"]
                if api is not None:
                    self._send(200, api_body(cfg, snap, api, time.time()), "application/json; charset=utf-8")
                    return
                page = render(cfg, snap, key or (trusted or None), query)
            except osx.OSFailure as exc:
                if api is not None:
                    self._send(500, json.dumps({"error": str(exc)}), "application/json; charset=utf-8")
                    return
                page = "<pre>%s</pre>" % e(exc)
            self._send(200, page, "text/html; charset=utf-8")

        def do_POST(self):
            if not self._addressed(post=True):
                return
            url = urlparse(self.path)
            trusted = self._trust()
            if not key and not trusted:
                self._send(403, "this board has no key file: read-only")
                return
            if not trusted and not authorized(key, self.headers):
                self._send(403, "key required")
                return
            try:
                size = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                size = -1
            if size < 0 or size > 64 * 1024:
                self._send(413, "too large")
                return
            form = {k: v[0] for k, v in parse_qs(self.rfile.read(size).decode("utf-8", "replace")).items()}
            text = form.get("text", "").strip()
            try:
                if last_segment(url) == "request":
                    if not text:
                        self._send(400, "empty request")
                        return
                    page = form.get("page", "")
                    problem = page_problem(page)
                    if problem:
                        self._send(400, problem)
                        return
                    argv = ["--request-file", "{input}", "--via", "web"]
                    if page:
                        argv.extend(["--page", page])
                        one_job(page, lambda: submit(cfg, "回答並交代", argv, text, by=self.user or "user",
                                                     act=("request", page, "request")))
                        sent, where = act_draft("request", page), "./?tab=decide&sent="
                    else:
                        submit(cfg, "新需求", argv, text, by=self.user)
                        sent, where = "request", "./?tab=tickets&sent="
                elif last_segment(url) == "act":
                    subject, page = form.get("subject", ""), form.get("page", "")
                    action, option = form.get("action", ""), form.get("option", "")
                    problem = act_problem(action, subject, page, text, option)
                    if problem:
                        self._send(400, problem)
                        return
                    row = (pool.snapshot().inbox.get(page) or {}) if action in PAGE_ACTIONS else {}
                    if row.get("audience") == MAIN_AUDIENCE:
                        self._send(400, MAIN_ACK_REFUSED % page)
                        return
                    if action in ("accept", "change") and row.get("asked_by") != MAIN_AUDIENCE:
                        self._send(400, NOT_ASKED % page)
                        return
                    by = self.user or "user"     # D-093 item 3: the trusted user's entry, else 'user'
                    script, argv = act_command(action, subject, page, text, by)
                    label = "#" + subject if re.fullmatch(r"[0-9]+", subject) else subject
                    one_job(page, lambda: submit(cfg, "%s %s" % (label, ACT_LABELS[action]), argv, text, by=by,
                                                 script=script, act=(subject, page, action), add_by=False))
                    sent = act_draft(subject, page) + ("-o" + option if option else "")
                    where = "./?tab=decide&sent="
                else:
                    self._send(404, "not found")
                    return
            except osx.OSFailure as exc:
                self._send(500, str(exc))
                return
            with lock:
                cache["snap"] = None
            self.send_response(303)
            self.send_header("Location", where + quote(sent))
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _send(self, code, body, ctype="text/plain; charset=utf-8"):
            data = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    try:
        server = ThreadingHTTPServer((host, port), Handler)
    except OSError as exc:
        raise osx.OSFailure(osx.explain(exc, "cannot listen on %s:%s" % (host, port)))
    served.update(served_hosts(settings, host, server.server_address[1]))
    moved = threading.Event()
    threading.Thread(target=watch_home, args=(cfg.home, server, moved), daemon=True).start()
    print("board: http://%s:%d/" % (host, server.server_address[1]), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    if moved.is_set():
        restart(server.server_address[1])
    return 0


HOME_POLL_SECONDS = 10


def watch_home(home, server, moved, poll=HOME_POLL_SECONDS):
    """Stop `server` and set `moved` once KeepDAG's HEAD is another commit than the one this process
    started on: a board runs for weeks and would go on serving old code."""
    sha, watch = home_version.head(home), home_version.HeadWatch(home)
    while sha is not None:
        time.sleep(poll)
        new = home_version.head(home) if watch.changed() else sha
        if new is not None and new != sha and home_version.only_under(home, sha, new, home_version.NOT_LOADED):
            sha = new
        elif new is not None and new != sha:
            print("board: KeepDAG moved from %s to %s: restarting on the new code" % (sha[:12], new[:12]),
                  file=sys.stderr, flush=True)
            moved.set()
            server.shutdown()
            return


def restart(port):
    """Replace this process with the same command on the same port (same pid, so a service manager
    sees one process)."""
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(sys.executable, [sys.executable, os.path.abspath(__file__)] + sys.argv[1:] + ["--port", str(port)])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("html")
    p.add_argument("--out")
    p.add_argument("--query", default="", help="the page's query, e.g. tab=dag")
    p = sub.add_parser("serve")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--key-file")
    args = ap.parse_args(argv)
    try:
        cfg = Config()
        pool = pool_for(cfg)
        if args.cmd == "html":
            query = {k: v[0] for k, v in parse_qs(args.query).items()}
            page = render(cfg, pool.snapshot(), query=query)     # a file has no key: read-only
            if args.out:
                osx.atomic_write(args.out, page)
            else:
                sys.stdout.write(page)
            return 0
        problems = board_settings_errors(cfg.raw.get("board"))
        if problems:
            for line in problems:
                print("board: %s" % line, file=sys.stderr)
            return 2
        key = None
        if args.key_file:
            with open(args.key_file) as fh:
                key = fh.read().strip()
            if not key:
                raise osx.OSFailure("key file %s is empty" % args.key_file)
        return serve(cfg, pool, args.host, args.port, key)
    except OSError as exc:
        print("board: %s" % osx.explain(exc, "cannot read the key file"), file=sys.stderr)
        return 2
    except osx.OSFailure as exc:
        print("board: %s" % exc, file=sys.stderr)
        return 2

if __name__ == "__main__":
    sys.exit(main())
