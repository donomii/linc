"""Shared fold conformance cases, including a deterministic independent oracle."""
import random


def valid_cases():
    return [
        ('99 0 1 2 3 3 pack {+} fold say say', '6\n99\n'),
        ('100 10 20 3 3 pack {-} fold say', '67\n'),
        ('"" "red" "blue" 2 pack {concat} fold say', 'redblue\n'),
        ('false false true false 3 pack {or} fold say', 'true\n'),
        ('true "last" 42 2 pack {swap drop} fold say', '42\n'),
        ('99 0 0 pack {"not called" fail} fold + say', '99\n'),
        ('{42} 0 pack {"not called" fail} fold call say', '42\n'),
        ('0 pack 1 2 2 pack {1 pack array-concat} fold {say} each', '1\n2\n'),
        ('0 1 1 pack {drop drop {42}} fold call say', '42\n'),
        ('1 2 2 pack dup 0 swap {+} fold say {say} each', '3\n1\n2\n'),
        ('0 1 2 2 pack 3 4 2 pack 2 pack {0 swap {+} fold +} fold say', '10\n'),
        ('99 1 2 2 pack 3 4 2 pack 2 pack {0 swap {+} fold} map {say} each say', '3\n7\n99\n'),
        ('0 1 2 2 pack {1 pack {2 *} map 0 array-at +} fold say', '6\n'),
        ('99 0 1 1 pack {.s +} fold say say', '0 1\n1\n99\n'),
        ('define add {+} 0 1 2 2 pack {add} fold say', '3\n'),
        ('4095 {1} times 4095 pack 0 swap {+} fold say', '4095\n'),
    ]


def error_cases():
    cases = [
        ('fold', 'stack underflow'), ('{} fold', 'stack underflow'),
        ('0 pack {} fold', 'stack underflow'),
        ('0 0 pack true fold', 'expected quotation'),
        ('0 false {} fold', 'expected array'),
        ('0 1 1 pack {} fold', 'fold quotation must leave exactly one value'),
        ('0 1 1 pack {drop drop} fold', 'fold quotation must leave exactly one value'),
        ('0 1 1 pack {dup} fold', 'fold quotation must leave exactly one value'),
        ('99 0 1 1 pack {3 pack} fold', 'pack count exceeds available stack values'),
        ('9223372036854775807 1 1 pack {+} fold', 'integer overflow'),
        ('define fold {}', 'invalid or reserved definition name'),
        ('define recurse {0 1 1 pack {drop drop recurse} fold} recurse', 'call depth limit exceeded'),
        # Without the per-element tick this fits the budget; with it, it must fail.
        ('4095 {1} times 4095 pack 140 {dup 0 swap {drop} fold drop} times drop',
         'execution step limit exceeded'),
    ]
    for body in ('drop drop drop', '{drop drop drop} call', 'drop {drop drop} dip',
                 'drop drop 1 1 pack {drop drop} each'):
        cases.append((f'99 0 1 1 pack {{{body}}} fold', 'stack underflow'))
    return cases


def generated_cases(count=50):
    rng = random.Random(1259)
    for _ in range(count):
        values = [rng.randrange(-20, 21) for _ in range(rng.randrange(20))]
        initial = rng.randrange(-100, 101)
        expected = initial
        for value in values:
            expected = expected * 2 + value
        array = ' '.join(map(str, values)) + f' {len(values)} pack'
        yield f'{initial} {array} {{swap 2 * +}} fold say', f'{expected}\n'
