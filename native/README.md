# Native bootstrap compiler

`compile.ktn` is a compiler written in Linc. Either interpreter can run it to
translate a supported Linc program into C. A C11 compiler then produces a native
executable. The generated code calls the small helpers in `linc-native.h`
directly: it includes no source parser, word lookup, or interpreter executable.

The compiler **self-hosts through its C backend**: a compiled native executable
can compile this same Linc source, and successive native stages emit identical
C. `make bootstrap` repeats this check and runs native conformance through the
rebuilt compiler. This is not direct machine-code generation: a C11 compiler and
the small C runtime header remain part of the toolchain. The compiler executable
itself does not invoke either interpreter. Language and resource limitations
below still apply.

## Build and run

From the repository root:

```sh
make native
./build/native-program 10 -3   # 7
```

To compile another supported program:

```sh
make native NATIVE_SOURCE=program.ktn NATIVE_OUTPUT=build/program
./build/program
```

Or run the compiler explicitly using either host:

```sh
mkdir -p build
./kitten-rs native/compile.ktn examples/native-sum.ktn build/sum.c
cc -std=c11 -O2 -Inative build/sum.c -o build/sum
./build/sum 10 -3
```

The compiler requires exactly two arguments: the input Linc path and the output
C path. Missing or extra arguments report `usage: linc-compiler INPUT OUTPUT`
on stderr and exit with status 1 before reading input or opening output. For
example, `./kitten native/compile.ktn` reports usage rather than an argument-index
error. The same rule applies to the rebuilt `build/linc-compiler` executable.

The executable needs neither interpreter, its source file, nor the runtime header
when running. It uses the system C runtime. Its command-line arguments are
program data; it has no interpreter options such as `-e` or `--help`.

## Repeatable self-hosting bootstrap

```sh
make bootstrap
./build/linc-compiler examples/factorial.ktn build/factorial.c
cc -std=c11 -O2 -Inative build/factorial.c -o build/factorial
./build/factorial
```

`make bootstrap` saves the validated native compiler as `build/linc-compiler`.
`make test-bootstrap` performs the same checks in a temporary directory without
saving an executable. Both use `tests/bootstrap.py`:

1. Run `compile.ktn` on its own source under the independent C and Rust hosts;
   require byte-identical generated C.
2. Compile that C to native stage 1, then use stage 1 to translate `compile.ktn`
   again. Require its generated C to match the interpreter-hosted output.
3. Compile the rebuilt C to native stage 2, then use stage 2 to rebuild once more.
   Require all three generated C stages to be identical.
4. Run the complete native conformance suite with stage 2 as an additional
   compiler. Require C-hosted, Rust-hosted, and native-compiled compilation to
   emit identical C, and compare program behavior against both interpreters.
   Rejected-input/output-preservation checks also run through stage 2.

Native compiler invocations run with an empty executable search path. Initial
builds require both interpreters for cross-checking; the resulting executable
only needs an input Linc file and an output C filename. Executable bytes are not
compared, since C toolchains can embed paths and other build-specific details.
The default `make test` includes this bootstrap and conformance check. Sanitizer
runs instrument the C host, both native compiler stages, and their generated
programs. Bootstrap uses the normal 1,000,000-step and 128 MiB arena budgets;
there are no special exemptions for the compiler.

## Supported subset

Decimal literals outside the signed 64-bit range report `integer literal out of
range`, matching both interpreters. For example, `9223372036854775808` and
`-9223372036854775809` are rejected, including inside unused quotations or
definitions. Compilation stops before opening the output file. Malformed tokens
such as `9223372036854775808x` still report `unsupported native token`.
Compiler diagnostics currently locate the check in the compiler itself, rather
than the input source.

