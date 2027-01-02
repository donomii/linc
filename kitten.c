/* Linc: a small Kitten-inspired interpreter. SPDX-License-Identifier: MIT
 * Build: cc -std=c11 -Wall -Wextra -Wpedantic -O2 kitten.c -o kitten
 * All runtime and parser code lives in this file; no external dependencies.
 */
#ifndef _POSIX_C_SOURCE
#define _POSIX_C_SOURCE 200809L
#endif
#include <ctype.h>
#include <errno.h>
#include <inttypes.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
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

#define SOURCE_LIMIT (1024u * 1024u)
#define STRING_LIMIT (1024u * 1024u)
#define MEMORY_LIMIT (128u * 1024u * 1024u)
#define STACK_LIMIT 4096
#define ARRAY_LIMIT (STACK_LIMIT - 1)
#define WORD_LIMIT 256
#define DEPTH_LIMIT 256
#define STEP_LIMIT 1000000u

typedef struct Node Node;
typedef struct Array Array;
typedef enum { INTEGER, BOOLEAN, STRING, QUOTATION, ARRAY } Type;
typedef struct {
    Type type;
    union {
        int64_t integer; bool boolean; char *string; Node *quotation; Array *array;
    } as;
} Value;
struct Array { size_t length; Value items[]; };
struct Node {
    bool is_word;
    char *word;
    Value value;
    size_t line, column;
    Node *next;
};
typedef struct Memory {
    struct Memory *next;
    max_align_t alignment;
    unsigned char data[];
} Memory;
typedef struct { char *name; Node *body; } Word;
typedef struct {
    const char *source, *cursor, *filename;
    size_t line, column;
} Parser;
static Memory *memory;
static size_t memory_bytes;
static Value stack[STACK_LIMIT];
static size_t stack_size, stack_floor, word_count, steps;
static Word words[WORD_LIMIT];
static int program_argc;
static char **program_argv;
static const char *filename = "<input>";
static size_t error_line = 1, error_column = 1;

/* A single monotonic deadline covers connect, send, and receive. All socket
 * I/O is nonblocking; every retry checks the remaining budget. */
