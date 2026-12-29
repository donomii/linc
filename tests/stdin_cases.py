"""Byte-oriented standard input conformance, shared by all implementations."""
import os
import subprocess
import tempfile


def run_input(command, data=None, bad_input=False, **options):
    if not bad_input:
        return subprocess.run(command, input=data, **options)
    # Reading a directory gives a real I/O error on the Linux test platform.
    with tempfile.TemporaryDirectory() as directory:
        descriptor = os.open(directory, os.O_RDONLY)
        try:
            return subprocess.run(command, stdin=descriptor, **options)
        finally:
            os.close(descriptor)


def cases():
    read = 'read-line say say'
    yield read, b'', b'false\n\n', None
    yield read, b'\n', b'true\n\n', None
    yield read, b'hello', b'true\nhello\n', None
    yield read, b'hello\nunused', b'true\nhello\n', None
    yield read, b'hello\r\n', b'true\nhello\r\n', None
    yield read, b'\r', b'true\n\r\n', None
    yield '3 {read-line say byte-length say} times', b'\n', b'true\n0\nfalse\n0\nfalse\n0\n', None
    yield 'read-line drop read-line drop swap say say', b'first\nsecond\n', b'first\nsecond\n', None
    copy = '{read-line} {say} while drop'
    for data in (b'a\n\nb\n', b'a\n\nb', bytes(x for x in range(1, 256) if x != 10)):
        yield copy, data, data if data.endswith(b'\n') else data + b'\n', None
    for ending in (b'', b'\n'):
        yield 'read-line say byte-length say', b'x' * 1048576 + ending, b'true\n1048576\n', None
    yield '2 {read-line say byte-length say} times', b'x' * 1048576 + b'\ny\n', b'true\n1048576\ntrue\n1\n', None
    # More than the whole-file limit, without split's 4095-element ceiling.
    yield '0 {read-line} {drop 1 +} while drop say', (b'x' * 256 + b'\n') * 5000, b'5000\n', None
    yield copy, b'ok\nbad\0line\n', b'ok\n', 'NUL byte in line'
    yield copy, b'\0', b'', 'NUL byte in line'
    for ending in (b'', b'\n'):
        yield read, b'x' * 1048577 + ending, b'', 'line exceeds 1048576 byte limit'