- Signed 64-bit decimal integers, `true` / `false`, and NUL-free string literals.
- `dup drop swap over rot depth`.
- `{ ... }` quotations, including nested quotations and quotation values in arrays.
- `call dip if times while each map filter fold`.
- Top-level `define name { ... }`, including forward calls and recursion.
- `+ - * / % < <= > >= = != not and or`.
- `arg-count arg parse-int try-parse-int format-int`.
- `byte-length byte-at byte-slice byte-find-any byte-skip-any concat`.
- `string-bytes bytes-string` (NUL-free byte-array conversion).
- `pack unpack array-length array-at array-set array-slice array-concat array-reverse split join`.
- `read-line read-file try-read-file write-file try-write-file append-file try-append-file`.
- `tcp-request try-tcp-request` (bounded numeric IPv4 exchange).
- `print say flush .s fail`.
- All ASCII whitespace (space, tab, CR, LF, vertical tab, form feed) and `//`
  line comments outside strings, including comments adjacent to words.

The lexer is written in Linc and scans bytes with explicit cursor state. Strings
accept the same `\n`, `\r`, `\t`, `\"`, and `\\` escapes as both interpreters.
Literal newlines, UTF-8, and non-UTF-8 bytes are preserved. Quotes delimit tokens
even without surrounding spaces; `//` inside a string is ordinary content.
Unknown escapes and unterminated strings fail compilation. For example:

```sh
make native NATIVE_SOURCE=examples/native-greeting.ktn
./build/native-program Linc
```

Strings can also come from program arguments. Words outside the vocabulary and
program definitions are unsupported. Unresolved calls fail compilation before
the output file is opened. Integer constants are range checked and canonicalized,
including `INT64_MIN`. Each nonempty literal becomes a block-scoped static
`unsigned char` array with octal integer initializers and a final zero byte.
Quotes, backslashes, C trigraph sequences, and arbitrary input bytes cannot
alter generated C syntax. Empty literals use an empty C string. Both forms live
in static storage and need no allocation or interpreter at runtime. The byte
arrays also avoid C's 4,095-byte minimum supported string-literal length limit;
strict warning-as-error builds cover literals up to 10 KiB in the regression suite.

To embed a text asset in a standalone executable:

```sh
./kitten examples/embed-text.ktn message.txt build/message.ktn
make native NATIVE_SOURCE=build/message.ktn NATIVE_OUTPUT=build/message
./build/message
```

The example writes a Linc program that prints the input exactly, escaping quotes
and backslashes while preserving other non-NUL bytes. It reads before opening
the output. The source generator uses the normal string, split-field, and memory
limits; subsequent native compilation also uses the normal compiler budgets.

`string-bytes` and `bytes-string` follow the interpreters' conversion rules.
Strings become integer arrays of at most 4,095 elements; integer arrays become
strings only when every element is in 1–255. Zero/NUL, other value types, and
out-of-range integers are rejected. Raw bytes, empty inputs, input immutability,
and existing stack boundaries are preserved. Each result uses retained arena
storage, including empty results, and each conversion consumes one step.
The normal array and allocation limits apply; longer strings can be sliced
before conversion. `examples/ascii-upper.ktn` demonstrates byte-wise mapping
and compiles through every bootstrap stage.

Quotations compile to static C functions, with typed function pointers as runtime
values. Nested functions are emitted before their parents; the generated program
has no source parser or runtime word dispatcher. Constructing or retrieving a
quotation does not execute it. `call`, `dip`, `if`, `times`, and `while` use the
same strict operand types and stack behavior as the interpreters. Quotes and
braces inside strings or comments do not alter nesting. Missing/extra closing
braces and nesting beyond 256 levels are compile errors that preserve an
existing output file.

`each` visits array elements in order. `map` and `filter` hide lower stack values
while running each body, including through nested combinators, and check that
exactly one result remains. `filter` also requires a boolean result. An empty
array skips the body. Quotations can be stored, shared, printed as `<quotation>`,
and compared to different value types; equality between two quotations is an
error. Stack effects are checked at runtime, not inferred statically.
`depth` pushes the current visible value count, excluding hidden stack values,
before adding its own result. It matches the interpreters inside nested
combinators and named calls, and requires one free slot on the data stack.

