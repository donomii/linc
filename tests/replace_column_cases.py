"""Shared byte-oriented cases for the replace-column command-line example."""


def cases():
    yield ['1', 'new'], b'red,old\nblue,old', b'red,new\nblue,new\n', None
    yield ['0', 'x'], b'\na,b\n', b'x\nx,b\n', None
    yield ['1', ''], b'a,b,\nc,,d\n', b'a,,\nc,,d\n', None
    yield ['0', 'x,y'], b'a,b\n', b'x,y,b\n', None
    yield ['1', 'x\ny'], b'a,b\n', b'a,x\ny\n', None
    yield ['1', b'\xff'], b'\xfe,old,\r\n', b'\xfe,\xff,\r\n', None
    yield ['0', 'x'], b'', b'', None
    yield ['1', 'x'], b'a,b\nshort\na,b\n', b'a,x\n', 'array index out of range'
    yield ['0', 'x'], b'a,b\nbad\0row\n', b'x,b\n', 'NUL byte in line'
    yield ['-1', 'x'], b'', b'', 'column index must be nonnegative'
    yield ['bad', 'x'], b'', b'', 'invalid integer string'
    for args in ([], ['0'], ['0', 'x', 'extra']):
        yield args, b'a,b\n', b'', 'usage: replace-column INDEX VALUE'
