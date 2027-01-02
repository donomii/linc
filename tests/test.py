#!/usr/bin/env python3
"""Black-box language and CLI regression tests; Python standard library only."""
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

from stdout_cases import FLUSH_CASES, run_prompt, run_output_failure
from depth_cases import VALID as depth_valid, ERRORS as depth_errors
from byte_array_cases import (valid_cases as byte_array_valid, error_cases as byte_array_errors,
                              generated_cases as byte_array_generated, memory_cases as byte_array_memory)
from tcp_cases import cases as tcp_cases, error_cases as tcp_errors, invalid_hosts, run_network
from stdin_cases import cases as stdin_cases, run_input
from replace_column_cases import cases as replace_column_cases
from fold_cases import valid_cases as fold_valid, error_cases as fold_errors, generated_cases as fold_generated
from array_cases import valid_cases, error_cases, generated_cases, memory_cases

BINARY = str(Path(sys.argv.pop(1) if len(sys.argv) > 1 else './kitten').resolve())
ROOT = Path(__file__).resolve().parent.parent


def run(source=None, args=()):
    return subprocess.run([BINARY, *args], input=source, text=True,
                          capture_output=True, timeout=10)


class LanguageTests(unittest.TestCase):
    def ok(self, source, expected):
        result = run(source)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, expected)
        self.assertEqual(result.stderr, '')

    def bad(self, source, message):
        result = run(source)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(message, result.stderr)
        self.assertRegex(result.stderr, r'<stdin>:\d+:\d+: error:')

    def test_flush(self):
        for source, expected in FLUSH_CASES:
            self.ok(source, expected)
        self.bad('define flush {}', 'invalid or reserved definition name')
        result = run_prompt([BINARY, str(ROOT / 'examples' / 'prompt.ktn')])
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (0, b'Name? Hello, Linc\n', b''))

    @unittest.skipUnless(Path('/dev/full').exists(), 'requires /dev/full')
    def test_flush_failure_stops_execution(self):
        for text in ('"x"', '"x" 16 {dup concat} times'):
            with tempfile.TemporaryDirectory() as directory:
                source = text + ' print\nflush\n"touched" "marker" write-file'
                result = run_output_failure([BINARY, '-e', source], cwd=directory, timeout=10)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stderr, b'<command>:2:1: error: cannot write standard output\n')
                self.assertFalse((Path(directory) / 'marker').exists())

    def test_depth(self):
        for source, expected in depth_valid:
            self.ok(source, expected)
        for source, diagnostic in depth_errors:
            self.bad(source, diagnostic)
        self.bad('define depth {}', 'invalid or reserved definition name')

    def test_byte_array_conversions(self):
        for source, expected in [*byte_array_valid(), *byte_array_generated()]:
            with self.subTest(source=source):
                result = subprocess.run([BINARY], input=source.encode() if isinstance(source, str) else source,
                                        capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, expected)
                self.assertEqual(result.stderr, b'')
        for source, diagnostic in byte_array_errors():
            with self.subTest(source=source):
                self.bad(source, diagnostic)
        for source in byte_array_memory():
            self.bad(source, 'memory limit exceeded')
        for word in ['string-bytes', 'bytes-string']:
            self.bad(f'define {word} {{}}', 'invalid or reserved definition name')
        result = subprocess.run([BINARY, str(ROOT / 'examples' / 'ascii-upper.ktn'), b'Hello, z!\n\xff\xc3\xa9'],
                                capture_output=True, timeout=10)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b'HELLO, Z!\n\xff\xc3\xa9', b''))

    def test_tcp_requests(self):
        for case in tcp_cases():
            with self.subTest(case=case.name):
                result = run_network([BINARY, '-e', case.source, *case.args], case,
                                     capture_output=True, timeout=10)
                self.assertEqual(result.returncode, int(case.diagnostic is not None), result.stderr)
                self.assertEqual(result.stdout, case.expected)
                if case.diagnostic:
                    self.assertIn(case.diagnostic.encode(), result.stderr)
                else:
                    self.assertEqual(result.stderr, b'')
        for source, diagnostic in tcp_errors():
            self.bad(source, diagnostic)
        for source in invalid_hosts():
            self.ok(source, 'false\n0\n')
        for word in ['tcp-request', 'try-tcp-request']:
            self.bad(f'define {word} {{}}', 'invalid or reserved definition name')

    def test_fold(self):
        for source, expected in [*fold_valid(), *fold_generated()]:
            with self.subTest(source=source):
                self.ok(source, expected)
        for source, diagnostic in fold_errors():
            with self.subTest(source=source):
                self.bad(source, diagnostic)
        for data, expected, status in [(b'10,-3,5\n2,4', b'12\n6\n', 0),
                                       (b'', b'', 0), (b'1,2\nbad', b'3\n', 1)]:
            result = run_input([BINARY, str(ROOT / 'examples' / 'sum-rows.ktn')],
                               data, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, status, result.stderr)
            self.assertEqual(result.stdout, expected)
            if status:
                self.assertIn(b'invalid integer string', result.stderr)
            else:
                self.assertEqual(result.stderr, b'')

    def test_replace_column_example(self):
        for args, data, expected, diagnostic in replace_column_cases():
            with self.subTest(args=args, data=data):
                result = run_input([BINARY, str(ROOT / 'examples' / 'replace-column.ktn'), *args],
                                   data, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, int(diagnostic is not None), result.stderr)
                self.assertEqual(result.stdout, expected)
                if diagnostic:
                    self.assertIn(diagnostic.encode(), result.stderr)
                else:
                    self.assertEqual(result.stderr, b'')

    def test_standard_input_lines(self):
        for source, data, expected, diagnostic in stdin_cases():
            with self.subTest(source=source, input_length=len(data)):
                result = run_input([BINARY, '-e', source], data, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, int(diagnostic is not None), result.stderr)
                self.assertEqual(result.stdout, expected)
                if diagnostic:
                    self.assertIn(diagnostic.encode(), result.stderr)
                else:
                    self.assertEqual(result.stderr, b'')
        result = run_input([BINARY, str(ROOT / 'examples' / 'number-lines.ktn')],
                           b'red\n\nblue', capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b'1: red\n2: \n3: blue\n')
        # Source-from-stdin consumes the stream before execution starts.
        self.ok('read-line say byte-length say', 'false\n0\n')
        self.bad('define read-line {}', 'invalid or reserved definition name')

    @unittest.skipUnless(sys.platform.startswith('linux'), 'directory stdin needs Linux')
    def test_standard_input_read_error(self):
        result = run_input([BINARY, '-e', 'read-line'], bad_input=True,
                           capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(b'cannot read standard input', result.stderr)
        self.assertEqual(result.stdout, b'')

    def test_array_slicing_and_concatenation(self):
        for source, expected in [*valid_cases(), *generated_cases()]:
            with self.subTest(source=source):
                self.ok(source, expected)
        result = run(args=[str(ROOT / 'examples' / 'select-fields.ktn'),
                           'red,green', 'blue,gold', '1', '2'])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, 'green,blue\n')
        self.assertEqual(result.stderr, '')

    def test_array_slice_concat_errors(self):
        for source, message in error_cases():
            with self.subTest(source=source):
                self.bad(source, message)
        for source in memory_cases():
            self.bad(source, 'memory limit exceeded')

    def test_byte_set_scans(self):
        self.ok('"abc,def" ",;" 0 byte-find-any say '
                '"abc,def" ",;" 4 byte-find-any say '
                '"  cat" " " 0 byte-skip-any say '
                '"aaa" "a" 1 byte-skip-any say '
                '"cat" "" 1 byte-skip-any say '
                '"cat" "" 0 byte-find-any say '
                '"" "x" 0 byte-find-any say "" "x" 0 byte-skip-any say',
                '3\n-1\n2\n3\n1\n-1\n-1\n0\n')
        rng = random.Random(629)
        cases = [(bytes(range(1, 256)), bytes([byte]), byte - 1) for byte in range(1, 256)]
        cases += [(b'', b'', 0), (b'abc', b'cccaaac', 0), ('猫x'.encode(), b'\x8c', 0)]
        for _ in range(80):
            text = bytes(rng.randrange(1, 256) for _ in range(rng.randrange(60)))
            members = bytes(rng.randrange(1, 256) for _ in range(rng.randrange(40)))
            cases.append((text, members, rng.randrange(len(text) + 1)))
        for text, members, start in cases:
            expected_find = next((i for i in range(start, len(text)) if text[i] in members), -1)
            expected_skip = next((i for i in range(start, len(text)) if text[i] not in members), len(text))
            source = f'0 arg 1 arg {start} byte-find-any say 0 arg 1 arg {start} byte-skip-any say'
            result = subprocess.run([BINARY, '-e', source, text, members],
                                    capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, f'{expected_find}\n{expected_skip}\n'.encode())
            self.assertEqual(result.stderr, b'')

    def test_byte_set_scan_errors(self):
        for word in ('byte-find-any', 'byte-skip-any'):
            for operands, error in [('"abc" "a" -1', 'byte scan start out of range'),
                                    ('"abc" "a" 4', 'byte scan start out of range'),
                                    ('"" "" 1', 'byte scan start out of range'),
                                    ('"abc" "a" 9223372036854775807', 'byte scan start out of range'),
                                    ('"abc" "a" true', 'expected integer'),
                                    ('"abc" false 0', 'expected string'),
                                    ('{} "a" 0', 'expected string'),
                                    ('"a" 0', 'stack underflow'), ('', 'stack underflow')]:
                self.bad(f'{operands} {word}', error)
            self.bad(f'define {word} {{}}', 'invalid or reserved')

    def test_byte_set_scan_large_input(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'text'
            path.write_bytes(b'a' * (1024 * 1024))
            source = ('0 arg read-file 130 {dup "z" 0 byte-find-any -1 = '
                      '{ } {"bad find" fail} if dup "a" 0 byte-skip-any 1048576 = '
                      '{ } {"bad skip" fail} if} times byte-length say')
            result = run(args=['-e', source, str(path)])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, '1048576\n')
            self.assertEqual(result.stderr, '')

    def test_literals_and_comments(self):
        self.ok('42 say -7 say +2 say true say false say // comment\n',
                '42\n-7\n2\ntrue\nfalse\n')
        self.ok('8 2 / say//adjacent comment\n3 say', '4\n3\n')
        self.ok('"a\\nb\\t\\\"\\\\" say', 'a\nb\t"\\\n')
        self.ok('"猫" print "" say', '猫\n')
        self.ok('// no final newline', '')

    def test_stack_words(self):
        self.ok('1 2 swap .s over .s rot .s drop dup .s',
                '2 1\n2 1 2\n1 2 2\n1 2 2\n')
        self.ok('.s', '\n')

    def test_arrays(self):
        self.ok('0 pack dup array-length say say', '0\n<array>\n')
        self.ok('"kept" 10 "cat" true 3 pack dup array-length say '
                'dup 0 array-at say dup 1 array-at say 2 array-at say say',
                '3\n10\ncat\ntrue\nkept\n')
        self.ok('{ 6 7 * } 1 pack 0 array-at call say', '42\n')
        self.ok('42 1 pack 1 pack 0 array-at 0 array-at say', '42\n')
        self.ok('"cat" 1 pack dup 0 array-at "s" concat say 0 array-at say', 'cats\ncat\n')
        self.ok('1 2 2 pack dup .s drop 0 array-at say', '<array> <array>\n1\n')
        self.ok('0 pack 0 = say', 'false\n')
        # Preserve ordering and signed integer values against a Python oracle.
        values = [-(2**63), -9, 0, 17, 2**63 - 1]
        source = ' '.join(map(str, values)) + f' {len(values)} pack '
        source += ' '.join(f'dup {i} array-at say' for i in range(len(values))) + ' drop'
        self.ok(source, ''.join(f'{value}\n' for value in values))
        # The count itself occupies the last available stack slot.
        self.ok('4095 { 7 } times 4095 pack dup array-length say 4094 array-at say',
                '4095\n7\n')

    def test_deep_array_lifetime(self):
        # Construction is iterative; releasing a deep chain must not exhaust
        # the native stack in either implementation.
        self.ok('0 pack 20000 { 1 pack } times drop "done" say', 'done\n')

    def test_array_errors(self):
        for source, message in [
            ('pack', 'stack underflow'), ('true pack', 'expected integer'),
            ('-1 pack', 'nonnegative count'), ('1 pack', 'exceeds available stack values'),
            ('1 2 pack', 'exceeds available stack values'),
            ('9223372036854775807 pack', 'exceeds available stack values'),
            ('array-length', 'stack underflow'), ('1 array-length', 'expected array'),
            ('array-at', 'stack underflow'), ('0 array-at', 'stack underflow'),
            ('0 pack true array-at', 'expected integer'), ('"cat" 0 array-at', 'expected array'),
            ('0 pack 0 array-at', 'array index out of range'),
            ('42 1 pack -1 array-at', 'array index out of range'),
            ('42 1 pack 1 array-at', 'array index out of range'),
            ('42 1 pack 9223372036854775807 array-at', 'array index out of range'),
            ('0 pack dup =', 'array equality is not supported'),
            ('0 pack dup !=', 'array equality is not supported'),
            ('0 pack call', 'expected quotation, got array'),
        ]:
            with self.subTest(source=source):
                self.bad(source, message)
        for word in ['pack', 'array-length', 'array-at']:
            self.bad(f'define {word} {{}}', 'invalid or reserved')
        self.bad('0 pack 0\narray-at', '<stdin>:2:1: error: array index out of range')

    def test_each(self):
        self.ok('"kept" 0 pack { unknown } each say', 'kept\n')
        self.ok('10 "cat" true 3 pack { say } each', '10\ncat\ntrue\n')
        self.ok('1 2 3 3 pack {} each .s', '1 2 3\n')
        self.ok('0 10 20 30 3 pack { + } each say', '60\n')
        self.ok('1 2 2 pack dup { drop } each 1 array-at say', '2\n')
        self.ok('1 2 2 pack 3 1 pack 2 pack { { say } each } each', '1\n2\n3\n')
        self.ok('{ 6 } { 7 * } 2 pack { call } each say', '42\n')
        self.ok('4095 { 1 } times 4095 pack 0 swap { + } each say', '4095\n')

    def test_each_errors_and_limits(self):
        for source, message in [
            ('each', 'stack underflow'), ('{} each', 'stack underflow'),
            ('1 {} each', 'expected array'), ('0 pack 1 each', 'expected quotation'),
            ('1 1 pack { drop drop } each', 'stack underflow'),
            ('1 1 pack {\nmissing\n} each', '<stdin>:2:1: error: unknown word'),
            ('4095 { 1 } times 4095 pack { dup }\neach', '<stdin>:2:1: error: stack overflow'),
            ('4095 { 1 } times 4095 pack 200 { dup { drop } each } times', 'execution step limit'),
            ('define forever { 1 1 pack { drop forever } each } forever', 'call depth limit'),
            ('define each {}', 'invalid or reserved'),
        ]:
            with self.subTest(source=source):
                self.bad(source, message)
        result = run('10 0 20 3 pack { 100 swap / say } each')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('division by zero', result.stderr)
        self.assertEqual(result.stdout, '10\n')

    def test_map(self):
        self.ok('99 1 2 2 pack { 10 * } map { say } each say', '10\n20\n99\n')
        self.ok('0 pack { unknown } map array-length say', '0\n')
        self.ok('1 true "cat" 3 pack {} map { say } each', '1\ntrue\ncat\n')
        self.ok('1 2 2 pack dup { 1 + } map { say } each { say } each', '2\n3\n1\n2\n')
        self.ok('1 2 2 pack 3 1 pack 2 pack { { 1 + } map } map '
                '{ { say } each } each', '2\n3\n4\n')
        self.ok('1 2 2 pack 1 pack { 0 swap { + } each } map { say } each', '3\n')
        self.ok('define twice { 2 * } 3 1 pack { twice } map 0 array-at say', '6\n')
        self.ok('99 1 1 pack { .s } map drop say', '1\n99\n')
        self.ok('4095 { 1 } times 4095 pack { 2 * } map 4094 array-at say', '2\n')

    def test_map_errors_and_limits(self):
        for source, message in [
            ('map', 'stack underflow'), ('{} map', 'stack underflow'),
            ('1 {} map', 'expected array'), ('0 pack 1 map', 'expected quotation'),
            ('1 1 pack { drop }\nmap', '<stdin>:2:1: error: map quotation must leave exactly one value'),
            ('1 1 pack { dup } map', 'map quotation must leave exactly one value'),
            ('1 1 pack {\nmissing\n} map', '<stdin>:2:1: error: unknown word'),
            ('4095 { 1 } times 4095 pack 250 { {} map } times', 'execution step limit'),
            ('define forever { 1 1 pack { drop forever } map } forever', 'call depth limit'),
            ('define map {}', 'invalid or reserved'),
        ]:
            with self.subTest(source=source):
                self.bad(source, message)
        # Earlier values must be inaccessible even if a body could restore its count.
        for body in ['+', 'swap', 'over', 'rot', 'drop drop 1', '{ + } call']:
            with self.subTest(body=body):
                self.bad(f'99 1 1 pack {{ {body} }} map', 'stack underflow')
        self.bad('99 1 1 pack { 2 pack } map', 'pack count exceeds available stack values')

    def test_filter(self):
        self.ok('99 3 -1 2 3 4 pack { 0 > } filter { say } each say', '3\n2\n3\n99\n')
        self.ok('0 pack { unknown } filter array-length say', '0\n')
        self.ok('1 true "cat" 3 pack { drop true } filter { say } each', '1\ntrue\ncat\n')
        self.ok('1 2 2 pack { drop false } filter array-length say', '0\n')
        self.ok('false true false true 4 pack {} filter { say } each', 'true\ntrue\n')
        self.ok('1 2 2 pack dup { 1 > } filter { say } each { say } each', '2\n1\n2\n')
        self.ok('1 2 2 pack 0 pack 2 pack { { 0 > } filter array-length 0 > } filter '
                '{ array-length say } each', '2\n')
        self.ok('99 1 2 2 pack 1 pack { 42 swap { 1 > } filter 0 array-at + } map '
                '0 array-at say say', '44\n99\n')
        self.ok('1 2 2 pack { 1 pack { 1 + } map 0 array-at 2 > } filter { say } each', '2\n')
        self.ok('define positive { 0 > } -1 2 2 pack { positive } filter 0 array-at say', '2\n')
        self.ok('99 true 1 pack { .s } filter drop say', 'true\n99\n')
        self.ok('4095 { true } times 4095 pack {} filter array-length say', '4095\n')

    def test_filter_errors_and_limits(self):
        for source, message in [
            ('filter', 'stack underflow'), ('{} filter', 'stack underflow'),
            ('1 {} filter', 'expected array'), ('0 pack 1 filter', 'expected quotation'),
            ('1 1 pack { drop }\nfilter', '<stdin>:2:1: error: filter quotation must leave exactly one value'),
            ('true 1 pack { dup } filter', 'filter quotation must leave exactly one value'),
            ('1 1 pack {\nmissing\n} filter', '<stdin>:2:1: error: unknown word'),
            ('4095 { true } times 4095 pack 250 { {} filter } times', 'execution step limit'),
            ('4095 { false } times 4095 pack 250 { dup {} filter drop } times', 'execution step limit'),
            ('define forever { true 1 pack { drop forever } filter } forever', 'call depth limit'),
            ('define filter {}', 'invalid or reserved'),
        ]:
            with self.subTest(source=source):
                self.bad(source, message)
        for value in ['0', '1', '"true"', '{}', '0 pack']:
            with self.subTest(value=value):
                self.bad(f'{value} 1 pack {{}}\nfilter', '<stdin>:2:1: error: expected boolean')
        for body in ['+', 'swap', 'drop drop true', '{ + } call']:
            with self.subTest(body=body):
                self.bad(f'99 1 1 pack {{ {body} }} filter', 'stack underflow')
        self.bad('99 1 1 pack { 2 pack } filter', 'pack count exceeds available stack values')
        result = run('1 0 2 3 pack { dup say 10 swap / 0 > } filter')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('division by zero', result.stderr)
        self.assertEqual(result.stdout, '1\n0\n')

    def test_nonempty_lines_example(self):
        example = str(ROOT / 'examples' / 'nonempty-lines.ktn')
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'input.txt'
            destination = Path(directory) / 'output.txt'
            for content in [b'', b'\n\n', b'one', b'\none\n\ntwo\n',
                            b' \n\n\t\n', b'a\r\n\r\nb', '猫\n\n犬'.encode(), b'\xff\n\n']:
                expected = b''.join(line + b'\n' for line in content.split(b'\n') if line)
                for target in [destination, source]:
                    with self.subTest(content=content, same_path=target == source):
                        destination.write_bytes(b'old contents')
                        source.write_bytes(content)
                        result = run(args=[example, str(source), str(target)])
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(result.stdout, '')
                        self.assertEqual(result.stderr, '')
                        self.assertEqual(target.read_bytes(), expected)
            for content, message in [(b'x' * (1024 * 1024), 'concatenated string exceeds'),
                                     (b'\n' * 4095, 'split exceeds')]:
                source.write_bytes(content)
                destination.write_bytes(b'keep me')
                result = run(args=[example, str(source), str(destination)])
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(message, result.stderr)
                self.assertEqual(destination.read_bytes(), b'keep me')

    def test_sum_squares_example(self):
        example = str(ROOT / 'examples' / 'sum-squares.ktn')
        for values in [[2, -3, 4], [0], [-9, 10], [3037000499]]:
            result = run(args=[example, ','.join(map(str, values))])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, f'{sum(value * value for value in values)}\n')
            self.assertEqual(result.stderr, '')
        for text, message in [('1,invalid', 'invalid integer string'),
                              ('3037000500', 'integer overflow')]:
            result = run(args=[example, text])
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn(message, result.stderr)

    def test_total_bytes_example(self):
        example = str(ROOT / 'examples' / 'total-bytes.ktn')
        with tempfile.TemporaryDirectory() as directory:
            paths = [Path(directory) / f'{index}.txt' for index in range(3)]
            contents = [b'', b'hello\r\n', '猫'.encode('utf-8')]
            for path, content in zip(paths, contents):
                path.write_bytes(content)
            for indexes in [[], [0], [0, 1, 2], [2, 1, 2]]:
                result = run(args=[example, *(str(paths[i]) for i in indexes)])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, f'{sum(len(contents[i]) for i in indexes)}\n')
                self.assertEqual(result.stderr, '')

    def test_reverse_args_example(self):
        example = str(ROOT / 'examples' / 'reverse-args.ktn')
        for arguments in [[], ['one'], ['one', 'two', 'three'], ['', 'two words', '猫', '--help']]:
            with self.subTest(arguments=arguments):
                result = run(args=[example, *arguments])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, ''.join(value + '\n' for value in reversed(arguments)))
                self.assertEqual(result.stderr, '')

    def test_arithmetic_and_logic(self):
        self.ok('7 3 + say 7 3 - say 7 3 * say 7 3 / say 7 3 % say',
                '10\n4\n21\n2\n1\n')
        self.ok('-7 3 / say -7 3 % say', '-2\n-1\n')
        self.ok('2 3 < say 3 3 <= say 4 3 > say 3 3 >= say', 'true\n' * 4)
        self.ok('true not say true false and say true false or say',
                'false\nfalse\ntrue\n')
        self.ok('"a" "a" = say 1 true = say 2 3 != say', 'true\nfalse\ntrue\n')
        self.ok('0 -9223372036854775808 * say', '0\n')

    def test_generated_integer_arithmetic(self):
        # Independent Python integer oracle, including every sign combination.
        rng = random.Random(0)
        cases = [(rng.randint(-10**8, 10**8), rng.randint(-10**8, 10**8))
                 for _ in range(100)]
        source, expected = [], []
        for a, b in cases:
            for op, value in [('+', a + b), ('-', a - b), ('*', a * b)]:
                source.append(f'{a} {b} {op} say')
                expected.append(str(value))
        self.ok('\n'.join(source), '\n'.join(expected) + '\n')

    def test_integer_boundaries(self):
        lo, hi = -(2**63), 2**63 - 1
        values = [lo, lo + 1, -2, -1, 0, 1, 2, hi - 1, hi]
        for a in values:
            for b in values:
                for op, value in [('+', a + b), ('-', a - b), ('*', a * b)]:
                    with self.subTest(a=a, b=b, op=op):
                        if lo <= value <= hi:
                            self.ok(f'{a} {b} {op} say', f'{value}\n')
                        else:
                            self.bad(f'{a} {b} {op}', 'integer overflow')
        for op in ['/', '%']:
            self.bad(f'{lo} -1 {op}', 'integer overflow')
            self.bad(f'1 0 {op}', 'division by zero')

    def test_combinators(self):
        self.ok('{ 6 7 * } call say', '42\n')
        self.ok('10 "saved" { 2 * } dip say say', 'saved\n20\n')
        self.ok('true { 1 } { unknown } if say false { unknown } { 2 } if say', '1\n2\n')
        self.ok('0 10 { 1 + } times say 0 { unknown } times', '10\n')
        self.ok('5 { 1 + } dup dip call say', '7\n')
        self.ok('{} call {{ 42 }} call call say', '42\n')

    def test_dip_stack_limit_and_diagnostics(self):
        self.ok('42 {4095 {0} times} dip say', '42\n')
        for source, location in [
            ('0 {4096 {0} times}\ndip', '2:1'),
            ('0 {0 {4095 {0} times} dip}\ndip', '2:1'),
            ('0 {\n4097 {0} times\n} dip', '2:7'),
            ('0 {\n1 0 /\n} dip', '2:5'),
        ]:
            with self.subTest(source=source):
                result = run(source)
                self.assertEqual(result.returncode, 1, result.stderr)
                error = 'division by zero' if '/' in source else 'stack overflow'
                self.assertEqual(result.stderr, f'<stdin>:{location}: error: {error}\n')
                self.assertEqual(result.stdout, '')

    def test_while(self):
        self.ok('3 { dup 0 > } { dup say 1 - } while say', '3\n2\n1\n0\n')
        self.ok('"kept" { false } { unknown } while say', 'kept\n')
        self.ok('true {} { false } while .s', '\n')
        self.ok('0 { 1 + dup 3 < } {} while say', '3\n')
        self.ok('define countdown { { dup 0 > } { 1 - } while } '
                '1000 countdown say', '0\n')
        self.ok('2 { dup 0 > } { 2 { dup 0 > } { 1 - } while drop 1 - } '
                'while say', '0\n')

    def test_while_errors(self):
        for source, message in [
            ('while', 'stack underflow'), ('{} while', 'stack underflow'),
            ('{} 1 while', 'expected quotation'), ('1 {} while', 'expected quotation'),
            ('{} {}\nwhile', '<stdin>:2:1: error: stack underflow'),
            ('{ 1 } {}\nwhile', '<stdin>:2:1: error: expected boolean'),
            ('{\nunknown\n} {} while', '<stdin>:2:1: error: unknown word'),
            ('{ true } {\nunknown\n} while', '<stdin>:2:1: error: unknown word'),
            ('{ true } {} while', 'execution step limit'),
            ('define while {}', 'invalid or reserved'),
        ]:
            with self.subTest(source=source):
                self.bad(source, message)

    def test_sum_to_example(self):
        example = str(ROOT / 'examples' / 'sum-to.ktn')
        for limit in [-3, 0, 1, 10, 1000]:
            with self.subTest(limit=limit):
                result = run(args=[example, str(limit)])
                self.assertEqual(result.returncode, 0, result.stderr)
                expected = limit * (limit + 1) // 2 if limit > 0 else 0
                self.assertEqual(result.stdout, f'{expected}\n')
                self.assertEqual(result.stderr, '')

    def test_definitions_and_examples(self):
        self.ok('9 square say define square { dup * }', '81\n')
        self.ok('define a { b } define b { 4 } a say', '4\n')
        for path, expected in [('factorial.ktn', '3628800\n'),
                               ('combinators.ktn', '144\nsaved\n20\n7\n10\n')]:
            result = run(args=[str(ROOT / 'examples' / path)])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, expected)

    def test_explicit_failure(self):
        result = run('"before" say "bad input: 100% literal %s"\nfail "after" say')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, 'before\n')
        self.assertEqual(result.stderr, '<stdin>:2:1: error: bad input: 100% literal %s\n')
        self.bad('fail', 'stack underflow')
        self.bad('42 fail', 'expected string')
        self.bad('define fail {}', 'invalid or reserved')

    def test_runtime_errors(self):
        for source, message in [
            ('+', 'stack underflow'), ('swap', 'stack underflow'),
            ('true 1 +', 'expected integer'), ('1 call', 'expected quotation'),
            ('1 {} {} if', 'expected boolean'), ('-1 {} times', 'nonnegative'),
            ('missing', "unknown word 'missing'"), ('{} {} =', 'quotation equality'),
            ('true 1 and', 'expected boolean'), ('{} dip', 'stack underflow'),
        ]:
            with self.subTest(source=source):
                self.bad(source, message)
        result = run('1\n  missing')
        self.assertIn('<stdin>:2:3: error:', result.stderr)
        self.bad('define forever { forever } forever', 'call depth limit')
        self.bad('1000001 {} times', 'execution step limit')
        self.bad('0 4096 { dup } times', 'stack overflow')

    def test_parse_errors(self):
        for source, message in [
            ('}', "unexpected '}'"), ('{', "expected '}'"),
            ('"no end', 'unterminated string'), ('"bad\\q"', 'unknown string escape'),
            ('9223372036854775808', 'integer literal out of range'),
            ('-9223372036854775809', 'integer literal out of range'),
            ('define x 3', "expected '{'"), ('define 123 {}', 'invalid or reserved'),
            ('define dup {}', 'invalid or reserved'), ('define true {}', 'invalid or reserved'),
            ('define x {} define x {}', 'duplicate definition'),
            ('{ define x {} }', 'only allowed at top level'),
            ('\x00', 'NUL byte'), ('{' * 257 + '}' * 257, 'quotation nesting limit'),
            (' '.join(f'define w{i} {{}}' for i in range(257)), 'too many definitions'),
        ]:
            with self.subTest(source=source[:80]):
                self.bad(source, message)
        result = run('"must not print" say {')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')  # Parsing finishes before execution.
        self.bad(' ' * (1024 * 1024 + 1), 'source exceeds')
        self.ok(' ' * (1024 * 1024), '')

    def test_cli(self):
        result = run(args=['-e', '6 7 * say'])
        self.assertEqual((result.returncode, result.stdout), (0, '42\n'))
        self.assertEqual(run('3 say', ['-']).stdout, '3\n')
        help_result = run(args=['--help'])
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        self.assertTrue(help_result.stdout.startswith('Usage: '))
        self.assertEqual(help_result.stderr, '')
        for args in [['-e'], ['--unknown'], ['--help', 'extra']]:
            self.assertEqual(run(args=args).returncode, 2)
        with tempfile.TemporaryDirectory() as directory:
            result = run(args=[str(Path(directory) / 'missing.ktn')])
            self.assertEqual(result.returncode, 1)
            self.assertIn('cannot open file', result.stderr)
        if os.path.exists('/dev/full'):
            for arguments in (['-e', '42 say'], ['--help']):
                with self.subTest(arguments=arguments), open('/dev/full', 'w') as output:
                    result = subprocess.run([BINARY, *arguments], stdout=output,
                                            stderr=subprocess.PIPE, text=True, timeout=10)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn('cannot write standard output', result.stderr)
            # Failure to print usage must not change the invalid-argument status.
            with open('/dev/full', 'w') as errors:
                result = subprocess.run([BINARY, '--unknown'], stderr=errors,
                                        stdout=subprocess.PIPE, timeout=10)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, b'')

    def test_program_arguments(self):
        source = 'arg-count say 0 arg say 1 arg say 2 arg say 0 arg say'
        arguments = ['two words', '', '猫']
        expected = '3\ntwo words\n\n猫\ntwo words\n'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'arguments.ktn'
            path.write_text(source)
            for args, stdin in [
                (['-e', source, *arguments], None),
                ([str(path), *arguments], None),
                (['-', *arguments], source),
            ]:
                with self.subTest(args=args):
                    result = run(stdin, args)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, expected)
                    self.assertEqual(result.stderr, '')
            path.write_text('arg-count say')
            self.assertEqual(run(args=[str(path)]).stdout, '0\n')
        self.ok('arg-count say', '0\n')
        for args in [['-'], ['-e', 'arg-count say']]:
            result = run('arg-count say', args)
            self.assertEqual((result.returncode, result.stdout), (0, '0\n'))

        # Interpreter-looking flags and source text after the program are data.
        arguments = ['--help', '-e', '-', '--', '42 say']
        result = run(args=[str(ROOT / 'examples' / 'arguments.ktn'), *arguments])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, '\n'.join(arguments) + '\n')

    def test_program_argument_errors(self):
        for source, message in [
            ('arg', 'stack underflow'), ('true arg', 'expected integer'),
            ('"0" arg', 'expected integer'), ('0 arg', 'argument index out of range'),
            ('define arg {}', 'invalid or reserved'),
            ('define arg-count {}', 'invalid or reserved'),
        ]:
            with self.subTest(source=source):
                self.bad(source, message)
        for index in [-1, 1, -(2**63), 2**63 - 1]:
            result = run(args=['-e', f'{index}\narg', 'only'])
            self.assertEqual(result.returncode, 1)
            self.assertIn('<command>:2:1: error: argument index out of range', result.stderr)

    def test_format_int(self):
        rng = random.Random(1)
        values = [-(2**63), -(2**63) + 1, -100, -1, 0, 1, 100, 2**63 - 2, 2**63 - 1]
        values += [rng.randint(-(2**63), 2**63 - 1) for _ in range(100)]
        # Compare decimal text with Python and independently check parse round-trips.
        self.ok('\n'.join(f'{value} format-int say' for value in values),
                ''.join(f'{value}\n' for value in values))
        self.ok('\n'.join(f'{value} dup format-int parse-int = say' for value in values),
                'true\n' * len(values))
        self.ok('99 +00042 format-int dup "!" concat say say say', '42!\n42\n99\n')
        self.ok('-0 format-int "0" = say', 'true\n')
        self.ok('-2 0 42 3 pack { format-int } map "," join say', '-2,0,42\n')

    def test_format_int_errors(self):
        self.bad('format-int', 'stack underflow')
        for value in ['true', 'false', '"12"', '{}', '0 pack']:
            with self.subTest(value=value):
                self.bad(f'{value}\nformat-int', '<stdin>:2:1: error: expected integer')
        self.bad('define format-int {}', 'invalid or reserved')

    def test_save_sum_example(self):
        example = str(ROOT / 'examples' / 'save-sum.ktn')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'total.txt'
            for args in [[], ['10', '-3', '+5'], ['-9223372036854775808'],
                         ['9223372036854775807'], ['0000', '-0']]:
                with self.subTest(args=args):
                    path.write_text('old contents')
                    result = run(args=[example, str(path), *args])
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, '')
                    self.assertEqual(result.stderr, '')
                    self.assertEqual(path.read_bytes(), f'{sum(map(int, args))}\n'.encode())
            for args, message in [(['1', 'invalid'], 'invalid integer string'),
                                  (['9223372036854775807', '1'], 'integer overflow')]:
                path.write_text('keep me')
                result = run(args=[example, str(path), *args])
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(message, result.stderr)
                self.assertEqual(result.stdout, '')
                self.assertEqual(path.read_text(), 'keep me')

    def test_parse_int(self):
        for text, expected in [('0', 0), ('-0', 0), ('+0', 0), ('0009', 9),
                               ('+42', 42), ('-42', -42),
                               ('-9223372036854775808', -(2**63)),
                               ('9223372036854775807', 2**63 - 1)]:
            with self.subTest(text=text):
                self.ok(f'"{text}" parse-int say', f'{expected}\n')
        # Conversion leaves shared immutable strings intact.
        self.ok('"21" dup parse-int 2 * say say', '42\n21\n')

    def test_parse_int_errors(self):
        for text in ['', '+', '-', ' 1', '1 ', '\t1', '1\n', '1 2', '1x',
                     '1.0', '1e2', '0x10', '1_000', '--1', '+-1', '１２',
                     '9223372036854775808', '-9223372036854775809', '9' * 1000]:
            with self.subTest(text=text[:40]):
                result = run(args=['-e', '0 arg\nparse-int say', text])
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(result.stdout, '')
                self.assertIn('<command>:2:1: error: invalid integer string', result.stderr)
        self.bad('parse-int', 'stack underflow')
        for value in ['42', 'true', '{}']:
            self.bad(f'{value} parse-int', 'expected string')
        self.bad('define parse-int {}', 'invalid or reserved')

    def test_try_parse_int(self):
        for text, expected in [('0', 0), ('-0', 0), ('+0009', 9), ('-42', -42),
                               ('-9223372036854775808', -(2**63)),
                               ('9223372036854775807', 2**63 - 1)]:
            with self.subTest(text=text):
                self.ok(f'"{text}" try-parse-int .s', f'{expected} true\n')
        for text in ['', '+', '-', ' 1', '1 ', '\t1', '1\n', '1x', '1.0',
                     '1e2', '0x10', '1_000', '--1', '１２', '9' * 1000,
                     '9223372036854775808', '-9223372036854775809']:
            with self.subTest(text=text[:40]):
                result = run(args=['-e', '0 arg try-parse-int .s', text])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, '0 false\n')
                self.assertEqual(result.stderr, '')
        self.ok('"21" dup try-parse-int { 2 * } { drop -1 } if say say', '42\n21\n')
        self.ok('"123" try-parse-int drop say "bad" try-parse-int '
                '{ say } { drop "invalid" say } if', '123\ninvalid\n')

    def test_try_parse_int_errors(self):
        self.bad('try-parse-int', 'stack underflow')
        for value in ['42', 'true', '{}']:
            self.bad(f'{value} try-parse-int', 'expected string')
        self.bad('define try-parse-int {}', 'invalid or reserved')

    def test_sum_valid_example(self):
        example = str(ROOT / 'examples' / 'sum-valid.ktn')
        for arguments, expected in [([], 0), (['10', 'invalid', '-3'], 7),
                                    (['0', '', '9223372036854775808', '+2'], 2),
                                    (['bad', ' 4', '１２'], 0),
                                    (['-9223372036854775808', '9223372036854775807'], -1)]:
            result = run(args=[example, *arguments])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, f'{expected}\n')
            self.assertEqual(result.stderr, '')
        result = run(args=[example, '9223372036854775807', '1'])
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('integer overflow', result.stderr)

    def test_sum_example(self):
        example = str(ROOT / 'examples' / 'sum.ktn')
        for arguments, expected in [([], 0), (['10', '-3', '+5'], 12),
                                    (['0008', '2'], 10),
                                    (['9223372036854775807', '-9223372036854775808'], -1)]:
            result = run(args=[example, *arguments])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, f'{expected}\n')
        for arguments, message in [(['12oops'], 'invalid integer string'),
                                   (['9223372036854775807', '1'], 'integer overflow')]:
            result = run(args=[example, *arguments])
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn(message, result.stderr)

    def test_string_bytes(self):
        self.ok('"" byte-length say "Cat" byte-length say', '0\n3\n')
        self.ok('"Cat" 0 byte-at say "Cat" 2 byte-at say', '67\n116\n')
        self.ok('"猫" dup byte-length say dup 0 byte-at say say', '3\n231\n猫\n')
        self.ok('"a\\nb" 1 byte-at say "\\t" byte-length say', '10\n1\n')
        # Byte values must remain unsigned even when plain C char is signed.
        result = subprocess.run([BINARY], input=b'"\x80\xff" dup byte-length say '
                                b'dup 0 byte-at say 1 byte-at say',
                                capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b'2\n128\n255\n')

    def test_string_byte_errors(self):
        for source, message in [
            ('byte-length', 'stack underflow'), ('1 byte-length', 'expected string'),
            ('byte-at', 'stack underflow'), ('0 byte-at', 'stack underflow'),
            ('"x" true byte-at', 'expected integer'), ('1 0 byte-at', 'expected string'),
            ('define byte-length {}', 'invalid or reserved'),
            ('define byte-at {}', 'invalid or reserved'),
        ]:
            with self.subTest(source=source):
                self.bad(source, message)
        for text, index in [('', 0), ('x', -1), ('x', 1), ('猫', 3),
                            ('x', -(2**63)), ('x', 2**63 - 1)]:
            result = run(args=['-e', f'0 arg {index}\nbyte-at', text])
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn('<command>:2:1: error: byte index out of range', result.stderr)

    def test_byte_slice(self):
        self.ok('"kitten" 3 3 byte-slice say', 'ten\n')
        self.ok('"cat" dup 1 1 byte-slice say say', 'a\ncat\n')
        # Compare all valid ranges with Python byte slicing, including UTF-8 cuts.
        for data in [b'', b'Cat', b'a\nb', '猫é'.encode('utf-8'), b'\x80\xff']:
            for start in range(len(data) + 1):
                for count in range(len(data) - start + 1):
                    with self.subTest(data=data, start=start, count=count):
                        result = subprocess.run(
                            [BINARY, '-e', f'0 arg {start} {count} byte-slice print', data],
                            capture_output=True, timeout=10)
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(result.stdout, data[start:start + count])
                        self.assertEqual(result.stderr, b'')
        self.ok('"12345" 1 3 byte-slice 1 1 byte-slice parse-int say', '3\n')
        self.ok('"a" 20 { dup concat } times 0 1048576 byte-slice byte-length say',
                '1048576\n')

    def test_byte_slice_errors(self):
        for source, message in [
            ('byte-slice', 'stack underflow'), ('0 byte-slice', 'stack underflow'),
            ('0 0 byte-slice', 'stack underflow'), ('1 0 0 byte-slice', 'expected string'),
            ('"cat" true 1 byte-slice', 'expected integer'),
            ('"cat" 0 false byte-slice', 'expected integer'),
            ('define byte-slice {}', 'invalid or reserved'),
        ]:
            with self.subTest(source=source):
                self.bad(source, message)
        for text, start, count in [('', 0, 1), ('cat', -1, 1), ('cat', 0, -1),
                                   ('cat', 4, 0), ('cat', 3, 1), ('cat', 2, 2),
                                   ('cat', 2**63 - 1, 2**63 - 1),
                                   ('cat', 1, 2**63 - 1), ('cat', -(2**63), 0),
                                   ('cat', 0, -(2**63))]:
            with self.subTest(text=text, start=start, count=count):
                result = run(args=['-e', f'0 arg {start} {count}\nbyte-slice', text])
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn('<command>:2:1: error: byte slice out of range', result.stderr)

    def test_slice_file_example(self):
        example = str(ROOT / 'examples' / 'slice-file.ktn')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'input.txt'
            data = b'header\n\x80\xff\ntrailer'
            path.write_bytes(data)
            for start, count in [(0, len(data)), (7, 2), (len(data), 0)]:
                result = subprocess.run([BINARY, example, str(path), str(start), str(count)],
                                        capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, data[start:start + count])
                self.assertEqual(path.read_bytes(), data)

    def test_bytes_example(self):
        for text in ['', 'Cat', 'two words', '猫', 'é', 'e\u0301', '\t\n']:
            with self.subTest(text=text):
                result = run(args=[str(ROOT / 'examples' / 'bytes.ktn'), text])
                self.assertEqual(result.returncode, 0, result.stderr)
                expected = ''.join(f'{byte}\n' for byte in text.encode('utf-8'))
                self.assertEqual(result.stdout, expected)

    def test_split(self):
        cases = [(b'', b','), (b'abc', b','), (b',a,,b,', b','),
                 (b'one::two::', b'::'), (b'aaa', b'aa'), (b'ab', b'longer'),
                 (b'a\r\nb\r\n', b'\r\n'), ('猫é猫'.encode('utf-8'), '猫'.encode('utf-8')),
                 (b'\x80\xff\x80', b'\xff'), ('猫'.encode('utf-8'), b'\x8c'),
                 (b'{ unknown }', b',')]
        for data, delimiter in cases:
            with self.subTest(data=data, delimiter=delimiter):
                result = subprocess.run(
                    [BINARY, '-e', '0 arg 1 arg split dup array-length say { say } each',
                     data, delimiter], capture_output=True, timeout=10)
                fields = data.split(delimiter)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, str(len(fields)).encode() + b'\n' +
                                 b''.join(field + b'\n' for field in fields))
                self.assertEqual(result.stderr, b'')
        self.ok('"a,b" dup "," split { say } each say', 'a\nb\na,b\n')
        self.ok('"12,30" "," split 0 swap { parse-int + } each say', '42\n')

    def test_split_errors_and_limits(self):
        for source, message in [
            ('split', 'stack underflow'), ('"," split', 'stack underflow'),
            ('1 "," split', 'expected string'), ('"a" 1 split', 'expected string'),
            ('"a" "" split', 'nonempty delimiter'), ('"" "" split', 'nonempty delimiter'),
            ('define split {}', 'invalid or reserved'),
        ]:
            with self.subTest(source=source):
                self.bad(source, message)
        result = run(args=['-e', '0 arg "," split array-length say', ',' * 4094])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, '4095\n')
        result = run(args=['-e', '0 arg ","\nsplit', ',' * 4095])
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('<command>:2:1: error: split exceeds 4095 element limit', result.stderr)
        self.ok('"x" 20 { dup concat } times "," split 0 array-at byte-length say', '1048576\n')

    def test_sum_fields_example(self):
        example = str(ROOT / 'examples' / 'sum-fields.ktn')
        for text, expected in [('10,-3,+5', 12), ('0008', 8),
                               ('-9223372036854775808,9223372036854775807', -1)]:
            result = run(args=[example, text])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, f'{expected}\n')
            self.assertEqual(result.stderr, '')
        for text, message in [('', 'invalid integer string'), ('1,,2', 'invalid integer string'),
                              ('1, 2', 'invalid integer string'), ('"1",2', 'invalid integer string'),
                              ('9223372036854775807,1', 'integer overflow')]:
            result = run(args=[example, text])
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn(message, result.stderr)

    def test_join(self):
        cases = [([], b','), ([b''], b','), ([b'one'], b'ignored'),
                 ([b'', b'a', b'', b'b', b''], b','), ([b'one', b'two'], b''),
                 (['猫'.encode('utf-8'), b'x'], 'é'.encode('utf-8')),
                 ([b'\x80', b'\xff'], b'\r\n')]
        for fields, separator in cases:
            with self.subTest(fields=fields, separator=separator):
                source = ' '.join(f'{i} arg' for i in range(len(fields)))
                source += f' {len(fields)} pack {len(fields)} arg join print'
                result = subprocess.run([BINARY, '-e', source, *fields, separator],
                                        capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, separator.join(fields))
                self.assertEqual(result.stderr, b'')
        self.ok('"a" "b" 2 pack dup "," join say { say } each', 'a,b\na\nb\n')
        for text in ['', 'a,,b,', ',,,', '猫,x']:
            result = run(args=['-e', '0 arg "," split "," join print', text])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, text)

    def test_join_errors_and_limits(self):
        for source, message in [
            ('join', 'stack underflow'), ('"," join', 'stack underflow'),
            ('"text" "," join', 'expected array'), ('0 pack 1 join', 'expected string'),
            ('1 1 pack "," join', 'join requires string elements'),
            ('"x" true 2 pack "," join', 'join requires string elements'),
            ('{} 1 pack "" join', 'join requires string elements'),
            ('0 pack 1 pack "" join', 'join requires string elements'),
            ('define join {}', 'invalid or reserved'),
        ]:
            with self.subTest(source=source):
                self.bad(source, message)
        self.bad('1 1 pack ""\njoin', '<stdin>:2:1: error: join requires string elements')
        # Exact boundary from an element or from the separator alone.
        self.ok('"x" 20 { dup concat } times 1 pack "" join byte-length say', '1048576\n')
        self.ok('"" "" 2 pack "x" 20 { dup concat } times join byte-length say', '1048576\n')
        self.bad('"x" 20 { dup concat } times dup 2 pack "" join', 'joined string exceeds')
        self.bad('"" "" "" 3 pack "x" 20 { dup concat } times join', 'joined string exceeds')
        self.bad('"x" 20 { dup concat } times "" 2 pack "," join', 'joined string exceeds')

    def test_crlf_to_lf_example(self):
        example = str(ROOT / 'examples' / 'crlf-to-lf.ktn')
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'input.txt'
            target = Path(directory) / 'output.txt'
            for content in [b'', b'one\r\ntwo', b'\r\n\r\n', b'one\n\rtwo\r\n',
                            b'\x80\r\n\xff', b'x' * (1024 * 1024)]:
                for destination in [target, source]:
                    source.write_bytes(content)
                    result = run(args=[example, str(source), str(destination)])
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, '')
                    self.assertEqual(result.stderr, '')
                    self.assertEqual(destination.read_bytes(), content.replace(b'\r\n', b'\n'))
            for content, message in [(b'bad\x00data', 'NUL byte in file'),
                                     (b'\r\n' * 4095, 'split exceeds')]:
                source.write_bytes(content)
                target.write_bytes(b'keep this')
                result = run(args=[example, str(source), str(target)])
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(message, result.stderr)
                self.assertEqual(target.read_bytes(), b'keep this')

    def test_concat(self):
        for left, right in [('', ''), ('', 'cat'), ('cat', ''), ('kit', 'ten'),
                            ('猫', 'é'), ('a\n', '\tb')]:
            with self.subTest(left=left, right=right):
                result = run(args=['-e', '0 arg 1 arg concat say', left, right])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, left + right + '\n')
        self.ok('"cat" dup "s" concat say say', 'cats\ncat\n')
        self.ok('"x" dup concat dup byte-length say 1 byte-at say', '2\n120\n')
        self.ok('"12" "3" concat parse-int say', '123\n')
        result = subprocess.run([BINARY], input=b'"\x80" "\xff" concat '
                                b'dup byte-length say dup 0 byte-at say 1 byte-at say',
                                capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b'2\n128\n255\n')

    def test_concat_errors_and_limits(self):
        for source, message in [
            ('concat', 'stack underflow'), ('"x" concat', 'stack underflow'),
            ('1 "x" concat', 'expected string'), ('"x" true concat', 'expected string'),
            ('define concat {}', 'invalid or reserved'),
        ]:
            with self.subTest(source=source):
                self.bad(source, message)
        # Reach the exact 1 MiB boundary without requiring a large source file.
        self.ok('"a" 20 { dup concat } times "" concat byte-length say', '1048576\n')
        self.bad('"a" 20 { dup concat } times "b" concat', 'concatenated string exceeds')
        self.bad('"a" "b" 20 { dup concat } times concat', 'concatenated string exceeds')
        # Dropping a result does not reclaim arena storage before process exit.
        self.bad('"a" 19 { dup concat } times 200 { dup dup concat drop } times',
                 'memory limit exceeded')

    def test_greeting_example(self):
        for name in ['Kitten', '', '猫']:
            result = run(args=[str(ROOT / 'examples' / 'greeting.ktn'), name])
            greeting = f'Hello, {name}!'
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, f'{greeting}\n{len(greeting.encode("utf-8"))}\n')

    def test_read_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'a file 猫.txt'
            for content in [b'', b'hello\r\nworld\n', '猫\né'.encode('utf-8'),
                            b'"this is data" say', b'\x80\xff']:
                with self.subTest(content=content):
                    path.write_bytes(content)
                    result = subprocess.run([BINARY, str(ROOT / 'examples' / 'cat.ktn'),
                                             str(path)], capture_output=True, timeout=10)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, content)
                    self.assertEqual(result.stderr, b'')
                    self.assertEqual(path.read_bytes(), content)
            path.write_bytes(b'21')
            result = run(args=['-e', '0 arg read-file dup parse-int 2 * say say', str(path)])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, '42\n21\n')

    def test_read_file_batch_storage(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'input.txt'
            # Previously, 200 reads exceeded the arena budget even for empty files.
            for content in [b'', b'hello']:
                path.write_bytes(content)
                result = run(args=['-e', '200 { 0 arg read-file drop } times "done" say', str(path)])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, 'done\n')
                self.assertEqual(result.stderr, '')
            # Rejected input must not accumulate a full-size allocation per attempt.
            for content in [b'bad\x00data', b'x' * (1024 * 1024 + 1)]:
                path.write_bytes(content)
                result = run(args=['-e', '0 200 { 0 arg try-read-file '
                                   '{ drop 1 + } { drop } if } times say', str(path)])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, '0\n')
                self.assertEqual(result.stderr, '')

    def test_read_file_results_survive_later_reads(self):
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / 'first.txt'
            second = Path(directory) / 'second.txt'
            first.write_bytes(b'first')
            for content in [b'x' * (1024 * 1024), b'last', b'', b'bad\x00data']:
                second.write_bytes(content)
                result = run(args=['-e', '0 arg read-file 1 arg try-read-file '
                                   'say byte-length say say', str(first), str(second)])
                self.assertEqual(result.returncode, 0, result.stderr)
                expected = 'false\n0\n' if b'\x00' in content else f'true\n{len(content)}\n'
                self.assertEqual(result.stdout, expected + 'first\n')
                self.assertEqual(result.stderr, '')

    def test_file_sizes_example(self):
        example = str(ROOT / 'examples' / 'file-sizes.ktn')
        with tempfile.TemporaryDirectory() as directory:
            empty = Path(directory) / 'empty.txt'
            small = Path(directory) / 'small.txt'
            empty.write_bytes(b'')
            small.write_bytes('猫'.encode('utf-8'))
            for paths, expected in [([], ''), ([str(small), str(empty)] * 100, '3\n0\n' * 100)]:
                result = run(args=[example, *paths])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, expected)
                self.assertEqual(result.stderr, '')

    def test_read_file_errors_and_limits(self):
        self.bad('read-file', 'stack underflow')
        self.bad('42 read-file', 'expected string')
        self.bad('define read-file {}', 'invalid or reserved')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'input.txt'
            result = run(args=['-e', '0 arg\nread-file', str(path)])
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn('<command>:2:1: error: cannot open file', result.stderr)
            for content, message in [(b'before\x00after', 'NUL byte in file'),
                                     (b'x' * (1024 * 1024 + 1), 'file exceeds')]:
                path.write_bytes(content)
                result = run(args=['-e', '0 arg\nread-file print', str(path)])
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(result.stdout, '')
                self.assertIn(f'<command>:2:1: error: {message}', result.stderr)
            path.write_bytes(b'x' * (1024 * 1024))
            result = run(args=['-e', '0 arg read-file byte-length say', str(path)])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, '1048576\n')
            if sys.platform.startswith('linux'):
                result = run(args=['-e', '0 arg read-file', directory])
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn('cannot read file', result.stderr)

    def test_try_read_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'input.txt'
            for content in [b'', b'hello\r\n', '猫'.encode('utf-8'), b'\x80\xff',
                            b'x' * (1024 * 1024)]:
                with self.subTest(length=len(content)):
                    path.write_bytes(content)
                    result = subprocess.run(
                        [BINARY, '-e', '0 arg try-read-file say print', str(path)],
                        capture_output=True, timeout=10)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, b'true\n' + content)
                    self.assertEqual(result.stderr, b'')

    def test_try_read_file_failures(self):
        self.bad('try-read-file', 'stack underflow')
        self.bad('42 try-read-file', 'expected string')
        self.bad('define try-read-file {}', 'invalid or reserved')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'input.txt'
            good = Path(directory) / 'good.txt'
            good.write_text('still running', encoding='utf-8')
            for content in [None, b'before\x00after', b'x' * (1024 * 1024 + 1)]:
                if content is not None:
                    path.write_bytes(content)
                result = run(args=['-e', '0 arg try-read-file say byte-length say '
                                   '1 arg read-file say', str(path), str(good)])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, 'false\n0\nstill running\n')
                self.assertEqual(result.stderr, '')
            if sys.platform.startswith('linux'):
                result = run(args=['-e', '0 arg try-read-file say byte-length say', directory])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, 'false\n0\n')
                self.assertEqual(result.stderr, '')

    @unittest.skipUnless(sys.platform.startswith('linux'), 'requires Unix descriptor limits')
    def test_try_read_file_closes_failed_reads(self):
        import resource

        def limit_descriptors():
            resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))

        with tempfile.TemporaryDirectory() as directory:
            bad = Path(directory) / 'bad.txt'
            good = Path(directory) / 'good.txt'
            bad.write_bytes(b'\x00')
            good.write_text('ok', encoding='utf-8')
            # More failures than available descriptors must not prevent a later open.
            result = subprocess.run(
                [BINARY, '-e', '64 { 0 arg try-read-file drop drop } times '
                 '1 arg read-file say', str(bad), str(good)],
                text=True, capture_output=True, timeout=10, preexec_fn=limit_descriptors)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, 'ok\n')
            self.assertEqual(result.stderr, '')

    def test_cat_or_example(self):
        example = str(ROOT / 'examples' / 'cat-or.ktn')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'input.txt'
            for content, expected in [(None, 'fallback'), ('', ''), ('hello', 'hello'),
                                      ('bad\x00data', 'fallback')]:
                if content is not None:
                    path.write_text(content, encoding='utf-8')
                result = run(args=[example, str(path), 'fallback'])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, expected)
                self.assertEqual(result.stderr, '')

    def test_write_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'output 猫.txt'
            for content in ['long initial content\r\n', '猫', 'short', '']:
                result = run(args=['-e', '0 arg 1 arg write-file .s', content, str(path)])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, '\n')  # Both operands were consumed.
                self.assertEqual(path.read_bytes(), content.encode('utf-8'))
            result = subprocess.run([BINARY, '-', str(path)],
                                    input=b'"\x80\xff" 0 arg write-file',
                                    capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(path.read_bytes(), b'\x80\xff')
            result = run(args=['-e', '"saved" dup 0 arg write-file say '
                              '0 arg read-file say', str(path)])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, 'saved\nsaved\n')

    def test_write_file_errors(self):
        self.bad('write-file', 'stack underflow')
        self.bad('"text" 42 write-file', 'expected string')
        self.bad('define write-file {}', 'invalid or reserved')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'keep.txt'
            path.write_bytes(b'keep this')
            for source, message in [('0 arg write-file', 'stack underflow'),
                                    ('42 0 arg write-file', 'expected string')]:
                result = run(args=['-e', source, str(path)])
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(message, result.stderr)
                self.assertEqual(path.read_bytes(), b'keep this')
            missing = Path(directory) / 'missing' / 'output.txt'
            result = run(args=['-e', '"text" 0 arg\nwrite-file', str(missing)])
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn('<command>:2:1: error: cannot open file', result.stderr)
            self.assertFalse(missing.exists())
        if os.path.exists('/dev/full'):
            # Exercise both buffered close failure and a larger direct write.
            for source in ['"x"', '"x" 14 { dup concat } times']:
                result = run(args=['-e', source + ' 0 arg\nwrite-file', '/dev/full'])
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertRegex(result.stderr, r'<command>:2:1: error: cannot (write|close) file')

    def test_try_write_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'output 猫.txt'
            for content in [b'long initial content\r\n', '猫'.encode('utf-8'), b'', b'\x80\xff']:
                with self.subTest(content=content):
                    result = subprocess.run(
                        [BINARY, '-e', '0 arg dup 1 arg try-write-file say print',
                         content, str(path)], capture_output=True, timeout=10)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, b'true\n' + content)
                    self.assertEqual(result.stderr, b'')
                    self.assertEqual(path.read_bytes(), content)

    def test_try_write_file_failures(self):
        self.bad('try-write-file', 'stack underflow')
        self.bad('"text" 42 try-write-file', 'expected string')
        self.bad('define try-write-file {}', 'invalid or reserved')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'keep.txt'
            path.write_bytes(b'keep this')
            for source, message in [('0 arg try-write-file', 'stack underflow'),
                                    ('42 0 arg try-write-file', 'expected string')]:
                result = run(args=['-e', source, str(path)])
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(message, result.stderr)
                self.assertEqual(path.read_bytes(), b'keep this')
            missing = Path(directory) / 'missing' / 'output.txt'
            cases = [(str(missing), '"text"'), (directory, '"text"')]
            if os.path.exists('/dev/full'):
                # Exercise both buffered close failure and a larger direct write.
                cases += [('/dev/full', '"x"'), ('/dev/full', '"x" 14 { dup concat } times')]
            for target, source in cases:
                with self.subTest(target=target, source=source):
                    result = run(args=['-e', source + ' 0 arg try-write-file say '
                                       '"after" 1 arg write-file .s', target, str(path)])
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, 'false\n\n')
                    self.assertEqual(result.stderr, '')
                    self.assertEqual(path.read_bytes(), b'after')
            self.assertFalse(missing.exists())

    def test_append_file(self):
        with tempfile.TemporaryDirectory() as directory:
            for word in ['append-file', 'try-append-file']:
                path = Path(directory) / (word + ' 猫.txt')
                expected = b''
                for content in [b'', b'first\r\n', '猫\n'.encode(), b'', b'\x80\xff']:
                    with self.subTest(word=word, content=content):
                        result = subprocess.run(
                            [BINARY, '-e', f'99 0 arg dup 1 arg {word} '
                             + ('say ' if word.startswith('try-') else '') + 'print say',
                             content, str(path)], capture_output=True, timeout=10)
                        self.assertEqual(result.returncode, 0, result.stderr)
                        flag = b'true\n' if word.startswith('try-') else b''
                        self.assertEqual(result.stdout, flag + content + b'99\n')
                        self.assertEqual(result.stderr, b'')
                        expected += content
                        self.assertEqual(path.read_bytes(), expected)
                # Appending does not read or validate the existing file's contents.
                prefix = b'\x00\xff' + b'x' * (1024 * 1024)
                path.write_bytes(prefix)
                result = run(args=['-e', f'"tail" 0 arg {word}', str(path)])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, '')
                self.assertEqual(result.stderr, '')
                self.assertEqual(path.read_bytes(), prefix + b'tail')

    def test_append_file_errors(self):
        for word in ['append-file', 'try-append-file']:
            self.bad(word, 'stack underflow')
            self.bad(f'"text" 42 {word}', 'expected string')
            self.bad(f'define {word} {{}}', 'invalid or reserved')
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'keep.txt'
                path.write_bytes(b'keep this')
                missing = Path(directory) / 'new.txt'
                for target in [path, missing]:
                    for source, message in [('0 arg', 'stack underflow'),
                                            ('42 0 arg', 'expected string')]:
                        result = run(args=['-e', f'{source}\n{word}', str(target)])
                        self.assertEqual(result.returncode, 1, result.stderr)
                        self.assertIn(f'<command>:2:1: error: {message}', result.stderr)
                        self.assertEqual(path.read_bytes(), b'keep this')
                        self.assertFalse(missing.exists())
                cases = [(str(Path(directory) / 'missing' / 'out.txt'), '"text"', 'open'),
                         (directory, '"text"', 'open')]
                if os.path.exists('/dev/full'):
                    cases += [('/dev/full', '"x"', '(write|close)'),
                              ('/dev/full', '"x" 14 { dup concat } times', '(write|close)')]
                for target, source, operation in cases:
                    with self.subTest(word=word, target=target, source=source):
                        result = run(args=['-e', f'{source} 0 arg\n{word} .s "after" say', target])
                        if word.startswith('try-'):
                            self.assertEqual(result.returncode, 0, result.stderr)
                            self.assertEqual(result.stdout, 'false\nafter\n')
                            self.assertEqual(result.stderr, '')
                        else:
                            self.assertEqual(result.returncode, 1, result.stderr)
                            self.assertEqual(result.stdout, '')
                            self.assertRegex(result.stderr,
                                             rf'<command>:2:1: error: cannot {operation} file')

    def test_append_line_example(self):
        example = str(ROOT / 'examples' / 'append-line.ktn')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'events.log'
            expected = b''
            for message in ['started', '', '猫', 'two\nlines']:
                result = run(args=[example, str(path), message])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, '')
                self.assertEqual(result.stderr, '')
                expected += message.encode() + b'\n'
                self.assertEqual(path.read_bytes(), expected)
            path.write_bytes(b'unterminated')
            result = run(args=[example, str(path), 'suffix'])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(path.read_bytes(), b'unterminatedsuffix\n')

    def test_save_or_print_example(self):
        example = str(ROOT / 'examples' / 'save-or-print.ktn')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'output.txt'
            for content in ['', 'hello\n', '猫']:
                for target, expected in [(str(path), ''), (directory, content)]:
                    with self.subTest(content=content, target=target):
                        result = run(args=[example, target, content])
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(result.stdout, expected)
                        self.assertEqual(result.stderr, '')
                        self.assertEqual(path.read_bytes(), content.encode('utf-8'))

    def test_copy_example(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source.txt'
            target = Path(directory) / 'target.txt'
            example = str(ROOT / 'examples' / 'copy.ktn')
            for content in [b'', b'hello\r\n', b'\x80\xff', b'x' * (1024 * 1024)]:
                source.write_bytes(content)
                for destination in [target, source]:
                    result = run(args=[example, str(source), str(destination)])
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, '')
                    self.assertEqual(destination.read_bytes(), content)
                    self.assertEqual(source.read_bytes(), content)
            source.write_bytes(b'invalid\x00input')
            target.write_bytes(b'keep this')
            result = run(args=[example, str(source), str(target)])
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn('NUL byte in file', result.stderr)
            self.assertEqual(target.read_bytes(), b'keep this')


if __name__ == '__main__':
    unittest.main(verbosity=2)
