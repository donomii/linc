"""Shared string/byte-array vectors and independent Python byte oracles."""
import random


def literal(data):
    return b'"' + data.replace(b'\\', b'\\\\').replace(b'"', b'\\"') + b'"'


def valid_cases():
    yield '99 "Az" string-bytes {say} each say', b'65\n122\n99\n'
    yield '"" string-bytes array-length say 0 pack bytes-string byte-length say', b'0\n0\n'
    yield '65 10 255 3 pack bytes-string print', b'A\n\xff'
    yield '65 66 2 pack dup bytes-string print {say} each', b'AB65\n66\n'
    yield '"cat" dup string-bytes {1 +} map bytes-string say say', b'dbu\ncat\n'
    yield '"Hello!" string-bytes {dup 65 >= swap 90 <= and} filter bytes-string print', b'H'
    yield '"a" "z" 2 pack {string-bytes {1 +} map bytes-string} map "" join print', b'b{'
    yield '"A" string-bytes "B" string-bytes array-concat bytes-string print', b'AB'
    yield ('"x" 12 {dup concat} times 0 4095 byte-slice string-bytes '
           'dup array-length say bytes-string dup byte-length say 4094 byte-at say'), b'4095\n4095\n120\n'
    yield '4095 {0} times "x" string-bytes array-length say', b'1\n'
    yield '4095 {0} times 0 pack bytes-string byte-length say', b'0\n'
    data = bytes(range(1, 256))
    yield literal(data) + b' string-bytes {say} each', b''.join(f'{b}\n'.encode() for b in data)
    yield literal(data) + b' string-bytes bytes-string print', data
    yield (' '.join(map(str, data)) + ' 255 pack bytes-string print'), data


def error_cases():
    for word, bad_values, diagnostic in [
        ('string-bytes', ['42', 'false', '0 pack', '{}'], 'expected string'),
        ('bytes-string', ['42', 'false', '"bytes"', '{}'], 'expected array'),
    ]:
        yield word, 'stack underflow'
        for value in bad_values:
            yield f'{value} {word}', diagnostic
    for value in ['true', '"65"', '{}', '0 pack']:
        yield f'65 {value} 2 pack bytes-string', 'bytes-string requires integer elements'
    for value in [0, -1, 256, -9223372036854775808, 9223372036854775807]:
        yield f'65 {value} 2 pack bytes-string', 'bytes-string byte must be in 1..255'
    yield '0 false 2 pack bytes-string', 'bytes-string byte must be in 1..255'
    yield 'false 0 2 pack bytes-string', 'bytes-string requires integer elements'
    yield '"x" 12 {dup concat} times string-bytes', 'string-bytes exceeds 4095 element limit'
    yield '"hidden" 1 1 pack {drop string-bytes} map', 'stack underflow'
    yield '0 pack 1 1 pack {drop bytes-string} map', 'stack underflow'


def generated_cases(count=24):
    rng = random.Random(202612291429)
    for _ in range(count):
        data = bytes(rng.randrange(1, 256) for _ in range(rng.randrange(80)))
        yield literal(data) + b' string-bytes {17 + 1 - 255 % 1 +} map bytes-string print', \
            bytes((b + 16) % 255 + 1 for b in data)


def memory_cases():
    yield '"x" 12 {dup concat} times 0 4095 byte-slice 2500 {dup string-bytes drop} times'
    yield '4095 {65} times 4095 pack 40000 {dup bytes-string drop} times'
