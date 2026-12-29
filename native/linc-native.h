/* Linc bootstrap native runtime. SPDX-License-Identifier: MIT
 * Original code derived from this repository's public C interpreter.
 * Compiled programs call these helpers directly; no source parser or word
 * dispatcher is linked into the executable.
 */
#ifndef LINC_NATIVE_H
#define LINC_NATIVE_H
#include <errno.h>
#include <inttypes.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define N_STRING_LIMIT (1024u * 1024u)
#define N_MEMORY_LIMIT (128u * 1024u * 1024u)

typedef enum { N_INTEGER, N_BOOLEAN, N_STRING } NType;
typedef struct {
    NType type;
    union { int64_t integer; bool boolean; const char *string; } as;
} NValue;
static NValue n_stack[4096];
static size_t n_size, n_step;
static int n_argc;
static char **n_argv;

/* Runtime allocations are retained until normal or exceptional exit, as in
 * the C interpreter. Static literal strings and argv are borrowed. */
typedef struct NMemory {
    struct NMemory *next;
    max_align_t alignment;
    unsigned char data[];
} NMemory;
static NMemory *n_memory;
static size_t n_memory_bytes;

static inline void n_cleanup(void) {
    while (n_memory) {
        NMemory *next = n_memory->next;
        free(n_memory);
        n_memory = next;
    }
    n_memory_bytes = 0;
}
static inline _Noreturn void n_fail(const char *message) {
    fprintf(stderr, "<native>:instruction %zu: error: %s\n", n_step, message);
    n_cleanup();
    exit(EXIT_FAILURE);
}
static inline void *n_allocate(size_t size) {
    if (size > N_MEMORY_LIMIT - sizeof(NMemory) ||
        size + sizeof(NMemory) > N_MEMORY_LIMIT - n_memory_bytes)
        n_fail("memory limit exceeded");
    NMemory *block = calloc(1, sizeof(*block) + size);
    if (!block) n_fail("out of memory");
    n_memory_bytes += sizeof(*block) + size;
    block->next = n_memory;
    n_memory = block;
    return block->data;
}
static inline char *n_copy_text(const char *text, size_t length) {
    char *copy = n_allocate(length + 1);
    memcpy(copy, text, length);
    return copy;
}
static inline void n_tick(void) {
    if (++n_step > 1000000) n_fail("execution step limit exceeded");
}
static inline void n_need(size_t count) {
    if (n_size < count) n_fail("stack underflow");
}
static inline void n_push(NValue value) {
    if (n_size == 4096) n_fail("stack overflow");
    n_stack[n_size++] = value;
}
static inline void n_push_i(int64_t n) { n_push((NValue){.type = N_INTEGER, .as.integer = n}); }
static inline void n_push_b(bool b) { n_push((NValue){.type = N_BOOLEAN, .as.boolean = b}); }
static inline void n_push_s(const char *s) { n_push((NValue){.type = N_STRING, .as.string = s}); }
static inline NValue n_pop(NType type) {
    n_need(1);
    NValue value = n_stack[--n_size];
    if (value.type != type) {
        if (type == N_INTEGER) n_fail("expected integer");
        if (type == N_BOOLEAN) n_fail("expected boolean");
        n_fail("expected string");
    }
    return value;
}
static inline void n_stack_word(int op) {
    if (op == 0) { n_need(1); n_push(n_stack[n_size - 1]); }
    else if (op == 1) { n_need(1); --n_size; }
    else if (op == 2) {
        n_need(2); NValue a = n_stack[n_size - 1];
        n_stack[n_size - 1] = n_stack[n_size - 2]; n_stack[n_size - 2] = a;
    } else if (op == 3) { n_need(2); n_push(n_stack[n_size - 2]); }
    else {
        n_need(3); NValue a = n_stack[n_size - 3];
        n_stack[n_size - 3] = n_stack[n_size - 2];
        n_stack[n_size - 2] = n_stack[n_size - 1]; n_stack[n_size - 1] = a;
    }
}
static inline void n_arithmetic(char op) {
    int64_t b = n_pop(N_INTEGER).as.integer, a = n_pop(N_INTEGER).as.integer, result = 0;
    switch (op) {
    case '+':
        if ((b > 0 && a > INT64_MAX - b) || (b < 0 && a < INT64_MIN - b)) n_fail("integer overflow");
        result = a + b; break;
    case '-':
        if ((b < 0 && a > INT64_MAX + b) || (b > 0 && a < INT64_MIN + b)) n_fail("integer overflow");
        result = a - b; break;
    case '*':
        if (a > 0 ? (b > 0 ? a > INT64_MAX / b : b < INT64_MIN / a)
                  : (a < 0 && (b > 0 ? a < INT64_MIN / b : b < 0 && a < INT64_MAX / b)))
            n_fail("integer overflow");
        result = a * b; break;
    case '/': case '%':
        if (!b) n_fail("division by zero");
        if (a == INT64_MIN && b == -1) n_fail("integer overflow");
        result = op == '/' ? a / b : a % b; break;
    }
    n_push_i(result);
}
static inline void n_compare(int op) {
    int64_t b = n_pop(N_INTEGER).as.integer, a = n_pop(N_INTEGER).as.integer;
    n_push_b(op == 0 ? a < b : op == 1 ? a <= b : op == 2 ? a > b : a >= b);
}
static inline void n_equal(bool negate) {
    n_need(2);
    NValue b = n_stack[--n_size], a = n_stack[--n_size];
    bool equal = false;
    if (a.type == b.type) {
        if (a.type == N_INTEGER) equal = a.as.integer == b.as.integer;
        else if (a.type == N_BOOLEAN) equal = a.as.boolean == b.as.boolean;
        else equal = !strcmp(a.as.string, b.as.string);
    }
    n_push_b(negate ? !equal : equal);
}
static inline void n_logic(int op) {
    bool b = n_pop(N_BOOLEAN).as.boolean;
    if (!op) { n_push_b(!b); return; }
    bool a = n_pop(N_BOOLEAN).as.boolean;
    n_push_b(op == 1 ? a && b : a || b);
}
static inline void n_arg_count(void) { n_push_i(n_argc); }
static inline void n_arg(void) {
    int64_t index = n_pop(N_INTEGER).as.integer;
    if (index < 0 || index >= n_argc) n_fail("argument index out of range");
    n_push((NValue){.type = N_STRING, .as.string = n_argv[index]});
}
static inline void n_parse_int(bool recoverable) {
    const char *text = n_pop(N_STRING).as.string, *digits = text;
    if (*digits == '+' || *digits == '-') ++digits;
    bool valid = *digits != '\0';
    for (; *digits; ++digits) if (*digits < '0' || *digits > '9') valid = false;
    intmax_t number = 0;
    if (valid) {
        errno = 0; number = strtoimax(text, NULL, 10);
        valid = errno != ERANGE && number >= INT64_MIN && number <= INT64_MAX;
    }
    if (!valid && !recoverable) n_fail("invalid integer string: expected signed 64-bit decimal");
    n_push_i(valid ? (int64_t)number : 0);
    if (recoverable) n_push_b(valid);
}
static inline void n_byte_length(void) {
    size_t length = strlen(n_pop(N_STRING).as.string);
    if (length > INT64_MAX) n_fail("string length out of range");
    n_push_i((int64_t)length);
}
static inline void n_byte_at(void) {
    int64_t index = n_pop(N_INTEGER).as.integer;
    const char *text = n_pop(N_STRING).as.string;
    if (index < 0 || (uint64_t)index >= strlen(text))
        n_fail("byte index out of range");
    n_push_i((unsigned char)text[index]);
}
static inline void n_byte_slice(void) {
    int64_t count = n_pop(N_INTEGER).as.integer;
    int64_t start = n_pop(N_INTEGER).as.integer;
    const char *text = n_pop(N_STRING).as.string;
    size_t length = strlen(text);
    if (start < 0 || count < 0 || (uint64_t)start > length ||
        (uint64_t)count > length - (size_t)start)
        n_fail("byte slice out of range");
    if ((uint64_t)count > N_STRING_LIMIT) n_fail("byte slice exceeds 1 MiB limit");
    n_push_s(n_copy_text(text + (size_t)start, (size_t)count));
}
static inline void n_concat(void) {
    const char *right = n_pop(N_STRING).as.string;
    const char *left = n_pop(N_STRING).as.string;
    size_t left_length = strlen(left), right_length = strlen(right);
    if (left_length > N_STRING_LIMIT || right_length > N_STRING_LIMIT - left_length)
        n_fail("concatenated string exceeds 1 MiB limit");
    char *text = n_allocate(left_length + right_length + 1);
    memcpy(text, left, left_length);
    memcpy(text + left_length, right, right_length);
    n_push_s(text);
}
static inline void n_format_int(void) {
    int64_t value = n_pop(N_INTEGER).as.integer;
    char text[21]; /* Sign, 19 decimal digits, and NUL. */
    int length = snprintf(text, sizeof(text), "%" PRId64, value);
    if (length < 0 || (size_t)length >= sizeof(text)) n_fail("cannot format integer");
    n_push_s(n_copy_text(text, (size_t)length));
}
static inline void n_fail_word(void) { n_fail(n_pop(N_STRING).as.string); }
static inline void n_display(NValue value) {
    if (value.type == N_INTEGER) printf("%" PRId64, value.as.integer);
    else if (value.type == N_BOOLEAN) fputs(value.as.boolean ? "true" : "false", stdout);
    else fputs(value.as.string, stdout);
}
static inline void n_print(int mode) {
    if (mode == 2) {
        for (size_t i = 0; i < n_size; ++i) {
            if (i) putchar(' ');
            n_display(n_stack[i]);
        }
    } else { n_need(1); n_display(n_stack[--n_size]); }
    if (mode) putchar('\n');
}
static inline void n_init(int argc, char **argv) { n_argc = argc - 1; n_argv = argv + 1; }
static inline int n_finish(void) {
    if (fflush(stdout) == EOF || ferror(stdout)) n_fail("cannot write standard output");
    n_cleanup();
    return 0;
}
#endif