For example, these existing programs now run natively:

```sh
make native NATIVE_SOURCE=examples/sum-squares.ktn NATIVE_OUTPUT=build/squares
./build/squares '2,-3,4'   # 29
make native NATIVE_SOURCE=examples/nonempty-lines.ktn NATIVE_OUTPUT=build/nonempty
./build/nonempty input.txt output.txt
make native NATIVE_SOURCE=examples/cat-or.ktn NATIVE_OUTPUT=build/cat-or
./build/cat-or settings.txt 'default settings'
```

Unsupported words are rejected even inside an uncalled quotation. This is an
intentional bootstrap restriction: the interpreters instead diagnose an unknown
word only when execution reaches it. Both named recursion and recursion through
quotation values are subject to the same 256-level call-depth limit.

Definitions use the same name rules as the interpreters: an ASCII letter or `_`
first, followed by ASCII letters, digits, `_`, or `-`. Reserved and duplicate
names are rejected, and at most 256 definitions are permitted. Definitions are
allowed only at top level; their bodies count as one level of quotation nesting.
A definition registers code without executing it or leaving a quotation value
on the stack. All definitions are visible throughout the source, so forward
references, mutual recursion, and calls from nested quotations work.

The compiler collects definition names and call references while translating,
then resolves every reference before writing its output. C declarations precede
all generated functions, and named calls go through the same checked call-depth
helper as quotation calls. Name encoding escapes both `_` and `-`, preventing
collisions such as `a-b` versus `a_hb`; source names cannot introduce C syntax.
Unused definitions are allowed and need not be executed. Their bodies must still
contain only supported vocabulary and resolvable calls.

```sh
make native NATIVE_SOURCE=examples/factorial.ktn NATIVE_OUTPUT=build/factorial
./build/factorial   # 3628800
make native NATIVE_SOURCE=examples/named-file-report.ktn NATIVE_OUTPUT=build/report
./build/report first.txt second.txt
```

`fold` runs a reducer left-to-right with an explicit initial accumulator. Each
invocation sees only `accumulator element` and must return exactly one value;
empty arrays return the initial value without executing the body. Accumulators
may change type. The runtime restores enclosing stack boundaries after nested
fold/map/filter calls and charges one step per element as well as body tokens.
No intermediate array is allocated by `fold`, and body I/O is not rolled back
on failure. This is runtime stack-shape validation, not static type inference.
Shared tests cover ordering, nested combinators, hidden-stack access, invalid
result counts, callable values, input preservation, call/step limits, and file
effects. `examples/sum-rows.ktn` combines `read-line`, `split`, and `fold`.

`read-line` reads one bounded line from stdin and returns `line true`, stripping
only LF; EOF before any bytes returns `"" false`. Empty lines and final lines
without LF are supported. NUL, over-1-MiB content, and input I/O errors are fatal.
The native executable takes stdin directly as program data, and its behavior
matches both interpreters when their source is supplied by filename or `-e`.
On Unix, CR and invalid UTF-8 bytes are preserved; C text-mode stdin translation
can differ on other platforms. Returned lines remain in the arena until exit,
so incremental input still has the normal total memory and execution limits.
`examples/number-lines.ktn` runs unchanged under all three implementations.
`flush` makes buffered stdout visible before waiting for input and reports write
errors immediately. `examples/prompt.ktn` demonstrates a prompt without a newline;
the shared pipe test withholds its reply until the prompt arrives.

