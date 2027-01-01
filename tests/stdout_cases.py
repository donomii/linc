"""Shared stdout checks, including a prompt/input handshake over pipes."""
import os
import selectors
import subprocess
import time


FLUSH_CASES = [
    ('flush 1 true "x" {} 0 pack flush .s', '1 true x <quotation> <array>\n'),
    ('4096 {0} times flush drop depth say', '4095\n'),
    ('99 1 2 2 pack {flush} map {say} each say', '1\n2\n99\n'),
    ('"a" print flush "b" say flush', 'ab\n'),
]


def run_prompt(command, prompt=b'Name? ', reply=b'Linc\n', timeout=10, **options):
    options.pop('capture_output', None)
    deadline = time.monotonic() + timeout
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, **options) as child:
        try:
            received = b''
            with selectors.DefaultSelector() as selector:
                selector.register(child.stdout, selectors.EVENT_READ)
                while len(received) < len(prompt):
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not selector.select(remaining):
                        raise subprocess.TimeoutExpired(command, timeout)
                    chunk = os.read(child.stdout.fileno(), len(prompt) - len(received))
                    if not chunk:
                        raise AssertionError(f'process exited before prompt: {received!r}')
                    received += chunk
            assert received == prompt, received
            # No input is supplied until the whole prompt has become visible.
            out, err = child.communicate(reply, timeout=max(0, deadline - time.monotonic()))
            return subprocess.CompletedProcess(command, child.returncode, received + out, err)
        except BaseException:
            child.kill()
            child.communicate()
            raise


def run_output_failure(command, **options):
    options.pop('capture_output', None)
    with open('/dev/full', 'wb') as output:
        result = subprocess.run(command, stdout=output, stderr=subprocess.PIPE, **options)
    result.stdout = b''
    return result
