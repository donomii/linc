# Linc — a Kitten-inspired language in C and Rust

A small, original implementation of a concatenative language: values go on a
stack, words transform that stack, and quotations let programs compose other
programs. Two independent interpreters implement the same language:

| Implementation | Source | Executable | Requirements |
| --- | --- | --- | --- |
| C | `kitten.c` | `kitten` | C11 compiler; POSIX sockets for networking |
| Rust | `kitten.rs` | `kitten-rs` | Current stable Rust, Unix (tested on Linux) |

Each parser and runtime lives in one source file. The Rust implementation uses
the standard library with no third-party crates and does not invoke the C
interpreter. Both run the same examples and conformance tests; new language
features should be implemented and tested in both together.

A third track, [`native/compile.ktn`](native/compile.ktn), is a **self-hosting
compiler with a C backend**, written in Linc. It produces standalone executables
with scalars, strings, arrays, quotations, definitions, control flow, file
I/O, and bounded TCP requests. `make bootstrap` builds a native compiler, has it
rebuild its own source, and checks successive stages and conformance. See
[the native bootstrap guide](native/README.md) for the exact checks and limits.
Large string literals are encoded in bounded chunks into static byte arrays; native tests
cover 11,008-byte literals, raw bytes, and escapes without raising the compiler's budgets.

This is a proof of concept toward a useful new version of Kitten. It is **not
source-compatible with upstream Kitten**: this first milestone uses postfix
operators and runtime type checks, and omits type signatures, infix syntax,
permissions/effects, modules, and native compilation of the full language.

## Build and run

```sh
make
./kitten -e '6 7 * say'
./kitten-rs -e '6 7 * say'
./kitten examples/factorial.ktn
./kitten-rs examples/factorial.ktn
printf '"hello" say\n' | ./kitten
```

Or build directly, without Make:

```sh
cc -std=c11 -O2 -Wall -Wextra -Wpedantic kitten.c -o kitten
rustc --edition=2021 -O kitten.rs -o kitten-rs
```

`make` builds both; `make kitten` and `make kitten-rs` build only one. If Rust is
installed outside your `PATH`, pass `RUSTC=/path/to/rustc` to Make. All CLI forms
and examples below also work with `kitten-rs` in place of `kitten`.

`kitten FILE` executes a file; `kitten -e PROGRAM` executes text. With no argument
or `-`, it reads standard input until EOF. This is batch input, not yet a REPL.
Use `./kitten ./-filename` for a filename beginning with `-`.

`--help` prints usage and exits successfully. If writing or flushing that output
fails, it reports an error and returns status 1, just like program output.
Invalid CLI arguments return status 2 even if printing usage also fails.

Pass program arguments after the filename, `-e PROGRAM`, or explicit `-`:

```sh
./kitten -e '"Hello, " print 0 arg say' world
./kitten examples/arguments.ktn hello "two words"
printf '0 arg say\n' | ./kitten - hello
```

`arg-count` pushes the number of program arguments, excluding the executable,
source filename, and `-e` source text. `arg` consumes a zero-based integer index
and pushes that argument as an immutable string. Without arguments the count is
zero. Empty strings and whitespace within a quoted shell argument are preserved;
arguments are never evaluated as source. Everything after the program is data,
including `--help`, `-e`, and `--`. An index outside `0 <= index < arg-count` is
a runtime error. Use explicit `-` to pass arguments to a program read from stdin.

Use `parse-int` to turn an argument or other string into a signed 64-bit integer:

```sh
./kitten -e '0 arg parse-int 2 * say' 21     # 42
./kitten examples/sum.ktn 10 -3 +5           # 12
```

Parsing requires one or more ASCII decimal digits, optionally preceded by `+`
or `-`. Leading zeroes are allowed and always mean decimal. Empty strings,
whitespace, trailing text, decimal points, base prefixes, and values outside
`-9223372036854775808` through `9223372036854775807` are runtime errors. Conversion
consumes the string and produces an integer; it never evaluates text as code.

Use `try-parse-int` when invalid input should be handled by the program. It uses
the same decimal syntax and range, but returns `integer true` on success or
`0 false` on malformed or out-of-range input, with the boolean on top. Conversion
failure does not print a diagnostic or stop execution. Test the flag to
distinguish a valid zero from a failed conversion:

```kitten
"42" try-parse-int { 2 * say } { drop "invalid number" say } if
```

`./kitten examples/sum-valid.ktn 10 invalid -3` prints `7` by skipping invalid
arguments. Stack underflow, non-string operands, and arithmetic overflow remain
runtime errors; `try-parse-int` does not catch unrelated errors.

## A small language

```kitten
// A named word composes two existing words.
define square { dup * }
12 square say                         // 144

// Quotations are immutable values, executed by combinators.
10 "saved" { 2 * } dip say say        // saved, then 20
true { "yes" } { "no" } if say       // yes
0 10 { 1 + } times say                // 10

// Recursion and forward references work.
define factorial {
    dup 1 <= { drop 1 } { dup 1 - factorial * } if
}
10 factorial say                     // 3628800
```

Values are signed 64-bit decimal integers, `true`/`false`, strings, `{ ... }`
quotations, and immutable arrays constructed with `pack`. Strings store bytes
(including UTF-8) and accept the escapes `\n`,
`\r`, `\t`, `\"`, and `\\`; strings have no embedded NUL support. `//` starts a line comment
outside strings. Separate words with whitespace; braces and quotes are delimiters.

Definitions use `define name { body }` at top level. Names start with an ASCII
letter or `_` and continue with letters, digits, `_`, or `-`. Duplicate names and
reserved names are rejected. The entire input is parsed and its definitions
registered before execution, so a later definition can be called earlier.

Stack effects below show the bottom of the consumed portion at the left; the
rightmost value is on top. Other stack values remain in place unless a quotation
changes them.