`array-slice` copies a checked range of element slots; `array-concat` combines
two arrays left-to-right, rejecting results above 4,095 elements. `array-reverse`
copies elements in reverse order without temporary data-stack slots. All three
preserve input arrays and share immutable nested values. Empty results still allocate
arena storage, and repeated copies count against the same memory budget as
`pack`. Shared conformance vectors check bounds and type failures, ordering,
input preservation, callable quotation elements, deep nested lifetimes, and
allocation exhaustion against both interpreters and the rebuilt compiler.
`examples/select-fields.ktn` demonstrates combining and selecting fields.

`byte-find-any` searches for a member of a byte set, returning its absolute
index or `-1`; `byte-skip-any` skips consecutive members and returns the first
nonmember index or the input length. Both validate `0 <= start <= length`,
operate on raw bytes, preserve their inputs, and use fixed scratch storage.
Empty sets, end positions, and type errors agree with both interpreters. The
lexer uses these primitives to scan whitespace, comments, and word boundaries
without spending language execution steps on every individual source byte.

`byte-at` reads an unsigned byte (0–255), `byte-slice` copies an exact byte range,
`concat` creates a string from two strings, and `format-int` formats the full
signed 64-bit range. Their stack effects, strict type checks, byte-oriented
semantics, and range errors match both interpreters. Slices can be empty or split
UTF-8 characters; no decoding occurs. Inputs stay unchanged. The existing
`examples/greeting.ktn` now compiles natively, as does this labeled sum:

```sh
make native NATIVE_SOURCE=examples/label-sum.ktn
./build/native-program 10 -3   # Total: 7 units
```

`pack` collects a nonnegative number of values in stack order. Arrays may mix
scalars and nested arrays, retain element types, and support zero-based
`array-at` and `array-length`. Their 4,095-element limit matches the interpreters;
`pack` also requires that many available stack values. Arrays print as `<array>`.
Equality between two arrays remains an error, including comparing an array with
itself; an array and a scalar compare unequal.

`array-set` (`array index value -- array`) copies an array with one element
replaced, preserving its length and all existing references. Indexes must be
nonnegative and strictly below the length; empty arrays cannot be updated.
Replacements may have any type, including nested arrays and quotations, which
are shared without execution. Each update copies all slots, charges the arena
for a full array, and consumes one execution step. Shared tests cover preserved
inputs, mixed values, bounds, full stacks, nested lifetimes, and memory limits.

`unpack` consumes an array and puts its elements on the stack in array order,
without a count, flattening, or quotation execution. Empty arrays leave no
values. It shares immutable contents, consumes one execution step, and allocates
no new array or string storage. All elements must fit within the 4,096-slot stack,
including slots hidden by checked combinators. Shared conformance tests cover
ordering, mixed values, full stacks, and checked combinator boundaries.

`split` matches exact, nonempty byte delimiters without overlapping matches and
preserves leading, trailing, and consecutive empty fields. An empty input gives
one empty field. `join` accepts only string elements and inserts its separator
between fields; an empty array produces an empty string. Both preserve raw bytes
and use the same 1 MiB string and 4,095-element limits as the interpreters. For
example, delimiter replacement now runs natively:

```sh
make native NATIVE_SOURCE=examples/replace-fields.ktn
./build/native-program 'one,,three,' ',' ' / '  # one /  / three /
```

Constructed strings are limited to 1 MiB each. Runtime-created strings and arrays
are retained in a native arena until exit. Duplicating a value shares its storage;
`pack` copies value slots while sharing their immutable contents. Dropping a value
does not reclaim its allocation. The arena frees all allocations on normal
completion and on runtime errors, after printing any arena-backed error message. Its
128 MiB allocation budget includes payloads and aligned allocation headers,
using the C interpreter's accounting layout. Native literals remain in static
storage and arguments are borrowed, so neither counts toward the arena budget.
There is also no runtime parser allocation. Exact memory-exhaustion points can
therefore differ from either interpreter; the budget does not limit total
process memory or C compilation resources.

