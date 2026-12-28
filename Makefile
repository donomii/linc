CC = cc
CFLAGS = -std=c11 -O2 -Wall -Wextra -Wpedantic

.PHONY: all test sanitize clean
all: kitten
kitten: kitten.c
	$(CC) $(CPPFLAGS) $(CFLAGS) kitten.c $(LDFLAGS) -o $@
test: kitten
	python3 tests/test.py ./kitten
sanitize:
	$(CC) $(CPPFLAGS) -std=c11 -g -O1 -Wall -Wextra -Wpedantic -fsanitize=address,undefined -fno-omit-frame-pointer kitten.c $(LDFLAGS) -o kitten-sanitize
	ASAN_OPTIONS=detect_leaks=1 python3 tests/test.py ./kitten-sanitize
clean:
	rm -f kitten kitten-sanitize
