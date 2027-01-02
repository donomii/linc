/* Linc bootstrap native runtime. SPDX-License-Identifier: MIT
 * Original code derived from this repository's public C interpreter.
 * Compiled programs call these helpers directly; no source parser or word
 * dispatcher is linked into the executable.
 */
#ifndef LINC_NATIVE_H
#define LINC_NATIVE_H
#ifndef _POSIX_C_SOURCE
#define _POSIX_C_SOURCE 200809L
#endif
#include <errno.h>
#include <inttypes.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#if defined(__unix__) || defined(__APPLE__)
#include <arpa/inet.h>
#include <fcntl.h>
#include <poll.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>
#endif

#define N_STACK_LIMIT 4096
#define N_ARRAY_LIMIT (N_STACK_LIMIT - 1)
#define N_STRING_LIMIT (1024u * 1024u)
#define N_MEMORY_LIMIT (128u * 1024u * 1024u)

/* A single monotonic deadline covers connect, send, and receive. All socket
 * I/O is nonblocking; every retry checks the remaining budget. */
#if defined(CLOCK_MONOTONIC) && (defined(MSG_NOSIGNAL) || defined(SO_NOSIGPIPE))
static inline int64_t n_tcp_clock(void) {
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now)) return -1;
    return (int64_t)now.tv_sec * 1000 + now.tv_nsec / 1000000;
}
static inline bool n_tcp_wait(int fd, short events, int64_t deadline) {
    for (;;) {
        int64_t now = n_tcp_clock();
        if (now < 0 || now >= deadline) return false;
        struct pollfd ready = {.fd = fd, .events = events};
        int result = poll(&ready, 1, (int)(deadline - now));
        if (result > 0) return true; /* send/recv or SO_ERROR diagnoses errors. */
        if (result == 0 || errno != EINTR) return false;
    }
}
#endif
static inline bool n_tcp_exchange(const char *request, const char *host, int64_t port,
                                  int64_t timeout, char *response, size_t *length) {
    *length = 0;
#if defined(CLOCK_MONOTONIC) && (defined(MSG_NOSIGNAL) || defined(SO_NOSIGPIPE))
    int64_t start = n_tcp_clock();
    if (start < 0) return false;
    int64_t deadline = start + timeout;
    struct sockaddr_in address = {0};
    address.sin_family = AF_INET;
    address.sin_port = htons((uint16_t)port);
    if (inet_pton(AF_INET, host, &address.sin_addr) != 1) return false;
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd < 0) return false;
    bool success = false;
    int flags = fcntl(fd, F_GETFL, 0);
    if (flags < 0 || fcntl(fd, F_SETFL, flags | O_NONBLOCK) < 0) goto done;
    int send_flags = 0;
#ifdef MSG_NOSIGNAL
    send_flags = MSG_NOSIGNAL;
#else
    int no_sigpipe = 1;
    if (setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &no_sigpipe, sizeof(no_sigpipe))) goto done;
#endif
    if (connect(fd, (struct sockaddr *)&address, sizeof(address))) {
        if (errno != EINPROGRESS || !n_tcp_wait(fd, POLLOUT, deadline)) goto done;
        int error = 0;
        socklen_t size = sizeof(error);
        if (getsockopt(fd, SOL_SOCKET, SO_ERROR, &error, &size) || error) goto done;
    }
    size_t sent = 0, request_length = strlen(request);
    while (sent < request_length) {
        if (!n_tcp_wait(fd, POLLOUT, deadline)) goto done;
        ssize_t count = send(fd, request + sent, request_length - sent, send_flags);
        if (count > 0) sent += (size_t)count;
        else if (count == 0 || (errno != EINTR && errno != EAGAIN && errno != EWOULDBLOCK)) goto done;
    }
    if (shutdown(fd, SHUT_WR)) goto done;
    for (;;) {
        if (!n_tcp_wait(fd, POLLIN, deadline)) goto done;
        ssize_t count = recv(fd, response + *length, N_STRING_LIMIT + 1 - *length, 0);
        if (count == 0) { success = true; break; }
        if (count < 0) {
            if (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK) continue;
            goto done;
        }
        if (memchr(response + *length, '\0', (size_t)count)) goto done;
        *length += (size_t)count;
        if (*length > N_STRING_LIMIT) goto done;
    }
done:
    /* Close before allocating a language value, including every failure path.
     * Never retry close: an interrupted close may already release the fd. */
    if (close(fd)) success = false;
    return success;
#else
    (void)request; (void)host; (void)port; (void)timeout; (void)response;
    return false;
