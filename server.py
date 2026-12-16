"""Локальная учебная основа. Только Python 3.10+, без внешних сервисов."""
import argparse
import getpass
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

STATUSES = {"new": "Новая", "in_progress": "В работе", "done": "Готово"}
NEXT = {"new": "in_progress", "in_progress": "done"}
SESSION_SECONDS = 8 * 60 * 60
ITERATIONS = 600_000
USERS = [("client-a", "Клиент А", "client"), ("client-b", "Клиент Б", "client"), ("operator", "Оператор", "operator")]


def password_hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS).hex()


@contextmanager
def connect(db):
    con = sqlite3.connect(db, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    try:
        with con:
            yield con
    finally:
        con.close()


def initialize(db, password):
    if len(password) < 10:
        raise ValueError("Нужен учебный пароль длиной от 10 символов.")
    Path(db).parent.mkdir(parents=True, exist_ok=True)
    with connect(db) as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, login TEXT UNIQUE NOT NULL,
          label TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('client','operator')),
          salt BLOB NOT NULL, password_hash TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY,
          user_id INTEGER NOT NULL REFERENCES users(id), expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS requests(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
          title TEXT NOT NULL, body TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'new'
          CHECK(status IN ('new','in_progress','done')), created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, request_id INTEGER NOT NULL REFERENCES requests(id),
          author_id INTEGER NOT NULL REFERENCES users(id), text TEXT NOT NULL, created_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY, request_id INTEGER NOT NULL REFERENCES requests(id),
          actor_id INTEGER NOT NULL REFERENCES users(id), status TEXT NOT NULL, created_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS attempts(bucket TEXT PRIMARY KEY, started INTEGER NOT NULL, count INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS request_owner ON requests(user_id);
        CREATE INDEX IF NOT EXISTS message_request ON messages(request_id);
        """)
        if con.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            raise ValueError("База уже подготовлена. Существующие входы и заявки не изменены.")
        for login, label, role in USERS:
            salt = secrets.token_bytes(16)
            con.execute("INSERT INTO users(login,label,role,salt,password_hash) VALUES(?,?,?,?,?)",
                        (login, label, role, salt, password_hash(password, salt)))
        now = int(time.time())
        for owner, title, body in [(1, "Лендинг для студии «Контур»", "Нужна страница с описанием услуг и формой заявки."),
                                  (2, "Каталог мастерской «Линия»", "Нужен каталог из шести вымышленных товаров без оплаты.")]:
            rid = con.execute("INSERT INTO requests(user_id,title,body,created_at,updated_at) VALUES(?,?,?,?,?)",
                              (owner, title, body, now, now)).lastrowid
            con.execute("INSERT INTO history(request_id,actor_id,status,created_at) VALUES(?,?,?,?)", (rid, owner, "new", now))


class ApiError(Exception):
    def __init__(self, status, message, field=None):
        self.status, self.message, self.field = status, message, field


def clean(data, key, low, high):
    value = data.get(key)
    if not isinstance(value, str):
        raise ApiError(400, "Заполните текстовое поле.", key)
    value = value.strip()
    if not low <= len(value) <= high:
        raise ApiError(400, f"Нужно от {low} до {high} символов.", key)
    return value


def fields(data, allowed):
    if set(data) - set(allowed):
        raise ApiError(400, "Запрос содержит неизвестные поля.")


class PortalServer(ThreadingHTTPServer):
    daemon_threads = True
    def __init__(self, address, db, web):
        self.db, self.web = Path(db), Path(web)
        super().__init__(address, Handler)
        self.origin = f"http://127.0.0.1:{self.server_port}"
        self.authority = f"127.0.0.1:{self.server_port}"
        # Constant fake verification prevents a cheap username-existence shortcut.
        self.fake_salt = secrets.token_bytes(16)
        self.fake_hash = password_hash(secrets.token_urlsafe(24), self.fake_salt)


class Handler(BaseHTTPRequestHandler):
    server_version = "TrainingPortal"
    sys_version = ""

    def log_message(self, *_):
        pass  # Не записываем логины, пароли, сообщения и cookie в журналы.

    def reply(self, status, payload, cookie=None):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.common("application/json; charset=utf-8", len(body))
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body)

    def common(self, content_type, length):
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")

    def check_host(self):
        if self.headers.get("Host") != self.server.authority:
            raise ApiError(403, "Откройте портал по адресу 127.0.0.1, указанному при запуске.")

    def json_body(self):
        if self.headers.get("Origin") != self.server.origin:
            raise ApiError(403, "Запрос разрешён только со страницы этого портала.")
        if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            raise ApiError(415, "Нужен запрос в формате JSON.")
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ApiError(400, "Не удалось прочитать длину запроса.")
        if not 0 < size <= 16384:
            # Consume a bounded rejected body so Windows can deliver the 413
            # response instead of resetting a socket with unread request bytes.
            if 16384 < size <= 65536:
                self.rfile.read(size)
            raise ApiError(413, "Запрос пустой или слишком большой.")
        try:
            data = json.loads(self.rfile.read(size))
        except (ValueError, UnicodeError):
            raise ApiError(400, "Не удалось прочитать JSON.")
        if not isinstance(data, dict):
            raise ApiError(400, "Нужен JSON-объект.")
        return data

    def token_hash(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
            token = cookie["portal_session"].value
        except (KeyError, ValueError, CookieError):
            return ""
        return hashlib.sha256(token.encode()).hexdigest()

    def user(self, con):
        row = con.execute("SELECT u.id,u.label,u.role FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires>?",
                          (self.token_hash(), int(time.time()))).fetchone()
        if not row:
            raise ApiError(401, "Войдите в портал.")
        return dict(row)

    def accessible_request(self, con, rid, user):
        row = con.execute("SELECT r.*,u.label AS owner_label FROM requests r JOIN users u ON u.id=r.user_id WHERE r.id=?", (rid,)).fetchone()
        if not row or (user["role"] != "operator" and row["user_id"] != user["id"]):
            raise ApiError(404, "Заявка недоступна или не существует.")
        return dict(row)

    def login(self, data):
        fields(data, ["login", "password"])
        login = clean(data, "login", 1, 80)
        password = data.get("password")
        if not isinstance(password, str) or not 1 <= len(password) <= 200:
            raise ApiError(400, "Введите пароль длиной до 200 символов.", "password")
        now = int(time.time())
        # Per-address limit is deliberately small for this local training service.
        with connect(self.server.db) as con:
            con.execute("BEGIN IMMEDIATE")
            bucket = self.client_address[0]
            row = con.execute("SELECT * FROM attempts WHERE bucket=?", (bucket,)).fetchone()
            if row and row["started"] > now - 60 and row["count"] >= 12:
                raise ApiError(429, "Слишком много попыток. Подождите минуту.")
            if not row or row["started"] <= now - 60:
                con.execute("INSERT OR REPLACE INTO attempts VALUES(?,?,1)", (bucket, now))
            else:
                con.execute("UPDATE attempts SET count=count+1 WHERE bucket=?", (bucket,))
        with connect(self.server.db) as con:
            row = con.execute("SELECT * FROM users WHERE login=?", (login,)).fetchone()
            salt = row["salt"] if row else self.server.fake_salt
            expected = row["password_hash"] if row else self.server.fake_hash
            valid = hmac.compare_digest(password_hash(password, salt), expected)
            if not row or not valid:
                raise ApiError(401, "Не удалось войти. Проверьте логин и пароль.")
            con.execute("DELETE FROM sessions WHERE expires<=?", (now,))
            con.execute("DELETE FROM sessions WHERE token_hash=?", (self.token_hash(),))
            token = secrets.token_urlsafe(32)
            con.execute("INSERT INTO sessions VALUES(?,?,?)", (hashlib.sha256(token.encode()).hexdigest(), row["id"], now+SESSION_SECONDS))
            user = {k: row[k] for k in ("id", "label", "role")}
        self.reply(200, {"user": user}, f"portal_session={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={SESSION_SECONDS}")

    def dispatch(self, method):
        self.check_host()
        path = urlsplit(self.path).path
        if method == "GET" and path == "/api/health":
            return self.reply(200, {"ok": True, "mode": "local-training"})
        data = self.json_body() if method == "POST" else None
        if method == "POST" and path == "/api/login":
            return self.login(data)
        if path.startswith("/api/"):
            with connect(self.server.db) as con:
                user = self.user(con)
                if method == "GET" and path == "/api/me":
                    result, status = {"user": user}, 200
                elif method == "POST" and path == "/api/logout":
                    fields(data, [])
                    con.execute("DELETE FROM sessions WHERE token_hash=?", (self.token_hash(),))
                    result, status = {"ok": True}, 200
                elif method == "GET" and path == "/api/requests":
                    rows = con.execute("SELECT r.id,r.title,r.status,r.created_at,r.updated_at,u.label AS owner_label FROM requests r JOIN users u ON u.id=r.user_id WHERE (?='operator' OR r.user_id=?) ORDER BY r.updated_at DESC,r.id DESC", (user["role"], user["id"])).fetchall()
                    result, status = {"requests": [dict(r) for r in rows]}, 200
                elif method == "POST" and path == "/api/requests":
                    if user["role"] != "client":
                        raise ApiError(403, "Новые заявки создаёт клиент.")
                    fields(data, ["title", "body"])
                    title, body = clean(data, "title", 3, 80), clean(data, "body", 10, 2000)
                    now = int(time.time())
                    rid = con.execute("INSERT INTO requests(user_id,title,body,created_at,updated_at) VALUES(?,?,?,?,?)", (user["id"],title,body,now,now)).lastrowid
                    con.execute("INSERT INTO history(request_id,actor_id,status,created_at) VALUES(?,?,?,?)", (rid,user["id"],"new",now))
                    result, status = {"id": rid}, 201
                elif re.fullmatch(r"/api/requests/[1-9][0-9]*(/(messages|status))?", path):
                    rid = int(path.split("/")[3])
                    if rid > 9223372036854775807:
                        raise ApiError(404, "Заявка недоступна или не существует.")
                    request = self.accessible_request(con, rid, user)
                    if method == "GET" and path == f"/api/requests/{rid}":
                        messages = con.execute("SELECT m.id,m.text,m.created_at,u.label AS author_label,u.role AS author_role FROM messages m JOIN users u ON u.id=m.author_id WHERE request_id=? ORDER BY m.id", (rid,)).fetchall()
                        history = con.execute("SELECT h.status,h.created_at,u.label AS actor_label FROM history h JOIN users u ON u.id=h.actor_id WHERE request_id=? ORDER BY h.id", (rid,)).fetchall()
                        result, status = {"request":request,"messages":[dict(m) for m in messages],"history":[dict(h) for h in history]}, 200
                    elif method == "POST" and path.endswith("/messages"):
                        fields(data, ["text"])
                        text = clean(data, "text", 1, 1000)
                        now = int(time.time())
                        con.execute("BEGIN IMMEDIATE")
                        # Recheck terminal state after acquiring the write lock.
                        request = self.accessible_request(con, rid, user)
                        if request["status"] == "done":
                            raise ApiError(409, "Заявка завершена. Переписка доступна для чтения.")
                        mid = con.execute("INSERT INTO messages(request_id,author_id,text,created_at) VALUES(?,?,?,?)", (rid,user["id"],text,now)).lastrowid
                        con.execute("UPDATE requests SET updated_at=? WHERE id=?", (now,rid))
                        result, status = {"id":mid}, 201
                    elif method == "POST" and path.endswith("/status"):
                        fields(data, ["status"])
                        if user["role"] != "operator":
                            raise ApiError(403, "Статус меняет оператор.")
                        wanted = data.get("status")
                        if not isinstance(wanted, str) or wanted not in STATUSES:
                            raise ApiError(400, "Выберите существующий статус.", "status")
                        con.execute("BEGIN IMMEDIATE")
                        request = self.accessible_request(con, rid, user)
                        if NEXT.get(request["status"]) != wanted:
                            raise ApiError(409, "Разрешён только следующий шаг: Новая → В работе → Готово.")
                        now = int(time.time())
                        con.execute("UPDATE requests SET status=?,updated_at=? WHERE id=?", (wanted,now,rid))
                        con.execute("INSERT INTO history(request_id,actor_id,status,created_at) VALUES(?,?,?,?)", (rid,user["id"],wanted,now))
                        result, status = {"ok":True}, 200
                    else:
                        raise ApiError(404, "Такого действия нет.")
                else:
                    raise ApiError(404, "Такого действия нет.")
            cookie = "portal_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0" if path == "/api/logout" else None
            return self.reply(status, result, cookie)
        if method != "GET":
            raise ApiError(404, "Такого действия нет.")
        allowed = {"/":"index.html", "/app.js":"app.js", "/style.css":"style.css", "/operator":"operator.html", "/operator.js":"operator.js"}
        name = allowed.get(path)
        if not name or not (self.server.web/name).is_file():
            raise ApiError(404, "Страница не найдена.")
        content = (self.server.web/name).read_bytes()
        mime = "text/html" if name.endswith("html") else "text/css" if name.endswith("css") else "text/javascript"
        self.send_response(200)
        self.common(mime+"; charset=utf-8", len(content))
        self.end_headers()
        self.wfile.write(content)

    def serve(self, method):
        try:
            self.dispatch(method)
        except ApiError as error:
            self.reply(error.status, {"error":error.message, **({"field":error.field} if error.field else {})})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            self.reply(500, {"error":"Сервер не смог выполнить запрос. Повторите позже."})

    def do_GET(self): self.serve("GET")
    def do_POST(self): self.serve("POST")
    def do_PUT(self): self.reply(405, {"error":"Такой способ запроса не поддерживается."})
    do_DELETE = do_PUT
    do_PATCH = do_PUT


def main():
    parser = argparse.ArgumentParser(description="Локальная серверная основа клиентского портала")
    parser.add_argument("--port", type=int, default=8775)
    parser.add_argument("--data-dir", type=Path, default=Path(__file__).resolve().parent/"runtime")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("Порт должен быть от 1024 до 65535.")
    db = args.data_dir/"portal.sqlite3"
    if not db.exists():
        print("Первый запуск. Создадим три вымышленных учебных входа: client-a, client-b, operator.")
        print("Придумайте отдельный учебный пароль от 10 символов для этих трёх входов.")
        print("Символы при вводе скрыты. Не используйте пароль от настоящих аккаунтов.")
        password = getpass.getpass("Учебный пароль: ")
        confirm = getpass.getpass("Повторите пароль: ")
        if not hmac.compare_digest(password.encode('utf-8'), confirm.encode('utf-8')):
            parser.error("Пароли различаются. Запустите команду ещё раз.")
        try:
            initialize(db, password)
        except ValueError as error:
            parser.error(str(error))
        del password, confirm
    try:
        server = PortalServer(("127.0.0.1", args.port), db, Path(__file__).resolve().parent/"web")
    except OSError:
        parser.error("Порт занят. Запустите с --port 8776 и используйте новый адрес.")
    print(f"Учебный портал: {server.origin}")
    print(f"Готовое окно оператора: {server.origin}/operator")
    print("Только на этом компьютере. Остановка: Ctrl+C. Данные сохраняются в runtime.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
