#!/usr/bin/env python3
"""TCP relay для Gmail SMTP, когда Docker не может выйти на SMTP-порт.

Устанавливается на хост и запускается systemd-сервисом shop-smtp-proxy.
Контейнер магазина ходит на 172.17.0.1:465, релей пересылает на Gmail:465.
"""
import os
import socket
import threading

BIND_HOST = os.getenv("SMTP_PROXY_BIND", "172.17.0.1")
BIND_PORT = int(os.getenv("SMTP_PROXY_PORT", "465"))
UPSTREAM_HOST = os.getenv("SMTP_PROXY_UPSTREAM", "smtp.gmail.com")
UPSTREAM_PORT = int(os.getenv("SMTP_PROXY_UPSTREAM_PORT", "465"))


def pipe(source: socket.socket, target: socket.socket) -> None:
    try:
        while True:
            chunk = source.recv(65536)
            if not chunk:
                break
            target.sendall(chunk)
    except OSError:
        pass
    finally:
        try:
            target.shutdown(socket.SHUT_WR)
        except OSError:
            pass


def handle(client: socket.socket) -> None:
    upstream = None
    try:
        upstream = socket.create_connection(
            (UPSTREAM_HOST, UPSTREAM_PORT), timeout=15
        )
        first = threading.Thread(target=pipe, args=(client, upstream), daemon=True)
        second = threading.Thread(target=pipe, args=(upstream, client), daemon=True)
        first.start()
        second.start()
        first.join()
        second.join()
    except OSError:
        pass
    finally:
        for sock in (client, upstream):
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass


def main() -> None:
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((BIND_HOST, BIND_PORT))
    server.listen(50)
    while True:
        client, _ = server.accept()
        threading.Thread(target=handle, args=(client,), daemon=True).start()


if __name__ == "__main__":
    main()
