"""Shared networking oracles and isolated loopback fixtures (no external services)."""
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
import socket
import struct
import subprocess
import threading

LIMIT = 1024 * 1024
ARGS = '"127.0.0.1" 0 arg parse-int 3000'


@dataclass
class Case:
    name: str
    source: str
    expected: bytes
    response: tuple = (b'pong\n',)
    request: bytes = b'ping\n'
    mode: str = 'reply'
    requests: int = 1
    diagnostic: str = None
    args: tuple = ()


def cases():
    example = Path(__file__).resolve().parent.parent / 'examples' / 'tcp-request.ktn'
    yield Case('example', example.read_text(), b'pong\n', args=('ping\n', '127.0.0.1'))
    yield Case('strict', f'"ping\\n" {ARGS} tcp-request print', b'pong\n')
    yield Case('bytes and fragments', f'99 "ping\\n" {ARGS} try-tcp-request say print say',
               b'true\n\xff\n\x80ok99\n', (b'\xff\n', b'\x80', b'ok'))
    yield Case('empty exchange', f'"" {ARGS} try-tcp-request say byte-length say',
               b'true\n0\n', (), b'')
    yield Case('retained responses', f'2 {{"ping\\n" {ARGS} tcp-request}} times print print',
               b'1\n0\n', mode='counter', requests=2)
    yield Case('full response', f'"ping\\n" {ARGS} tcp-request byte-length say',
               b'1048576\n', (b'x' * LIMIT,))
    yield Case('full request', f'"x" 20 {{dup concat}} times {ARGS} tcp-request say',
               b'pong\n\n', request=b'x' * LIMIT)
    for name, response in [('too large', (b'x' * (LIMIT + 1),)), ('NUL', (b'part\0rest',))]:
        for word in ['tcp-request', 'try-tcp-request']:
            recoverable = word.startswith('try-')
            yield Case(name + ' ' + word, f'"ping\\n" {ARGS} {word} ' +
                       ('say byte-length say "alive" say' if recoverable else 'print'),
                       b'false\n0\nalive\n' if recoverable else b'', response,
                       diagnostic=None if recoverable else 'TCP request failed')
    for mode in ['refused', 'stall', 'trickle', 'reset']:
        request = '"x" 20 {dup concat} times' if mode == 'reset' else '"ping\\n"'
        yield Case(mode, f'{request} "127.0.0.1" 0 arg parse-int 100 '
                   'try-tcp-request say byte-length say', b'false\n0\n', mode=mode)
    yield Case('strict refusal', f'"ping\\n" {ARGS} tcp-request', b'',
               mode='refused', diagnostic='TCP request failed')
    for response, success in [((b'pong\n',), b'true\n'), ((b'\0',), b'false\n')]:
        yield Case('close every socket ' + success.decode().strip(),
                   f'48 {{"ping\\n" {ARGS} try-tcp-request say drop}} times',
                   success * 48, response, requests=48)


def error_cases():
    yield '"" "localhost" 1 100 tcp-request', 'TCP request failed'
    for word in ['tcp-request', 'try-tcp-request']:
        yield word, 'stack underflow'
        yield f'"" "127.0.0.1" 1 true {word}', 'expected integer'
        yield f'"" "127.0.0.1" false 100 {word}', 'expected integer'
        yield f'"" 42 1 100 {word}', 'expected string'
        yield f'false "127.0.0.1" 1 100 {word}', 'expected string'
        for port in [-1, 0, 65536, 9223372036854775807]:
            yield f'"" "127.0.0.1" {port} 100 {word}', 'TCP port must be in 1..65535'
        for timeout in [-1, 0, 60001, 9223372036854775807]:
            yield f'"" "127.0.0.1" 1 {timeout} {word}', 'TCP timeout must be in 1..60000 ms'


def invalid_hosts():
    for host in ['', 'localhost', '127.1', '127.00.0.1', '256.0.0.1', '::1', '127.0.0.1 ', 'é']:
        yield f'"" "{host}" 1 100 try-tcp-request say byte-length say'


@contextmanager
def server(case):
    """Bind before launching the client; propagate worker failures to the test."""
    errors = []
    stop = threading.Event()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
        if case.mode == 'refused':
            # Reserve an unused port without listening; no bind/release race.
            yield port
            return
        listener.listen()
        listener.settimeout(5)

        def serve():
            try:
                for index in range(case.requests):
                    connection, _ = listener.accept()
                    with connection:
                        connection.settimeout(5)
                        if case.mode == 'reset':
                            connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER,
                                                  struct.pack('ii', 1, 0))
                            continue
                        request = bytearray()
                        while True:
                            chunk = connection.recv(8192)
                            if not chunk:
                                break  # The client must send FIN before we respond.
                            request.extend(chunk)
                            if len(request) > LIMIT:
                                raise AssertionError('oversized request from client')
                        if request != case.request:
                            raise AssertionError(f'request mismatch: {len(request)} bytes')
                        try:
                            if case.mode == 'counter':
                                connection.sendall(f'{index}\n'.encode())
                            elif case.mode == 'stall':
                                if not stop.wait(0.6):
                                    connection.sendall(b'late')
                            elif case.mode == 'trickle':
                                for _ in range(15):
                                    if stop.wait(0.04):
                                        break
                                    connection.sendall(b'x')
                            else:
                                for chunk in case.response:
                                    connection.sendall(chunk)
                        except (BrokenPipeError, ConnectionResetError):
                            # Size/NUL/deadline rejection can close during the response.
                            pass
            except Exception as error:
                errors.append(error)

        worker = threading.Thread(target=serve, daemon=True)
        worker.start()
        try:
            yield port
        finally:
            stop.set()
            worker.join(6)
            if worker.is_alive():
                raise AssertionError('loopback worker did not finish')
        if errors:
            raise errors[0]


def run_network(command, case, runner=subprocess.run, **options):
    with server(case) as port:
        return runner([*command, str(port)], **options)
