"""Shared immutable-array conformance vectors and a Python oracle."""
import random


def valid_cases():
    return [
        ('99 10 20 30 3 pack dup 1 77 array-set unpack .s '
         'drop drop drop unpack .s', '99 <array> 10 77 30\n99 10 20 30\n'),
        ('"old" 1 pack 0 true array-set unpack say', 'true\n'),
        ('1 2 2 pack 1 "new" array-set unpack say say', 'new\n1\n'),
        ('0 1 pack 0 {42} array-set 0 array-at call say', '42\n'),
        ('0 1 pack dup 0 rot array-set 0 array-at 0 array-at say', '0\n'),
        ('1 2 2 pack 3 4 2 pack 2 pack {0 99 array-set} map '
         '{unpack say say} each', '2\n99\n4\n99\n'),
        ('4093 {0} times 1 1 pack 0 7 array-set 0 array-at say', '7\n'),
        ('4095 {0} times 4095 pack 4094 42 array-set '
         'dup array-length say dup 0 array-at say 4094 array-at say', '4095\n0\n42\n'),
        ('0 1 pack 10000 {dup 0 rot array-set} times drop "done" say', 'done\n'),
        ('99 0 pack unpack say', '99\n'),
        ('10 20 30 3 pack unpack .s', '10 20 30\n'),
        ('"7,3" "," split {parse-int} map unpack - say', '4\n'),
        ('99 "cat" true {42} 7 1 pack 4 pack dup unpack '
         '0 array-at say call say say say array-length say say', '7\n42\ntrue\ncat\n4\n99\n'),
        ('1 2 2 pack dup unpack + say unpack - say', '3\n-1\n'),
        ('99 1 2 2 pack 3 4 2 pack 2 pack {unpack +} map unpack + say say', '10\n99\n'),
        ('0 1 2 2 pack 3 4 2 pack 2 pack {unpack + +} fold say', '10\n'),
        ('4095 {0} times 0 pack unpack depth say', '4095\n'),
        ('4094 {0} times 7 1 pack dup unpack say', '7\n'),
        ('1 2 2 pack {4094 {0} times} dip unpack say say', '2\n1\n'),
        ('1 2 2 pack 1 pack {4094 {0} times} dip {unpack +} map 0 array-at say', '3\n'),
        ('0 4094 {dup 1 +} times 4095 pack unpack 4095 pack '
         'dup 0 array-at say 4094 array-at say', '0\n4094\n'),
        # Unpacking copies value slots without charging per-element execution steps.
        ('4094 {0} times 4094 pack 300 {dup unpack 4094 pack drop} times '
         'array-length say', '4094\n'),
        ('0 pack array-reverse array-length say', '0\n'),
        ('99 42 1 pack array-reverse {say} each say', '42\n99\n'),
        ('1 2 3 3 pack dup array-reverse {say} each {say} each', '3\n2\n1\n1\n2\n3\n'),
        ('"cat" true {42} 7 1 pack 4 pack array-reverse '
         'dup 0 array-at 0 array-at say dup 1 array-at call say '
         'dup 2 array-at say 3 array-at say', '7\n42\ntrue\ncat\n'),
        ('"a" "b" 2 pack 1 pack {array-reverse} map 0 array-at "," join say', 'b,a\n'),
        ('4094 {0} times 0 pack dup array-reverse array-length say', '0\n'),
        ('0 4094 {dup 1 +} times 4095 pack array-reverse '
         'dup 0 array-at say 4094 array-at say', '4094\n0\n'),
        ('99 10 20 30 3 pack 1 2 array-slice {say} each say', '20\n30\n99\n'),
        ('0 pack 0 0 array-slice array-length say', '0\n'),
        ('1 2 2 pack 2 0 array-slice array-length say', '0\n'),
        ('1 2 2 pack 0 0 array-slice array-length say', '0\n'),
        ('0 pack 0 pack array-concat array-length say', '0\n'),
        ('0 pack 42 1 pack array-concat 0 pack array-concat {say} each', '42\n'),
        ('1 2 2 pack dup array-concat {say} each', '1\n2\n1\n2\n'),
        ('"cat" true 2 pack 42 1 pack array-concat {say} each', 'cat\ntrue\n42\n'),
        ('10 20 30 3 pack dup 1 1 array-slice 40 1 pack array-concat '
         '{say} each {say} each', '20\n40\n10\n20\n30\n'),
        ('{6 7 *} 1 pack 42 1 pack 1 pack array-concat 0 2 array-slice '
         'dup 0 array-at call say 1 array-at 0 array-at say', '42\n42\n'),
        ('"a" "b" 2 pack 1 pack {0 1 array-slice "c" 1 pack array-concat} map '
         '0 array-at "," join say', 'a,c\n'),
        ('4094 {1} times 4094 pack 2 1 pack array-concat '
         'dup array-length say dup 4094 array-at say 4094 1 array-slice {say} each',
         '4095\n2\n2\n'),
        # Copies share immutable references and must remain safe to release, even
        # when the arrays form a chain much deeper than the call depth limit.
        ('0 pack 10000 {1 pack 0 1 array-slice 0 pack array-concat array-reverse} times '
         'drop "done" say', 'done\n'),
    ]