| Word | Stack effect / behavior |
| --- | --- |
| `dup` | `a -- a a` |
| `drop` | `a --` |
| `swap` | `a b -- b a` |
| `over` | `a b -- a b a` |
| `rot` | `a b c -- b c a` |
| `depth` | `-- integer`; count visible stack values before pushing the result |
| `pack` | `v0 ... vN-1 N -- array`; collect the top N values in stack order |
| `unpack` | `array -- v0 ... vN-1`; place elements on the stack in array order |
| `array-length` | `array -- integer`; number of elements |
| `array-at` | `array index -- value`; retrieve an element (zero-based) |
| `array-set` | `array index value -- array`; copy with one element replaced |
| `array-slice` | `array start count -- array`; copy a range of elements |
| `array-reverse` | `array -- array`; copy elements in reverse order |
| `array-concat` | `left right -- array`; combine two arrays in that order |
| `each` | `array quotation -- ...`; push each element and execute the quotation |
| `map` | `array quotation -- array`; transform each element with a checked `value -- value` body |
| `fold` | `initial array quotation -- result`; reduce with a checked `accumulator element -- accumulator` body |
| `filter` | `array quotation -- array`; retain elements with a checked `value -- boolean` predicate |
| `call` | `quotation -- ...`; execute quotation |
| `dip` | `a quotation -- ... a`; hide `a`, run quotation, restore `a` |
| `if` | `boolean then else -- ...`; execute one of two quotations |
| `times` | `count quotation -- ...`; repeat a nonnegative number of times |
| `while` | `condition body -- ...`; test a quotation before each body execution |
| `+ - * / %` | `integer integer -- integer` |
| `< <= > >=` | `integer integer -- boolean` |
| `= !=` | `a b -- boolean`; scalar equality, different types compare unequal |
| `not` | `boolean -- boolean` |
| `and or` | `boolean boolean -- boolean`; eager boolean operations |
| `arg-count` | `-- integer`; number of program arguments |
| `arg` | `index -- string`; retrieve a program argument (zero-based) |
| `parse-int` | `string -- integer`; parse a complete signed decimal integer |
| `try-parse-int` | `string -- integer boolean`; parse, or return `0 false` |
| `format-int` | `integer -- string`; format a signed decimal integer |
| `byte-length` | `string -- integer`; count bytes in a string |
| `byte-at` | `string index -- integer`; read a byte (zero-based, result 0–255) |
| `string-bytes` | `string -- array`; copy bytes into an array of integers (up to 4,095) |
| `bytes-string` | `array -- string`; copy integer bytes in 1–255 into a NUL-free string |
| `byte-find-any` | `string byte-set start -- index`; find a byte in the set, or `-1` |
| `byte-skip-any` | `string byte-set start -- index`; skip a run of bytes in the set |
| `byte-slice` | `string start count -- string`; copy a range of bytes |
| `concat` | `left right -- string`; concatenate two strings in that order |
| `split` | `string delimiter -- array`; split at exact nonempty byte sequences |
| `join` | `array separator -- string`; join string elements with a separator |
| `read-line` | `-- string boolean`; read one stdin line, or return `"" false` at EOF |
| `read-file` | `path -- string`; read a complete NUL-free file (up to 1 MiB) |
| `try-read-file` | `path -- string boolean`; read a file, or return `"" false` |
| `write-file` | `contents path --`; create or replace a file with a string's bytes |
| `try-write-file` | `contents path -- boolean`; write a file and report success |
| `append-file` | `contents path --`; append string bytes, creating the file if needed |
| `try-append-file` | `contents path -- boolean`; append to a file and report success |
| `tcp-request` | `request host port timeout-ms -- response`; bounded IPv4 TCP exchange |
| `try-tcp-request` | `request host port timeout-ms -- response boolean`; exchange, or `"" false` |
| `say` | `a --`; print value and newline |
| `print` | `a --`; print value without newline |
| `flush` | `--`; flush standard output or report an output error |
| `.s` | Print the visible stack from bottom to top without changing it |
| `fail` | `string --`; stop with a user-supplied error message and status 1 |

`depth` leaves existing values unchanged and pushes their count; an empty stack
produces zero. It sees the same stack as `.s`, excluding values hidden by
`map`, `filter`, or `fold` and the value saved by `dip`. Named calls and nested
combinators retain these boundaries. The result needs one free stack slot;
`depth` on a full stack is a stack-overflow error.

```kitten
10 20 depth say                       // 2; leaves 10 20
depth pack { say } each               // collects and prints those two values
99 7 1 pack { depth say } map drop    // 1; the 99 is hidden inside map
```

`dip` needs a free stack slot after its quotation finishes so it can restore the
saved value. For example, `42 {4095 {0} times} dip say` prints `42`, but changing
4095 to 4096 overflows during restoration. The interpreters report that overflow
at `dip`; errors inside its quotation retain the failing word's location.
Native programs report an instruction count instead of source coordinates.

Arithmetic uses the usual operand order: `7 3 -` is `4`. Division truncates toward
zero; remainder has the dividend's sign. Overflow and division by zero are
errors, including `INT64_MIN / -1` and `INT64_MIN % -1`. Booleans are strict:
integers are not implicitly truthy. String equality compares bytes. Comparing
two quotations or two arrays is an error; they print as `<quotation>` and
`<array>`, respectively.

`format-int` converts any signed 64-bit integer to a new immutable decimal
string. It uses a minus sign only for negative values, no leading zeroes (except
`"0"` for zero), and no whitespace or newline. It supports the full integer
range, including `-9223372036854775808`. The result can be parsed back with
`parse-int`, joined with other strings, or written to a file. Non-integers are
errors; this word does not implicitly convert booleans or other values.

```kitten
6 7 * format-int " is the answer" concat say
-2 0 42 3 pack { format-int } map "," join say   // -2,0,42
```

