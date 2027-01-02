#!/usr/bin/env python3
"""Bootstrap compiler tests: both hosts emit identical C; native programs agree."""
import os
from pathlib import Path
import random
import shlex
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

ROOT = Path(__file__).resolve().parent.parent
HOSTS = [str(Path(p).resolve()) for p in sys.argv[1:3]]
CC = shlex.split(sys.argv[3])
NATIVE_FLAGS = shlex.split(os.environ.get('LINC_NATIVE_CFLAGS', ''))
del sys.argv[1:4]
COMPILER = str(ROOT / 'native' / 'compile.ktn')
NATIVE_COMPILER = os.environ.get('LINC_NATIVE_COMPILER')
COMPILER_HOSTS = HOSTS + ([str(Path(NATIVE_COMPILER).resolve())] if NATIVE_COMPILER else [])


def compile_source(host, source, output):
    command = [host, COMPILER] if host in HOSTS else [host]
    env = None if host in HOSTS else dict(os.environ, PATH='')
    return subprocess.run([*command, str(source), str(output)],
                          env=env, capture_output=True, timeout=10)


class NativeTests(unittest.TestCase):
    def test_compiler_argument_count(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'input.ktn'
            output = Path(directory) / 'output.c'
            missing = Path(directory) / 'missing'
            source.write_bytes(b'42 say')
            for args in [[], [str(source)], [str(missing)],
                         [str(source), str(output), 'extra'],
                         [str(missing), str(output), 'extra'],
                         [str(source), str(missing), 'extra']]:
                for host in COMPILER_HOSTS:
                    with self.subTest(host=host, args=args):
                        output.write_bytes(b'keep this')
                        command = [host, COMPILER] if host in HOSTS else [host]
                        env = None if host in HOSTS else dict(os.environ, PATH='')
                        result = subprocess.run([*command, *args], env=env,
                                                capture_output=True, timeout=10)
                        self.assertEqual(result.returncode, 1, result.stderr)
                        self.assertIn(b'usage: linc-compiler INPUT OUTPUT', result.stderr)
                        self.assertEqual(result.stdout, b'')
                        self.assertEqual(source.read_bytes(), b'42 say')
                        self.assertEqual(output.read_bytes(), b'keep this')
                        self.assertFalse(missing.exists())

    def check_program(self, source, args=(), status=0, diagnostic=None,
                      files=None, expected_files=None, descriptor_limit=None, expected_stdout=None,
                      stdin_data=None, stdin_error=False, network_case=None, prompt=False, stdout_error=False):
        if isinstance(source, str):
            source = source.encode()

        def run_runtime(command, **options):
            if descriptor_limit:
                # A preexec_fn can deadlock after fork when the loopback fixture
                # has a server thread. Set limits in a fresh process, then exec
                # the tested runtime with the same argv and empty native PATH.
                command = [sys.executable, '-c',
                           'import os, resource, sys\n'
                           'limit = int(sys.argv[1])\n'
                           'resource.setrlimit(resource.RLIMIT_NOFILE, (limit, limit))\n'
                           'os.execv(sys.argv[2], sys.argv[2:])',
                           str(descriptor_limit), *command]
            def runner(command, **options):
                if prompt:
                    return run_prompt(command, **options)
                if stdout_error:
                    return run_output_failure(command, **options)
                return run_input(command, stdin_data, stdin_error, **options)
            if network_case is not None:
                return run_network(command, network_case, runner=runner, **options)
            return runner(command, **options)

        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            program = directory / 'source.ktn'
            generated = directory / 'program.c'
            executable = directory / 'program'
            program.write_bytes(source)
            generated_bytes = []
            interpreted = []
            run_dirs = [directory / name for name in ('c-run', 'rust-run', 'native-run')]
            for run_dir in run_dirs:
                run_dir.mkdir()
                for name, contents in (files or {}).items():
                    path = run_dir / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(contents)
            for host in COMPILER_HOSTS:
                result = compile_source(host, program, generated)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, b'')
                self.assertEqual(result.stderr, b'')
                generated_bytes.append(generated.read_bytes())
            for host, run_dir in zip(HOSTS, run_dirs):
                interpreted.append(run_runtime([host, str(program), *args],
                                               cwd=run_dir, capture_output=True, timeout=10))
            for output in generated_bytes[1:]:
                self.assertEqual(generated_bytes[0], output)
            build = subprocess.run([*CC, '-std=c11', '-O2', '-Wall', '-Wextra',
                                    '-Wpedantic', '-Werror', *NATIVE_FLAGS, '-I', str(ROOT / 'native'),
                                    str(generated), '-o', str(executable)],
                                   capture_output=True, timeout=30)
            self.assertEqual(build.returncode, 0, build.stderr)
            # Native execution needs neither the source nor either interpreter.
            program.unlink()
            generated.unlink()
            env = dict(os.environ, PATH='')
            native = run_runtime([str(executable), *args], cwd=run_dirs[-1], env=env,
                                 capture_output=True, timeout=10)
            self.assertEqual(native.returncode, status, native.stderr)
            if expected_stdout is not None:
                self.assertEqual(native.stdout, expected_stdout.encode() if isinstance(expected_stdout, str)
                                 else expected_stdout)
            for result in interpreted:
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertEqual(native.stdout, result.stdout)
                if diagnostic:
                    self.assertIn(diagnostic.encode(), native.stderr)
                    self.assertIn(diagnostic.encode(), result.stderr)
                else:
                    self.assertEqual(native.stderr, result.stderr)
            snapshots = [{str(path.relative_to(run_dir)): path.read_bytes()
                          for path in run_dir.rglob('*') if path.is_file()}
                         for run_dir in run_dirs]
            self.assertEqual(snapshots[0], snapshots[-1])
            self.assertEqual(snapshots[1], snapshots[-1])
            if expected_files is not None:
                self.assertEqual(snapshots[-1], expected_files)
            if status:
                self.assertRegex(native.stderr, rb'<native>:instruction \d+: error:')

    def test_flush(self):
        for source, expected in FLUSH_CASES:
            self.check_program(source, expected_stdout=expected)
        self.check_program((ROOT / 'examples' / 'prompt.ktn').read_bytes(),
                           prompt=True, expected_stdout=b'Name? Hello, Linc\n')

    @unittest.skipUnless(Path('/dev/full').exists(), 'requires /dev/full')
    def test_flush_failure_stops_execution(self):
        for text in ('"x"', '"x" 16 {dup concat} times'):
            self.check_program(text + ' print\nflush\n"touched" "marker" write-file',
                               stdout_error=True, status=1, diagnostic='cannot write standard output',
                               expected_files={})

    def test_depth(self):
        for source, expected in depth_valid:
            self.check_program(source, expected_stdout=expected)
        for source, diagnostic in depth_errors:
            self.check_program(source, status=1, diagnostic=diagnostic)

    def test_byte_array_conversions(self):
        for source, expected in [*byte_array_valid(), *byte_array_generated(12)]:
            with self.subTest(source=source):
                self.check_program(source, expected_stdout=expected)
        for source, diagnostic in byte_array_errors():
            with self.subTest(source=source):
                self.check_program(source, status=1, diagnostic=diagnostic)
        for source in byte_array_memory():
            self.check_program(source, status=1, diagnostic='memory limit exceeded')
        self.check_program((ROOT / 'examples' / 'ascii-upper.ktn').read_bytes(),
                           args=[b'Hello, z!\n\xff\xc3\xa9'], expected_stdout=b'HELLO, Z!\n\xff\xc3\xa9')
        # A rejected conversion must not reach the following file write.
        self.check_program('"before" "out" write-file 65 0 2 pack bytes-string "out" write-file',
                           status=1, diagnostic='bytes-string byte must be in 1..255',
                           expected_files={'out': b'before'})

    def test_tcp_requests(self):
        for case in tcp_cases():
            with self.subTest(case=case.name):
                self.check_program(case.source, args=case.args, network_case=case,
                                   expected_stdout=case.expected,
                                   status=int(case.diagnostic is not None), diagnostic=case.diagnostic,
                                   descriptor_limit=32 if case.requests > 1 else None)
        for source, diagnostic in tcp_errors():
            with self.subTest(source=source):
                self.check_program(source, status=1, diagnostic=diagnostic)
        self.check_program(' '.join(invalid_hosts()), expected_stdout=b'false\n0\n' * 8)

    def test_fold(self):
        for source, expected in [*fold_valid(), *fold_generated(12)]:
            with self.subTest(source=source):
                self.check_program(source, expected_stdout=expected)
        for source, diagnostic in fold_errors():
            if source == 'define fold {}':
                continue  # Reserved-name rejection is checked by the compiler tests.
            with self.subTest(source=source):
                self.check_program(source, status=1, diagnostic=diagnostic)
        self.check_program('0 1 2 2 pack {dup format-int "out" append-file drop drop} fold',
                           status=1, diagnostic='fold quotation must leave exactly one value',
                           expected_files={'out': b'1'})
        for data, expected, diagnostic in [(b'10,-3,5\n2,4', b'12\n6\n', None),
                                           (b'', b'', None),
                                           (b'1,2\nbad', b'3\n', 'invalid integer string')]:
            self.check_program((ROOT / 'examples' / 'sum-rows.ktn').read_bytes(),
                               stdin_data=data, expected_stdout=expected,
                               status=int(diagnostic is not None), diagnostic=diagnostic)

    def test_replace_column_example(self):
        for args, data, expected, diagnostic in replace_column_cases():
            with self.subTest(args=args, data=data):
                self.check_program((ROOT / 'examples' / 'replace-column.ktn').read_bytes(),
                                   args=args, stdin_data=data, expected_stdout=expected,
                                   status=int(diagnostic is not None), diagnostic=diagnostic)

    def test_standard_input_lines(self):
        for source, data, expected, diagnostic in stdin_cases():
            with self.subTest(source=source, input_length=len(data)):
                self.check_program(source, stdin_data=data, expected_stdout=expected,
                                   status=int(diagnostic is not None), diagnostic=diagnostic)
        self.check_program((ROOT / 'examples' / 'number-lines.ktn').read_bytes(),
                           stdin_data=b'red\n\nblue', expected_stdout=b'1: red\n2: \n3: blue\n')

    @unittest.skipUnless(sys.platform.startswith('linux'), 'directory stdin needs Linux')
    def test_standard_input_read_error(self):
        self.check_program('read-line', stdin_error=True, status=1,
                           diagnostic='cannot read standard input', expected_stdout=b'')

    def test_array_slicing_and_concatenation(self):
        for source, expected in [*valid_cases(), *generated_cases(12)]:
            with self.subTest(source=source):
                self.check_program(source, expected_stdout=expected)
        for source, message in error_cases():
            if source.startswith('define '):
                continue  # Compiler rejects reserved names before code generation.
            with self.subTest(source=source):
                self.check_program(source, status=1, diagnostic=message)
        for source in memory_cases():
            self.check_program(source, status=1, diagnostic='memory limit exceeded')
        self.check_program((ROOT / 'examples' / 'select-fields.ktn').read_bytes(),
                           ['red,green', 'blue,gold', '1', '2'], expected_stdout='green,blue\n')

    def test_native_vocabulary(self):
        self.check_program('// comment\r\n\t+00042 say -9223372036854775808 say '
                           '9223372036854775807 say -0 say//adjacent comment\n'
                           '1 2 swap .s over .s rot .s drop dup .s')
        self.check_program('true false and say true false or not say '
                           '2 3 < say 2 3 <= say 3 2 > say 3 2 >= say '
                           '1 true = say true true = say 1 2 != say')
        self.check_program('arg-count say 0 arg dup print byte-length say '
                           '1 arg try-parse-int .s drop drop 2 arg parse-int say '
                           '0 arg 0 arg = say', [b'\xff', 'bad', '-9223372036854775808'])
        self.check_program((ROOT / 'examples' / 'native-sum.ktn').read_bytes(), ['10', '-3'])
        self.check_program(' // no instructions')

    def test_string_literals_and_lexer(self):
        self.check_program(r'"" byte-length say "hello // world"say '
                           r'"\"\\\n\r\t" print "123"parse-int say '
                           r'"cat""cat"= say "cat""dog"!= say '
                           r'1"two"say say "{}"say')
        self.check_program(b'\v\f"line one\nline two\r\n"say\v\f'
                           b'// "unterminated ignored \\q\n"ok"say// EOF')
        # Every supported byte survives C source generation, including bytes that
        # are not UTF-8, control bytes, and C's quote/backslash/trigraph syntax.
        data = bytes(range(1, 256)) + b'??/??=\\x123";exit(7);//'
        literal = b'"' + data.replace(b'\\', b'\\\\').replace(b'"', b'\\"') + b'"'
        self.check_program(literal + b'dup print byte-length say')
        self.check_program(' ' * 5000 + '42 say' + '// trailing comment' * 300)
        self.check_program((ROOT / 'examples' / 'native-greeting.ktn').read_bytes(), ['Linc'])
        self.check_program('"before"say "error %s // literal"fail',
                           status=1, diagnostic='error %s // literal')

    def test_chunked_string_literals(self):
        # Exercise both sides of the encoder's 256-byte chunk boundary and C's
        # 4095-byte minimum string-literal limit. Long data formerly exhausted
        # the compiler arena by retaining every growing escaped prefix. The 10 KiB
        # case also exceeded the step budget before list-text used array-reverse;
        # 11008 bytes (43 chunks) required unpacking each fragment-list link.
        alphabet = bytes(range(1, 256)) + b'??/??=";exit(7);//'
        for size in (255, 256, 257, 511, 512, 513, 4095, 4096, 8192, 10240, 11008):
            data = (alphabet * (size // len(alphabet) + 1))[:size]
            literal = b'"' + data.replace(b'\\', b'\\\\').replace(b'"', b'\\"') + b'"'
            with self.subTest(size=size):
                self.check_program(literal + b'dup print byte-length say',
                                   expected_stdout=data + str(size).encode() + b'\n')
        # Escapes count as one decoded byte, even when their source spelling
        # straddles a chunk boundary; decoding must not reinterpret raw slashes.
        source = b'"' + b'x' * 255 + b'\\n\\r\\t\\"\\\\' + b'y' * 252 + b'\\n"'
        data = b'x' * 255 + b'\n\r\t"\\' + b'y' * 252 + b'\n'
        self.check_program(source + b'print', expected_stdout=data)
        # Static storage must survive repeated calls and nested quotation scopes.
        literal = b'"' + b'z' * 4096 + b'"'
        self.check_program(b'define saved {' + literal + b'} saved dup 2 {saved = say saved} times '
                           b'{"inner" print}call byte-length say byte-length say',
                           expected_stdout=b'true\ntrue\ninner4096\n4096\n')

    def test_embed_text_example(self):
        data = b'Hello, "Linc"!\n\\n is text; // so is this.\n\xff'
        program = b'"' + data.replace(b'\\', b'\\\\').replace(b'"', b'\\"') + b'" print\n'
        self.check_program((ROOT / 'examples' / 'embed-text.ktn').read_bytes(),
                           args=['input.txt', 'output.ktn'], files={'input.txt': data},
                           expected_files={'input.txt': data, 'output.ktn': program})
        self.check_program(program, expected_stdout=data)

    def test_native_quotations_and_control_flow(self):
        self.check_program('{} dup .s say 1 = say '
                           '{6 7 *}1 pack 0 array-at call say '
                           '10 "saved" {2 *} dip say say '
                           'true {"yes"} {"wrong" fail} if say '
                           'false {"wrong" fail} {{"nested"}call} if say '
                           '0 10 {1 +} times say 0 {"wrong" fail} times '
                           '3 {dup 0 >} {dup say 1 -} while drop '
                           '{99 false} {"wrong" fail} while say')
        self.check_program('{"{ // }"say// } ignored\n {42}call}call')
        self.check_program('0 10 { 5 { 1 + } times } times say')
        self.check_program('42 {4095 {0} times} dip say', expected_stdout='42\n')
        # A quotation can return another quotation, be shared, or live in arrays.
        self.check_program('{{1 +}} call dup 2 pack 10 swap {call} each say')
        for example, args in [('sum-squares', ['2,-3,4']), ('sum-to', ['100']),
                              ('sum-valid', ['10', 'bad', '-3']),
                              ('reverse-args', ['one', 'two', 'three'])]:
            self.check_program((ROOT / 'examples' / (example + '.ktn')).read_bytes(), args)

    def test_native_collection_combinators(self):
        for source in [
            '99 1 2 2 pack { 10 * } map { say } each say',
            '0 pack { "never" fail } map array-length say',
            '0 pack { "never" fail } filter array-length say',
            '1 true "cat" {} 4 pack {} map { say } each',
            '1 2 2 pack dup { 1 + } map { say } each { say } each',
            '1 2 2 pack 3 1 pack 2 pack { { 1 + } map } map { {say} each } each',
            '1 2 2 pack 1 pack { 0 swap { + } each } map { say } each',
            '99 1 1 pack { .s } map drop say',
            '99 3 -1 2 3 4 pack { 0 > } filter { say } each say',
            '1 2 2 pack { drop false } filter array-length say',
            'false true false true 4 pack {} filter { say } each',
            '99 1 2 2 pack 1 pack { 42 swap { 1 > } filter 0 array-at + } map '
            '{say} each say',
            '99 true 1 pack { .s } filter drop say',
            '4095 {1} times 4095 pack {2 *} map 4094 array-at say',
            '4095 {true} times 4095 pack {} filter array-length say',
        ]:
            with self.subTest(source=source):
                self.check_program(source)

    def test_native_combinator_failures(self):
        cases = [
            ('1 call', 'expected quotation'), ('call', 'stack underflow'),
            ('{} dip', 'stack underflow'), ('1 {} {} if', 'expected boolean'),
            ('true 1 {} if', 'expected quotation'),
            ('-1 {} times', 'times requires a nonnegative count'),
            ('true {} times', 'expected integer'),
            ('{} {} while', 'stack underflow'), ('{1} {} while', 'expected boolean'),
            ('{} {} =', 'quotation equality'), ('{} dup !=', 'quotation equality'),
            ('1 {} each', 'expected array'), ('0 pack 1 each', 'expected quotation'),
            ('1 1 pack {drop} map', 'map quotation must leave exactly one value'),
            ('1 1 pack {dup} map', 'map quotation must leave exactly one value'),
            ('true 1 pack {dup} filter', 'filter quotation must leave exactly one value'),
            ('true 1 pack {drop} filter', 'filter quotation must leave exactly one value'),
            ('1 1 pack {} filter', 'expected boolean'),
            ('99 1 1 pack {2 pack} map', 'pack count exceeds available stack values'),
            ('99 true 1 pack {2 pack} filter', 'pack count exceeds available stack values'),
            ('{dup call} dup call', 'call depth limit exceeded'),
            ('4097 {1} times', 'stack overflow'),
            ('0 {4096 {0} times}\ndip', 'stack overflow'),
            ('0 {0 {4095 {0} times} dip}\ndip', 'stack overflow'),
            ('0 {\n4097 {0} times\n} dip', 'stack overflow'),
            ('0 {\n1 0 /\n} dip', 'division by zero'),
            ('{true} {} while', 'execution step limit exceeded'),
            ('4095 {1} times 4095 pack 250 {{} map} times', 'execution step limit exceeded'),
            ('4095 {true} times 4095 pack 250 {{} filter} times', 'execution step limit exceeded'),
            ('4095 {1} times 4095 pack 250 {dup {drop} each} times', 'execution step limit exceeded'),
        ]
        for combinator in ('map', 'filter'):
            for body in ('drop drop', 'swap', 'over', 'rot', 'drop dup', '{drop} dip',
                         '{drop drop} call', '1 1 pack {drop drop} map'):
                cases.append((f'99 1 1 pack {{{body}}} {combinator}', 'stack underflow'))
        for source, diagnostic in cases:
            with self.subTest(source=source):
                self.check_program(source, status=1, diagnostic=diagnostic)

    def test_native_quotation_limits(self):
        self.check_program('{' * 256 + '42 say' + '}call ' * 256)
        # Literal quotation bodies do not execute until called; each iteration
        # still consumes a step even when the body is empty.
        self.check_program('999997 {} times')
        self.check_program('999998 {} times', status=1, diagnostic='execution step limit exceeded')

    def test_native_quotation_file_effects(self):
        for filename in ('present', 'missing', 'invalid'):
            self.check_program((ROOT / 'examples' / 'cat-or.ktn').read_bytes(),
                               [filename, 'fallback'], files={'present': b'contents', 'invalid': b'\0'})
        for filename in ('saved', 'missing/destination'):
            self.check_program((ROOT / 'examples' / 'save-or-print.ktn').read_bytes(),
                               [filename, 'hello'], files={'saved': b'old'})
        self.check_program((ROOT / 'examples' / 'nonempty-lines.ktn').read_bytes(),
                           ['lines', 'lines'], files={'lines': b'a\n\nb\n'},
                           expected_files={'lines': b'a\nb\n'})
        self.check_program('"first" "log" write-file 2 {"next" "log" append-file} times '
                           'true {"stop" fail} {} if', status=1, diagnostic='stop',
                           expected_files={'log': b'firstnextnext'})

    def test_native_definitions(self):
        for source in [
            '9 square say define square { dup * }',
            'define a { b } define b { 4 } a say',
            'define unused { "never" fail } define empty {} empty 42 say',
            'define return-quote {{6 7 *}} return-quote call say',
            'define even {dup 0 = {drop true} {1 - odd} if} '
            'define odd {dup 0 = {drop false} {1 - even} if} '
            '10 even say 11 odd say 0 odd say',
            'define a-b {1} define a_hb {2} define a_b {3} define a-ub {4} '
            'define _ {5} define Main {6} define main {7} '
            'a-b say a_hb say a_b say a-ub say _ say Main say main say',
            'define x// comment before body\n{42}x say',
            'define twice {2 *} 99 1 2 2 pack {twice} map {say} each say',
            'define positive {0 >} 99 -1 2 2 pack {positive} filter {say} each say',
            'define show {.s} 99 1 1 pack {show} map drop say',
            'define empty {} 499998 {empty} times',
            '1 define x {2} x + say',
        ]:
            with self.subTest(source=source):
                self.check_program(source)
        self.check_program((ROOT / 'examples' / 'factorial.ktn').read_bytes())
        self.check_program(' '.join(f'define w{i} {{{i}}}' for i in range(256)) +
                           ' w0 say w255 say')
        self.check_program('define deepest {' + '{' * 255 + '42 say' + '}call ' * 255 +
                           '} deepest')
        for source, diagnostic in [
            ('define recurse {recurse} recurse', 'call depth limit exceeded'),
            ('define a {b} define b {a} a', 'call depth limit exceeded'),
            ('define hidden {drop drop} 99 1 1 pack {hidden} map', 'stack underflow'),
            ('define hidden {2 pack} 99 1 1 pack {hidden} map',
             'pack count exceeds available stack values'),
            ('define empty {} 499999 {empty} times', 'execution step limit exceeded'),
        ]:
            with self.subTest(source=source):
                self.check_program(source, status=1, diagnostic=diagnostic)

    def test_native_definition_file_effects(self):
        self.check_program((ROOT / 'examples' / 'named-file-report.ktn').read_bytes(),
                           ['first', 'missing', 'bad', 'last'],
                           files={'first': b'abc', 'bad': b'\0', 'last': b''})

        self.check_program('"saved" write-message define write-message {"output" write-file} '
                           'read-message say define read-message {"output" read-file}',
                           expected_files={'output': b'saved'})
        self.check_program('define log {"line" "log" append-file} log '
                           'define stop {"stopped" fail} stop', status=1, diagnostic='stopped',
                           expected_files={'log': b'line'})

    def test_invalid_definitions_preserve_output(self):
        cases = [
            ('define', 'expected a word'), ('define {}', 'expected a word'),
            ('define "x" {}', 'expected a word'),
            ('define x', "expected '{'"), ('define x 3', "expected '{'"),
            ('define x }', "expected '{'"),
            ('define x {', "expected '}'"), ('define x {} }', "unexpected '}'"),
            ('define x {} define x {}', 'duplicate definition'),
            ('{ define x {} }', 'only allowed at top level'),
            ('define outer {define inner {}}', 'only allowed at top level'),
            (' '.join(f'define w{i} {{}}' for i in range(257)), 'too many definitions'),
            ('define x {' + '{' * 256 + '}' * 257, 'quotation nesting limit exceeded'),
        ]
        for name in ['define', 'true', 'false', 'dup', 'if', 'map', 'fold', 'try-append-file',
                     'byte-find-any', 'byte-skip-any', 'array-slice', 'array-concat', 'array-reverse', 'array-set', 'unpack', 'read-line',
                     'tcp-request', 'try-tcp-request', 'string-bytes', 'bytes-string', 'depth', 'flush', '0', '-x', 'x?', 'x.y', 'é', 'xé', 'x;exit(1)']:
            cases.append((f'define {name} {{}}', 'invalid or reserved definition name'))
        with tempfile.TemporaryDirectory() as directory:
            source, output = Path(directory) / 'input.ktn', Path(directory) / 'output.c'
            for program, diagnostic in cases:
                with self.subTest(program=program):
                    source.write_text('"must not execute" say ' + program)
                    for host in COMPILER_HOSTS:
                        output.write_bytes(b'keep this')
                        result = compile_source(host, source, output)
                        self.assertEqual(result.returncode, 1, result.stderr)
                        self.assertIn(diagnostic.encode(), result.stderr)
                        self.assertEqual(result.stdout, b'')
                        self.assertEqual(output.read_bytes(), b'keep this')
                        if host in HOSTS:
                            interpreted = subprocess.run([host, str(source)],
                                                         capture_output=True, timeout=10)
                            self.assertEqual(interpreted.returncode, 1, interpreted.stderr)
                            self.assertIn(diagnostic.encode(), interpreted.stderr)
                            self.assertEqual(interpreted.stdout, b'')

    def test_native_byte_set_scans(self):
        data = bytes(range(1, 256))
        for members in (b'', data, data[::2], b'\x80\xff\x80'):
            source = ' '.join(f'0 arg 1 arg {start} {word} say'
                              for start in (0, 1, 126, 127, 128, 253, 254, 255)
                              for word in ('byte-find-any', 'byte-skip-any'))
            self.check_program(source, [data, members])
        self.check_program('"" "" 0 byte-find-any say "" "" 0 byte-skip-any say '
                           '"  cat" " " 0 byte-skip-any say '
                           '"a,b;c" ",;" 0 byte-find-any say')
        for word in ('byte-find-any', 'byte-skip-any'):
            for operands, error in [('"abc" "a" -1', 'byte scan start out of range'),
                                    ('"abc" "a" 4', 'byte scan start out of range'),
                                    ('"" "" 1', 'byte scan start out of range'),
                                    ('"abc" "a" true', 'expected integer'),
                                    ('"abc" false 0', 'expected string'),
                                    ('{} "a" 0', 'expected string'),
                                    ('"a" 0', 'stack underflow')]:
                self.check_program(f'{operands} {word}', status=1, diagnostic=error)
        self.check_program('"text" read-file 130 {dup "z" 0 byte-find-any drop '
                           'dup "a" 0 byte-skip-any drop} times byte-length say',
                           files={'text': b'a' * (1024 * 1024)})
        self.check_program((ROOT / 'examples' / 'scan-fields.ktn').read_bytes(),
                           ['  alpha\tbeta\r\ngamma  '])
        # Large comments and whitespace no longer exhaust the compiler budget.
        self.check_program((' \t\v\f' * 10000) + '// ' + ('comment ' * 10000) +
                           '\n8 2 / dup say// adjacent\n2 / say')
        self.check_program('"// braces {}"say// no final newline')

    def test_native_string_operations(self):
        self.check_program('"" "" concat byte-length say '
                           '"cat" dup "s" concat say say '
                           '"kitten" dup 3 3 byte-slice say say '
                           '"cat" 3 0 byte-slice byte-length say '
                           '"" 0 0 byte-slice byte-length say '
                           '"cat" 0 byte-at say "cat" 2 byte-at say')
        self.check_program('0 arg dup 1 2 byte-slice dup print '
                           '0 byte-at say dup say "!" concat say', [b'a\xff\xfez'])
        self.check_program('0 arg 0 1 byte-slice say 0 arg 1 2 byte-slice say', ['猫'])
        self.check_program('1 format-int 2 format-int concat dup parse-int say '
                           'dup "12" = say 0 1 byte-slice say '
                           '0 format-int say -1 format-int say '
                           '-9223372036854775808 format-int dup say parse-int say '
                           '9223372036854775807 format-int dup say parse-int say')
        self.check_program((ROOT / 'examples' / 'greeting.ktn').read_bytes(), ['Linc'])
        self.check_program((ROOT / 'examples' / 'label-sum.ktn').read_bytes(), ['10', '-3'])

    def test_native_string_errors(self):
        for source, diagnostic in [
            ('"" 0 byte-at', 'byte index out of range'),
            ('"cat" -1 byte-at', 'byte index out of range'),
            ('"cat" 3 byte-at', 'byte index out of range'),
            ('"cat" 9223372036854775807 byte-at', 'byte index out of range'),
            ('"cat" -1 0 byte-slice', 'byte slice out of range'),
            ('"cat" 0 -1 byte-slice', 'byte slice out of range'),
            ('"cat" 4 0 byte-slice', 'byte slice out of range'),
            ('"cat" 2 2 byte-slice', 'byte slice out of range'),
            ('"cat" 0 9223372036854775807 byte-slice', 'byte slice out of range'),
            ('"cat" 9223372036854775807 0 byte-slice', 'byte slice out of range'),
            ('"cat" true byte-at', 'expected integer'),
            ('true 0 byte-at', 'expected string'),
            ('"cat" false 0 byte-slice', 'expected integer'),
            ('"cat" 0 false byte-slice', 'expected integer'),
            ('false 0 0 byte-slice', 'expected string'),
            ('true "cat" concat', 'expected string'),
            ('"cat" true concat', 'expected string'),
            ('true format-int', 'expected integer'),
            ('"12" format-int', 'expected integer'),
            ('concat', 'stack underflow'),
            ('0 byte-at', 'stack underflow'),
            ('0 0 byte-slice', 'stack underflow'),
            ('format-int', 'stack underflow'),
            # The diagnostic itself lives in the arena: print before freeing it.
            ('"error " 42 format-int concat fail', 'error 42'),
        ]:
            with self.subTest(source=source):
                self.check_program(source, status=1, diagnostic=diagnostic)

    def test_native_string_limits_and_lifetime(self):
        one_mib = '"x" ' + 'dup concat ' * 20
        self.check_program(one_mib + 'dup byte-length say '
                           'dup 1048575 1 byte-slice say '
                           'dup 0 1048576 byte-slice byte-length say '
                           '"" concat byte-length say')
        self.check_program(one_mib + '"x" concat', status=1,
                           diagnostic='concatenated string exceeds 1 MiB limit')
        self.check_program(one_mib + 'dup "" concat drop ' * 128,
                           status=1, diagnostic='memory limit exceeded')
        # Dropping newer allocations must leave retained copies and duplicates valid.
        self.check_program('"retained" " value" concat dup ' +
                           '123 format-int drop ' * 50 + 'say say')

    def test_native_arrays(self):
        self.check_program('99 10 "cat" true 3 pack dup array-length say '
                           'dup 0 array-at say dup 1 array-at say 2 array-at say say')
        self.check_program('0 pack dup print array-length say '
                           '0 pack 1 = say 0 pack false != say '
                           '"prefix" "text" concat 1 pack dup 1 pack '
                           '0 array-at 0 array-at say 0 array-at say')
        self.check_program('1 2 2 pack dup .s drop array-length say')
        self.check_program('0 pack ' + '1 pack ' * 400 + 'dup array-length say drop')

    def test_native_split_join(self):
        self.check_program('"red::green::blue" "::" split dup array-length say "::" join say '
                           '"a,,b," "," split dup 1 array-at byte-length say "," join say '
                           '"" "," split dup array-length say 0 array-at byte-length say '
                           '"aaaaa" "aa" split "|" join say '
                           '0 pack "," join byte-length say '
                           '"solo" 1 pack ":" join say "" "x" "" 3 pack "" join say')
        self.check_program('0 arg 1 arg split dup 0 array-at say 2 arg join say',
                           [b'a\xffb\xff\xff', b'\xff', b'\xfe'])
        self.check_program('"猫::犬" "::" split "/" join say '
                           '"saved,values" "," split dup ":" join say 1 array-at say')
        self.check_program((ROOT / 'examples' / 'replace-fields.ktn').read_bytes(),
                           ['one,,three,', ',', ' / '])

    def test_native_collection_errors(self):
        for source, diagnostic in [
            ('-1 pack', 'pack requires a nonnegative count'),
            ('1 pack', 'pack count exceeds available stack values'),
            ('1 2 3 pack', 'pack count exceeds available stack values'),
            ('9223372036854775807 pack', 'pack count exceeds available stack values'),
            ('true pack', 'expected integer'),
            ('pack', 'stack underflow'),
            ('"array" array-length', 'expected array'),
            ('0 pack -1 array-at', 'array index out of range'),
            ('0 pack 0 array-at', 'array index out of range'),
            ('42 1 pack 1 array-at', 'array index out of range'),
            ('42 1 pack 9223372036854775807 array-at', 'array index out of range'),
            ('0 pack true array-at', 'expected integer'),
            ('true 0 array-at', 'expected array'),
            ('0 array-at', 'stack underflow'),
            ('array-length', 'stack underflow'),
            ('0 pack 0 pack =', 'array equality is not supported'),
            ('0 pack dup !=', 'array equality is not supported'),
            ('0 pack 0 byte-at', 'expected string'),
            ('"text" "" split', 'split requires a nonempty delimiter'),
            ('false "," split', 'expected string'),
            ('"text" false split', 'expected string'),
            ('"," split', 'stack underflow'),
            ('"array" "," join', 'expected array'),
            ('0 pack false join', 'expected string'),
            ('1 1 pack "," join', 'join requires string elements'),
            ('"first" 0 pack 2 pack "," join', 'join requires string elements'),
            ('"," join', 'stack underflow'),
        ]:
            with self.subTest(source=source):
                self.check_program(source, status=1, diagnostic=diagnostic)

    def test_native_collection_limits(self):
        self.check_program('0 arg "," split dup array-length say "," join byte-length say',
                           [',' * 4094])
        self.check_program('0 arg "," split', [',' * 4095], status=1,
                           diagnostic='split exceeds 4095 element limit')
        half_mib = '"x" ' + 'dup concat ' * 19
        self.check_program(half_mib + 'dup 2 pack "" join byte-length say')
        self.check_program(half_mib + 'dup 2 pack "!" join', status=1,
                           diagnostic='joined string exceeds 1 MiB limit')
        one_mib = half_mib + 'dup concat '
        self.check_program('"" "" 2 pack ' + one_mib + 'join byte-length say')
        self.check_program('"" "" "" 3 pack ' + one_mib + 'join', status=1,
                           diagnostic='joined string exceeds 1 MiB limit')
        self.check_program(one_mib + '"," split dup array-length say "" join byte-length say')

    def test_native_file_effects(self):
        files = {'source.bin': b'hello\xff\n', 'target.bin': b'old contents'}
        self.check_program((ROOT / 'examples' / 'copy.ktn').read_bytes(),
                           ['source.bin', 'target.bin'], files=files,
                           expected_files={**files, 'target.bin': files['source.bin']})
        self.check_program((ROOT / 'examples' / 'copy.ktn').read_bytes(),
                           ['source.bin', 'source.bin'], files=files, expected_files=files)
        self.check_program('"empty" read-file byte-length say '
                           '"source.bin" read-file dup print "copy.bin" write-file '
                           '"" "target.bin" write-file "created" "new.bin" try-write-file say '
                           '"+end" "source.bin" append-file "!" "source.bin" try-append-file say '
                           '"" "new-empty" append-file', files={**files, 'empty': b''},
                           expected_files={'source.bin': b'hello\xff\n+end!', 'target.bin': b'',
                                           'copy.bin': files['source.bin'], 'new.bin': b'created',
                                           'empty': b'', 'new-empty': b''})
        self.check_program((ROOT / 'examples' / 'crlf-to-lf.ktn').read_bytes(), ['text', 'text'],
                           files={'text': b'one\r\n\r\ntwo\nlast\r'},
                           expected_files={'text': b'one\n\ntwo\nlast\r'})
        self.check_program((ROOT / 'examples' / 'append-line.ktn').read_bytes(), ['log', 'done'],
                           files={'log': b'start\n'}, expected_files={'log': b'start\ndone\n'})
        self.check_program('"saved" "out" write-file "stop" fail', status=1, diagnostic='stop',
                           expected_files={'out': b'saved'})

        raw_name = os.fsdecode(b'raw-\xff %s')
        self.check_program('0 arg read-file "copy" write-file', [os.fsencode(raw_name)],
                           files={raw_name: b'\xfe'}, expected_files={raw_name: b'\xfe', 'copy': b'\xfe'})

    def test_native_read_limits_and_recovery(self):
        files = {'exact': b'x' * 1048576, 'big': b'x' * 1048577,
                 'nul': b'bad\0input', 'empty': b'', 'good': b'valid', 'dir/child': b''}
        self.check_program('"exact" read-file byte-length say', files=files, expected_files=files)
        self.check_program(''.join(f'"{name}" try-read-file .s drop drop '
                                  for name in ['absent', 'big', 'nul', 'dir', 'empty', 'good']),
                           files=files, expected_files=files)
        for name, diagnostic in [('absent', 'cannot open file'), ('big', 'file exceeds'),
                                 ('nul', 'NUL byte in file'), ('dir', 'cannot read file')]:
            with self.subTest(name=name):
                self.check_program(f'"{name}" read-file "good" write-file',
                                   status=1, diagnostic=diagnostic, files=files, expected_files=files)
        # Appending never reads or validates the existing contents.
        self.check_program('"suffix" "binary" append-file', files={'binary': b'\0' + files['big']},
                           expected_files={'binary': b'\0' + files['big'] + b'suffix'})

    def test_native_file_errors(self):
        files = {'out': b'keep', 'dir/child': b''}
        for word in ['write-file', 'try-write-file', 'append-file', 'try-append-file']:
            for source in [f'123 "out" {word}', f'"contents" false {word}']:
                with self.subTest(source=source):
                    self.check_program(source, status=1, diagnostic='expected string',
                                       files=files, expected_files=files)
        for word in ['read-file', 'try-read-file']:
            self.check_program(f'false {word}', status=1, diagnostic='expected string')
        for word in ['read-file', 'try-read-file', 'write-file', 'try-write-file',
                     'append-file', 'try-append-file']:
            self.check_program(word, status=1, diagnostic='stack underflow')
        self.check_program('"x" "missing/out" try-write-file say '
                           '"x" "dir" try-write-file say "x" "dir" try-append-file say',
                           files=files, expected_files=files)
        for word in ['write-file', 'append-file']:
            self.check_program(f'"x" "dir" {word}', status=1, diagnostic='cannot open file',
                               files=files, expected_files=files)

    @unittest.skipUnless(Path('/dev/full').exists(), 'requires /dev/full')
    def test_native_buffered_write_failures(self):
        for word in ['try-write-file', 'try-append-file']:
            self.check_program(f'"x" "/dev/full" {word} say '
                               f'"x" ' + 'dup concat ' * 16 + f'"/dev/full" {word} say')
        for word in ['write-file', 'append-file']:
            # C may report a buffered close error; Rust may fail during write.
            self.check_program(f'"x" "/dev/full" {word}', status=1, diagnostic='cannot')

    def test_native_file_handles_and_retained_reads(self):
        self.check_program('"good" read-file ' +
                           '"bad" try-read-file drop drop "good" read-file drop ' * 64 +
                           '"good" read-file say say', files={'good': b'saved', 'bad': b'\0'},
                           expected_files={'good': b'saved', 'bad': b'\0'}, descriptor_limit=32)

    def test_malformed_syntax_preserves_output(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'input.ktn'
            output = Path(directory) / 'output.c'
            for program, diagnostic in [
                (b'42 say "missing end', b'unterminated string'),
                (b'"trailing\\', b'unterminated string'),
                (b'"bad\\q"', b'unknown string escape'),
                (b'"bad\\0"', b'unknown string escape'),
                (b'"bad\\x41"', b'unknown string escape'),
                (b'"' + b'x' * 256, b'unterminated string'),
                (b'"' + b'x' * 8192 + b'\\', b'unterminated string'),
                (b'"' + b'x' * 8192 + b'\\q"', b'unknown string escape'),
                (b'42 say {', b"expected '}' before end of input"),
                (b'42 say }', b"unexpected '}'"),
                (b'{' * 257 + b'}' * 257, b'quotation nesting limit exceeded'),
            ]:
                with self.subTest(program=program):
                    source.write_bytes(program)
                    for host in COMPILER_HOSTS:
                        output.write_bytes(b'keep this')
                        result = compile_source(host, source, output)
                        self.assertEqual(result.returncode, 1, result.stderr)
                        self.assertIn(diagnostic, result.stderr)
                        self.assertEqual(result.stdout, b'')
                        self.assertEqual(output.read_bytes(), b'keep this')
                        if host in HOSTS:
                            interpreted = subprocess.run([host, str(source)],
                                                         capture_output=True, timeout=10)
                            self.assertEqual(interpreted.returncode, 1)
                            self.assertIn(diagnostic, interpreted.stderr)
                            self.assertEqual(interpreted.stdout, b'')

    def test_compiler_token_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'input.ktn'
            output = Path(directory) / 'output.c'
            for count in (4000, 4001):
                source.write_text('"" ' * count)
                for host in COMPILER_HOSTS:
                    output.write_bytes(b'keep this')
                    result = compile_source(host, source, output)
                    self.assertEqual(result.returncode, int(count > 4000), result.stderr)
                    if count > 4000:
                        self.assertIn(b'native compiler exceeds 4000 token limit', result.stderr)
                        self.assertEqual(output.read_bytes(), b'keep this')
                    else:
                        self.assertEqual(output.read_bytes().count(b'n_tick();'), count)

    def test_generated_native_arithmetic(self):
        rng = random.Random(82)
        pieces = []
        for _ in range(100):
            a, b = rng.randrange(-10000, 10001), rng.randrange(1, 10001)
            for op in ['+', '-', '*', '/', '%']:
                pieces.append(f'{a} {b} {op} say')
        self.check_program('\n'.join(pieces))

    def test_native_failures(self):
        for source, args, diagnostic in [
            ('1 0 /', [], 'division by zero'),
            ('9223372036854775807 1 +', [], 'integer overflow'),
            ('-9223372036854775808 -1 %', [], 'integer overflow'),
            ('3037000500 dup *', [], 'integer overflow'),
            ('true 1 +', [], 'expected integer'),
            ('1 not', [], 'expected boolean'),
            ('swap', [], 'stack underflow'),
            ('0 arg', [], 'argument index out of range'),
            ('0 arg parse-int', ['invalid'], 'invalid integer string'),
            ('42 say 0 arg fail', ['user error %s'], 'user error %s'),
        ]:
            with self.subTest(source=source):
                self.check_program(source, args, 1, diagnostic)

    def test_integer_literal_overflow_preserves_output(self):
        tokens = ['9223372036854775808', '+9223372036854775808',
                  '-9223372036854775809', '0009223372036854775808',
                  '-0009223372036854775809', '9' * 8192]
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'input.ktn'
            output = Path(directory) / 'output.c'
            for token in tokens:
                for body in (token, '{' + token + '} drop', 'define unused {' + token + '}'):
                    source.write_text('"must not execute" say ' + body)
                    for host in COMPILER_HOSTS:
                        with self.subTest(host=host, token=token[:30], context=body[:20]):
                            output.write_bytes(b'keep this')
                            result = compile_source(host, source, output)
                            self.assertEqual(result.returncode, 1, result.stderr)
                            self.assertIn(b'integer literal out of range', result.stderr)
                            self.assertEqual(result.stdout, b'')
                            self.assertEqual(output.read_bytes(), b'keep this')
                            if host in HOSTS:
                                interpreted = subprocess.run([host, str(source)],
                                                             capture_output=True, timeout=10)
                                self.assertEqual(interpreted.returncode, 1, interpreted.stderr)
                                self.assertIn(b'integer literal out of range', interpreted.stderr)
                                self.assertEqual(interpreted.stdout, b'')

    def test_rejected_input_preserves_output(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'input.ktn'
            output = Path(directory) / 'output.c'
            for program in ['unknown', '{unknown} drop', 'define x {missing} x',
                            '9223372036854775808x', '++9223372036854775808',
                            '--1', '١', '1;system(0)']:
                source.write_text(program)
                for host in COMPILER_HOSTS:
                    output.write_bytes(b'keep this')
                    result = compile_source(host, source, output)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn(b'unsupported native token:', result.stderr)
                    self.assertEqual(result.stdout, b'')
                    self.assertEqual(output.read_bytes(), b'keep this')



if __name__ == '__main__':
    unittest.main(verbosity=2)
