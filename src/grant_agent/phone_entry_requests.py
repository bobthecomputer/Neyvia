"""Private Tailscale request inbox, independent of the owner workspace and its provider accounts."""
from html import escape
import re
import secrets
import sqlite3
from contextlib import closing
from urllib.parse import parse_qs


_STYLE = """body{margin:0 auto;padding:32px 20px;max-width:640px;background:#0b1120;color:#eaf1ff;font:16px/1.5 system-ui}
small,p{color:#bbcae6}h1{font-size:28px;letter-spacing:-.7px}article{border-top:1px solid #334463;padding:16px 0}
pre{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit}button,a,input,textarea{font:inherit;border:0;border-radius:10px;padding:10px}
a{color:#c6dbff}button{background:#a8c6ff;color:#081529;cursor:pointer;margin:8px 0}textarea,input{box-sizing:border-box;width:100%;background:#1b2a46;color:white}
strong{overflow-wrap:anywhere}form{margin:4px 0}button:focus-visible{outline:2px solid white}"""


def form(action, label, content="", key=""):
    return ('<form action="/requests" method="post"><input type="hidden" name="op" value="' + action
            + '"><input type="hidden" name="key" value="' + escape(key) + '">' + content
            + '<button>' + label + '</button></form>')


def body(db, login, owner):
    head = ('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>Neyvia requests</title><style>' + _STYLE + '</style><small>NEYVIA &nbsp; / &nbsp; PRIVATE</small>')
    people = dict(db.execute("SELECT login, enabled FROM people"))
    if owner:
        page = [head, '<h1>Guest requests</h1><a href="/phone">Your PCs</a>',
                '<p>Approve a guest by their Tailscale sign-in. Send them the address of this page. '
                'They can submit requests and read your replies. They cannot use your accounts or control a PC.</p>',
                form("allow", "Allow requests", '<label>Tailscale email<input name="login" type="email" required maxlength="200"></label>')]
        for person, enabled in people.items():
            if enabled:
                page.append('<article><strong>' + escape(person) + '</strong>' + form("revoke", "Revoke access", key=person) + '</article>')
        tasks = db.execute("SELECT id, login, question, reply FROM tasks ORDER BY rowid DESC LIMIT 100")
    elif people.get(login):
        page = [head, '<h1>Your requests</h1><p>The owner reviews each request. Do not include passwords or private keys.</p>',
                form("ask", "Submit request", '<label>What do you need?<textarea name="text" rows="4" required maxlength="4000"></textarea></label>')]
        tasks = db.execute("SELECT id, login, question, reply FROM tasks WHERE login=? ORDER BY rowid DESC LIMIT 50", (login,))
    else:
        return head + '<h1>Approval needed</h1><p>Ask the owner to approve your Tailscale email. Then reload this page.</p>'
    for identity, person, question, reply in tasks:
        page.append('<article><strong>' + escape(person if owner else "Your request") + '</strong><pre>' + escape(question) + '</pre>')
        if reply:
            page.append('<small>Reply</small><pre>' + escape(reply) + '</pre>')
        elif owner and people.get(person):
            page.append(form("reply", "Share reply", '<label>Reply<textarea required name="text" rows="3" maxlength="16000"></textarea></label>', identity))
        else:
            page.append('<small>Waiting for review</small>')
        page.append('</article>')
    return "".join(page)


def update(db, login, owner, values):
    op, key, text = (values.get(k, "").strip() for k in ("op", "key", "text"))
    if owner and op == "allow":
        target = values.get("login", "").strip().lower()
        if not re.fullmatch(r"[a-z0-9._+-]{1,100}@[a-z0-9.-]{1,99}", target) or target == login:
            raise ValueError()
        db.execute("INSERT OR REPLACE INTO people VALUES (?,1)", (target,))
    elif owner and op == "revoke":
        db.execute("UPDATE people SET enabled=0 WHERE login=?", (key,))
    elif owner and op == "reply" and 0 < len(text) <= 16000:
        if not db.execute("UPDATE tasks SET reply=? WHERE id=? AND reply IS NULL AND login IN "
                          "(SELECT login FROM people WHERE enabled=1)", (text, key)).rowcount:
            raise ValueError()
    elif not owner and op == "ask" and 0 < len(text) <= 4000:
        if not db.execute("SELECT 1 FROM people WHERE login=? AND enabled=1", (login,)).fetchone():
            raise ValueError()
        if db.execute("SELECT count(*) FROM tasks WHERE login=? AND reply IS NULL", (login,)).fetchone()[0] >= 10:
            raise ValueError()
        db.execute("INSERT INTO tasks VALUES (?,?,?,NULL)", (secrets.token_hex(16), login, text))
    else:
        raise ValueError()


def serve(handler, entry):
    headers = handler.headers
    names = headers.get_all("Tailscale-User-Login", [])
    login = names[0].strip().lower() if len(names) == 1 else ""
    if not login or not entry.member(login) or handler.command not in ("GET", "POST"):
        return handler.reply(403, {"error": "Connect your Tailscale account."})
    owner = entry.owner(headers)
    try:
        with closing(sqlite3.connect(entry.requests)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS people (login TEXT PRIMARY KEY, enabled INTEGER NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, login TEXT NOT NULL, question TEXT NOT NULL, reply TEXT)")
            if handler.command == "POST":
                size = int(headers.get("Content-Length", "0"))
                if (headers.get("Origin") != entry.origin or headers.get("Sec-Fetch-Site") != "same-origin"
                        or headers.get("Transfer-Encoding") or not 0 < size <= 192000
                        or headers.get_content_type() != "application/x-www-form-urlencoded"):
                    raise ValueError()
                data = parse_qs(handler.rfile.read(size).decode(), max_num_fields=4)
                db.execute("BEGIN IMMEDIATE")
                update(db, login, owner, {k: v[0] for k, v in data.items() if len(v) == 1})
                db.commit()
                handler.send_response(303)
                handler.send_header("Location", "/requests")
                handler.send_header("Cache-Control", "no-store")
                handler.end_headers()
                return
            return handler.reply(200, body(db, login, owner).encode(), "text/html; charset=utf-8")
    except (ValueError, sqlite3.Error):
        return handler.reply(400, {"error": "Check permissions, request size and outstanding requests."})
