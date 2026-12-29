CC = cc
CFLAGS = -std=c11 -O2 -Wall -Wextra -Wpedantic
RUSTC = rustc
RUSTFLAGS = --edition=2021 -O -D warnings

.PHONY: all test test-c test-rust test-parity sanitize clean
all: kitten kitten-rs
kitten: kitten.c
	$(CC) $(CPPFLAGS) $(CFLAGS) kitten.c $(LDFLAGS) -o $@
kitten-rs: kitten.rs
	$(RUSTC) $(RUSTFLAGS) kitten.rs -o $@
test: test-c test-rust test-parity
test-c: kitten
	python3 tests/test.py ./kitten
test-rust: kitten-rs
	python3 tests/test.py ./kitten-rs
test-parity: kitten kitten-rs
	python3 tests/parity.py ./kitten ./kitten-rs
sanitize:
	$(CC) $(CPPFLAGS) -std=c11 -g -O1 -Wall -Wextra -Wpedantic -fsanitize=address,undefined -fno-omit-frame-pointer kitten.c $(LDFLAGS) -o kitten-sanitize
	ASAN_OPTIONS=detect_leaks=1 python3 tests/test.py ./kitten-sanitize
clean:
	rm -f kitten kitten-rs kitten-sanitize
