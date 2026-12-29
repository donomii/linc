# Native bootstrap compiler

`compile.ktn` is a compiler written in Linc. Either interpreter can run it to
translate a supported Linc program into C. A C11 compiler then produces a native
executable. The generated code calls the small helpers in `linc-native.h`
directly: it includes no source parser, word lookup, or interpreter executable.

This is the first bootstrap stage toward self-hosting, **not a fully self-hosted
compiler yet**. Its own source uses definitions, quotations, strings, arrays,
and file operations that this stage cannot compile.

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

- Signed 64-bit decimal integers and `true` / `false`.
- `dup drop swap over rot`.
- `+ - * / % < <= > >= = != not and or`.
- `arg-count arg parse-int try-parse-int byte-length`.
- `print say .s fail`.
- Spaces, tabs, CR, LF, and `//` line comments (including adjacent comments).

Strings can come from program arguments; source string literals are not yet
supported. Neither are definitions, quotations, combinators, collections, file
operations, or other words outside the list. Unsupported tokens fail compilation
before the output file is opened. Integer constants are range checked and
canonicalized, including `INT64_MIN`; arbitrary source text is never inserted
into generated C.

The compiler reads and translates the entire input before writing. It inherits
the host's 1 MiB text limits, 4,095-field limit for each `split` (including empty
fields during whitespace normalization), execution budget, and allocation
budget. Output writes are non-atomic. A future lexer should replace this
whitespace-based tokenization before supporting string literals.

The native runtime uses the same checked arithmetic, strict types, operand order,
4,096-value stack, and output behavior for this subset. It counts each source
token as an instruction. Diagnostics currently report an instruction index,
not source lines and columns; error wording may be less detailed than the
interpreters. No static stack-effect inference is claimed.

## Validation and next bootstrap stages

`make test-native` runs this compiler through both the C and Rust hosts and
requires identical generated C. It compiles that output with warnings treated
as errors, then compares native exit status, output, and error categories with
the interpreters. It also checks generated arithmetic, input rejection, and
that rejected input leaves existing output unchanged. Native test programs run
with their source removed and an empty executable search path. `make sanitize`
also runs this suite using the sanitized C host and builds the generated native
programs with AddressSanitizer and UndefinedBehaviorSanitizer.

The next stages are:

1. Add a real lexer and native string literals, then quotations and named
   definitions, retaining direct compiled calls and shared semantics.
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
