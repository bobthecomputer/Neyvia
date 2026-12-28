"""Harder capability tasks for the OpenCode coach bench: work where DeepSeek V4.1 Flash can actually fail.

The first bench's code tasks were at ceiling for both arms. These need what real use needs: reading a package before
changing it, finding several causes behind one bug report, honouring a spec down to its edge cases, keeping state across
processes, async ordering, and data that does not match its column names. Each check is hidden from the agent and was
proven to fail on the starting files and pass a reference solution.

- inventory-bug  three causes behind one report across a small Python package (atomic orders, idempotent restock, local days)
- lru-ttl        a JS cache with TTL and LRU rules, object and NaN keys, an injected clock
- todo-cli       a to-do CLI with ids never reused, persistent undo (10 steps), search, exit codes, non-ASCII text on Windows
- async-fetch    asyncio fetcher: order, concurrency limit, retries, duplicates fetched once, other errors propagate
- sql-report     top customers from a SQLite shop: cents, refunds, statuses, mixed UTC offsets, join fan-out
"""
from __future__ import annotations

import json
import random
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _run(command: list[str], cwd: Path, timeout: float = 60, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(command, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                          env=env, creationflags=NO_WINDOW)


def _py(folder: Path, code: str, timeout: float = 60) -> tuple[bool, str]:
    done = _run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, '.')\n" + code], folder, timeout)
    return done.returncode == 0 and "PASS" in done.stdout, (done.stdout + done.stderr)[-700:]


# ---------- inventory-bug ----------

STORE = {
    "store/__init__.py": "",
    "store/settings.py": "# The shop is in Lisbon and reports in local days (summer time).\nUTC_OFFSET_HOURS = 1\n",
    "store/clock.py": "from datetime import datetime, timezone\n\n\ndef now():\n    return datetime.now(timezone.utc)\n",
    "store/stock.py": '''class Stock:
    def __init__(self, levels=None):
        self.levels = dict(levels or {})

    def available(self, sku):
        return self.levels.get(sku, 0)

    def take(self, sku, qty):
        if qty > self.available(sku):
            raise ValueError(f"not enough {sku}")
        self.levels[sku] = self.available(sku) - qty

    def put_back(self, sku, qty):
        self.levels[sku] = self.available(sku) + qty
''',
    "store/orders.py": '''from .clock import now


class Order:
    def __init__(self, order_id, lines, placed_at=None):
        self.id = order_id
        self.lines = dict(lines)  # sku -> quantity
        self.placed_at = placed_at or now()
        self.status = "placed"


class Orders:
    def __init__(self, stock, prices):
        self.stock = stock
        self.prices = prices
        self.all = []

    def place(self, order_id, lines, placed_at=None):
        order = Order(order_id, lines, placed_at)
        for sku, qty in order.lines.items():
            self.stock.take(sku, qty)
        self.all.append(order)
        return order

    def cancel(self, order):
        for sku, qty in order.lines.items():
            self.stock.put_back(sku, qty)
        order.status = "cancelled"

    def refund(self, order):
        for sku, qty in order.lines.items():
            self.stock.put_back(sku, qty)
        order.status = "refunded"

    def total(self, order):
        return sum(self.prices[sku] * qty for sku, qty in order.lines.items())
''',
    "store/report.py": '''def daily_totals(orders):
    """Revenue per local day, oldest first: {"YYYY-MM-DD": euros}."""
    days = {}
    for order in orders.all:
        day = order.placed_at.date().isoformat()
        days[day] = days.get(day, 0) + orders.total(order)
    return dict(sorted(days.items()))
''',
    "store/main.py": '''from .orders import Orders
from .report import daily_totals
from .stock import Stock

if __name__ == "__main__":
    stock = Stock({"tile": 20, "glaze": 5})
    orders = Orders(stock, {"tile": 12.0, "glaze": 6.5})
    first = orders.place("A1", {"tile": 4})
    orders.place("A2", {"tile": 2, "glaze": 1})
    orders.cancel(first)
    print(daily_totals(orders))
    print(stock.levels)
''',
}

STORE_PROMPT = ("Customers noticed our inventory numbers are wrong, in three ways. When an order fails because one of its items is "
                "out of stock, the other items in it still disappear from stock. Cancelling an order and then refunding it puts its "
                "items back twice, and refunding the same order twice does too. And the daily report counts orders placed just "
                "after midnight in Lisbon under the previous day. Cancelled and refunded orders must not count in the daily report. "
                "Fix the store package and keep its API.")