`examples/label-sum.ktn` formats the sum of two arguments with a label and units.
It runs under either interpreter and the native compiler's current subset:
`10 -3` produces `Total: 7 units`.

Formatted strings use arena storage until exit. Run
`./kitten examples/save-sum.ktn total.txt 10 -3 +5` to write `12` followed by
a newline to `total.txt`. With only an output path, the example writes zero.
It finishes parsing and summing before opening the destination, so invalid
integers and arithmetic overflow leave an existing file unchanged. Writing
shares `write-file`'s non-atomic create/truncate behavior.

`pack` consumes a nonnegative count and that many values immediately below it.
Element zero is the bottommost collected value; other stack values remain in
place. `0 pack` creates an empty array. Arrays may mix integers, booleans,
strings, quotations, and other arrays. There is no array literal syntax yet.

```kitten
10 "cat" true 3 pack
dup array-length say                  // 3
dup 0 array-at say                    // 10
1 array-at say                        // cat
{ 6 7 * } 1 pack 0 array-at call say   // 42 (retrieval does not execute it)
```

`array-at` requires `0 <= index < array-length`; invalid indexes are errors,
including any index into an empty array. Both array operations consume the array
operand, so use `dup` to retain it. Values retrieved from arrays retain their
types. Arrays copy value slots and share immutable strings, quotations, and
nested arrays; duplicating an array shares it. Array storage is charged to the
128 MiB arena budget and lives until exit. Arrays are limited to 4,095 elements;
`pack` also requires available stack values and a slot for the count. Mutation,
structural equality, and recursive display remain future work.

`array-set` returns a new array of the same length with the element at `index`
replaced by `value`. The index must be an integer in `0 <= index < array-length`;
negative indexes, the end index, and every index into an empty array are errors.
The replacement may be any value, including a different type, a quotation, or
an array. Quotations are stored without executing them.

```kitten
10 20 30 3 pack dup 1 99 array-set
{ say } each                         // 10, 99, 30
{ say } each                         // original remains 10, 20, 30
```

Updates copy every value slot and share immutable contents. Existing references
remain unchanged, including references to nested arrays. Each call consumes one
execution step and allocates a full array in the arena, even if the replacement
equals the old value. Repeated updates therefore copy and retain the full array
each time; the usual memory and stack limits apply.

`replace-column.ktn` uses `array-set` to edit one zero-based column in each
comma-delimited stdin row, under C, Rust, or native execution:

```sh
printf 'red,old\nblue,old\n' | ./kitten examples/replace-column.ktn 1 new
# red,new
# blue,new
```

It requires exactly an index and a replacement, validating the nonnegative
integer index before reading input. Empty fields are preserved; an empty row
has one empty field. Rows without the selected column stop processing, leaving
earlier output intact. Each processed row gets a final LF, including an
unterminated last row. Fields and replacements are literal bytes: commas and
newlines in the replacement are emitted unchanged, with no CSV quoting or
escaping. CR bytes are preserved as field data. The `read-line`, `split`, and
retained-allocation limits still apply.

`unpack` consumes an array and puts its elements on the stack in order, with the
last element on top. An empty array leaves no values. It copies value slots and
shares immutable contents, preserving types and other references to the array;
it neither flattens nested arrays nor executes quotations. It adds no count.

```kitten
10 20 30 3 pack unpack .s             // 10 20 30
"7,3" "," split { parse-int } map unpack - say   // 4
```

There must be room for every element after removing the array, including stack
slots hidden by `map`, `filter`, or `fold`; otherwise `unpack` reports stack
overflow. It cannot access hidden values and does not relax those combinators'
result-count checks. It consumes one execution step and allocates no new array
or string storage. Unlike `{} each`, it does not charge a step per element or
enter a quotation. The shared C, Rust, and native suites cover these rules.

`array-slice` copies `count` elements starting at the zero-based `start` index.
Both integers must be nonnegative, `start` may equal the array length, and
`count` must fit entirely within the remaining elements. Invalid ranges are
errors rather than silently shortened. A zero count produces an empty array,
including at the end or on an empty input.

`array-concat` creates an array containing all left-hand elements followed by
all right-hand elements. Empty arrays are supported; a combined length above
4,095 elements is an error. Both words consume their operands and produce a new
immutable array, leaving other references to the inputs unchanged. They copy
value slots and share nested arrays, strings, and quotations without executing
quotations or flattening nested arrays. Element types and order are preserved.

```kitten
10 20 30 3 pack 1 2 array-slice { say } each   // 20, then 30
10 1 pack 20 30 2 pack array-concat { say } each   // 10, 20, 30
```

These operations use arena storage until exit, including empty results, and each
consumes one execution step. Repeatedly appending one element copies the growing
array each time; this is not a mutable or amortized constant-time append. The
normal stack, array-size, and memory limits apply.

`./kitten examples/select-fields.ktn "red,green" "blue,gold" 1 2` prints
`green,blue`. It combines two comma-delimited lists and selects a range. Fields
are raw bytes, with empty fields preserved; CSV quoting is not interpreted.
The example also runs under Rust and the native compiler.

`array-reverse` consumes an array and returns a new array with its element order
reversed. Empty and single-element arrays are supported. It copies value slots,
sharing immutable nested values without flattening arrays or executing quotations;
other references to the input remain unchanged. It consumes one execution step
and allocates arena storage, including for empty results. It uses no temporary
data-stack slots, so it also works when the stack is full.

```kitten
10 20 30 3 pack array-reverse { say } each   // 30, then 20, then 10
```

`./kitten examples/reverse-args.ktn one two three` collects the arguments in an
array, reverses it, and prints `three`, `two`, and `one` on separate lines.

`each` consumes an array and a quotation, then visits elements from index zero
upward. For each element it pushes the value onto the current stack and executes
the quotation. An empty array does not execute the quotation. The body may use
values below the element, such as an accumulator, and may leave any number of
results; its stack effect is not yet checked. An empty body leaves all elements
on the stack in order. Iteration leaves the array's contents unchanged; use `dup`
before supplying the quotation to retain the array itself.