#endif
}

typedef struct NArray NArray;
typedef void (*NQuotation)(void);
typedef enum { N_INTEGER, N_BOOLEAN, N_STRING, N_ARRAY, N_QUOTATION } NType;
typedef struct {
    NType type;
    union {
        int64_t integer; bool boolean; const char *string; const NArray *array; NQuotation quotation;
    } as;
} NValue;
struct NArray { size_t length; NValue items[]; };
static NValue n_stack[N_STACK_LIMIT];
static size_t n_size, n_step, n_floor, n_depth;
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
    if (n_size - n_floor < count) n_fail("stack underflow");
}
static inline void n_push(NValue value) {
    if (n_size == N_STACK_LIMIT) n_fail("stack overflow");
    n_stack[n_size++] = value;
}
static inline void n_push_i(int64_t n) { n_push((NValue){.type = N_INTEGER, .as.integer = n}); }
static inline void n_push_b(bool b) { n_push((NValue){.type = N_BOOLEAN, .as.boolean = b}); }
static inline void n_push_s(const char *s) { n_push((NValue){.type = N_STRING, .as.string = s}); }
static inline void n_stack_depth(void) { n_push_i((int64_t)(n_size - n_floor)); }
static inline NValue n_pop(NType type) {
    n_need(1);
    NValue value = n_stack[--n_size];
    if (value.type != type) {
        if (type == N_INTEGER) n_fail("expected integer");
        if (type == N_BOOLEAN) n_fail("expected boolean");
        if (type == N_QUOTATION) n_fail("expected quotation");
        if (type == N_ARRAY) n_fail("expected array");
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
        else if (a.type == N_STRING) equal = !strcmp(a.as.string, b.as.string);
        else if (a.type == N_QUOTATION) n_fail("quotation equality is not supported");
        else n_fail("array equality is not supported");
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
/* Byte-set scans use fixed scratch storage and borrow both strings. */
static inline void n_byte_scan(bool skip) {
    int64_t start = n_pop(N_INTEGER).as.integer;
    const unsigned char *set = (const unsigned char *)n_pop(N_STRING).as.string;
    const unsigned char *text = (const unsigned char *)n_pop(N_STRING).as.string;
    size_t length = strlen((const char *)text);
    if (start < 0 || (uint64_t)start > length) n_fail("byte scan start out of range");
    if (length > INT64_MAX) n_fail("string length out of range");
    bool members[256] = {false};
    for (; *set; ++set) members[*set] = true;
    size_t index = (size_t)start;
    while (index < length && members[text[index]] == skip) ++index;
    n_push_i(!skip && index == length ? -1 : (int64_t)index);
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
/* Callers bound lengths by N_ARRAY_LIMIT before allocating. */
static inline NArray *n_new_array(size_t length) {
    NArray *array = n_allocate(sizeof(*array) + length * sizeof(NValue));
    array->length = length;
    return array;
}
static inline void n_array_set(void) {
    n_need(1);
    NValue value = n_stack[--n_size];
    int64_t index = n_pop(N_INTEGER).as.integer;
    const NArray *array = n_pop(N_ARRAY).as.array;
    if (index < 0 || (uint64_t)index >= array->length) n_fail("array index out of range");
    NArray *result = n_new_array(array->length);
    memcpy(result->items, array->items, array->length * sizeof(NValue));
    result->items[(size_t)index] = value;
    n_push((NValue){.type = N_ARRAY, .as.array = result});
}
static inline void n_array_slice(void) {
    int64_t count = n_pop(N_INTEGER).as.integer;
    int64_t start = n_pop(N_INTEGER).as.integer;
    const NArray *array = n_pop(N_ARRAY).as.array;
    if (start < 0 || count < 0 || (uint64_t)start > array->length ||
        (uint64_t)count > array->length - (size_t)start)
        n_fail("array slice out of range");
    NArray *result = n_new_array((size_t)count);
    memcpy(result->items, array->items + (size_t)start, result->length * sizeof(NValue));
    n_push((NValue){.type = N_ARRAY, .as.array = result});
}
static inline void n_string_bytes(void) {
    const unsigned char *text = (const unsigned char *)n_pop(N_STRING).as.string;
    size_t length = strlen((const char *)text);
    if (length > N_ARRAY_LIMIT) n_fail("string-bytes exceeds 4095 element limit");
    NArray *array = n_new_array(length);
    for (size_t i = 0; i < length; ++i)
        array->items[i] = (NValue){.type = N_INTEGER, .as.integer = text[i]};
    n_push((NValue){.type = N_ARRAY, .as.array = array});
}
static inline void n_bytes_string(void) {
    const NArray *array = n_pop(N_ARRAY).as.array;
    for (size_t i = 0; i < array->length; ++i) {
        if (array->items[i].type != N_INTEGER) n_fail("bytes-string requires integer elements");
        int64_t byte = array->items[i].as.integer;
        if (byte < 1 || byte > 255) n_fail("bytes-string byte must be in 1..255");
    }
    unsigned char *text = n_allocate(array->length + 1);
    for (size_t i = 0; i < array->length; ++i)
        text[i] = (unsigned char)array->items[i].as.integer;
    n_push_s((char *)text);
}
static inline void n_array_reverse(void) {
    const NArray *array = n_pop(N_ARRAY).as.array;
    NArray *result = n_new_array(array->length);
    for (size_t i = 0; i < array->length; ++i)
        result->items[i] = array->items[array->length - 1 - i];
    n_push((NValue){.type = N_ARRAY, .as.array = result});
}
static inline void n_array_concat(void) {
    const NArray *right = n_pop(N_ARRAY).as.array;
    const NArray *left = n_pop(N_ARRAY).as.array;
    if (right->length > N_ARRAY_LIMIT - left->length) n_fail("array exceeds 4095 element limit");
    NArray *result = n_new_array(left->length + right->length);
    memcpy(result->items, left->items, left->length * sizeof(NValue));
    memcpy(result->items + left->length, right->items, right->length * sizeof(NValue));
    n_push((NValue){.type = N_ARRAY, .as.array = result});
}
static inline void n_unpack(void) {
    const NArray *array = n_pop(N_ARRAY).as.array;
    if (array->length > N_STACK_LIMIT - n_size) n_fail("stack overflow");
    memcpy(n_stack + n_size, array->items, array->length * sizeof(NValue));
    n_size += array->length;
}
static inline void n_pack(void) {
    int64_t count = n_pop(N_INTEGER).as.integer;
    if (count < 0) n_fail("pack requires a nonnegative count");
    if ((uint64_t)count > n_size - n_floor) n_fail("pack count exceeds available stack values");
    size_t length = (size_t)count; /* Bounded by the stack limit. */
    NArray *array = n_new_array(length);
    n_size -= length;
    memcpy(array->items, n_stack + n_size, length * sizeof(NValue));
    n_push((NValue){.type = N_ARRAY, .as.array = array});
}
/* Quotations are static compiled functions, shared by value like interpreter
 * quotation nodes. Calls count depth even when the body is empty. */
static inline void n_push_q(NQuotation body) {
    n_push((NValue){.type = N_QUOTATION, .as.quotation = body});
}
static inline void n_execute(NQuotation body) {
    if (++n_depth > 256) n_fail("call depth limit exceeded");
    body();
    --n_depth;
}
static inline void n_call(void) { n_execute(n_pop(N_QUOTATION).as.quotation); }
static inline void n_dip(void) {
    NQuotation body = n_pop(N_QUOTATION).as.quotation;
    n_need(1);
    NValue saved = n_stack[--n_size];
    n_execute(body);
    n_push(saved);
}
static inline void n_if(void) {
    NQuotation otherwise = n_pop(N_QUOTATION).as.quotation;
    NQuotation then = n_pop(N_QUOTATION).as.quotation;
    bool condition = n_pop(N_BOOLEAN).as.boolean;
    n_execute(condition ? then : otherwise);
}
static inline void n_times(void) {
    NQuotation body = n_pop(N_QUOTATION).as.quotation;
    int64_t count = n_pop(N_INTEGER).as.integer;
    if (count < 0) n_fail("times requires a nonnegative count");
    for (int64_t i = 0; i < count; ++i) { n_tick(); n_execute(body); }
}
static inline void n_while(void) {
    NQuotation body = n_pop(N_QUOTATION).as.quotation;
    NQuotation condition = n_pop(N_QUOTATION).as.quotation;
    for (;;) {
        n_tick();
        n_execute(condition);
        if (!n_pop(N_BOOLEAN).as.boolean) break;
        n_execute(body);
    }
}
static inline void n_each(void) {
    NQuotation body = n_pop(N_QUOTATION).as.quotation;
    const NArray *array = n_pop(N_ARRAY).as.array;
    for (size_t i = 0; i < array->length; ++i) {
        n_tick(); n_push(array->items[i]); n_execute(body);
    }
}
static inline void n_fold(void) {
    NQuotation body = n_pop(N_QUOTATION).as.quotation;
    const NArray *array = n_pop(N_ARRAY).as.array;
    n_need(1);
    NValue accumulator = n_stack[--n_size];
    size_t saved_floor = n_floor, base = n_size;
    n_floor = base;
    for (size_t i = 0; i < array->length; ++i) {
        n_tick(); n_push(accumulator); n_push(array->items[i]); n_execute(body);
        if (n_size != base + 1) n_fail("fold quotation must leave exactly one value");
        accumulator = n_stack[--n_size];
    }
    n_floor = saved_floor;
    n_push(accumulator);
}
static inline void n_transform(bool filtering) {
    NQuotation body = n_pop(N_QUOTATION).as.quotation;
    const NArray *array = n_pop(N_ARRAY).as.array;
    NArray *result = n_new_array(array->length);
    result->length = 0;
    size_t saved_floor = n_floor, base = n_size;
    n_floor = base;
    for (size_t i = 0; i < array->length; ++i) {
        n_tick(); n_push(array->items[i]); n_execute(body);
        if (n_size != base + 1)
            n_fail(filtering ? "filter quotation must leave exactly one value"
                             : "map quotation must leave exactly one value");
        if (filtering) {
            if (n_pop(N_BOOLEAN).as.boolean)
                result->items[result->length++] = array->items[i];
        } else result->items[result->length++] = n_stack[--n_size];
    }
    n_floor = saved_floor;
    n_push((NValue){.type = N_ARRAY, .as.array = result});
}
static inline void n_array_length(void) {
    n_push_i((int64_t)n_pop(N_ARRAY).as.array->length);
}
static inline void n_array_at(void) {
    int64_t index = n_pop(N_INTEGER).as.integer;
    const NArray *array = n_pop(N_ARRAY).as.array;
    if (index < 0 || (uint64_t)index >= array->length) n_fail("array index out of range");
    n_push(array->items[(size_t)index]);
}
static inline void n_split(void) {
    const char *separator = n_pop(N_STRING).as.string;
    const char *text = n_pop(N_STRING).as.string;
    size_t separator_length = strlen(separator), text_length = strlen(text);
    if (!separator_length) n_fail("split requires a nonempty delimiter");
    if (text_length > N_STRING_LIMIT) n_fail("split input exceeds 1 MiB limit");
    const char *start = text, *match;
    size_t count = 1;
    while ((match = strstr(start, separator))) {
        if (count == N_ARRAY_LIMIT) n_fail("split exceeds 4095 element limit");
        ++count;
        start = match + separator_length;
    }
    NArray *array = n_new_array(count);
    start = text;
    for (size_t i = 0; i < count; ++i) {
        match = strstr(start, separator);
        size_t length = (size_t)((match ? match : text + text_length) - start);
        array->items[i] = (NValue){.type = N_STRING, .as.string = n_copy_text(start, length)};
        if (match) start = match + separator_length;
    }
    n_push((NValue){.type = N_ARRAY, .as.array = array});
}
static inline void n_join(void) {
    const char *separator = n_pop(N_STRING).as.string;
    const NArray *array = n_pop(N_ARRAY).as.array;
    size_t separator_length = strlen(separator), length = 0;
    for (size_t i = 0; i < array->length; ++i) {
        if (array->items[i].type != N_STRING) n_fail("join requires string elements");
        if (i) {
            if (separator_length > N_STRING_LIMIT - length) n_fail("joined string exceeds 1 MiB limit");
            length += separator_length;
        }
        size_t item_length = strlen(array->items[i].as.string);
        if (item_length > N_STRING_LIMIT - length) n_fail("joined string exceeds 1 MiB limit");
        length += item_length;
    }
    char *text = n_allocate(length + 1), *cursor = text;
    for (size_t i = 0; i < array->length; ++i) {
        if (i) {
            memcpy(cursor, separator, separator_length);
            cursor += separator_length;
        }
        size_t item_length = strlen(array->items[i].as.string);
        memcpy(cursor, array->items[i].as.string, item_length);
        cursor += item_length;
    }
    n_push_s(text);
}
static inline _Noreturn void n_io_fail(const char *operation, const char *path, int error) {
    fprintf(stderr, "<native>:instruction %zu: error: cannot %s file '%s': %s\n",
            n_step, operation, path, strerror(error));
    n_cleanup();
    exit(EXIT_FAILURE);
}
static inline void n_tcp_request(bool recoverable) {
    int64_t timeout = n_pop(N_INTEGER).as.integer;
    int64_t port = n_pop(N_INTEGER).as.integer;
    const char *host = n_pop(N_STRING).as.string;
    const char *request = n_pop(N_STRING).as.string;
    if (port < 1 || port > 65535) n_fail("TCP port must be in 1..65535");
    if (timeout < 1 || timeout > 60000) n_fail("TCP timeout must be in 1..60000 ms");
    static char response[N_STRING_LIMIT + 1];
    size_t length;
    bool success = n_tcp_exchange(request, host, port, timeout, response, &length);
    if (!success && !recoverable) n_fail("TCP request failed");
    n_push_s(success ? n_copy_text(response, length) : "");
    if (recoverable) n_push_b(success);
}
static inline void n_read_line(void) {
    static char text[N_STRING_LIMIT + 1];
    size_t length = 0;
    int byte = EOF;
    while (length <= N_STRING_LIMIT) {
        byte = fgetc(stdin);
        if (byte == EOF || byte == '\n') break;
        text[length++] = (char)byte;
    }
    if (ferror(stdin)) n_fail("cannot read standard input");
    if (length > N_STRING_LIMIT) n_fail("line exceeds 1048576 byte limit");
    if (memchr(text, '\0', length)) n_fail("NUL byte in line");
    n_push_s(n_copy_text(text, length));
    n_push_b(length > 0 || byte == '\n');
}
static inline void n_read_file(bool recoverable) {
    const char *path = n_pop(N_STRING).as.string;
    FILE *input = fopen(path, "rb");
    const char *operation = input ? NULL : "open", *problem = NULL;
    int error = errno;
    /* Reused scratch storage is outside the arena; retain only valid contents. */
    static char buffer[N_STRING_LIMIT + 1];
    size_t length = 0, got;
    if (input) {
        while ((got = fread(buffer + length, 1, sizeof(buffer) - length, input))) {
            length += got;
            if (length > N_STRING_LIMIT) {
                problem = "file exceeds 1048576 byte limit";
                break;
            }
        }
        if (!problem && ferror(input)) { operation = "read"; error = errno; }
        if (!problem && !operation && memchr(buffer, '\0', length)) problem = "NUL byte in file";
        int closed = fclose(input);
        if (!problem && !operation && closed) { operation = "close"; error = errno; }
    }
    bool success = !problem && !operation;
    if (!success && !recoverable) {
        if (problem) n_fail(problem);
        n_io_fail(operation, path, error);
    }
    /* Close before allocation, including allocation failures. Rejected reads
     * expose no partial data and consume no arena space. */
    n_push_s(success ? n_copy_text(buffer, length) : "");
    if (recoverable) n_push_b(success);
}
static inline void n_write_file(bool recoverable, bool append) {
    const char *path = n_pop(N_STRING).as.string;
    const char *text = n_pop(N_STRING).as.string; /* Check both before opening. */
    FILE *output = fopen(path, append ? "ab" : "wb");
    bool success = false;
    if (!output && !recoverable) n_io_fail("open", path, errno);
    if (output) {
        size_t length = strlen(text), written = fwrite(text, 1, length, output);
        bool write_failed = written != length || ferror(output);
        int write_error = errno;
        int closed = fclose(output); /* Includes buffered write failures. */
        int close_error = errno;
        if (!recoverable && write_failed) n_io_fail("write", path, write_error);
        if (!recoverable && closed) n_io_fail("close", path, close_error);
        success = !write_failed && !closed;
    }
    if (recoverable) n_push_b(success);
}
static inline void n_fail_word(void) { n_fail(n_pop(N_STRING).as.string); }
static inline void n_display(NValue value) {
    if (value.type == N_INTEGER) printf("%" PRId64, value.as.integer);
    else if (value.type == N_BOOLEAN) fputs(value.as.boolean ? "true" : "false", stdout);
    else if (value.type == N_STRING) fputs(value.as.string, stdout);
    else if (value.type == N_QUOTATION) fputs("<quotation>", stdout);
    else fputs("<array>", stdout);
}
static inline void n_print(int mode) {
    if (mode == 2) {
        for (size_t i = n_floor; i < n_size; ++i) {
            if (i != n_floor) putchar(' ');
            n_display(n_stack[i]);
        }
    } else { n_need(1); n_display(n_stack[--n_size]); }
    if (mode) putchar('\n');
}
static inline void n_flush(void) {
    if (fflush(stdout) == EOF || ferror(stdout)) n_fail("cannot write standard output");
}
static inline void n_init(int argc, char **argv) { n_argc = argc - 1; n_argv = argv + 1; }
static inline int n_finish(void) {
    n_flush();
    n_cleanup();
    return 0;
}
#endif