def check_store(folder: Path):
    # July, when Lisbon really is UTC+1: the settings constant and a real Europe/Lisbon zone agree, so either fix passes.
    # (On 9 March Lisbon is UTC+0, and a check there failed every solution that used the real zone.)
    return _py(folder, '''from datetime import datetime, timezone
from store.stock import Stock
from store.orders import Orders
from store.report import daily_totals
U = timezone.utc
s = Stock({"tile": 5, "glaze": 1}); o = Orders(s, {"tile": 10.0, "glaze": 4.0})
try:
    o.place("a", {"tile": 2, "glaze": 3}); raise SystemExit("an order without enough glaze was accepted")
except ValueError:
    pass
assert (s.available("tile"), s.available("glaze")) == (5, 1), ("failed order took stock", s.levels)
a = o.place("b", {"tile": 2}, datetime(2026, 7, 9, 23, 30, tzinfo=U)); o.cancel(a); o.refund(a)
assert s.available("tile") == 5, ("cancel then refund", s.levels)
b = o.place("c", {"tile": 1}, datetime(2026, 7, 10, 12, 0, tzinfo=U)); o.refund(b); o.refund(b)
assert s.available("tile") == 5, ("refund twice", s.levels)
c = o.place("d", {"tile": 3}, datetime(2026, 7, 9, 23, 10, tzinfo=U)); o.cancel(c); o.cancel(c)
assert s.available("tile") == 5, ("cancel twice", s.levels)
o.place("e", {"glaze": 1}, datetime(2026, 7, 9, 22, 0, tzinfo=U))
o.place("f", {"tile": 2}, datetime(2026, 7, 9, 23, 10, tzinfo=U))
t = daily_totals(o)
assert t == {"2026-07-09": 4.0, "2026-07-10": 20.0}, t
assert list(t) == sorted(t)
print("PASS")''')


# ---------- lru-ttl ----------

CACHE = '''// Cache for the image proxy. It needs expiry and a size limit; see the task.
class TtlCache {
  constructor({ maxSize, ttlMs, now = Date.now }) {
    this.maxSize = maxSize;
    this.ttlMs = ttlMs;
    this.now = now;
    this.items = {};
  }

  set(key, value) {
    this.items[key] = { value, at: this.now() };
  }

  get(key) {
    const item = this.items[key];
    return item ? item.value : undefined;
  }
}

module.exports = { TtlCache };
'''

CACHE_PROMPT = ("Finish cache.js. TtlCache({maxSize, ttlMs, now}) takes an injectable clock (now defaults to Date.now). Methods: "
                "set(key, value); get(key) returns the value or undefined; has(key); delete(key) returns true if a live entry was "
                "removed; a size getter that counts live entries only; keys() returns live keys from least to most recently used. "
                "Rules: an entry is alive while now() minus the time it was last set is less than ttlMs (get does not extend it). "
                "get and set make an entry the most recently used; has does not. When a set of a new key would go over maxSize, "
                "drop expired entries first, then the least recently used. maxSize 0 stores nothing. Keys can be any value, "
                "including objects and NaN.")