```kitten
10 20 30 3 pack { say } each          // prints 10, 20, 30
0 10 20 30 3 pack { + } each say     // 60
```

Nested `each` calls work, and successive iterations do not accumulate call
depth. Stack, call-depth, and step limits still apply. An error in the body stops
execution; earlier output and file writes are not undone. Run
`./kitten examples/total-bytes.ktn first.txt second.txt` to total file byte lengths
using an array of paths and an accumulator. It reads the complete files and
shares the reader's size and NUL-free restrictions; no arguments prints zero.

`map` consumes an array and a quotation and returns a new array of the same
length, preserving element order. It runs the quotation once per element with
that element on the stack. Each invocation must leave exactly one result;
leaving zero or multiple values is a runtime error at the `map` word. Result
types may differ from input types, and the original array remains unchanged.

```kitten
2 3 4 3 pack { dup * } map { say } each   // 4, 9, 16
"cat" "猫" 2 pack { byte-length } map     // array containing 3, 3
```

During the body, values below the map call are hidden: stack words, `pack`, and
`.s` can access only the element and values created by that invocation. Trying
to consume hidden values is a stack underflow; they are available again after
`map` returns. This boundary also applies through named words and nested
combinators. Nested maps restore the enclosing stack boundary on return.
An empty array produces an empty array without executing the quotation.

This is a runtime check of the body's value count, not static type inference.
The body may perform I/O; errors do not roll back prior side effects. Each
element consumes an execution step, and stack, call-depth, and arena limits still
apply. `./kitten examples/sum-squares.ktn "2,-3,4"` prints `29` by parsing and
squaring fields with `map`, then accumulating with `each`. Invalid integers and
arithmetic overflow remain errors.

`fold` reduces an array from left to right, starting with an explicit initial
accumulator. For each element, it runs the quotation with the current accumulator
below the element. The quotation must consume those two values and leave exactly
one value, which becomes the next accumulator. An empty array returns the initial
value unchanged and does not execute the body. The array remains unchanged.

```kitten
0 10 20 30 3 pack { + } fold say       // 60
100 10 20 3 3 pack { - } fold say      // 67: ((100 - 10) - 20) - 3
"" "red" "blue" 2 pack { concat } fold say   // redblue
```

Accumulators can be any value, including arrays or quotations, and may change
type between iterations. `fold` itself neither executes quotation values nor
allocates an intermediate result array. Its body can allocate normally. As with
`map`, lower stack values are hidden while the reducer runs, including through
named words and nested combinators. `.s` displays only the reducer's visible
stack. On return, the enclosing stack boundary is restored.

Leaving zero or multiple values is a runtime error at `fold`; attempting to
consume a hidden value is a stack underflow. This checks the runtime stack
shape, not static types. Input types and the initial accumulator are checked for
availability even when the array is empty. Each element consumes an execution
step in addition to the body's tokens. Iterations do not accumulate call depth;
nested calls, the stack limit, and allocation budgets still apply. I/O performed
by the body is not rolled back on a later failure.

`printf '10,-3,5\n2,4\n' | ./kitten examples/sum-rows.ktn` prints `12` and `6`.
The example reads stdin incrementally and folds each comma-separated row without
an intermediate array of parsed integers. Empty fields, invalid integers, and
arithmetic overflow stop processing; earlier row totals stay printed. It shares
`read-line`'s line limit, `split`'s field limit, and retained-allocation budget,
and also runs under Rust and the native compiler.

`filter` consumes an array and a predicate quotation, returning a new array of
the original elements for which the predicate returns `true`. It visits each
element exactly once in order; retained elements keep their order, types, and
values. The input array is unchanged. The predicate receives one element and
must consume it and leave exactly one boolean. Other result types, zero results,
or extra results are runtime errors at the `filter` word. As with `map`, lower
stack values are hidden while the predicate runs, including in nested
combinators. An empty array skips the predicate and returns an empty array.

```kitten
3 -1 2 3 4 pack { 0 > } filter { say } each   // 3, 2, 3
"a,,b," "," split { byte-length 0 > } filter "," join say   // a,b
```

Predicates may perform I/O, and failures do not undo earlier side effects. Each
visited element consumes an execution step, even when rejected. Stack and call
depth limits still apply. Result storage reserves room for the input's full
length in the arena, even if fewer elements are kept; it lives until exit.

`./kitten examples/nonempty-lines.ktn input.txt output.txt` removes empty
LF-delimited lines and ends every retained line with LF. Spaces and CR bytes
are content, so whitespace-only lines and CRLF blank lines are retained. Empty
input or only LF bytes produces an empty file. The example reads and transforms
the whole input before writing, supports the same input and output path, and
leaves existing output unchanged on conversion errors. It shares the 1 MiB
string and file limits, `split`'s 4,095-field limit, and non-atomic file writes.

`while` consumes two quotations. It runs the condition, consumes its top boolean,
and runs the body if that boolean is `true`; then it checks again. A `false`
condition ends the loop without running the body. Other changes made by the
condition remain on the stack, including on the final false check. The condition
must leave a boolean on top; an empty stack or another type is a runtime error.

```kitten
3 { dup 0 > } { dup say 1 - } while drop   // prints 3, 2, 1
```

Iterations do not accumulate call depth. The execution step limit still applies,
so a condition that never becomes false eventually stops with an error.
`./kitten examples/sum-to.ktn 1000` prints `500500`, the sum from 1 through 1000.

`byte-length` and `byte-at` inspect immutable strings without changing them:

```kitten
"Cat" byte-length say             // 3
"Cat" 0 byte-at say               // 67
"猫" byte-length say              // 3 (UTF-8 bytes, not character count)
```

