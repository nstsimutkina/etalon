#!/usr/bin/env python3
"""Точка входа контейнера.

server.py жёстко привязан к 127.0.0.1 и проверяет заголовок Host == "127.0.0.1:8775";
менять его нельзя. Поэтому внутри контейнера перед server.py работает локальный проброс:

    0.0.0.0:8776  (сюда Docker пробрасывает порт 8775 хоста)
        ->  127.0.0.1:8775  (server.py, без изменений)

Заголовок Host в HTTP-запросе сохраняется ("127.0.0.1:8775"), поэтому проверка
Origin/Host в server.py продолжает работать как в обычном запуске.
"""
import os
import socket
import subprocess
import sys
import threading

LISTEN_PORT = int(os.environ.get("PROXY_PORT", "8776"))   # принимает Docker
TARGET = ("127.0.0.1", int(os.environ.get("PORT", "8775")))  # server.py


def pipe(src, dst):
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            dst.sendall(data)
    except OSError:
        pass
    finally:
        for s in (src, dst):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            s.close()


def serve():
    proxy = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    proxy.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    proxy.bind(("0.0.0.0", LISTEN_PORT))
    proxy.listen(128)
    while True:
        client, _ = proxy.accept()
        try:
            upstream = socket.create_connection(TARGET, timeout=10)
        except OSError:
            client.close()
            continue
        threading.Thread(target=pipe, args=(client, upstream), daemon=True).start()
        threading.Thread(target=pipe, args=(upstream, client), daemon=True).start()


if __name__ == "__main__":
    threading.Thread(target=serve, daemon=True).start()
    # server.py остаётся без изменений; SIGTERM и Ctrl+C завершают его штатно.
    try:
        sys.exit(subprocess.run([sys.executable, "server.py", "--port", str(TARGET[1])], check=False).returncode)
    except KeyboardInterrupt:
        pass