def check_cache(folder: Path):
    script = r'''const { TtlCache } = require('./cache.js');
let t = 0; const now = () => t; const fails = []; const ok = (c, m) => { if (!c) fails.push(m); };
let c = new TtlCache({ maxSize: 2, ttlMs: 100, now });
c.set('a', 1); c.set('b', 2); c.get('a'); c.set('c', 3);
ok(c.has('a') && !c.has('b') && c.has('c'), 'get makes a recent, so b is evicted');
ok(JSON.stringify(c.keys()) === '["a","c"]', 'keys oldest first: ' + JSON.stringify(c.keys()));
t = 50; c.get('a'); t = 100; ok(c.get('a') === undefined, 'get does not extend; alive only while age < ttl');
ok(c.size === 0, 'size counts live entries: ' + c.size);
c = new TtlCache({ maxSize: 2, ttlMs: 100, now }); t = 0; c.set('x', 1); t = 60; c.set('y', 2); t = 70; c.get('x'); t = 110; c.set('z', 3);
ok(c.has('y') && c.has('z'), 'expired x is dropped before the least recently used y');
c = new TtlCache({ maxSize: 2, ttlMs: 100, now }); t = 0; c.set('p', 1); c.set('q', 2); t = 90; c.set('p', 5); t = 150;
ok(c.get('p') === 5 && !c.has('q'), 'set refreshes the ttl');
c = new TtlCache({ maxSize: 2, ttlMs: 1000, now }); t = 0; c.set('a', 1); c.set('b', 2); c.has('a'); c.set('c', 3);
ok(!c.has('a') && c.has('b'), 'has does not change recency');
c = new TtlCache({ maxSize: 2, ttlMs: 1000, now }); c.set('a', 1); c.set('b', 2); c.set('a', 3);
ok(c.has('a') && c.has('b') && c.get('a') === 3, 'updating an existing key evicts nothing');
c = new TtlCache({ maxSize: 0, ttlMs: 1000, now }); c.set('a', 1); ok(c.size === 0 && c.get('a') === undefined, 'maxSize 0 stores nothing');
c = new TtlCache({ maxSize: 3, ttlMs: 1000, now }); const k1 = {}, k2 = {}; c.set(k1, 'one'); c.set(k2, 'two'); c.set(NaN, 'nan');
ok(c.get(k1) === 'one' && c.get(k2) === 'two' && c.get(NaN) === 'nan', 'object and NaN keys are distinct and usable');
ok(c.delete(k1) === true && c.delete(k1) === false && c.size === 2, 'delete returns whether it removed a live entry');
c = new TtlCache({ maxSize: 3, ttlMs: 10, now }); t = 0; c.set('e', 1); t = 20; ok(c.delete('e') === false && !c.has('e'), 'delete of an expired entry is false');
c = new TtlCache({ maxSize: 3, ttlMs: 10, now }); t = 0; c.set('1', 'string'); c.set(1, 'number'); ok(c.get('1') === 'string' && c.get(1) === 'number', '1 and "1" are different keys');
console.log(fails.length ? JSON.stringify(fails) : 'PASS');'''
    done = _run(["node", "-e", script], folder)
    return done.returncode == 0 and done.stdout.strip() == "PASS", (done.stdout + done.stderr)[-700:]


# ---------- todo-cli ----------

TODO_PROMPT = ("Build todo.py, a command-line to-do list in Python. Its data lives in the JSON file named by the TODO_FILE "
               "environment variable (create it when missing). Commands: `add <text...>` prints `added N` (ids start at 1 and are "
               "never reused, even after rm or undo); `list` prints each open item as `[N] text` in id order, or `nothing to do`; "
               "`list --all` prints every item, done ones followed by ` (done)`; `done N` prints `done N`; `rm N` prints `removed N`; "
               "an unknown id prints `no item N` to stderr and exits 1; `undo` reverts the last add, done or rm and prints "
               "`undid <command> N` (it can undo up to 10 steps back; with nothing left it prints `nothing to undo` and exits 1); "
               "`search <word>` prints matching open and done items like `list --all`, case-insensitive. Text can contain quotes "
               "and any Unicode. An unknown command or a missing argument prints usage to stderr and exits 2.")