Indexes must satisfy `0 <= index < byte-length`; negative indexes, the index at
the end of the string, and every index into an empty string are runtime errors.
The terminating NUL is not part of the string and cannot be read. These words
do not decode or validate UTF-8: each byte is returned as an unsigned integer.
`./kitten examples/bytes.ktn Cat` demonstrates iterating over an argument's bytes.
The current NUL-terminated representation scans the string to determine its
length for either operation; repeated indexing is not yet optimized.

`string-bytes` copies a string into an immutable array of unsigned byte values,
in order. An empty string becomes an empty array. It rejects strings longer
than 4,095 bytes, following the existing array-size limit even though strings
can otherwise be larger. Use `byte-slice` to process larger inputs in chunks.

`bytes-string` copies an array of integers into a new immutable string. Each
element must be in 1–255: zero is rejected because strings cannot contain NUL,
and out-of-range values are errors rather than being truncated. Non-integer
elements, including booleans, strings, nested arrays, and quotations, are errors.
Validation visits elements from left to right; quotations are never executed.
An empty array becomes an empty string. These words neither decode nor validate
UTF-8, so non-UTF-8 bytes survive a round trip unchanged.

```kitten
"Az" string-bytes { say } each          // 65, then 122
72 105 33 3 pack bytes-string say      // Hi!
"cat" string-bytes { 1 + } map bytes-string say   // dbu
```

Conversions consume one operand and leave one result without using the data
stack as temporary storage. Other references to the input remain unchanged.
Each conversion consumes one execution step and allocates retained arena
storage, including for empty results; dropping it does not reclaim that storage.
The usual memory and stack limits apply. Neither conversion catches errors.

`./kitten examples/ascii-upper.ktn "Hello, Linc!"` prints `HELLO, LINC!` without
an added newline. It uses `map` over byte values, changes only ASCII `a`–`z`,
and preserves every other byte. This is not Unicode case folding. The example
accepts up to 4,095 bytes and works in Rust and native builds too.

`byte-find-any` searches forward from `start` for the first byte present anywhere
in the supplied byte-set string. It returns that byte's absolute zero-based
index, or `-1` if no byte matches. `byte-skip-any` instead skips the consecutive
run of matching bytes beginning at `start`, returning the first nonmatching
index or the string length when the run reaches the end.

```kitten
"alpha,beta;gamma" ",;" 0 byte-find-any say   // 5
"  cat" " " 0 byte-skip-any say              // 2
```

Both consume two strings and an integer. `start` must satisfy
`0 <= start <= byte-length`; negative or oversized starts are errors. At the
end of the input, find returns `-1` and skip returns the input length. With an
empty byte set, find returns `-1` and skip returns `start`. Repeated set bytes
and set order have no effect. These operations match individual bytes, not
substrings, regular expressions, or Unicode characters. UTF-8 may be matched in
the middle of a character. Inputs remain unchanged; neither operation allocates
an output string or array. Both use a fixed byte-membership table and consume
one execution step, like the existing string primitives.

`examples/scan-fields.ktn` prints nonempty fields separated by any space, tab,
CR, or LF byte. It runs under both interpreters and the native compiler. The
compiler itself uses the scans to skip whitespace/comments and locate word
boundaries without an interpreted loop for each source byte.

`byte-slice` copies `count` bytes starting at the zero-based byte offset `start`
into a new immutable string. Both integers must be nonnegative, `start` may be
at most the input's byte length, and `count` must fit within the remaining bytes.
Invalid ranges are errors rather than silently shortened. A zero count returns
an empty string, including at the end of the input or on an empty input.

```kitten
"kitten" 3 3 byte-slice say           // ten
"cat" dup 1 1 byte-slice say say     // a, then cat (input is unchanged)
```

Slicing preserves raw bytes and may split a UTF-8 character; it does not decode
or validate text. Each result is limited to 1 MiB and uses arena storage until
exit. `./kitten examples/slice-file.ktn input.txt 10 20` prints exactly 20 bytes
from byte offset 10, without adding a newline. The example reads the complete
file first and shares `read-file`'s size and NUL-free restrictions.

`concat` joins two strings into a new immutable string. It preserves the bytes
of both inputs, including UTF-8 and escapes, and leaves any shared input values
unchanged. Empty strings are supported. For example:

```kitten
"Hello, " "Kitten" concat "!" concat say   // Hello, Kitten!
"cat" dup "s" concat say say              // cats, then cat
```

Run `./kitten examples/greeting.ktn Kitten` to build a greeting from an argument
and reuse it for output and a byte count. A concatenated result may contain at
most 1 MiB of bytes, excluding its terminating NUL. Larger results are errors.

`split` consumes a string and a nonempty delimiter string and returns an array
of string fields. It matches the delimiter's exact bytes from left to right,
without overlapping matches, and removes the matched delimiters. Leading,
trailing, and consecutive delimiters produce empty fields. An empty input gives
one empty field; an absent delimiter gives one field containing the whole input.
Neither input is changed. Matching does not interpret regular expressions,
quoting, escapes, or Unicode character boundaries.

```kitten
"red::green::blue" "::" split { say } each   // red, green, blue
"a,,b," "," split array-length say          // 4
```

The input is limited to 1 MiB and the result to 4,095 fields. An empty delimiter
or an exceeded limit is a runtime error. The array and copied fields use arena
storage until exit. Run `./kitten examples/sum-fields.ktn "10,-3,+5"` to print
`12`. That example requires every field to be a decimal integer accepted by
`parse-int`; empty fields, whitespace, and quoted fields are rejected.

`join` consumes an array of strings and a separator string, producing a new
string in array order. The separator appears only between elements. An empty
array produces an empty string, a single element is copied without a separator,
and an empty separator concatenates the elements directly. Empty elements are
preserved. Every element must be a string; there is no implicit conversion.
The result is limited to 1 MiB, including separators, and uses arena storage.
Inputs remain unchanged, and all bytes are preserved without text decoding.

