CC = cc
CFLAGS = -std=c11 -O2 -Wall -Wextra -Wpedantic
RUSTC = rustc
RUSTFLAGS = --edition=2021 -O -D warnings
PYTHON = python3
NATIVE_SOURCE = examples/native-sum.ktn
NATIVE_OUTPUT = build/native-program

.PHONY: all test test-c test-rust test-parity test-native test-bootstrap bootstrap native sanitize clean
all: kitten kitten-rs
kitten: kitten.c
	$(CC) $(CPPFLAGS) $(CFLAGS) kitten.c $(LDFLAGS) -o $@
kitten-rs: kitten.rs
	$(RUSTC) $(RUSTFLAGS) kitten.rs -o $@
test: test-c test-rust test-parity test-bootstrap
test-c: kitten
	"$(PYTHON)" tests/test.py ./kitten
test-rust: kitten-rs
	"$(PYTHON)" tests/test.py ./kitten-rs
test-parity: kitten kitten-rs
	"$(PYTHON)" tests/parity.py ./kitten ./kitten-rs
test-native: kitten kitten-rs
	"$(PYTHON)" tests/native.py ./kitten ./kitten-rs "$(CC)"
test-bootstrap: kitten kitten-rs
	"$(PYTHON)" tests/bootstrap.py ./kitten ./kitten-rs "$(CC)"
bootstrap: kitten kitten-rs
	"$(PYTHON)" tests/bootstrap.py ./kitten ./kitten-rs "$(CC)" build/linc-compiler
native: kitten
	mkdir -p build
	./kitten native/compile.ktn "$(NATIVE_SOURCE)" build/native.c
	$(CC) $(CPPFLAGS) $(CFLAGS) -Inative build/native.c $(LDFLAGS) -o "$(NATIVE_OUTPUT)"
sanitize: kitten-rs
	$(CC) $(CPPFLAGS) -std=c11 -g -O1 -Wall -Wextra -Wpedantic -fsanitize=address,undefined -fno-omit-frame-pointer kitten.c $(LDFLAGS) -o kitten-sanitize
	ASAN_OPTIONS=detect_leaks=1 "$(PYTHON)" tests/test.py ./kitten-sanitize
	ASAN_OPTIONS=detect_leaks=1 LINC_NATIVE_CFLAGS="-fsanitize=address,undefined -fno-omit-frame-pointer" "$(PYTHON)" tests/bootstrap.py ./kitten-sanitize ./kitten-rs "$(CC)"
clean:
	rm -f kitten kitten-rs kitten-sanitize