def error_cases():
    cases = [
        ('array-set', 'stack underflow'),
        ('0 array-set', 'stack underflow'),
        ('0 42 array-set', 'stack underflow'),
        ('true 0 42 array-set', 'expected array'),
        ('0 pack false 42 array-set', 'expected integer'),
        ('0 pack 0 42 array-set', 'array index out of range'),
        ('1 1 pack -1 42 array-set', 'array index out of range'),
        ('1 1 pack 1 42 array-set', 'array index out of range'),
        ('1 1 pack 9223372036854775807 42 array-set', 'array index out of range'),
        ('1 1 pack -9223372036854775808 42 array-set', 'array index out of range'),
        ('0 pack 1 1 pack {drop 0 42 array-set} map', 'stack underflow'),
        ('unpack', 'stack underflow'),
        ('true unpack', 'expected array'),
        ('"array" unpack', 'expected array'),
        ('{} unpack', 'expected array'),
        ('1 unpack', 'expected array'),
        ('1 2 2 pack {4095 {0} times} dip\nunpack', 'stack overflow'),
        ('1 2 3 3 pack 1 pack {4094 {0} times} dip {unpack} map', 'stack overflow'),
        ('0 pack 1 1 pack {drop unpack} map', 'stack underflow'),
        ('0 pack 1 pack {unpack} map', 'map quotation must leave exactly one value'),
        ('1 2 2 pack 1 pack {unpack} map', 'map quotation must leave exactly one value'),
        ('array-reverse', 'stack underflow'),
        ('true array-reverse', 'expected array'),
        ('"array" array-reverse', 'expected array'),
        ('{} array-reverse', 'expected array'),
        ('1 array-reverse', 'expected array'),
        ('0 pack 1 1 pack {drop array-reverse} map', 'stack underflow'),
        ('array-slice', 'stack underflow'),
        ('0 0 array-slice', 'stack underflow'),
        ('0 pack true 0 array-slice', 'expected integer'),
        ('0 pack 0 false array-slice', 'expected integer'),
        ('"array" 0 0 array-slice', 'expected array'),
        ('array-concat', 'stack underflow'),
        ('0 pack array-concat', 'stack underflow'),
        ('0 pack 1 array-concat', 'expected array'),
        ('false 0 pack array-concat', 'expected array'),
        ('4095 {1} times 4095 pack dup array-concat', 'array exceeds 4095 element limit'),
        ('4095 {1} times 4095 pack 2 1 pack array-concat', 'array exceeds 4095 element limit'),
        ('99 1 1 pack {drop 0 0 array-slice} map', 'stack underflow'),
        ('0 pack 1 1 pack {drop 0 pack array-concat} map', 'stack underflow'),
    ]
    for start, count in [(-1, 0), (0, -1), (4, 0), (3, 1), (2, 2),
                         (9223372036854775807, 0), (0, 9223372036854775807),
                         (1, 9223372036854775807)]:
        cases.append((f'10 20 30 3 pack {start} {count} array-slice', 'array slice out of range'))
    for word in ('array-slice', 'array-concat', 'array-reverse', 'array-set', 'unpack'):
        cases.append((f'define {word} {{}}', 'invalid or reserved definition name'))
    return cases


def generated_cases(count=40):
    rng = random.Random(1129)
    for _ in range(count):
        left = [rng.randrange(-100, 101) for _ in range(rng.randrange(12))]
        right = [rng.randrange(-100, 101) for _ in range(rng.randrange(12))]
        combined = left + right
        start = rng.randrange(len(combined) + 1)
        length = rng.randrange(len(combined) - start + 1)
        def array(values):
            return ' '.join(map(str, values)) + f' {len(values)} pack'
        selected = list(reversed(combined[start:start + length]))
        update = ''
        if selected:
            index = rng.randrange(length)
            value = rng.randrange(-100, 101)
            selected[index] = value
            update = f'{index} {value} array-set '
        source = (f'{array(left)} {array(right)} array-concat '
                  f'{start} {length} array-slice array-reverse unpack {length} pack '
                  + update + '{format-int} map "," join say')
        yield source, ','.join(map(str, selected)) + '\n'


def memory_cases():
    for operation in ('dup 0 4095 array-slice', 'dup 0 pack array-concat', 'dup array-reverse', 'dup 0 true array-set'):
        yield f'4095 {{1}} times 4095 pack 2500 {{{operation} drop}} times'