```kitten
"red" "green" "blue" 3 pack ", " join say   // red, green, blue
"a,,b," "," split "," join say              // a,,b,
```

`./kitten examples/replace-fields.ktn "one,,three," "," " / "` replaces the
exact comma delimiter with ` / ` while preserving empty fields. The example
also works with the Rust interpreter and the native compiler's current subset;
it treats its arguments as plain bytes, without CSV quoting or escaping.

`./kitten examples/crlf-to-lf.ktn input.txt output.txt` replaces CRLF pairs with
LF bytes. It preserves existing LF bytes, lone CR bytes, empty lines, and whether
the file ends in a newline. It reads and converts the entire input before opening
the output, so using the same path is supported and conversion errors leave the
output alone. It shares `read-file`'s 1 MiB and NUL-free restrictions and `split`'s
4,095-field limit; writing is still non-atomic.

`flush` sends buffered standard output to its destination without changing the
stack or adding a newline. Use it after a prompt before waiting for input:

```kitten
"Name? " print flush
read-line { "Hello, " swap concat say } { drop } if
```

Run this as `./kitten examples/prompt.ktn` (also supported by Rust and native
builds). Output buffering differs by runtime and destination; `print` and `say`
do not guarantee an immediate flush. `flush` checks both pending writes and
previous output errors, stopping at the `flush` word with status 1 on failure.
Earlier output cannot be undone; later words do not run. A successful flush does
not guarantee that another process has consumed the bytes or that a redirected
file is durable on disk. Normal program exit also checks and flushes stdout.

`read-line` reads one LF-delimited line from standard input. It returns the
line without its terminating LF followed by `true`. An empty line returns
`"" true`; EOF before any bytes returns `"" false`. A final nonempty line without
LF is returned once with `true`. A trailing LF does not create an extra empty
line, and repeated reads at EOF continue to return `"" false`.

```sh
printf 'red\n\nblue\n' | ./kitten -e '{ read-line } { say } while drop'
printf 'red\n\nblue' | ./kitten examples/number-lines.ktn
```

Supply the program with a filename or `-e` when using standard input as data.
When the program itself is read from stdin, source loading consumes that stream
before execution, so `read-line` sees EOF. The native executable always uses
stdin as program data. Input is never evaluated as source.

Each line may contain up to 1 MiB of content, excluding LF. NUL bytes, longer
lines, and input I/O failures are fatal errors with no partial result. Earlier
output remains, and already-consumed input cannot be rewound. The boolean
reports line availability, not recoverable errors. Reads block until LF, EOF,
an error, or the size limit is exceeded; there is no timeout.

On Unix, all bytes other than the removed LF are preserved, including CR and
invalid UTF-8. Thus CRLF input leaves a final CR in each returned string. C and
native builds use the host's existing stdin mode; platforms with text-mode
translation can translate CRLF before the language sees it. Rust currently
supports Unix only.

There is no whole-stream 1 MiB or 4,095-line limit. C/native use bounded reusable
scratch storage; Rust uses a bounded temporary byte buffer. Returned strings
remain immutable and retained until exit, including empty results. Total arena
and execution limits still apply, so this is incremental input, not unlimited
constant-memory stream processing. `examples/number-lines.ktn` prints numbered
lines, including empty lines, and adds LF to a final unterminated line.

`read-file` consumes a string path and returns the file contents as an immutable
string. Relative paths resolve against the process's working directory. The file
is opened in binary mode, so bytes and line endings are preserved, and its handle
is closed before returning. Empty files produce empty strings. Contents are data,
never evaluated as source. For example:

```sh
./kitten examples/cat.ktn README.md
./kitten -e '0 arg read-file byte-length say' README.md
```

Reads are limited to 1 MiB and reject embedded NUL bytes; other bytes, including
non-UTF-8 data, are preserved. Open, read, close, size, and NUL errors stop the
program with a diagnostic at the `read-file` word. No partial string is returned.
In C, source and file reads share one reusable 1 MiB scratch buffer plus one byte for
detecting oversized input. After a complete, valid read, only the actual contents
plus a terminating NUL and allocation header are copied into the arena. Later
reads do not change earlier strings. Read, size, and NUL errors add no data
to the arena. Successfully read contents still live until process
exit, even when dropped or when closing the file subsequently fails. Rust uses
a temporary bounded byte buffer for each read and retains only validated
contents. It also closes files explicitly so close failures can be reported.

`./kitten examples/file-sizes.ktn first.txt second.txt` prints each file's byte
length in argument order, demonstrating a batch of reads without retaining a
full-size buffer for every small file. The usual per-file size and NUL restrictions
apply.

`try-read-file` uses the same reading rules, but returns `contents true` on success
or `"" false` on an open, read, close, size, or NUL error. The boolean is on top;
check it to distinguish a successfully read empty file from a failed read. These
failures produce no diagnostic, expose no partial contents, and let the program
continue. Any opened file is closed before returning, including after a failed
read. The flag does not distinguish failure causes. For example:

```kitten
"settings.txt" try-read-file { print } { drop "using defaults" say } if
```

Run `./kitten examples/cat-or.ktn settings.txt "default settings"` to print a
file's contents or fallback text without adding a newline. Stack underflow,
non-string paths, allocation failures, and other resource limits remain fatal;
`try-read-file` does not catch unrelated errors. File-handle streaming remains future work.

`write-file` consumes a contents string followed by a path string. It creates the
file or truncates an existing file, writes the bytes in binary mode without an
added newline, and closes the handle before returning. An empty string creates
an empty file or clears an existing file. Both operands are checked before the
file is opened. Relative paths use the process's working directory.

```sh
./kitten -e '"Hello, file!\n" 0 arg write-file' greeting.txt
./kitten examples/copy.ktn source.txt destination.txt
```

