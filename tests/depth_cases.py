"""Shared visible-stack depth cases for the interpreters and native runtime."""

VALID = [
    ('depth say 10 true "x" {} 0 pack depth say .s', '0\n5\n10 true x <quotation> <array>\n'),
    ('depth depth .s', '0 1\n'),
    ('10 20 {depth say} dip depth say .s', '1\n2\n10 20\n'),
    ('99 1 2 2 pack {drop depth} map {say} each depth say say', '0\n0\n1\n99\n'),
    ('99 1 2 2 pack {depth say drop true} filter array-length say depth say', '1\n1\n2\n1\n'),
    ('99 0 1 2 2 pack {depth say +} fold say depth say', '2\n2\n3\n1\n'),
    ('define count {depth} 99 7 1 pack {count say 1 pack {count say} each} map drop depth say',
     '1\n1\n1\n'),
    ('99 7 1 pack {1 pack {depth say} map depth say} map drop depth say', '1\n1\n1\n'),
    ('4095 {0} times depth say', '4095\n'),
]

ERRORS = [('4094 {0} times 0 0 depth', 'stack overflow')]
