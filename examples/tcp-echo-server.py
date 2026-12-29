#!/usr/bin/env python3
"""One-request loopback demo server. SPDX-License-Identifier: MIT"""
import socket
import sys

with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(('127.0.0.1', int(sys.argv[1]) if len(sys.argv) > 1 else 9000))
    listener.listen(1)
    print(f'Listening on 127.0.0.1:{listener.getsockname()[1]} for one request', flush=True)
    connection, _ = listener.accept()
    with connection:
        connection.settimeout(5)
        request = bytearray()
        while chunk := connection.recv(8192):
            request.extend(chunk)
            if len(request) > 1024 * 1024 - 6:
                raise SystemExit('request too large')
        connection.sendall(b'echo: ' + request)