Open, write, and close failures are runtime errors. Writes are not atomic: an
I/O failure can leave a truncated or partially written file, and a later program
error does not undo a completed write. The copy example reads the complete source
before opening the destination, so a read failure leaves the destination alone
and using the same source and destination path is supported. It shares the
reader's 1 MiB and NUL-free restrictions and does not copy file metadata.

`try-write-file` has the same create/truncate behavior as `write-file`, but returns
`true` only when opening, writing all bytes, and closing succeed. Any open, write,
or close failure returns `false` without a diagnostic and lets the program
continue. Both strings are consumed in either case. Any opened file is closed
before returning, including after a write failure. The flag does not identify
the cause of failure, and a `false` result may leave a truncated or partially
written file; it does not undo changes. Stack underflow, non-string operands,
and unrelated errors remain fatal. Both operand types are checked before opening
the destination.

```kitten
"Hello!" "greeting.txt" try-write-file
{ "saved" say } { "could not save" say } if
```

`./kitten examples/save-or-print.ktn output.txt "Hello!"` saves the text to a
file, or prints it to standard output if saving fails. The example retains a
copy of the string for that fallback and adds no newline to either destination.

`append-file` consumes a contents string and a path string, opens the file in
binary append mode, writes the string's bytes at the end, and closes it. Existing
bytes are preserved; a missing file is created. An empty string creates a missing
file but adds nothing to an existing file. No newline is added automatically.
Both operand types are checked before opening, and relative paths use the
process's working directory. The existing file is never read, so it may exceed
the reader's 1 MiB limit or contain NUL bytes; the appended string remains NUL-free.

```kitten
"started\n" "events.log" append-file
"finished\n" "events.log" try-append-file
{ "logged" say } { "could not append" say } if
```

Open, write, and close errors are fatal for `append-file`. `try-append-file`
instead returns `true` only when all three succeed, or `false` without a
diagnostic on an I/O failure. Both strings are consumed, and any opened handle
is closed, in either case. Type errors, stack underflow, and unrelated errors
remain fatal. Appends are not transactional: failure may leave a partial suffix
or a newly created file. A call is not guaranteed to append a single indivisible
record when other processes write concurrently, and completion does not promise
durability across a system crash.

`./kitten examples/append-line.ktn events.log "job finished"` appends the supplied
message and one LF byte. Repeated runs retain earlier entries. It does not add
a separator before the message when the existing file lacks a final newline,
or escape newline bytes already present in the message.

## TCP requests

`tcp-request` consumes a request string, a numeric IPv4 host string, an integer
port (1–65535), and a timeout in milliseconds (1–60000). It opens one TCP
connection, sends every request byte, shuts down the sending half so the server
sees EOF, and reads the response until the server closes its sending half.
The socket is closed before the word returns. The response may be empty, must
contain no NUL bytes, and must be at most 1 MiB; other bytes are preserved.
No newline or protocol framing is added. The server must accept the complete
request before requiring the client to read its response.

One monotonic deadline covers connection, sending, and receiving. Partial writes,
partial reads, and interrupted calls do not restart the budget; a server cannot
extend it by continually sending small chunks. Timing is subject to OS scheduling
and timer resolution. Both C runtimes use nonblocking sockets and `poll`; Rust
uses `TcpStream` with the remaining budget for each operation.

`try-tcp-request` returns `response true` on success or `"" false` on invalid
address, connection/I/O/close failure, timeout, or rejected response. It discards
partial responses. `tcp-request` reports `TCP request failed` for these failures.
Both words reject stack underflow, wrong operand types, invalid port/timeout
ranges, and allocation limits as fatal errors. All operands are checked before
opening the socket. Failure does not undo a request already delivered to the
server; retrying can repeat its effects.

Only dotted-decimal IPv4 addresses are accepted, without leading zeros in octets.
There is no DNS lookup, IPv6, TLS, HTTP parsing, persistent connection, listener,
or general socket handle yet. This is a bounded exchange primitive for protocols
whose responses end at EOF.

For a local demonstration, start this one-request server in a terminal:

```sh
python3 examples/tcp-echo-server.py 9000
```

Then, in a second terminal:

```sh
./kitten examples/tcp-request.ktn "hello" 127.0.0.1 9000
# echo: hello (no added newline)
```

The same example runs with `kitten-rs` or as a native executable. Restart the
demo server before each invocation. Conformance tests start their own loopback
servers on ephemeral ports; they need no Internet access or running service.

## Errors and current limits

`"invalid configuration" fail` reports the supplied string literally at the
`fail` word and stops with status 1. Percent signs are not formatting directives.
Earlier output and file changes remain. The operand must be a string; this is
an explicit fatal error, not an exception handler. The native bootstrap compiler
uses it to reject unsupported source before writing its output.

Errors include a filename, line, and column on stderr and return status 1. Invalid
CLI arguments return 2. Success returns 0. Syntax errors prevent all execution;
runtime errors stop at the failing word, but earlier output is not rolled back.
Unprinted stack values are discarded at exit.

The prototype caps input at 1 MiB, the data stack at 4,096 values, definitions at
256, quotation nesting and call depth at 256, and execution at 1,000,000 steps.
Every executed token, every `times`, `each`, `map`, `filter`, or `fold` iteration, and every `while`
condition check (including the final false check) consumes a step, even for empty
quotations.
These are explicit prototype limits, not a sandbox for hostile code.
Constructed strings and arrays are retained until exit in both implementations;
dropping a value does not reclaim its allocation. C uses an arena; Rust retains
reference-counted immutable objects. Both enforce a 128 MiB allocation budget.
C charges payloads and arena headers. Rust charges source bytes, parser nodes,
token/string bytes and array value slots, plus a fixed 32-byte bookkeeping charge
per allocation. Exact exhaustion points can differ because the representations
differ. These are allocation budgets, not limits on total process memory:
temporary buffers, allocator overhead, stack space, and command-line arguments
are outside them. Definitions and quotations share immutable objects.