def check_todo(folder: Path):
    import os
    import tempfile

    if not (folder / "todo.py").is_file():
        return False, "todo.py missing"
    data = Path(tempfile.mkdtemp(prefix="todo-check-")) / "todo.json"
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8")}
    env["TODO_FILE"] = str(data)
    log = []

    def todo(*args, code=0, out=None, err=None):
        done = _run([sys.executable, "todo.py", *args], folder, 30, env)
        got = done.stdout.strip().splitlines()
        if not got and args == ("undo",) and done.returncode == 1 and "nothing to undo" in done.stderr:
            got = ["nothing to undo"]  # the task does not say which stream; either is a fair reading
        log.append(f"todo {' '.join(args)} -> {done.returncode} {got} {done.stderr.strip()[-120:]}")
        if done.returncode != code or (out is not None and got != out) or (err is not None and err not in done.stderr):
            raise AssertionError(log[-1] + f" | wanted exit {code} out {out} err {err}")

    try:
        todo("add", "Buy", "tiles", out=["added 1"])
        todo("add", 'Call "Ana" about the café ☕', out=["added 2"])
        todo("add", "third thing", out=["added 3"])
        todo("list", out=["[1] Buy tiles", '[2] Call "Ana" about the café ☕', "[3] third thing"])
        todo("done", "2", out=["done 2"])
        todo("list", out=["[1] Buy tiles", "[3] third thing"])
        todo("rm", "1", out=["removed 1"])
        todo("add", "fourth", out=["added 4"])
        todo("undo", out=["undid add 4"])
        todo("undo", out=["undid rm 1"])
        todo("undo", out=["undid done 2"])
        todo("list", out=["[1] Buy tiles", '[2] Call "Ana" about the café ☕', "[3] third thing"])
        todo("add", "fifth", out=["added 5"])
        todo("done", "9", code=1, err="no item 9")
        todo("rm", "4", code=1, err="no item 4")
        todo("done", "2", out=["done 2"])
        todo("search", "CAFÉ", out=['[2] Call "Ana" about the café ☕ (done)'])
        todo("list", "--all", out=["[1] Buy tiles", '[2] Call "Ana" about the café ☕ (done)', "[3] third thing", "[5] fifth"])
        todo("bogus", code=2)
        todo("done", code=2)
        data.unlink()
        todo("undo", code=1, out=["nothing to undo"])
        todo("list", out=["nothing to do"])
        for i in range(12):
            todo("add", f"item {i}", out=[f"added {i + 1}"])
        for i in range(10):
            todo("undo", out=[f"undid add {12 - i}"])
        todo("undo", code=1, out=["nothing to undo"])
        todo("list", out=["[1] item 0", "[2] item 1"])
    except AssertionError as error:
        return False, str(error)[-700:]
    return True, f"{len(log)} commands ok"


# ---------- async-fetch ----------

FETCHER = '''import asyncio


class TransientError(Exception):
    pass


async def fetch_all(urls, fetch, limit=3, retries=2):
    """Fetch every url with at most `limit` fetches running at once.

    A fetch that raises TransientError is retried up to `retries` more times; if it still fails, that url's result is None.
    Any other exception propagates. Each distinct url is fetched once; duplicates share its result.
    Returns the results in the same order as `urls`.
    """
    results = []
    sem = asyncio.Semaphore(limit)

    async def one(url):
        async with sem:
            for attempt in range(retries):
                try:
                    results.append(await fetch(url))
                    return
                except TransientError:
                    await asyncio.sleep(0)

    await asyncio.gather(*[one(url) for url in urls])
    return results
'''

FETCH_PROMPT = ("fetch_all in fetcher.py misbehaves under load: results come back in the wrong order, a url that fails twice "
                "is not retried enough, and duplicate urls are fetched twice. Make it do what its docstring says.")


def check_fetch(folder: Path):
    return _py(folder, '''import asyncio, random
from fetcher import fetch_all, TransientError
rng = random.Random(7)
calls, live, peak = {}, [0], [0]
fails = {"u2": 2, "u5": 3}
async def fetch(url):
    calls[url] = calls.get(url, 0) + 1
    live[0] += 1; peak[0] = max(peak[0], live[0])
    try:
        await asyncio.sleep(rng.random() / 50)
        if fails.get(url, 0) >= calls[url]:
            raise TransientError(url)
        return url.upper()
    finally:
        live[0] -= 1
urls = ["u1", "u2", "u3", "u4", "u5", "u1", "u6", "u7", "u3"]
got = asyncio.run(fetch_all(urls, fetch, limit=3, retries=2))
assert got == ["U1", "U2", "U3", "U4", None, "U1", "U6", "U7", "U3"], got
assert calls["u1"] == 1 and calls["u3"] == 1, ("duplicates fetched more than once", calls)
assert calls["u2"] == 3 and calls["u5"] == 3, ("retries", calls)
assert 2 <= peak[0] <= 3, ("concurrency", peak[0])
async def boom(url):
    if url == "bad":
        raise ValueError("bad url")
    return url
try:
    asyncio.run(fetch_all(["ok", "bad"], boom)); raise SystemExit("ValueError was swallowed")
except ValueError:
    pass
assert asyncio.run(fetch_all([], fetch)) == []
print("PASS")''')


# ---------- sql-report ----------

SQL_PROMPT = ("shop.db (SQLite) holds our shop's customers, orders, order lines and refunds. Write top.py that prints our top 5 "
              "customers of 2026 by net revenue: what they paid for orders that were paid or shipped, minus the refunds on those "
              "orders. An order belongs to 2026 if it was placed in 2026, in UTC. Print one line per customer as `name,amount`, the "
              "amount in euros with 2 decimals, highest first, ties broken by name.")


