# Native bootstrap compiler

`compile.ktn` is a compiler written in Linc. Either interpreter can run it to
translate a supported Linc program into C. A C11 compiler then produces a native
executable. The generated code calls the small helpers in `linc-native.h`
directly: it includes no source parser, word lookup, or interpreter executable.

This is the first bootstrap stage toward self-hosting, **not a fully self-hosted
compiler yet**. Its own source still uses definitions, quotations, arrays, and
file operations that this stage cannot compile. String literals and a byte-oriented lexer are
now supported.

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

The executable needs neither interpreter, its source file, nor the runtime header
when running. It uses the system C runtime. Its command-line arguments are
program data; it has no interpreter options such as `-e` or `--help`.

## Supported subset

- Signed 64-bit decimal integers, `true` / `false`, and NUL-free string literals.
- `dup drop swap over rot`.
- `+ - * / % < <= > >= = != not and or`.
- `arg-count arg parse-int try-parse-int byte-length`.
- `print say .s fail`.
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

Strings can also come from program arguments. Definitions, quotations,
combinators, collections, file operations, and words outside the list remain
unsupported. Unsupported tokens fail compilation before the output file is
opened. Integer constants are range checked and canonicalized, including
`INT64_MIN`. Every literal byte becomes a fixed-width, three-digit octal C escape,
so quotes, backslashes, C trigraph sequences, and arbitrary input bytes cannot
alter generated C syntax. Literal strings live in static storage in the native
executable and need no allocation or interpreter at runtime.

The compiler reads and translates the entire input before writing. It inherits
the host's 1 MiB text limits, execution budget, and allocation budget. It accepts
at most 4,000 source tokens, reserving data-stack space for compiler temporaries;
other host limits can be reached sooner. Whitespace and comments no longer count
as `split` fields. Emitted instruction fragments are joined once at the end.
Encoding an individual string still repeatedly concatenates its escaped bytes,
so large literals can exhaust the host's allocation or execution budget before
the text limit. Output writes are non-atomic. Compilation diagnostics currently
point into the compiler source, rather than the input source being compiled.

The native runtime uses the same checked arithmetic, strict types, operand order,
4,096-value stack, and output behavior for this subset. It counts each source
token as an instruction. Diagnostics currently report an instruction index,
not source lines and columns; error wording may be less detailed than the
interpreters. No static stack-effect inference is claimed.

## Validation and next bootstrap stages

`make test-native` runs this compiler through both the C and Rust hosts and
requires identical generated C. It compiles that output with warnings treated
as errors, then compares native exit status, output, and error categories with
the interpreters. It also checks generated arithmetic, every non-NUL literal
byte, escapes, comment boundaries, malformed input, and that rejected input
leaves existing output unchanged. Native test programs run
with their source removed and an empty executable search path. `make sanitize`
also runs this suite using the sanitized C host and builds the generated native
programs with AddressSanitizer and UndefinedBehaviorSanitizer.

The next stages are:

1. Add quotations and named definitions, retaining direct compiled calls and
   shared semantics; improve lexer diagnostics and large-literal efficiency.
2. Add the collection, control-flow, and file primitives used by `compile.ktn`.
3. Compile the compiler itself using an interpreter-hosted bootstrap; run that
   native compiler to rebuild its own source.
4. Require successive native compiler stages to emit identical C and pass the
   shared supported-subset tests before declaring self-hosting complete.

The C backend is a deliberate portable first target. Direct machine-code
generation can be considered later; it is not required to eliminate the
interpreter dependency from the compiler's own execution.

## Sources and license

This compiler and runtime are original MIT-licensed code based on this
repository's [public C implementation](https://github.com/donomii/linc/blob/main/kitten.c)
and [MIT license](https://github.com/donomii/linc/blob/main/LICENSE). No new external
language implementation was consulted or copied for this bootstrap stage.
