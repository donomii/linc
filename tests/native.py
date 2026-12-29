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

ROOT = Path(__file__).resolve().parent.parent
HOSTS = [str(Path(p).resolve()) for p in sys.argv[1:3]]
CC = shlex.split(sys.argv[3])
NATIVE_FLAGS = shlex.split(os.environ.get('LINC_NATIVE_CFLAGS', ''))
del sys.argv[1:4]
COMPILER = str(ROOT / 'native' / 'compile.ktn')


class NativeTests(unittest.TestCase):
    def check_program(self, source, args=(), status=0, diagnostic=None):
        if isinstance(source, str):
            source = source.encode()
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            program = directory / 'source.ktn'
            generated = directory / 'program.c'
            executable = directory / 'program'
            program.write_bytes(source)
            generated_bytes = []
            interpreted = []
            for host in HOSTS:
                result = subprocess.run([host, COMPILER, str(program), str(generated)],
                                        capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, b'')
                self.assertEqual(result.stderr, b'')
                generated_bytes.append(generated.read_bytes())
                interpreted.append(subprocess.run([host, str(program), *args],
                                                   capture_output=True, timeout=10))
            self.assertEqual(generated_bytes[0], generated_bytes[1])
            build = subprocess.run([*CC, '-std=c11', '-O2', '-Wall', '-Wextra',
                                    '-Wpedantic', '-Werror', *NATIVE_FLAGS, '-I', str(ROOT / 'native'),
                                    str(generated), '-o', str(executable)],
                                   capture_output=True, timeout=30)
            self.assertEqual(build.returncode, 0, build.stderr)
            # Native execution needs neither the source nor either interpreter.
            program.unlink()
            generated.unlink()
            env = dict(os.environ, PATH='')
            native = subprocess.run([str(executable), *args], cwd=directory, env=env,
                                    capture_output=True, timeout=10)
            self.assertEqual(native.returncode, status, native.stderr)
            for result in interpreted:
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertEqual(native.stdout, result.stdout)
                if diagnostic:
                    self.assertIn(diagnostic.encode(), native.stderr)
                    self.assertIn(diagnostic.encode(), result.stderr)
                else:
                    self.assertEqual(native.stderr, result.stderr)
            if status:
                self.assertRegex(native.stderr, rb'<native>:instruction \d+: error:')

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

    def test_malformed_strings_preserve_output(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'input.ktn'
            output = Path(directory) / 'output.c'
            for program, diagnostic in [
                (b'42 say "missing end', b'unterminated string'),
                (b'"trailing\\', b'unterminated string'),
                (b'"bad\\q"', b'unknown string escape'),
                (b'"bad\\0"', b'unknown string escape'),
                (b'"bad\\x41"', b'unknown string escape'),
            ]:
                with self.subTest(program=program):
                    source.write_bytes(program)
                    for host in HOSTS:
                        output.write_bytes(b'keep this')
                        result = subprocess.run([host, COMPILER, str(source), str(output)],
                                                capture_output=True, timeout=10)
                        self.assertEqual(result.returncode, 1, result.stderr)
                        self.assertIn(diagnostic, result.stderr)
                        self.assertEqual(result.stdout, b'')
                        self.assertEqual(output.read_bytes(), b'keep this')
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
                for host in HOSTS:
                    output.write_bytes(b'keep this')
                    result = subprocess.run([host, COMPILER, str(source), str(output)],
                                            capture_output=True, timeout=10)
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

    def test_rejected_input_preserves_output(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'input.ktn'
            output = Path(directory) / 'output.c'
            for program in ['unknown', '{ 42 } call', 'define x { 1 } x',
                            '9223372036854775808', '1;system(0)', 'read-file']:
                source.write_text(program)
                for host in HOSTS:
                    output.write_bytes(b'keep this')
                    result = subprocess.run([host, COMPILER, str(source), str(output)],
                                            capture_output=True, timeout=10)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn(b'unsupported native token:', result.stderr)
                    self.assertEqual(result.stdout, b'')
                    self.assertEqual(output.read_bytes(), b'keep this')
            # The current bootstrap stage must not pretend to compile itself.
            for host in HOSTS:
                result = subprocess.run([host, COMPILER, COMPILER, str(output)],
                                        capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 1)
                self.assertIn(b'unsupported native token: define', result.stderr)


if __name__ == '__main__':
    unittest.main(verbosity=2)
