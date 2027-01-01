#!/usr/bin/env python3
"""Deterministic C/Rust differential tests, in addition to the shared oracle suite."""
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

from stdout_cases import FLUSH_CASES, run_prompt
from depth_cases import VALID as depth_valid, ERRORS as depth_errors
from byte_array_cases import (valid_cases as byte_array_valid, error_cases as byte_array_errors,
                              generated_cases as byte_array_generated)
from tcp_cases import cases as tcp_cases, error_cases as tcp_errors, invalid_hosts, run_network
from stdin_cases import cases as stdin_cases, run_input
from fold_cases import valid_cases as fold_valid, error_cases as fold_errors, generated_cases as fold_generated
from array_cases import valid_cases, error_cases, generated_cases

BINARIES = [str(Path(p).resolve()) for p in sys.argv[1:3]]
del sys.argv[1:3]
if len(BINARIES) != 2:
    raise SystemExit('usage: parity.py C_BINARY RUST_BINARY')


def execute(binary, source, args=()):
    result = subprocess.run([binary, '-', *args], input=source,
                            capture_output=True, timeout=10)
    return result.returncode, result.stdout, result.stderr


class ParityTests(unittest.TestCase):
    def same(self, source, args=()):
        if isinstance(source, str):
            source = source.encode()
        results = [execute(binary, source, args) for binary in BINARIES]
        self.assertEqual(results[0], results[1], repr(source[:400]))

    def test_flush(self):
        for source, _ in FLUSH_CASES:
            self.same(source)
        self.same('define flush {}')
        source = '"Name? " print flush read-line {"Hello, " swap concat say} {drop} if'
        results = [run_prompt([binary, '-e', source]) for binary in BINARIES]
        self.assertEqual((results[0].returncode, results[0].stdout, results[0].stderr),
                         (results[1].returncode, results[1].stdout, results[1].stderr))

    def test_depth(self):
        for source, _ in [*depth_valid, *depth_errors]:
            self.same(source)
        self.same('define depth {}')

    def test_byte_array_conversions(self):
        for source, _ in [*byte_array_valid(), *byte_array_generated(), *byte_array_errors()]:
            self.same(source)
        # Allocation accounting differs, so resource failures are checked by the
        # shared oracle rather than comparing implementation-specific locations.

    def test_tcp_requests(self):
        for case in tcp_cases():
            with self.subTest(case=case.name):
                results = [run_network([binary, '-e', case.source, *case.args], case,
                                       capture_output=True, timeout=10) for binary in BINARIES]
                self.assertEqual((results[0].returncode, results[0].stdout, results[0].stderr),
                                 (results[1].returncode, results[1].stdout, results[1].stderr))
        for source, _ in tcp_errors():
            self.same(source)
        for source in invalid_hosts():
            self.same(source)

    def test_fold(self):
        for source, _ in [*fold_valid(), *fold_generated(), *fold_errors()]:
            self.same(source)

    def test_standard_input_lines(self):
        for source, data, _, _ in stdin_cases():
            results = [run_input([binary, '-e', source], data, capture_output=True, timeout=10)
                       for binary in BINARIES]
            self.assertEqual((results[0].returncode, results[0].stdout, results[0].stderr),
                             (results[1].returncode, results[1].stdout, results[1].stderr))

    def test_array_slicing_and_concatenation(self):
        for source, _ in [*valid_cases(), *generated_cases(), *error_cases()]:
            self.same(source)

    def test_generated_stack_programs(self):
        rng = random.Random(20261229)
        words = ['dup', 'drop', 'swap', 'over', 'rot', '+', '-', '*', '/', '%',
                 '<', '<=', '>', '>=', '=', '!=', 'not', 'and', 'or',
                 'format-int', 'parse-int', 'try-parse-int', 'say', '.s']
        literals = ['-9223372036854775808', '9223372036854775807', '-1', '0',
                    '1', '42', 'true', 'false', '"12"', '""', '{}', '0 pack']
        for _ in range(200):
            # Includes deliberate underflows, type errors, and arithmetic errors.
            program = [rng.choice(literals) for _ in range(rng.randrange(1, 8))]
            program += [rng.choice(words + literals) for _ in range(15)]
            self.same(' '.join(program) + ' .s')

    def test_generated_combinators(self):
        rng = random.Random(37)
        for _ in range(100):
            values = [rng.randrange(-100, 101) for _ in range(rng.randrange(20))]
            array = ' '.join(map(str, values)) + f' {len(values)} pack'
            offset, modulus = rng.randrange(-10, 11), rng.randrange(1, 9)
            self.same(f'{array} {{ {offset} + }} map {{ {modulus} % 0 = }} filter '
                      '{ format-int } map "," join say')
            self.same(f'{array} 0 swap {{ + }} each say')
        for program in [
            'define square { dup * } 7 { square } call say',
            'define a { b } a say define b { 42 }',
            '5 { dup 0 > } { dup say 1 - } while drop',
            '99 1 2 2 pack { 42 swap 1 pack { 1 + } map 0 array-at + } map { say } each say',
            '99 1 1 pack { drop drop true } filter',
            '1 1 pack { dup } map', 'false true 2 pack {} filter { say } each',
            '1 2 { + } dip', 'true { 1 } { unknown } if say',
            '42 {4095 {0} times} dip say', '0 {4096 {0} times}\ndip',
            '0 {0 {4095 {0} times} dip}\ndip',
            '0 {\n4097 {0} times\n} dip', '0 {\n1 0 /\n} dip',
        ]:
            self.same(program)

    def test_parser_and_diagnostics(self):
        for program in [
            '', '// EOF comment', '1//comment\n2 + say', '\v\f42 say',
            '"猫"\n1 swap +', '"escaped\\ntext" print\nmissing',
            '"bad\\q"', '"unterminated', '}', '{', '{ define a {} }',
            'define a 1', 'define 1 {}', 'define dup {}', 'define a {} define a {}',
            '9223372036854775808', '-9223372036854775809',
            '"nothing" say {', 'define forever { forever } forever',
            '{' * 257 + '}' * 257, '\x00', '"user error %s" fail',
        ]:
            with self.subTest(program=program[:80]):
                self.same(program)
        self.same(b'"\x80\xff" dup byte-length say print')
        self.same('0 arg byte-length say 0 arg print', [b'\x80\xff'])

    def test_byte_set_scans(self):
        rng = random.Random(529)
        for _ in range(100):
            text = bytes(rng.randrange(1, 256) for _ in range(rng.randrange(30)))
            members = bytes(rng.randrange(1, 256) for _ in range(rng.randrange(20)))
            start = rng.randrange(-1, len(text) + 2)
            for word in ('byte-find-any', 'byte-skip-any'):
                self.same(f'0 arg 1 arg {start} {word} say', [text, members])

    def test_file_effects(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source.bin'
            output = Path(directory) / 'output.bin'
            for content in [b'', b'a\n\nb', b'\xff\n', b'bad\x00data']:
                source.write_bytes(content)
                results = []
                for binary in BINARIES:
                    output.write_bytes(b'prefix\n')
                    result = execute(binary, b'0 arg try-read-file { "!" concat } '
                                     b'{ drop "fallback" } if 1 arg try-append-file say '
                                     b'1 arg read-file print', [str(source), str(output)])
                    results.append((result, output.read_bytes()))
                self.assertEqual(results[0], results[1])


if __name__ == '__main__':
    unittest.main(verbosity=2)
