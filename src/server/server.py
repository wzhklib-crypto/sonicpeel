#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SonicPeel 团队授权与用量统计后端
=================================
零外部依赖，仅用 Python 标准库。Python 3.8+ 即可运行。

功能：
  - 成员注册 / 登录（账号密码，pbkdf2 加盐哈希，不存明文）
  - 令牌会话（可吊销；成员被停用后立即失效）
  - 用量事件上报（登录、分离任务：文件名 / 时长 / 轨道 / 时间戳）
  - 离线补传（客户端断网期间缓存，联网后批量补交，带 occurred_at）
  - 管理后台 API（管理员密码登录，查看成员 / 统计 / 事件，停用 / 删除成员）

启动：
  python3 server.py
默认读取同目录 config.json；可用 SERVER_CONFIG 环境变量指定路径。
"""

import os
import sys
import json
import time
import hmac
import hashlib
import secrets
import sqlite3
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.environ.get("SERVER_CONFIG", os.path.join(HERE, "config.json"))
DB_PATH = os.environ.get("SP_DB_PATH", os.path.join(HERE, "sonicpeel.db"))
ADMIN_HTML = os.path.join(HERE, "admin.html")

with open(CONFIG_PATH, "r", encoding="utf-8") as f:
    CFG = json.load(f)

HOST = CFG.get("host", "0.0.0.0")
PORT = int(CFG.get("port", 8899))
ADMIN_PASSWORD = CFG.get("admin_password", "SONICPEEL-CHANGE-ME-2026")
TOKEN_DAYS = int(CFG.get("token_days", 30))

_db_lock = threading.Lock()


# --------------------------------------------------------------------------- DB
def db():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    with db() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                display_name TEXT NOT NULL DEFAULT '',
                salt TEXT NOT NULL,
                pw_hash TEXT NOT NULL,
                disabled INTEGER NOT NULL DEFAULT 0,
                is_admin INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL,
                last_login REAL
            );
            CREATE TABLE IF NOT EXISTS tokens (
                token TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                created_at REAL NOT NULL,
                expires_at REAL NOT NULL,
                revoked INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                kind TEXT NOT NULL,
                occurred_at REAL NOT NULL,
                received_at REAL NOT NULL,
                payload TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_events_user ON events(user_id, occurred_at);
            CREATE INDEX IF NOT EXISTS idx_events_kind ON events(kind, occurred_at);
            """
        )


# ------------------------------------------------------------------------- 密码
def hash_password(password, salt=None):
    if salt is None:
        salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), 200000)
    return salt, dk.hex()


def verify_password(password, salt, pw_hash):
    _, calc = hash_password(password, salt)
    return hmac.compare_digest(calc, pw_hash)


# ------------------------------------------------------------------------- 令牌
def new_token():
    return secrets.token_urlsafe(32)


def issue_token(conn, user_id):
    tok = new_token()
    now = time.time()
    conn.execute(
        "INSERT INTO tokens(token,user_id,created_at,expires_at) VALUES(?,?,?,?)",
        (tok, user_id, now, now + TOKEN_DAYS * 86400),
    )
    return tok


def user_from_token(conn, token):
    if not token:
        return None, "缺少令牌"
    row = conn.execute(
        """SELECT t.token, t.expires_at, t.revoked, u.*
           FROM tokens t JOIN users u ON u.id=t.user_id WHERE t.token=?""",
        (token,),
    ).fetchone()
    if not row:
        return None, "令牌无效"
    if row["revoked"]:
        return None, "令牌已吊销"
    if row["expires_at"] < time.time():
        return None, "登录已过期"
    if row["disabled"]:
        return None, "账号已被停用"
    return row, None


def admin_from_token(conn, token):
    if not token:
        return False
    row = conn.execute(
        "SELECT revoked, expires_at FROM tokens WHERE token=?", (token,)
    ).fetchone()
    return bool(row and not row["revoked"] and row["expires_at"] >= time.time())


# ------------------------------------------------------------------------- 工具
def now_str(ts):
    try:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return str(ts)