#if defined(CLOCK_MONOTONIC) && (defined(MSG_NOSIGNAL) || defined(SO_NOSIGPIPE))
static int64_t tcp_clock(void) {
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now)) return -1;
    return (int64_t)now.tv_sec * 1000 + now.tv_nsec / 1000000;
}
static bool tcp_wait(int fd, short events, int64_t deadline) {
    for (;;) {
        int64_t now = tcp_clock();
        if (now < 0 || now >= deadline) return false;
        struct pollfd ready = {.fd = fd, .events = events};
        int result = poll(&ready, 1, (int)(deadline - now));
        if (result > 0) return true; /* send/recv or SO_ERROR diagnoses errors. */
        if (result == 0 || errno != EINTR) return false;
    }
}
#endif
static bool tcp_exchange(const char *request, const char *host, int64_t port,
                         int64_t timeout, char *response, size_t *length) {
    *length = 0;
#if defined(CLOCK_MONOTONIC) && (defined(MSG_NOSIGNAL) || defined(SO_NOSIGPIPE))
    int64_t start = tcp_clock();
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
        if (errno != EINPROGRESS || !tcp_wait(fd, POLLOUT, deadline)) goto done;
        int error = 0;
        socklen_t size = sizeof(error);
        if (getsockopt(fd, SOL_SOCKET, SO_ERROR, &error, &size) || error) goto done;
    }
    size_t sent = 0, request_length = strlen(request);
    while (sent < request_length) {
        if (!tcp_wait(fd, POLLOUT, deadline)) goto done;
        ssize_t count = send(fd, request + sent, request_length - sent, send_flags);
        if (count > 0) sent += (size_t)count;
        else if (count == 0 || (errno != EINTR && errno != EAGAIN && errno != EWOULDBLOCK)) goto done;
    }
    if (shutdown(fd, SHUT_WR)) goto done;
    for (;;) {
        if (!tcp_wait(fd, POLLIN, deadline)) goto done;
        ssize_t count = recv(fd, response + *length, STRING_LIMIT + 1 - *length, 0);
        if (count == 0) { success = true; break; }
        if (count < 0) {
            if (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK) continue;
            goto done;
        }
        if (memchr(response + *length, '\0', (size_t)count)) goto done;
        *length += (size_t)count;
        if (*length > STRING_LIMIT) goto done;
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

static void cleanup(void) {
    while (memory) {
        Memory *next = memory->next;
        free(memory);
        memory = next;
    }
    memory_bytes = 0;
}
static _Noreturn void fail(const char *format, ...) {
    va_list args;
    fprintf(stderr, "%s:%zu:%zu: error: ", filename, error_line, error_column);
    va_start(args, format);
    vfprintf(stderr, format, args);
    va_end(args);
    fputc('\n', stderr);
    cleanup();
    exit(EXIT_FAILURE);
}
static void *allocate(size_t size) {
    /* Include arena headers and check the addition before allocating. */
    if (size > MEMORY_LIMIT - sizeof(Memory) ||
        size + sizeof(Memory) > MEMORY_LIMIT - memory_bytes)
        fail("memory limit exceeded");
    Memory *block = calloc(1, sizeof(*block) + size);
    if (!block) fail("out of memory");
    memory_bytes += sizeof(*block) + size;
    block->next = memory;
    memory = block;
    return block->data;
}
static char *copy_text(const char *start, size_t size) {
    char *text = allocate(size + 1);
    memcpy(text, start, size);
    return text;
}
static void locate(Parser *p) {
    error_line = p->line;
    error_column = p->column;
}
static char advance(Parser *p) {
    char c = *p->cursor++;
    if (c == '\n') { ++p->line; p->column = 1; }
    else ++p->column;
    return c;
}
static void skip_space(Parser *p) {
    for (;;) {
        while (isspace((unsigned char)*p->cursor)) advance(p);
        if (p->cursor[0] != '/' || p->cursor[1] != '/') break;
        while (*p->cursor && *p->cursor != '\n') advance(p);
    }
    locate(p);
}
static bool delimiter(char c) {
    return !c || isspace((unsigned char)c) || c == '{' || c == '}' || c == '"';
}
static char *token(Parser *p) {
    const char *start = p->cursor;
    while (!delimiter(*p->cursor)) {
        if (p->cursor[0] == '/' && p->cursor[1] == '/') break;
        advance(p);
    }
    if (start == p->cursor) fail("expected a word");
    return copy_text(start, (size_t)(p->cursor - start));
}
static bool integer_token(const char *s) {
    if (*s == '-' || *s == '+') ++s;
    if (!*s) return false;
    for (; *s; ++s) if (!isdigit((unsigned char)*s)) return false;
    return true;
}
static bool parse_integer(const char *text, int64_t *result) {
    if (!integer_token(text)) return false;
    errno = 0;
    intmax_t number = strtoimax(text, NULL, 10);
    if (errno == ERANGE || number < INT64_MIN || number > INT64_MAX) return false;
    *result = (int64_t)number;
    return true;
}
static const char *const builtin_names[] = {
    "dup", "drop", "swap", "over", "rot", "depth", "call", "dip", "if", "times", "while", "each", "map", "filter", "fold",
    "+", "-", "*", "/", "%", "=", "!=", "<", "<=", ">", ">=",
    "not", "and", "or", "say", "print", "flush", ".s", "arg-count", "arg", "parse-int", "format-int",
    "byte-length", "byte-at", "byte-slice", "byte-find-any", "byte-skip-any", "concat", "split", "join", "read-line", "read-file", "write-file",
    "tcp-request", "try-tcp-request", "try-parse-int", "try-read-file", "try-write-file", "append-file", "try-append-file",
    "pack", "unpack", "array-length", "array-at", "array-set", "array-slice", "array-concat", "array-reverse", "string-bytes", "bytes-string", "fail", NULL
};
static bool builtin(const char *name) {
    for (size_t i = 0; builtin_names[i]; ++i)
        if (!strcmp(name, builtin_names[i])) return true;
    return false;
}
static Word *find_word(const char *name) {
    for (size_t i = 0; i < word_count; ++i)
        if (!strcmp(words[i].name, name)) return &words[i];
    return NULL;
}
static Node *parse_sequence(Parser *p, unsigned depth);
static Value parse_string(Parser *p) {
    advance(p);
    /* First locate the closing quote, so short strings use only their space. */
    const char *end = p->cursor;
    while (*end && *end != '"') {
        if (*end == '\\' && end[1]) ++end;
        ++end;
    }
    if (!*end) fail("unterminated string");
    char *text = allocate((size_t)(end - p->cursor) + 1);
    size_t length = 0;
    while (p->cursor < end) {
        char c = advance(p);
        if (c == '\\') {
            locate(p);
            switch (advance(p)) {
            case 'n': c = '\n'; break;
            case 'r': c = '\r'; break;
            case 't': c = '\t'; break;
            case '\\': c = '\\'; break;
            case '"': c = '"'; break;
            default: fail("unknown string escape");
            }
        }
        text[length++] = c;
    }
    advance(p);
    return (Value){.type = STRING, .as.string = text};
}
static bool valid_name(const char *s) {
    if (!isalpha((unsigned char)*s) && *s != '_') return false;
    for (++s; *s; ++s)
        if (!isalnum((unsigned char)*s) && *s != '_' && *s != '-') return false;
    return true;
}
static void parse_definition(Parser *p) {
    skip_space(p);
    char *name = token(p);
    if (!valid_name(name) || builtin(name) || !strcmp(name, "define") ||
        !strcmp(name, "true") || !strcmp(name, "false"))
        fail("invalid or reserved definition name '%s'", name);
    if (find_word(name)) fail("duplicate definition '%s'", name);
    if (word_count == WORD_LIMIT) fail("too many definitions");
    skip_space(p);
    if (*p->cursor != '{') fail("expected '{' after definition name");
    advance(p);
    Node *body = parse_sequence(p, 1);
    words[word_count++] = (Word){name, body};
}
static Node *parse_sequence(Parser *p, unsigned depth) {
    if (depth > DEPTH_LIMIT) fail("quotation nesting limit exceeded");
    Node *head = NULL, **tail = &head;
    for (;;) {
        skip_space(p);
        if (!*p->cursor) {
            if (depth) fail("expected '}' before end of input");
            return head;
        }
        if (*p->cursor == '}') {
            if (!depth) fail("unexpected '}'");
            advance(p);
            return head;
        }
        Node *node = allocate(sizeof(*node));
        node->line = p->line;
        node->column = p->column;
        if (*p->cursor == '{') {
            advance(p);
            node->value = (Value){.type = QUOTATION,
                .as.quotation = parse_sequence(p, depth + 1)};
        } else if (*p->cursor == '"') {
            node->value = parse_string(p);
        } else {
            char *name = token(p);
            if (!strcmp(name, "define")) {
                if (depth) fail("definitions are only allowed at top level");
                parse_definition(p);
                continue;
            }
            if (integer_token(name)) {
                int64_t number;
                if (!parse_integer(name, &number)) fail("integer literal out of range");
                node->value = (Value){.type = INTEGER, .as.integer = number};
            } else if (!strcmp(name, "true") || !strcmp(name, "false")) {
                node->value = (Value){.type = BOOLEAN, .as.boolean = !strcmp(name, "true")};
            } else {
                node->is_word = true;
                node->word = name;
            }
        }
        *tail = node;
        tail = &node->next;
    }
}
static void push(Value value) {
    if (stack_size == STACK_LIMIT) fail("stack overflow");
    stack[stack_size++] = value;
}
static void need(size_t count) {
    size_t available = stack_size - stack_floor;
    if (available < count) fail("stack underflow: need %zu values, have %zu", count, available);
}
static Value pop_type(Type type) {
    static const char *const names[] = {"integer", "boolean", "string", "quotation", "array"};
    need(1);
    Value value = stack[--stack_size];
    if (value.type != type) fail("expected %s, got %s", names[type], names[value.type]);
    return value;
}
static void tick(void) {
    if (++steps > STEP_LIMIT) fail("execution step limit exceeded");
}
static void display(Value value) {
    switch (value.type) {
    case INTEGER: printf("%" PRId64, value.as.integer); break;
    case BOOLEAN: fputs(value.as.boolean ? "true" : "false", stdout); break;
    case STRING: fputs(value.as.string, stdout); break;
    case QUOTATION: fputs("<quotation>", stdout); break;
    case ARRAY: fputs("<array>", stdout); break;
    }
}
static int64_t arithmetic(const char *op, int64_t a, int64_t b) {
    switch (*op) {
    case '+':
        if ((b > 0 && a > INT64_MAX - b) || (b < 0 && a < INT64_MIN - b))
            fail("integer overflow");
        return a + b;
    case '-':
        if ((b < 0 && a > INT64_MAX + b) || (b > 0 && a < INT64_MIN + b))
            fail("integer overflow");
        return a - b;
    case '*':
        if (a > 0 ? (b > 0 ? a > INT64_MAX / b : b < INT64_MIN / a)
                  : (a < 0 && (b > 0 ? a < INT64_MIN / b : b < 0 && a < INT64_MAX / b)))
            fail("integer overflow");
        return a * b;
    case '/': case '%':
        if (!b) fail("division by zero");
        if (a == INT64_MIN && b == -1) fail("integer overflow");
        return *op == '/' ? a / b : a % b;
    }
    fail("internal arithmetic error");
    return 0;
}
static bool equal(Value a, Value b) {
    if (a.type != b.type) return false;
    switch (a.type) {
    case INTEGER: return a.as.integer == b.as.integer;
    case BOOLEAN: return a.as.boolean == b.as.boolean;
    case STRING: return !strcmp(a.as.string, b.as.string);
    case QUOTATION: fail("quotation equality is not supported");
    case ARRAY: fail("array equality is not supported");
    }
    return false;
}
static void execute(Node *node, unsigned depth);
static char *read_text(FILE *input, size_t limit, const char *kind, bool recoverable);
static void run_word(const char *name, unsigned depth) {
    if (!strcmp(name, "dup")) { need(1); push(stack[stack_size - 1]); }
    else if (!strcmp(name, "depth")) {
        push((Value){.type = INTEGER, .as.integer = (int64_t)(stack_size - stack_floor)});
    }
    else if (!strcmp(name, "drop")) { need(1); --stack_size; }
    else if (!strcmp(name, "swap")) {
        need(2);
        Value a = stack[stack_size - 1];
        stack[stack_size - 1] = stack[stack_size - 2];
        stack[stack_size - 2] = a;
    } else if (!strcmp(name, "over")) { need(2); push(stack[stack_size - 2]); }
    else if (!strcmp(name, "rot")) {
        need(3);
        Value a = stack[stack_size - 3];
        stack[stack_size - 3] = stack[stack_size - 2];
        stack[stack_size - 2] = stack[stack_size - 1];
        stack[stack_size - 1] = a;
    } else if (!strcmp(name, "pack")) {
        int64_t count = pop_type(INTEGER).as.integer;
        if (count < 0) fail("pack requires a nonnegative count");
        if ((uint64_t)count > stack_size - stack_floor)
            fail("pack count exceeds available stack values");
        size_t length = (size_t)count; /* Bounded by STACK_LIMIT before allocation. */
        Array *array = allocate(sizeof(*array) + length * sizeof(Value));
        array->length = length;
        stack_size -= length;
        memcpy(array->items, stack + stack_size, length * sizeof(Value));
        push((Value){.type = ARRAY, .as.array = array});
    } else if (!strcmp(name, "unpack")) {
        Array *array = pop_type(ARRAY).as.array;
        if (array->length > STACK_LIMIT - stack_size) fail("stack overflow");
        memcpy(stack + stack_size, array->items, array->length * sizeof(Value));
        stack_size += array->length;
    } else if (!strcmp(name, "array-length")) {
        Array *array = pop_type(ARRAY).as.array;
        push((Value){.type = INTEGER, .as.integer = (int64_t)array->length});
    } else if (!strcmp(name, "array-at")) {
        int64_t index = pop_type(INTEGER).as.integer;
        Array *array = pop_type(ARRAY).as.array;
        if (index < 0 || (uint64_t)index >= array->length) fail("array index out of range");
        push(array->items[(size_t)index]);
    } else if (!strcmp(name, "array-set")) {
        need(1);
        Value value = stack[--stack_size];
        int64_t index = pop_type(INTEGER).as.integer;
        Array *array = pop_type(ARRAY).as.array;
        if (index < 0 || (uint64_t)index >= array->length) fail("array index out of range");
        Array *result = allocate(sizeof(*result) + array->length * sizeof(Value));
        result->length = array->length;
        memcpy(result->items, array->items, array->length * sizeof(Value));
        result->items[(size_t)index] = value;
        push((Value){.type = ARRAY, .as.array = result});
    } else if (!strcmp(name, "array-slice")) {
        int64_t count = pop_type(INTEGER).as.integer;
        int64_t start = pop_type(INTEGER).as.integer;
        Array *array = pop_type(ARRAY).as.array;
        if (start < 0 || count < 0 || (uint64_t)start > array->length ||
            (uint64_t)count > array->length - (size_t)start)
            fail("array slice out of range");
        size_t length = (size_t)count;
        Array *result = allocate(sizeof(*result) + length * sizeof(Value));
        result->length = length;
        memcpy(result->items, array->items + (size_t)start, length * sizeof(Value));
        push((Value){.type = ARRAY, .as.array = result});
    } else if (!strcmp(name, "array-reverse")) {
        Array *array = pop_type(ARRAY).as.array;
        Array *result = allocate(sizeof(*result) + array->length * sizeof(Value));
        result->length = array->length;
        for (size_t i = 0; i < array->length; ++i)
            result->items[i] = array->items[array->length - 1 - i];
        push((Value){.type = ARRAY, .as.array = result});
    } else if (!strcmp(name, "array-concat")) {
        Array *right = pop_type(ARRAY).as.array;
        Array *left = pop_type(ARRAY).as.array;
        if (right->length > ARRAY_LIMIT - left->length) fail("array exceeds 4095 element limit");
        size_t length = left->length + right->length;
        Array *result = allocate(sizeof(*result) + length * sizeof(Value));
        result->length = length;
        memcpy(result->items, left->items, left->length * sizeof(Value));
        memcpy(result->items + left->length, right->items, right->length * sizeof(Value));
        push((Value){.type = ARRAY, .as.array = result});
    } else if (!strcmp(name, "map") || !strcmp(name, "filter")) {
        bool filtering = !strcmp(name, "filter");
        Node *body = pop_type(QUOTATION).as.quotation;
        Array *array = pop_type(ARRAY).as.array;
        Array *result = allocate(sizeof(*result) + array->length * sizeof(Value));
        result->length = 0;
        size_t saved_floor = stack_floor, base = stack_size;
        size_t line = error_line, column = error_column;
        stack_floor = base; /* The body can use only its element and temporary values. */
        for (size_t i = 0; i < array->length; ++i) {
            error_line = line; error_column = column;
            tick();
            push(array->items[i]);
            execute(body, depth + 1);
            error_line = line; error_column = column;
            if (stack_size != base + 1) fail("%s quotation must leave exactly one value", name);
            if (filtering) {
                if (pop_type(BOOLEAN).as.boolean)
                    result->items[result->length++] = array->items[i];
            } else {
                result->items[result->length++] = stack[--stack_size];
            }
        }
        stack_floor = saved_floor;
        push((Value){.type = ARRAY, .as.array = result});
    } else if (!strcmp(name, "fold")) {
        Node *body = pop_type(QUOTATION).as.quotation;
        Array *array = pop_type(ARRAY).as.array;
        need(1);
        Value accumulator = stack[--stack_size];
        size_t saved_floor = stack_floor, base = stack_size;
        size_t line = error_line, column = error_column;
        stack_floor = base;
        for (size_t i = 0; i < array->length; ++i) {
            error_line = line; error_column = column;
            tick();
            push(accumulator); push(array->items[i]);
            execute(body, depth + 1);
            error_line = line; error_column = column;
            if (stack_size != base + 1) fail("fold quotation must leave exactly one value");
            accumulator = stack[--stack_size];
        }
        stack_floor = saved_floor;
        push(accumulator);
    } else if (!strcmp(name, "each")) {
        Node *body = pop_type(QUOTATION).as.quotation;
        Array *array = pop_type(ARRAY).as.array;
        size_t line = error_line, column = error_column;
        for (size_t i = 0; i < array->length; ++i) {
            error_line = line; error_column = column;
            tick(); /* Each element consumes a step even with an empty body. */
            push(array->items[i]);
            execute(body, depth + 1);
        }
    } else if (!strcmp(name, "call")) {
        execute(pop_type(QUOTATION).as.quotation, depth + 1);
    } else if (!strcmp(name, "dip")) {
        Node *body = pop_type(QUOTATION).as.quotation;
        need(1);
        Value saved = stack[--stack_size];
        size_t line = error_line, column = error_column;
        execute(body, depth + 1);
        error_line = line; error_column = column;
        push(saved);
    } else if (!strcmp(name, "if")) {
        Node *otherwise = pop_type(QUOTATION).as.quotation;
        Node *then = pop_type(QUOTATION).as.quotation;
        bool condition = pop_type(BOOLEAN).as.boolean;
        execute(condition ? then : otherwise, depth + 1);
    } else if (!strcmp(name, "times")) {
        Node *body = pop_type(QUOTATION).as.quotation;
        int64_t count = pop_type(INTEGER).as.integer;
        if (count < 0) fail("times requires a nonnegative count");
        size_t line = error_line, column = error_column;
        for (int64_t i = 0; i < count; ++i) {
            error_line = line; error_column = column;
            tick(); /* Empty quotations also consume the execution budget. */
            execute(body, depth + 1);
        }
    } else if (!strcmp(name, "while")) {
        Node *body = pop_type(QUOTATION).as.quotation;
        Node *condition = pop_type(QUOTATION).as.quotation;
        size_t line = error_line, column = error_column;
        for (;;) {
            error_line = line; error_column = column;
            tick(); /* Charge every condition check, even an empty quotation. */
            execute(condition, depth + 1);
            error_line = line; error_column = column;
            if (!pop_type(BOOLEAN).as.boolean) break;
            execute(body, depth + 1);
        }
    } else if (strlen(name) == 1 && strchr("+-*/%", *name)) {
        int64_t b = pop_type(INTEGER).as.integer;
        int64_t a = pop_type(INTEGER).as.integer;
        push((Value){.type = INTEGER, .as.integer = arithmetic(name, a, b)});
    } else if (!strcmp(name, "=") || !strcmp(name, "!=")) {
        need(2);
        Value b = stack[--stack_size], a = stack[--stack_size];
        bool result = equal(a, b);
        push((Value){.type = BOOLEAN, .as.boolean = *name == '=' ? result : !result});
    } else if (!strcmp(name, "<") || !strcmp(name, "<=") ||
               !strcmp(name, ">") || !strcmp(name, ">=")) {
        int64_t b = pop_type(INTEGER).as.integer;
        int64_t a = pop_type(INTEGER).as.integer;
        bool result = *name == '<' ? a < b : a > b;
        if (name[1] == '=') result = result || a == b;
        push((Value){.type = BOOLEAN, .as.boolean = result});
    } else if (!strcmp(name, "not")) {
        bool a = pop_type(BOOLEAN).as.boolean;
        push((Value){.type = BOOLEAN, .as.boolean = !a});
    } else if (!strcmp(name, "and") || !strcmp(name, "or")) {
        bool b = pop_type(BOOLEAN).as.boolean;
        bool a = pop_type(BOOLEAN).as.boolean;
        push((Value){.type = BOOLEAN, .as.boolean = *name == 'a' ? a && b : a || b});
    } else if (!strcmp(name, "tcp-request") || !strcmp(name, "try-tcp-request")) {
        int64_t timeout = pop_type(INTEGER).as.integer;
        int64_t port = pop_type(INTEGER).as.integer;
        const char *host = pop_type(STRING).as.string;
        const char *request = pop_type(STRING).as.string;
        if (port < 1 || port > 65535) fail("TCP port must be in 1..65535");
        if (timeout < 1 || timeout > 60000) fail("TCP timeout must be in 1..60000 ms");
        static char response[STRING_LIMIT + 1];
        size_t length;
        bool recoverable = !strcmp(name, "try-tcp-request");
        bool success = tcp_exchange(request, host, port, timeout, response, &length);
        if (!success && !recoverable) fail("TCP request failed");
        push((Value){.type = STRING, .as.string = success ? copy_text(response, length) : ""});
        if (recoverable) push((Value){.type = BOOLEAN, .as.boolean = success});
    } else if (!strcmp(name, "read-line")) {
        static char text[STRING_LIMIT + 1];
        size_t length = 0;
        int byte = EOF;
        while (length <= STRING_LIMIT) {
            byte = fgetc(stdin);
            if (byte == EOF || byte == '\n') break;
            text[length++] = (char)byte;
        }
        if (ferror(stdin)) fail("cannot read standard input");
        if (length > STRING_LIMIT) fail("line exceeds 1048576 byte limit");
        if (memchr(text, '\0', length)) fail("NUL byte in line");
        push((Value){.type = STRING, .as.string = copy_text(text, length)});
        push((Value){.type = BOOLEAN, .as.boolean = length > 0 || byte == '\n'});
    } else if (!strcmp(name, "read-file") || !strcmp(name, "try-read-file")) {
        const char *path = pop_type(STRING).as.string;
        bool recoverable = !strcmp(name, "try-read-file");
        FILE *input = fopen(path, "rb");
        if (!input && !recoverable) fail("cannot open file '%s': %s", path, strerror(errno));
        char *text = input ? read_text(input, STRING_LIMIT, "file", recoverable) : NULL;
        if (input && fclose(input)) {
            if (!recoverable) fail("cannot close file '%s': %s", path, strerror(errno));
            text = NULL;
        }
        push((Value){.type = STRING, .as.string = text ? text : ""});
        if (recoverable) push((Value){.type = BOOLEAN, .as.boolean = text != NULL});
    } else if (!strcmp(name, "write-file") || !strcmp(name, "try-write-file") ||
               !strcmp(name, "append-file") || !strcmp(name, "try-append-file")) {
        const char *path = pop_type(STRING).as.string;
        const char *text = pop_type(STRING).as.string;
        bool recoverable = !strncmp(name, "try-", 4), success = false;
        const char *operation = recoverable ? name + 4 : name;
        size_t length = strlen(text);
        FILE *output = fopen(path, !strcmp(operation, "append-file") ? "ab" : "wb");
        if (!output && !recoverable) fail("cannot open file '%s': %s", path, strerror(errno));
        if (output) {
            size_t written = fwrite(text, 1, length, output);
            bool write_failed = written != length || ferror(output);
            int write_error = errno;
            int close_result = fclose(output); /* Also reports buffered write errors. */
            if (!recoverable && write_failed)
                fail("cannot write file '%s': %s", path, strerror(write_error));
            if (!recoverable && close_result)
                fail("cannot close file '%s': %s", path, strerror(errno));
            success = !write_failed && !close_result;
        }
        if (recoverable) push((Value){.type = BOOLEAN, .as.boolean = success});
    } else if (!strcmp(name, "split")) {
        const char *separator = pop_type(STRING).as.string;
        const char *text = pop_type(STRING).as.string;
        size_t separator_length = strlen(separator), text_length = strlen(text);
        if (!separator_length) fail("split requires a nonempty delimiter");
        if (text_length > STRING_LIMIT) fail("split input exceeds 1 MiB limit");
        const char *start = text, *match;
        size_t count = 1;
        while ((match = strstr(start, separator))) {
            if (count == ARRAY_LIMIT) fail("split exceeds %u element limit", (unsigned)ARRAY_LIMIT);
            ++count;
            start = match + separator_length;
        }
        Array *array = allocate(sizeof(*array) + count * sizeof(Value));
        array->length = count;
        start = text;
        for (size_t i = 0; i < count; ++i) {
            match = strstr(start, separator);
            size_t length = (size_t)((match ? match : text + text_length) - start);
            array->items[i] = (Value){.type = STRING, .as.string = copy_text(start, length)};
            if (match) start = match + separator_length;
        }
        push((Value){.type = ARRAY, .as.array = array});
    } else if (!strcmp(name, "join")) {
        const char *separator = pop_type(STRING).as.string;
        Array *array = pop_type(ARRAY).as.array;
        size_t separator_length = strlen(separator), length = 0;
        for (size_t i = 0; i < array->length; ++i) {
            if (array->items[i].type != STRING) fail("join requires string elements");
            if (i) {
                if (separator_length > STRING_LIMIT - length) fail("joined string exceeds 1 MiB limit");
                length += separator_length;
            }
            size_t item_length = strlen(array->items[i].as.string);
            if (item_length > STRING_LIMIT - length) fail("joined string exceeds 1 MiB limit");
            length += item_length;
        }
        char *text = allocate(length + 1), *cursor = text;
        for (size_t i = 0; i < array->length; ++i) {
            if (i) {
                memcpy(cursor, separator, separator_length);
                cursor += separator_length;
            }
            size_t item_length = strlen(array->items[i].as.string);
            memcpy(cursor, array->items[i].as.string, item_length);
            cursor += item_length;
        }
        push((Value){.type = STRING, .as.string = text});
    } else if (!strcmp(name, "concat")) {
        const char *right = pop_type(STRING).as.string;
        const char *left = pop_type(STRING).as.string;
        size_t left_length = strlen(left), right_length = strlen(right);
        if (left_length > STRING_LIMIT || right_length > STRING_LIMIT - left_length)
            fail("concatenated string exceeds 1 MiB limit");
        char *text = allocate(left_length + right_length + 1);
        memcpy(text, left, left_length);
        memcpy(text + left_length, right, right_length);
        push((Value){.type = STRING, .as.string = text});
    } else if (!strcmp(name, "string-bytes")) {
        const unsigned char *text = (const unsigned char *)pop_type(STRING).as.string;
        size_t length = strlen((const char *)text);
        if (length > ARRAY_LIMIT) fail("string-bytes exceeds 4095 element limit");
        Array *array = allocate(sizeof(*array) + length * sizeof(Value));
        array->length = length;
        for (size_t i = 0; i < length; ++i)
            array->items[i] = (Value){.type = INTEGER, .as.integer = text[i]};
        push((Value){.type = ARRAY, .as.array = array});
    } else if (!strcmp(name, "bytes-string")) {
        const Array *array = pop_type(ARRAY).as.array;
        for (size_t i = 0; i < array->length; ++i) {
            if (array->items[i].type != INTEGER) fail("bytes-string requires integer elements");
            int64_t byte = array->items[i].as.integer;
            if (byte < 1 || byte > 255) fail("bytes-string byte must be in 1..255");
        }
        unsigned char *text = allocate(array->length + 1);
        for (size_t i = 0; i < array->length; ++i)
            text[i] = (unsigned char)array->items[i].as.integer;
        push((Value){.type = STRING, .as.string = (char *)text});
    } else if (!strcmp(name, "byte-length")) {
        size_t length = strlen(pop_type(STRING).as.string);
        if (length > INT64_MAX) fail("string length out of range");
        push((Value){.type = INTEGER, .as.integer = (int64_t)length});
    } else if (!strcmp(name, "byte-at")) {
        int64_t index = pop_type(INTEGER).as.integer;
        const char *text = pop_type(STRING).as.string;
        if (index < 0 || (uint64_t)index >= strlen(text))
            fail("byte index out of range");
        push((Value){.type = INTEGER, .as.integer = (unsigned char)text[index]});
    } else if (!strcmp(name, "byte-find-any") || !strcmp(name, "byte-skip-any")) {
        int64_t start = pop_type(INTEGER).as.integer;
        const unsigned char *set = (const unsigned char *)pop_type(STRING).as.string;
        const unsigned char *text = (const unsigned char *)pop_type(STRING).as.string;
        size_t length = strlen((const char *)text);
        if (start < 0 || (uint64_t)start > length) fail("byte scan start out of range");
        if (length > INT64_MAX) fail("string length out of range");
        bool members[256] = {false}, skip = !strcmp(name, "byte-skip-any");
        for (; *set; ++set) members[*set] = true;
        size_t index = (size_t)start;
        while (index < length && members[text[index]] == skip) ++index;
        int64_t result = !skip && index == length ? -1 : (int64_t)index;
        push((Value){.type = INTEGER, .as.integer = result});
    } else if (!strcmp(name, "byte-slice")) {
        int64_t count = pop_type(INTEGER).as.integer;
        int64_t start = pop_type(INTEGER).as.integer;
        const char *text = pop_type(STRING).as.string;
        size_t length = strlen(text);
        if (start < 0 || count < 0 || (uint64_t)start > length ||
            (uint64_t)count > length - (size_t)start)
            fail("byte slice out of range");
        if ((uint64_t)count > STRING_LIMIT) fail("byte slice exceeds 1 MiB limit");
        push((Value){.type = STRING,
                     .as.string = copy_text(text + (size_t)start, (size_t)count)});
    } else if (!strcmp(name, "format-int")) {
        int64_t value = pop_type(INTEGER).as.integer;
        char text[21]; /* Sign, 19 decimal digits, and terminating NUL. */
        int length = snprintf(text, sizeof(text), "%" PRId64, value);
        if (length < 0 || (size_t)length >= sizeof(text)) fail("cannot format integer");
        push((Value){.type = STRING, .as.string = copy_text(text, (size_t)length)});
    } else if (!strcmp(name, "parse-int") || !strcmp(name, "try-parse-int")) {
        const char *text = pop_type(STRING).as.string;
        int64_t number = 0;
        bool success = parse_integer(text, &number);
        bool recoverable = !strcmp(name, "try-parse-int");
        if (!success && !recoverable)
            fail("invalid integer string: expected signed 64-bit decimal");
        push((Value){.type = INTEGER, .as.integer = number});
        if (recoverable) push((Value){.type = BOOLEAN, .as.boolean = success});
    } else if (!strcmp(name, "arg-count")) {
        push((Value){.type = INTEGER, .as.integer = program_argc});
    } else if (!strcmp(name, "arg")) {
        int64_t index = pop_type(INTEGER).as.integer;
        if (index < 0 || index >= program_argc) fail("argument index out of range");
        /* argv strings live until exit; language strings are immutable. */
        push((Value){.type = STRING, .as.string = program_argv[index]});
    } else if (!strcmp(name, "fail")) {
        const char *message = pop_type(STRING).as.string;
        fail("%s", message);
    } else if (!strcmp(name, "flush")) {
        if (fflush(stdout) == EOF || ferror(stdout)) fail("cannot write standard output");
    } else if (!strcmp(name, "say") || !strcmp(name, "print")) {
        need(1);
        display(stack[--stack_size]);
        if (*name == 's') putchar('\n');
    } else if (!strcmp(name, ".s")) {
        for (size_t i = stack_floor; i < stack_size; ++i) {
            if (i != stack_floor) putchar(' ');
            display(stack[i]);
        }
        putchar('\n');
    } else {
        Word *word = find_word(name);
        if (!word) fail("unknown word '%s'", name);
        execute(word->body, depth + 1);
    }
}
static void execute(Node *node, unsigned depth) {
    if (depth > DEPTH_LIMIT) fail("call depth limit exceeded");
    for (; node; node = node->next) {
        error_line = node->line;
        error_column = node->column;
        tick();
        if (node->is_word) run_word(node->word, depth);
        else push(node->value);
    }
}
static char *read_text(FILE *input, size_t limit, const char *kind, bool recoverable) {
    /* Reads are synchronous. Copy validated bytes before reusing this buffer. */
    static char text[(SOURCE_LIMIT > STRING_LIMIT ? SOURCE_LIMIT : STRING_LIMIT) + 1];
    size_t length = 0, got;
    while ((got = fread(text + length, 1, limit + 1 - length, input))) {
        length += got;
        if (length > limit) {
            if (recoverable) return NULL;
            fail("%s exceeds %zu byte limit", kind, limit);
        }
    }
    if (ferror(input)) {
        if (recoverable) return NULL;
        fail("cannot read %s: %s", kind, strerror(errno));
    }
    if (memchr(text, '\0', length)) {
        if (recoverable) return NULL;
        fail("NUL byte in %s", kind);
    }
    return copy_text(text, length);
}
static void usage(FILE *out) {
    fputs("Usage: kitten [-e PROGRAM | FILE | -] [ARG ...]\n"
          "Run a program from a file, -e text, or standard input (default).\n"
          "Arguments after the program are available through arg-count and arg.\n"
          "Examples: kitten -e '6 7 * say'\n"
          "          kitten -e '0 arg say' hello\n", out);
}
int main(int argc, char **argv) {
    char *source;
    int first_arg = 1;
    if (argc == 2 && !strcmp(argv[1], "--help")) {
        usage(stdout);
        if (fflush(stdout) == EOF || ferror(stdout)) fail("cannot write standard output");
        return 0;
    }
    if (argc >= 3 && !strcmp(argv[1], "-e")) {
        first_arg = 3;
        filename = "<command>";
        size_t length = strlen(argv[2]);
        if (length > SOURCE_LIMIT) fail("source exceeds 1 MiB limit");
        source = copy_text(argv[2], length);
    } else if (argc == 1 || (argc >= 2 && strcmp(argv[1], "-e") &&
               (argv[1][0] != '-' || !strcmp(argv[1], "-")))) {
        if (argc >= 2) first_arg = 2;
        FILE *input = stdin;
        filename = "<stdin>";
        if (argc >= 2 && strcmp(argv[1], "-")) {
            filename = argv[1];
            input = fopen(filename, "rb");
            if (!input) fail("cannot open file: %s", strerror(errno));
        }
        source = read_text(input, SOURCE_LIMIT, "source", false);
        if (input != stdin && fclose(input)) fail("cannot close input file");
    } else { usage(stderr); return 2; }
    program_argc = argc - first_arg;
    program_argv = argv + first_arg;
    Parser parser = {source, source, filename, 1, 1};
    Node *program = parse_sequence(&parser, 0);
    execute(program, 0);
    if (fflush(stdout) == EOF || ferror(stdout)) fail("cannot write standard output");
    cleanup();
    return 0;
}