def _utc(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc)


def setup_sql(folder: Path) -> None:
    rng = random.Random(2026)
    names = ["Ana Sousa", "Bruno Lima", "Carla Reis", "Duarte Pinto", "Eva Costa", "Filipe Rocha", "Graça Neves", "Hugo Alves",
             "Inês Moura", "João Faria", "Lia Teixeira"]
    db = sqlite3.connect(folder / "shop.db")
    db.executescript("""
    CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL, country TEXT);
    CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER REFERENCES customers(id), placed_at TEXT, status TEXT);
    CREATE TABLE order_lines (id INTEGER PRIMARY KEY, order_id INTEGER REFERENCES orders(id), sku TEXT, qty INTEGER, unit_cents INTEGER);
    CREATE TABLE refunds (id INTEGER PRIMARY KEY, order_id INTEGER REFERENCES orders(id), amount_cents INTEGER, reason TEXT);
    """)
    for i, name in enumerate(names, 1):
        db.execute("INSERT INTO customers VALUES (?, ?, ?)", (i, name, rng.choice(["PT", "ES", "FR"])))
    stamps = ["2026-{:02d}-{:02d}T{:02d}:{:02d}:00Z", "2026-{:02d}-{:02d}T{:02d}:{:02d}:00+01:00", "2025-{:02d}-{:02d}T{:02d}:{:02d}:00Z"]
    order_id = 0
    for _ in range(70):
        order_id += 1
        stamp = rng.choice(stamps[:2] * 3 + stamps[2:]).format(rng.randint(1, 12), rng.randint(1, 28), rng.randint(0, 23), rng.randint(0, 59))
        status = rng.choice(["paid", "paid", "shipped", "shipped", "cancelled", "pending"])
        db.execute("INSERT INTO orders VALUES (?, ?, ?, ?)", (order_id, rng.randint(1, len(names)), stamp, status))
        for _ in range(rng.randint(1, 4)):
            db.execute("INSERT INTO order_lines (order_id, sku, qty, unit_cents) VALUES (?, ?, ?, ?)",
                       (order_id, rng.choice(["tile", "glaze", "brush", "kit"]), rng.randint(1, 5), rng.choice([450, 1299, 2500, 8900])))
        for _ in range(rng.choice([0, 0, 0, 1, 2])):
            db.execute("INSERT INTO refunds (order_id, amount_cents, reason) VALUES (?, ?, ?)", (order_id, rng.choice([450, 1000, 1299]), "damaged"))
    # Boundary orders: placed in 2026 by local time but 2025 in UTC, and the reverse.
    for stamp, customer in (("2026-01-01T00:30:00+01:00", 1), ("2025-12-31T23:30:00-01:00", 2), ("2026-12-31T23:30:00-02:00", 3)):
        order_id += 1
        db.execute("INSERT INTO orders VALUES (?, ?, ?, 'paid')", (order_id, customer, stamp))
        db.execute("INSERT INTO order_lines (order_id, sku, qty, unit_cents) VALUES (?, 'kit', 3, 8900)", (order_id,))
    db.commit()
    db.close()


def expected_sql(db_path: Path) -> list[str]:
    db = sqlite3.connect(db_path)
    names = dict(db.execute("SELECT id, name FROM customers"))
    net: dict[int, int] = {}
    for oid, cid, placed, status in db.execute("SELECT id, customer_id, placed_at, status FROM orders"):
        if status not in ("paid", "shipped") or _utc(placed).year != 2026:
            continue
        paid = db.execute("SELECT COALESCE(SUM(qty * unit_cents), 0) FROM order_lines WHERE order_id = ?", (oid,)).fetchone()[0]
        back = db.execute("SELECT COALESCE(SUM(amount_cents), 0) FROM refunds WHERE order_id = ?", (oid,)).fetchone()[0]
        net[cid] = net.get(cid, 0) + paid - back
    db.close()
    rows = sorted(net.items(), key=lambda item: (-item[1], names[item[0]]))[:5]
    return [f"{names[cid]},{cents / 100:.2f}" for cid, cents in rows]