def json_body(handler):
    try:
        length = int(handler.headers.get("Content-Length", "0"))
    except ValueError:
        length = 0
    if length <= 0 or length > 8 * 1024 * 1024:
        return {}
    raw = handler.rfile.read(length)
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return {}


# ============================================================== HTTP HANDLER
class Handler(BaseHTTPRequestHandler):
    server_version = "SonicPeelAuth/1.0"

    def log_message(self, fmt, *args):
        try:
            sys.stderr.write("[%s] %s\n" % (now_str(time.time()), fmt % args))
        except Exception:
            pass

    # ---------- 响应helper ----------
    def _send(self, code, obj, ctype="application/json; charset=utf-8"):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-Admin-Token")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def ok(self, data=None):
        self._send(200, {"ok": True, **(data or {})})

    def fail(self, msg, code=400):
        self._send(code, {"ok": False, "error": msg})

    def token_of(self, body):
        h = self.headers.get("Authorization", "")
        if h.lower().startswith("bearer "):
            return h[7:].strip()
        return body.get("token", "")

    def admin_token_of(self, body):
        return self.headers.get("X-Admin-Token", "") or body.get("admin_token", "")

    # ---------- 路由 ----------
    def do_OPTIONS(self):
        self._send(200, {})

    def do_GET(self):
        p = urlparse(self.path)
        path = p.path
        q = parse_qs(p.query)
        try:
            if path in ("/", "/admin", "/admin/"):
                return self.serve_admin()
            if path == "/api/health":
                return self.ok({"service": "sonicpeel-auth", "time": now_str(time.time())})
            return self.fail("Not found", 404)
        except Exception as e:
            return self.fail("服务器内部错误: %s" % e, 500)

    def do_POST(self):
        p = urlparse(self.path)
        path = p.path
        body = json_body(self)
        try:
            routes = {
                "/api/register": self.api_register,
                "/api/login": self.api_login,
                "/api/validate": self.api_validate,
                "/api/logout": self.api_logout,
                "/api/event": self.api_event,
                "/api/me": self.api_me,
                "/api/admin/login": self.api_admin_login,
                "/api/admin/overview": self.api_admin_overview,
                "/api/admin/users": self.api_admin_users,
                "/api/admin/events": self.api_admin_events,
                "/api/admin/user/toggle": self.api_admin_user_toggle,
                "/api/admin/user/delete": self.api_admin_user_delete,
            }
            fn = routes.get(path)
            if not fn:
                return self.fail("Not found", 404)
            return fn(body)
        except Exception as e:
            return self.fail("服务器内部错误: %s" % e, 500)

    # ---------- 静态后台 ----------
    def serve_admin(self):
        if not os.path.exists(ADMIN_HTML):
            return self._send(200, "<h3>admin.html 缺失</h3>", "text/html; charset=utf-8")
        with open(ADMIN_HTML, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    # ---------- 成员 API ----------
    def api_register(self, body):
        username = str(body.get("username", "")).strip().lower()
        password = str(body.get("password", ""))
        display = str(body.get("display_name", "")).strip()
        if not username or not password:
            return self.fail("账号和密码不能为空")
        if len(username) < 2 or len(username) > 32:
            return self.fail("账号长度需 2-32 位")
        if len(password) < 6:
            return self.fail("密码至少 6 位")
        with _db_lock, db() as c:
            if c.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
                return self.fail("账号已存在")
            salt, ph = hash_password(password)
            cur = c.execute(
                "INSERT INTO users(username,display_name,salt,pw_hash,created_at) VALUES(?,?,?,?,?)",
                (username, display or username, salt, ph, time.time()),
            )
            uid = cur.lastrowid
            tok = issue_token(c, uid)
            return self.ok({"token": tok, "user": {"id": uid, "username": username, "display_name": display or username}})

    def api_login(self, body):
        username = str(body.get("username", "")).strip().lower()
        password = str(body.get("password", ""))
        with _db_lock, db() as c:
            row = c.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
            if not row:
                return self.fail("账号或密码错误")
            if row["disabled"]:
                return self.fail("账号已被停用，请联系管理员")
            if not verify_password(password, row["salt"], row["pw_hash"]):
                return self.fail("账号或密码错误")
            tok = issue_token(c, row["id"])
            c.execute("UPDATE users SET last_login=? WHERE id=?", (time.time(), row["id"]))
            c.execute(
                "INSERT INTO events(user_id,kind,occurred_at,received_at,payload) VALUES(?,?,?,?,?)",
                (row["id"], "login", time.time(), time.time(), json.dumps({"client": body.get("client", "mac")}, ensure_ascii=False)),
            )
            return self.ok({
                "token": tok,
                "user": {"id": row["id"], "username": username, "display_name": row["display_name"]},
            })

    def api_validate(self, body):
        tok = self.token_of(body)
        with db() as c:
            user, err = user_from_token(c, tok)
            if err:
                return self.fail(err, 401)
            return self.ok({"user": {"id": user["id"], "username": user["username"], "display_name": user["display_name"]}})

    def api_me(self, body):
        return self.api_validate(body)

    def api_logout(self, body):
        tok = self.token_of(body)
        with _db_lock, db() as c:
            c.execute("UPDATE tokens SET revoked=1 WHERE token=?", (tok,))
        return self.ok()

    def api_event(self, body):
        tok = self.token_of(body)
        with _db_lock, db() as c:
            user, err = user_from_token(c, tok)
            if err:
                return self.fail(err, 401)
            events = body.get("events")
            if isinstance(events, list):
                items = events
            else:
                items = [body]
            n = 0
            for ev in items:
                kind = str(ev.get("kind", "usage"))[:32]
                occurred = ev.get("occurred_at") or time.time()
                try:
                    occurred = float(occurred)
                except Exception:
                    occurred = time.time()
                payload = {k: v for k, v in ev.items() if k not in ("token", "kind", "occurred_at")}
                c.execute(
                    "INSERT INTO events(user_id,kind,occurred_at,received_at,payload) VALUES(?,?,?,?,?)",
                    (user["id"], kind, occurred, time.time(), json.dumps(payload, ensure_ascii=False)),
                )
                n += 1
            return self.ok({"received": n})

    # ---------- 管理 API ----------
    def api_admin_login(self, body):
        pw = str(body.get("password", ""))
        if not hmac.compare_digest(pw, ADMIN_PASSWORD):
            return self.fail("管理员密码错误", 401)
        with _db_lock, db() as c:
            tok = new_token()
            now = time.time()
            # 管理员令牌用特殊 user_id=0
            c.execute(
                "INSERT INTO tokens(token,user_id,created_at,expires_at) VALUES(?,0,?,?)",
                (tok, now, now + 12 * 3600),
            )
            return self.ok({"admin_token": tok})

    def _check_admin(self, body):
        tok = self.admin_token_of(body)
        with db() as c:
            if not admin_from_token(c, tok):
                return None
        return tok

    def api_admin_overview(self, body):
        if not self._check_admin(body):
            return self.fail("管理员登录已失效", 401)
        with db() as c:
            total_users = c.execute("SELECT COUNT(*) FROM users WHERE is_admin=0").fetchone()[0]
            active_users = c.execute("SELECT COUNT(*) FROM users WHERE is_admin=0 AND disabled=0").fetchone()[0]
            login_cnt = c.execute("SELECT COUNT(*) FROM events WHERE kind='login'").fetchone()[0]
            usage_rows = c.execute("SELECT payload FROM events WHERE kind='usage'").fetchall()
            files = 0
            secs = 0.0
            for r in usage_rows:
                try:
                    d = json.loads(r["payload"])
                except Exception:
                    continue
                files += int(d.get("file_count", 1) or 1)
                try:
                    secs += float(d.get("duration_sec", 0) or 0)
                except Exception:
                    pass
            today = time.time() - 86400
            today_login = c.execute("SELECT COUNT(*) FROM events WHERE kind='login' AND occurred_at>=?", (today,)).fetchone()[0]
            return self.ok({
                "total_users": total_users,
                "active_users": active_users,
                "login_count": login_cnt,
                "files_processed": files,
                "total_seconds": round(secs, 1),
                "today_logins": today_login,
            })

    def api_admin_users(self, body):
        if not self._check_admin(body):
            return self.fail("管理员登录已失效", 401)
        with db() as c:
            rows = c.execute("SELECT * FROM users WHERE is_admin=0 ORDER BY created_at DESC").fetchall()
            out = []
            for u in rows:
                logins = c.execute("SELECT COUNT(*) FROM events WHERE kind='login' AND user_id=?", (u["id"],)).fetchone()[0]
                usages = c.execute("SELECT COUNT(*) FROM events WHERE kind='usage' AND user_id=?", (u["id"],)).fetchone()[0]
                secs = 0.0
                for r in c.execute("SELECT payload FROM events WHERE kind='usage' AND user_id=?", (u["id"],)).fetchall():
                    try:
                        secs += float(json.loads(r["payload"]).get("duration_sec", 0) or 0)
                    except Exception:
                        pass
                out.append({
                    "id": u["id"],
                    "username": u["username"],
                    "display_name": u["display_name"],
                    "disabled": bool(u["disabled"]),
                    "created_at": now_str(u["created_at"]),
                    "last_login": now_str(u["last_login"]) if u["last_login"] else "从未登录",
                    "login_count": logins,
                    "usage_count": usages,
                    "total_seconds": round(secs, 1),
                })
            return self.ok({"users": out})

    def api_admin_events(self, body):
        if not self._check_admin(body):
            return self.fail("管理员登录已失效", 401)
        uid = body.get("user_id")
        limit = min(int(body.get("limit", 100) or 100), 1000)
        with db() as c:
            if uid:
                rows = c.execute(
                    """SELECT e.*, u.username FROM events e JOIN users u ON u.id=e.user_id
                       WHERE e.user_id=? ORDER BY e.occurred_at DESC LIMIT ?""",
                    (uid, limit),
                ).fetchall()
            else:
                rows = c.execute(
                    """SELECT e.*, u.username FROM events e JOIN users u ON u.id=e.user_id
                       ORDER BY e.occurred_at DESC LIMIT ?""",
                    (limit,),
                ).fetchall()
            out = []
            for r in rows:
                try:
                    payload = json.loads(r["payload"])
                except Exception:
                    payload = {}
                out.append({
                    "id": r["id"],
                    "username": r["username"],
                    "kind": r["kind"],
                    "occurred_at": now_str(r["occurred_at"]),
                    "offline": r["occurred_at"] + 5 < r["received_at"],
                    "payload": payload,
                })
            return self.ok({"events": out})

    def api_admin_user_toggle(self, body):
        if not self._check_admin(body):
            return self.fail("管理员登录已失效", 401)
        uid = body.get("user_id")
        disabled = 1 if body.get("disabled") else 0
        with _db_lock, db() as c:
            c.execute("UPDATE users SET disabled=? WHERE id=? AND is_admin=0", (disabled, uid))
            if disabled:
                c.execute("UPDATE tokens SET revoked=1 WHERE user_id=?", (uid,))
        return self.ok({"user_id": uid, "disabled": bool(disabled)})

    def api_admin_user_delete(self, body):
        if not self._check_admin(body):
            return self.fail("管理员登录已失效", 401)
        uid = body.get("user_id")
        with _db_lock, db() as c:
            c.execute("DELETE FROM events WHERE user_id=?", (uid,))
            c.execute("DELETE FROM tokens WHERE user_id=?", (uid,))
            c.execute("DELETE FROM users WHERE id=? AND is_admin=0", (uid,))
        return self.ok({"user_id": uid})


def main():
    init_db()
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    print("=" * 56, flush=True)
    print("  SonicPeel 授权后端已启动", flush=True)
    print("  地址: http://%s:%d" % (HOST, PORT), flush=True)
    print("  管理后台: http://<服务器IP>:%d/" % PORT, flush=True)
    print("  数据库: %s" % DB_PATH, flush=True)
    print("  管理员密码: %s" % ADMIN_PASSWORD, flush=True)
    print("=" * 56, flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止", flush=True)
        srv.shutdown()


if __name__ == "__main__":
    main()