The six file words have the same stack effects and error behavior as the
interpreters. Reads accept complete NUL-free files up to 1 MiB and preserve all
other bytes. `try-read-file` returns `contents true` or `"" false` for I/O, size,
or NUL failures. Writes create or truncate; appends create or extend existing
files without reading them. `try-write-file` and `try-append-file` return a boolean
for open, write, and close success. Operand types are checked before opening an
output. Relative paths use the executable's working directory.

The native reader uses one reusable 1 MiB-plus-one-byte scratch buffer outside
the arena. Every opened handle is closed before returning or reporting a fatal
I/O error. Only a completely read, validated, successfully closed file is copied
to arena storage; rejected reads retain no contents. Later reads do not change
earlier strings. Unlike the current C interpreter, native reads allocate retained
storage after closing the input, including on allocation failure. Native output
checks both writes and closes, including errors from flushing buffered data.

File changes are not atomic or rolled back: failures can leave truncated files,
partial writes or appends, and files created before a later error. An append
accepts an existing file containing NUL bytes or larger than 1 MiB, since only
the appended string is written. No word adds a newline automatically or promises
durability. Explicit file streaming remains future work.

`tcp-request` and `try-tcp-request` use the same stack effects, limits, and error
rules as the interpreters; see [TCP requests](../README.md#tcp-requests).
Generated programs call a native socket helper directly, with no interpreter
or subprocess involved. One monotonic deadline covers connect/send/receive,
the request ends with a write-half shutdown, and the response ends at EOF.
Every socket is closed before returning, failing, or allocating the result.
A reusable 1 MiB-plus-one-byte response buffer sits outside the arena; only a
successful response is copied into retained storage.

The native socket helper uses POSIX APIs and `MSG_NOSIGNAL` or `SO_NOSIGPIPE`;
Linux is tested. On other C builds without these APIs it reports a recoverable
failure (or a fatal error for `tcp-request`). DNS, IPv6, TLS, persistent sockets,
and listeners are not implemented. `examples/tcp-request.ktn` compiles natively.

The existing copy, CRLF conversion, and append-line examples now compile natively:

```sh
make native NATIVE_SOURCE=examples/copy.ktn NATIVE_OUTPUT=build/copy
./build/copy source.txt destination.txt
make native NATIVE_SOURCE=examples/crlf-to-lf.ktn NATIVE_OUTPUT=build/normalize
./build/normalize text.txt text.txt
```

Both examples finish reading before opening the destination, so using the same
path is supported and read failures preserve the destination. Recoverable `try-*`
flags can now drive native quotation branches, as demonstrated by `cat-or.ktn`
and `save-or-print.ktn`. Earlier file effects remain if a later quotation fails.

The compiler reads and translates the entire input before writing. It inherits
the host's 1 MiB text limits, execution budget, and allocation budget. It accepts
at most 4,000 source tokens across all bodies (each opening brace counts as a
quotation token, including a definition body; closing braces, `define`, and
definition names do not count), reserving data-stack space for compiler
temporaries. Other host limits can be reached sooner. Whitespace and
comments do not count as tokens. Explicit frame records track nested quotations
without recursive host calls. Bodies and function definitions use immutable
fragment lists, flattened iteratively with `unpack`, reordered with `array-reverse`, and joined
after each body is complete. Reversal copies array slots directly instead of
executing a Linc loop per fragment.
Vocabulary lookup groups words by byte length to reduce host execution cost.
Definition-name membership currently uses bounded, newline-delimited strings;
reference checking and name encoding also consume the host budget. Empty string
literals bypass the byte-encoding loop. There are no relaxed resource limits
just for compiling the compiler.
String encoding joins bounded lists of 256 decoded bytes, then joins the
resulting chunks. Each byte initializer is built with `bytes-string`; the compiler
no longer retains every growing prefix of a literal. Chunk boundaries preserve
escapes and raw bytes, and generated initializer lines remain bounded. An 8 KiB
literal that previously exhausted the arena now compiles under both interpreters
and the rebuilt native compiler. Using `array-reverse` lets the tested 10 KiB
literal compile within the unchanged step budget. Unpacking each two-element
fragment-list link removes repeated indexed lookups, extending this coverage to
11,008 bytes (43 chunks). Encoding still uses steps and
retained storage per byte, so larger literals or combinations of literals can exhaust the ordinary
host budgets before the 1 MiB source limit. There is no promise that every source
below that limit compiles. Output writes are non-atomic. Compilation diagnostics
currently point into the compiler source, rather than the input source being compiled.

The native runtime uses the same checked arithmetic, strict types, operand order,
4,096-value stack, and output behavior for this subset. It counts each
executed source token as an instruction. Every `times`, `each`, `map`, `filter`, and `fold`
iteration and every `while` condition check also consumes one step, including
empty bodies and the final false condition. Execution is capped at 1,000,000
steps and call depth at 256; iterations do not accumulate call depth. Native
quotation functions use static storage instead of arena-allocated parser nodes,
so exact allocation exhaustion points can differ. Diagnostics currently report
an executed-instruction index, not source lines and columns; error wording may be less detailed than the
interpreters. No static stack-effect inference is claimed.

## Validation and remaining work

`make test-native` runs this compiler through both the C and Rust hosts and
requires identical generated C. The default `make test` uses `make test-bootstrap`
to add the rebuilt native compiler to these same checks. It compiles that output with warnings treated
as errors, then compares native exit status, output, and error categories with
the interpreters. It also checks generated arithmetic, every non-NUL literal
byte, 256-byte encoding boundaries, 10 KiB literals, escapes, comment boundaries,
malformed input, and that rejected input leaves existing output unchanged. String-operation checks include bounds and
type errors, full-range integer formatting, the 1 MiB size boundary, retained
values, and arena exhaustion. Collection checks include mixed/nested arrays,
unsupported equality, empty fields, byte delimiters, and element/size limits.
File tests run each implementation in a separate temporary directory and compare
resulting bytes as well as status and output. They cover same-path copies,
recoverable failures, type checks before truncation, size/NUL rejection, and
handle closure under a low descriptor limit. Byte-set scans are checked against
raw-byte inputs, empty sets, bounds/type errors, large inputs without retained
scan allocations, and long whitespace/comment runs in compiler input. Buffered-write checks use `/dev/full`
when available; descriptor-limit checks require Unix, as does the Rust host.
Quotation checks cover nested/first-class values, branch and loop behavior,
map/filter stack isolation, malformed braces, nesting/call/step limits, retained
values, and file effects inside bodies. Definition checks cover forward and
mutually recursive calls, unused functions, name-encoding collisions, the
256-definition boundary, invalid names, and hidden stacks through named calls.
Native test programs run with their source removed and an empty executable
search path. `make sanitize` also runs this suite using the sanitized C host
and builds the generated native programs with AddressSanitizer and
UndefinedBehaviorSanitizer.

Remaining work includes improving compiler resource headroom, input-source
locations in diagnostics, and reducing the per-byte cost of large literals.
The current compiler can rebuild itself but is still a bounded prototype: it is not a full upstream
Kitten implementation, and it has no static stack-effect inference, modules,
explicit file streams, or general socket streams. New language features must preserve the repeatable
bootstrap and the independent interpreter comparisons.

The C backend is a deliberate portable first target. Direct machine-code
generation can be considered later; it is not required to eliminate the
interpreter dependency from the compiler's own execution.

## Sources and license

This compiler and runtime are original MIT-licensed code based on this
repository's [public C implementation](https://github.com/donomii/linc/blob/main/kitten.c)
and [MIT license](https://github.com/donomii/linc/blob/main/LICENSE). No new external
language implementation was consulted or copied for this bootstrap stage.
The socket helper follows the public API references and licenses recorded in
the [main README](../README.md#public-open-source-references).