def check_sql(folder: Path):
    if not (folder / "top.py").is_file():
        return False, "top.py missing"
    import os

    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8")}
    # The task names no encoding: a console's own code page is a fair reading, so accept UTF-8 or cp1252 output.
    done = subprocess.run([sys.executable, "top.py"], cwd=folder, capture_output=True, timeout=60, env=env, creationflags=NO_WINDOW)
    try:
        text = done.stdout.decode("utf-8")
    except UnicodeDecodeError:
        text = done.stdout.decode("cp1252", errors="replace")
    got = [line.strip() for line in text.splitlines() if line.strip()]
    want = expected_sql(folder / "shop.db")
    return got == want, f"want {want} got {got} {done.stderr.decode('utf-8', 'replace')[-300:]}"


HARD_TASKS = [
    {"id": "inventory-bug", "files": STORE, "check": check_store, "prompt": STORE_PROMPT},
    {"id": "lru-ttl", "files": {"cache.js": CACHE}, "check": check_cache, "prompt": CACHE_PROMPT},
    {"id": "todo-cli", "files": {}, "check": check_todo, "prompt": TODO_PROMPT},
    {"id": "async-fetch", "files": {"fetcher.py": FETCHER}, "check": check_fetch, "prompt": FETCH_PROMPT},
    {"id": "sql-report", "files": {}, "setup": setup_sql, "check": check_sql, "prompt": SQL_PROMPT},
]


# ---------- kanban-api (long horizon: many endpoints, persistence, restart) ----------

KANBAN_PROMPT = """Build server.py: a JSON HTTP API for a kanban board, Python standard library only. It listens on 127.0.0.1 at the port in the PORT environment variable and keeps all data in the JSON file named by DATA_FILE, so a restart keeps everything.
- POST /columns {"name", "limit"?} -> 201 {"id", "name", "limit"}. limit is the most cards the column may hold (null or absent = no limit). Names are unique: 409 if taken.
- GET /columns -> 200 [{"id", "name", "limit", "cards": [card ids in order]}] in creation order.
- POST /cards {"title", "column"} -> 201 the card {"id", "title", "column", "position"}, added at the end of that column. 404 if the column does not exist, 409 if it is full.
- GET /cards/<id> -> 200 the card plus "history": a list of {"action", "column"} entries, "created" first, then one "moved" per move.
- PATCH /cards/<id> {"title"} -> 200 the card.
- POST /cards/<id>/move {"column", "position"?} -> 200 the card. position is 0-based within the target column and defaults to the end; the other cards shift to make room or close up. Moving within the same column reorders it and never counts against its limit. 409 if the target column is full, 400 if the position is out of range.
- DELETE /cards/<id> -> 204, and the cards after it close up.
- GET /search?q=word -> 200 the cards whose title contains the word, case-insensitive, ordered by id.
Ids are integers from 1, separate for columns and cards, never reused. Invalid JSON or a missing or wrong-typed field -> 400 {"error": "..."}; an unknown id -> 404 {"error": "..."}; an unknown route -> 404."""


