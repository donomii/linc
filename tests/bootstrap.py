#!/usr/bin/env python3
"""Rebuild the Linc-written compiler twice, then exercise the rebuilt compiler."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / 'native' / 'compile.ktn'


def checked(command, **options):
    result = subprocess.run(command, capture_output=True, timeout=120, **options)
    if result.returncode or result.stdout or result.stderr:
        raise RuntimeError(f'{command!r}: status {result.returncode}\n'
                           f'{result.stdout.decode(errors="replace")}\n'
                           f'{result.stderr.decode(errors="replace")}')


def bootstrap():
    if len(sys.argv) not in (4, 5):
        raise SystemExit('usage: bootstrap.py C_HOST RUST_HOST CC [OUTPUT_EXECUTABLE]')
    hosts = [str(Path(host).resolve()) for host in sys.argv[1:3]]
    cc = shlex.split(sys.argv[3])
    flags = shlex.split(os.environ.get('LINC_NATIVE_CFLAGS', ''))
    with tempfile.TemporaryDirectory(prefix='linc-bootstrap-') as directory:
        directory = Path(directory)
        c_host, rust_host = directory / 'c-host.c', directory / 'rust-host.c'
        for host, output in zip(hosts, (c_host, rust_host)):
            checked([host, str(SOURCE), str(SOURCE), str(output)])
        reference = c_host.read_bytes()
        if rust_host.read_bytes() != reference:
            raise RuntimeError('C and Rust hosts emitted different compiler sources')
        print('C and Rust hosts emitted identical compiler C.', flush=True)
        current = c_host
        for stage in (1, 2):
            executable = directory / f'compiler-{stage}'
            checked([*cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Wpedantic', '-Werror',
                     *flags, '-I', str(ROOT / 'native'), str(current), '-o', str(executable)])
            current = directory / f'stage-{stage + 1}.c'
            checked([str(executable), str(SOURCE), str(current)],
                    env=dict(os.environ, PATH=''))
            if current.read_bytes() != reference:
                raise RuntimeError(f'native compiler stage {stage} changed generated C')
            print(f'Native stage {stage} rebuilt the compiler with identical C.', flush=True)
        # The final executable participates in every compiler comparison,
        # including rejected input and the complete native conformance corpus.
        env = dict(os.environ, LINC_NATIVE_COMPILER=str(executable))
        result = subprocess.run([sys.executable, str(ROOT / 'tests' / 'native.py'),
                                 *hosts, sys.argv[3]], env=env, timeout=600)
        if result.returncode:
            raise RuntimeError('rebuilt compiler failed native conformance tests')
        if len(sys.argv) == 5:
            output = Path(sys.argv[4])
            output.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(executable, output)
            print(f'Validated native compiler saved to {output}', flush=True)
        print('Bootstrap and rebuilt-compiler conformance passed.', flush=True)


if __name__ == '__main__':
    try:
        bootstrap()
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        raise SystemExit(str(error)) from error