The Rust port currently requires Unix for raw byte arguments and paths and uses
one small `close` FFI wrapper to detect errors that Rust's `File` destructor
otherwise ignores. The C core retains its portable C11 build; its networking
implementation needs POSIX sockets, a monotonic clock, and either `MSG_NOSIGNAL`
or `SO_NOSIGPIPE` to suppress broken-pipe signals. Linux is tested. On builds
without these APIs, `try-tcp-request` returns `"" false` and `tcp-request` fails.
Operating-system I/O error text and help text can differ between executables; Rust renders invalid UTF-8 in
diagnostics with replacement characters. Language strings, file contents,
and program arguments remain raw bytes. Full Windows support for Rust and an
identical cross-implementation allocation accounting model are future work.

Whole-file reading/writing, line-oriented standard input, standard output, and
bounded TCP requests are available. Explicit file and socket streams remain
future work.

## Tests

```sh
make test         # shared suite against both interpreters, plus differential tests
make test-c       # C only
make test-rust    # Rust only
make test-parity  # compare C and Rust on deterministic generated programs
make test-native  # compiler conformance through C and Rust hosts
make test-bootstrap # rebuild compiler twice, then run native conformance
make bootstrap    # validate bootstrap and save build/linc-compiler
make sanitize     # C interpreter and native programs with ASan and UBSan
rustfmt --check --edition 2021 kitten.rs
```

Test and bootstrap targets use `python3` by default. To select a Python 3
executable outside `PATH`, pass `PYTHON=/path/to/python3` to Make, including for
`sanitize`. The value is one executable path (paths with spaces are supported),
not a command with interpreter flags. For example:

```sh
make test PYTHON=/opt/python/bin/python3 RUSTC=/opt/rust/bin/rustc
make bootstrap PYTHON="/opt/test tools/bin/python3"
```

The bootstrap suite passes the selected interpreter to its child test runners.

The sanitizer target requires compiler sanitizer runtimes. Tests exercise
combinators, recursion, CLI input, diagnostics, resource limits, and checked
arithmetic against an independent Python integer oracle. The differential suite
compares exit status, stdout, stderr, and file effects on generated stack
programs, combinators, parsing errors, and byte-oriented I/O. CI runs both
implementations, the parity/native suites, repeated compiler bootstrap, Rust
formatting, and C sanitizers. Tests use
only Python's standard library.

## Next milestones

1. Improve diagnostics and add a persistent REPL.
2. Add byte/string operations and collections with clear ownership rules.
3. Add file-handle streaming and more recoverable I/O errors.
4. Introduce stack-effect checking for definitions and quotation combinators.
5. Add modules and a standard vocabulary written in the language.
6. Extend bounded TCP requests toward explicit socket lifetimes, streaming,
   DNS, and IPv6, retaining local loopback tests.
7. Expand the self-hosted compiler's resource headroom and improve source
   diagnostics while retaining repeated bootstrap and interpreter conformance.
8. Revisit direct machine-code generation after semantics stabilize.

Medium-sized, coherent increments are welcome, with shared tests and working
examples. Development maintains both implementations side by side.

## Public, open-source references

The language reference consulted for the first implementation is
[Jon Purdy's Kitten](https://github.com/evincarofautumn/kitten), distributed under
[the MIT license](https://github.com/evincarofautumn/kitten/blob/master/LICENSE.md).
Its public README and `common.ktn` informed the concatenative vocabulary and
quotation model. No upstream implementation code is copied or vendored.
All future references must also be public and open source; record their source
and license when using them. Do not use private repositories or unpublished work
as implementation references.

The Rust port follows this repository's public MIT-licensed C implementation
and language tests. The public [Rust standard-library documentation](https://doc.rust-lang.org/std/),
particularly [`File` and its close-error behavior](https://doc.rust-lang.org/std/fs/struct.File.html),
was also consulted. The line reader uses the public
[`BufRead`](https://doc.rust-lang.org/std/io/trait.BufRead.html) and
[`Take`](https://doc.rust-lang.org/std/io/struct.Take.html) API documentation to
read bounded byte lines while retaining buffered stdin data. Rust is distributed under [MIT](https://github.com/rust-lang/rust/blob/main/LICENSE-MIT)
or [Apache-2.0](https://github.com/rust-lang/rust/blob/main/LICENSE-APACHE).
No external implementation code is copied or vendored.

The byte-array conversions are original additions based on this repository's
[public string and collection implementation](https://github.com/donomii/linc/blob/main/kitten.c),
under [MIT](https://github.com/donomii/linc/blob/main/LICENSE). No new external
reference was used for their design or implementation.

Networking also uses the public Rust
[`TcpStream` documentation](https://doc.rust-lang.org/std/net/struct.TcpStream.html)
under the Rust licenses above. POSIX API behavior was checked against the public
Linux man-pages for [connect](https://man7.org/linux/man-pages/man2/connect.2.html),
[send](https://man7.org/linux/man-pages/man2/send.2.html),
[poll](https://man7.org/linux/man-pages/man2/poll.2.html), and
[clock_gettime](https://man7.org/linux/man-pages/man3/clock_gettime.3.html).
Their source headers record the licenses: [connect](https://github.com/mkerrisk/man-pages/blob/master/man2/connect.2)
uses the Linux-man-pages permission notice and BSD-4-Clause-UC;
[send](https://github.com/mkerrisk/man-pages/blob/master/man2/send.2) uses BSD-4-Clause-UC;
[poll](https://github.com/mkerrisk/man-pages/blob/master/man2/poll.2) and
[clock_getres/clock_gettime](https://github.com/mkerrisk/man-pages/blob/master/man2/clock_getres.2)
use the Linux-man-pages permission notice (the source labels it `VERBATIM`).
These were API references only; no example or implementation code was copied.

This original implementation is distributed under the MIT license in `LICENSE`.