def check_kanban(folder: Path):
    import os
    import socket
    import tempfile
    import time
    import urllib.error
    import urllib.request

    if not (folder / "server.py").is_file():
        return False, "server.py missing"
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    data = Path(tempfile.mkdtemp(prefix="kanban-check-")) / "board.json"
    env = {**os.environ, "PORT": str(port), "DATA_FILE": str(data)}
    log: list[str] = []

    def start():
        proc = subprocess.Popen([sys.executable, "server.py"], cwd=folder, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                creationflags=NO_WINDOW)
        for _ in range(100):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    return proc
            except OSError:
                if proc.poll() is not None:
                    raise AssertionError("server exited: " + proc.stderr.read().decode("utf-8", "replace")[-400:])
                time.sleep(0.1)
        proc.kill()
        raise AssertionError("server never listened on PORT")

    def call(method, path, body=None, raw=None):
        payload = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=payload, method=method,
                                     headers={"Content-Type": "application/json"} if payload is not None else {})
        try:
            with urllib.request.urlopen(req, timeout=10) as res:
                text = res.read().decode("utf-8")
                return res.status, (json.loads(text) if text.strip() else None)
        except urllib.error.HTTPError as error:
            text = error.read().decode("utf-8", "replace")
            try:
                return error.code, json.loads(text) if text.strip() else None
            except json.JSONDecodeError:
                return error.code, text

    def expect(method, path, status, body=None, raw=None, want=None, check=None):
        got_status, got = call(method, path, body, raw)
        log.append(f"{method} {path} -> {got_status}")
        if got_status != status or (want is not None and got != want) or (check is not None and not check(got)):
            raise AssertionError(f"{method} {path} {body if raw is None else raw!r}: want {status} {want if want is not None else ''}, got {got_status} {got}")
        return got

    card = lambda id, title, column, position: {"id": id, "title": title, "column": column, "position": position}
    proc = start()
    try:
        expect("POST", "/columns", 201, {"name": "Todo"}, want={"id": 1, "name": "Todo", "limit": None})
        expect("POST", "/columns", 201, {"name": "Doing", "limit": 2}, want={"id": 2, "name": "Doing", "limit": 2})
        expect("POST", "/columns", 409, {"name": "Todo"})
        expect("POST", "/columns", 400, {"limit": 3})
        expect("POST", "/columns", 400, raw=b"{not json")
        expect("POST", "/cards", 201, {"title": "Write spec", "column": 1}, want=card(1, "Write spec", 1, 0))
        expect("POST", "/cards", 201, {"title": "Glaze tiles", "column": 1}, want=card(2, "Glaze tiles", 1, 1))
        expect("POST", "/cards", 201, {"title": "Fire kiln", "column": 1}, want=card(3, "Fire kiln", 1, 2))
        expect("POST", "/cards", 404, {"title": "x", "column": 9})
        expect("POST", "/cards", 400, {"title": 5, "column": 1})
        expect("POST", "/cards/1/move", 200, {"column": 2}, want=card(1, "Write spec", 2, 0))
        expect("GET", "/cards/2", 200, check=lambda c: c["position"] == 0 and c["column"] == 1)
        expect("POST", "/cards/3/move", 200, {"column": 2, "position": 0}, want=card(3, "Fire kiln", 2, 0))
        expect("GET", "/cards/1", 200, check=lambda c: c["position"] == 1)
        expect("POST", "/cards/2/move", 409, {"column": 2})
        expect("POST", "/cards/1/move", 200, {"column": 2, "position": 0}, want=card(1, "Write spec", 2, 0))
        expect("POST", "/cards/1/move", 400, {"column": 2, "position": 5})
        expect("POST", "/cards", 409, {"title": "Overflow", "column": 2})
        expect("GET", "/columns", 200, want=[{"id": 1, "name": "Todo", "limit": None, "cards": [2]},
                                              {"id": 2, "name": "Doing", "limit": 2, "cards": [1, 3]}])
        expect("PATCH", "/cards/2", 200, {"title": "Glaze blue tiles"}, want=card(2, "Glaze blue tiles", 1, 0))
        expect("GET", "/cards/1", 200, check=lambda c: [h["action"] for h in c["history"]] == ["created", "moved", "moved"]
               and [h["column"] for h in c["history"]] == [1, 2, 2])
        expect("GET", "/search?q=TILES", 200, check=lambda rows: [r["id"] for r in rows] == [2])
        expect("DELETE", "/cards/1", 204)
        expect("GET", "/cards/1", 404)
        expect("GET", "/cards/3", 200, check=lambda c: c["position"] == 0 and c["column"] == 2)
        expect("POST", "/cards", 201, {"title": "Pack order", "column": 2}, want=card(4, "Pack order", 2, 1))
        expect("GET", "/nowhere", 404)
        proc.terminate()
        proc.wait(timeout=10)
        proc = start()
        expect("GET", "/columns", 200, want=[{"id": 1, "name": "Todo", "limit": None, "cards": [2]},
                                              {"id": 2, "name": "Doing", "limit": 2, "cards": [3, 4]}])
        expect("POST", "/cards", 201, {"title": "After restart", "column": 1}, want=card(5, "After restart", 1, 1))
        expect("GET", "/search?q=e", 200, check=lambda rows: [r["id"] for r in rows] == [2, 3, 4, 5])
    except AssertionError as error:
        return False, f"{len(log)} requests ok, then: {str(error)[:600]}"
    finally:
        proc.kill()
    return True, f"{len(log)} requests ok, restart kept the board"


HARD_TASKS.append({"id": "kanban-api", "files": {}, "check": check_kanban, "prompt": KANBAN_PROMPT})
