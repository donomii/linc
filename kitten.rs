// Linc's independent Rust interpreter. SPDX-License-Identifier: MIT
// Build: rustc --edition=2021 -O kitten.rs -o kitten-rs
// Byte-preserving OS arguments and explicit close-error handling currently require Unix.
use std::ffi::{OsStr, OsString};
use std::fs::{File, OpenOptions};
use std::io::{self, BufRead, Read, Write};
use std::net::{Ipv4Addr, Shutdown, SocketAddr, TcpStream};
use std::os::fd::IntoRawFd;
use std::os::unix::ffi::OsStrExt;
use std::rc::Rc;
use std::time::{Duration, Instant};

const TEXT_LIMIT: usize = 1024 * 1024;
const MEMORY_LIMIT: usize = 128 * 1024 * 1024;
const STACK_LIMIT: usize = 4096;
const ARRAY_LIMIT: usize = STACK_LIMIT - 1;
const DEPTH_LIMIT: usize = 256;
const STEP_LIMIT: usize = 1_000_000;
const BUILTINS: &str = "dup drop swap over rot depth pack unpack array-length array-at array-set array-slice array-concat array-reverse each map filter fold \
    call dip if times while + - * / % = != < <= > >= not and or \
    arg-count arg parse-int try-parse-int format-int byte-length byte-at byte-slice byte-find-any byte-skip-any \
    concat split join string-bytes bytes-string read-line read-file try-read-file write-file try-write-file \
    append-file try-append-file tcp-request try-tcp-request fail say print flush .s";

type Bytes = Rc<[u8]>;
type Code = Rc<[Node]>;
type Result<T> = std::result::Result<T, Error>;

#[derive(Clone)]
enum Value {
    Integer(i64),
    Boolean(bool),
    String(Bytes),
    Quotation(Code),
    Array(Rc<[Value]>),
}
impl Value {
    fn kind(&self) -> &'static str {
        match self {
            Self::Integer(_) => "integer",
            Self::Boolean(_) => "boolean",
            Self::String(_) => "string",
            Self::Quotation(_) => "quotation",
            Self::Array(_) => "array",
        }
    }
    fn display(&self, out: &mut impl Write) -> io::Result<()> {
        match self {
            Self::Integer(n) => write!(out, "{n}"),
            Self::Boolean(b) => write!(out, "{b}"),
            Self::String(s) => out.write_all(s),
            Self::Quotation(_) => out.write_all(b"<quotation>"),
            Self::Array(_) => out.write_all(b"<array>"),
        }
    }
}
#[derive(Clone, Copy)]
struct Location {
    line: usize,
    column: usize,
}
enum Instruction {
    Literal(Value),
    Word(Bytes),
}
struct Node {
    instruction: Instruction,
    location: Location,
}
struct Error {
    location: Location,
    message: String,
}

struct Runtime {
    stack: Vec<Value>,
    floor: usize,
    steps: usize,
    memory: usize,
    words: Vec<(Bytes, Code)>,
    arguments: Vec<Bytes>,
    location: Location,
    // Retain immutable allocations until exit, matching the C arena's lifetime.
    strings: Vec<Bytes>,
    arrays: Vec<Rc<[Value]>>,
    output_failed: bool,
}
impl Drop for Runtime {
    fn drop(&mut self) {
        self.stack.clear();
        // New arrays may refer to older arrays. Reverse order avoids recursive
        // destruction of arbitrarily deep array chains at shutdown.
        while self.arrays.pop().is_some() {}
    }
}
impl Runtime {
    fn new() -> Self {
        Self {
            stack: Vec::new(),
            floor: 0,
            steps: 0,
            memory: 0,
            words: Vec::new(),
            arguments: Vec::new(),
            location: Location { line: 1, column: 1 },
            strings: Vec::new(),
            arrays: Vec::new(),
            output_failed: false,
        }
    }
    fn error(&self, message: impl Into<String>) -> Error {
        Error {
            location: self.location,
            message: message.into(),
        }
    }
    fn fail<T>(&self, message: impl Into<String>) -> Result<T> {
        Err(self.error(message))
    }
    fn charge(&mut self, payload: usize) -> Result<()> {
        // Logical allocation budget: payload plus 32 bytes of bookkeeping.
        let size = payload
            .checked_add(32)
            .ok_or_else(|| self.error("memory limit exceeded"))?;
        if size > MEMORY_LIMIT - self.memory {
            return self.fail("memory limit exceeded");
        }
        self.memory += size;
        Ok(())
    }
    fn string(&mut self, text: &[u8]) -> Result<Bytes> {
        self.charge(text.len() + 1)?;
        let value: Bytes = text.into();
        self.strings.push(value.clone());
        Ok(value)
    }
    fn array(&mut self, values: Vec<Value>) -> Rc<[Value]> {
        // Capacity is charged by callers before building the result.
        let value: Rc<[Value]> = values.into();
        self.arrays.push(value.clone());
        value
    }
    fn charge_array(&mut self, length: usize) -> Result<()> {
        self.charge(std::mem::size_of::<usize>() + length * std::mem::size_of::<Value>())
    }
    fn need(&self, count: usize) -> Result<()> {
        let available = self.stack.len() - self.floor;
        if available < count {
            return self.fail(format!(
                "stack underflow: need {count} values, have {available}"
            ));
        }
        Ok(())
    }
    fn push(&mut self, value: Value) -> Result<()> {
        if self.stack.len() == STACK_LIMIT {
            return self.fail("stack overflow");
        }
        self.stack.push(value);
        Ok(())
    }
    fn pop(&mut self) -> Result<Value> {
        self.need(1)?;
        Ok(self.stack.pop().unwrap())
    }
    fn typed(&mut self, kind: &str) -> Result<Value> {
        let value = self.pop()?;
        if value.kind() != kind {
            return self.fail(format!("expected {kind}, got {}", value.kind()));
        }
        Ok(value)
    }
    fn int(&mut self) -> Result<i64> {
        if let Value::Integer(v) = self.typed("integer")? {
            Ok(v)
        } else {
            unreachable!()
        }
    }
    fn boolean(&mut self) -> Result<bool> {
        if let Value::Boolean(v) = self.typed("boolean")? {
            Ok(v)
        } else {
            unreachable!()
        }
    }
    fn text(&mut self) -> Result<Bytes> {
        if let Value::String(v) = self.typed("string")? {
            Ok(v)
        } else {
            unreachable!()
        }
    }
    fn quote(&mut self) -> Result<Code> {
        if let Value::Quotation(v) = self.typed("quotation")? {
            Ok(v)
        } else {
            unreachable!()
        }
    }
    fn collection(&mut self) -> Result<Rc<[Value]>> {
        if let Value::Array(v) = self.typed("array")? {
            Ok(v)
        } else {
            unreachable!()
        }
    }
    fn tick(&mut self) -> Result<()> {
        self.steps += 1;
        if self.steps > STEP_LIMIT {
            return self.fail("execution step limit exceeded");
        }
        Ok(())
    }
    fn execute(&mut self, code: &Code, depth: usize) -> Result<()> {
        if depth > DEPTH_LIMIT {
            return self.fail("call depth limit exceeded");
        }
        for node in code.iter() {
            self.location = node.location;
            self.tick()?;
            match &node.instruction {
                Instruction::Literal(value) => self.push(value.clone())?,
                Instruction::Word(name) => self.word(name, depth)?,
            }
        }
        Ok(())
    }
    fn word(&mut self, name: &[u8], depth: usize) -> Result<()> {
        let location = self.location;
        match name {
            b"depth" => self.push(Value::Integer((self.stack.len() - self.floor) as i64))?,
            b"dup" | b"over" => {
                let n = if name == b"dup" { 1 } else { 2 };
                self.need(n)?;
                self.push(self.stack[self.stack.len() - n].clone())?;
            }
            b"drop" => {
                self.pop()?;
            }
            b"swap" | b"rot" => {
                let n = if name == b"swap" { 2 } else { 3 };
                self.need(n)?;
                let start = self.stack.len() - n;
                self.stack[start..].rotate_left(1);
            }
            b"pack" => {
                let n = self.int()?;
                if n < 0 {
                    return self.fail("pack requires a nonnegative count");
                }
                if n as u64 > (self.stack.len() - self.floor) as u64 {
                    return self.fail("pack count exceeds available stack values");
                }
                self.charge_array(n as usize)?;
                let values = self.stack.split_off(self.stack.len() - n as usize);
                let array = self.array(values);
                self.push(Value::Array(array))?;
            }
            b"unpack" => {
                let array = self.collection()?;
                if array.len() > STACK_LIMIT - self.stack.len() {
                    return self.fail("stack overflow");
                }
                self.stack.extend_from_slice(&array);
            }
            b"array-length" => {
                let a = self.collection()?;
                self.push(Value::Integer(a.len() as i64))?;
            }
            b"array-at" => {
                let i = self.int()?;
                let a = self.collection()?;
                if i < 0 || i as u64 >= a.len() as u64 {
                    return self.fail("array index out of range");
                }
                self.push(a[i as usize].clone())?;
            }
            b"array-set" => {
                let value = self.pop()?;
                let index = self.int()?;
                let array = self.collection()?;
                if index < 0 || index as u64 >= array.len() as u64 {
                    return self.fail("array index out of range");
                }
                self.charge_array(array.len())?;
                let mut values = array.to_vec();
                values[index as usize] = value;
                let result = self.array(values);
                self.push(Value::Array(result))?;
            }
            b"array-slice" => {
                let count = self.int()?;
                let start = self.int()?;
                let array = self.collection()?;
                if start < 0
                    || count < 0
                    || start as u64 > array.len() as u64
                    || count as u64 > (array.len() - start as usize) as u64
                {
                    return self.fail("array slice out of range");
                }
                self.charge_array(count as usize)?;
                let result =
                    self.array(array[start as usize..start as usize + count as usize].to_vec());
                self.push(Value::Array(result))?;
            }
            b"array-reverse" => {
                let array = self.collection()?;
                self.charge_array(array.len())?;
                let result = self.array(array.iter().rev().cloned().collect());
                self.push(Value::Array(result))?;
            }
            b"array-concat" => {
                let right = self.collection()?;
                let left = self.collection()?;
                if right.len() > ARRAY_LIMIT - left.len() {
                    return self.fail("array exceeds 4095 element limit");
                }
                self.charge_array(left.len() + right.len())?;
                let mut values = Vec::with_capacity(left.len() + right.len());
                values.extend_from_slice(&left);
                values.extend_from_slice(&right);
                let result = self.array(values);
                self.push(Value::Array(result))?;
            }
            b"fold" => {
                let body = self.quote()?;
                let array = self.collection()?;
                let mut accumulator = self.pop()?;
                let saved_floor = self.floor;
                let base = self.stack.len();
                self.floor = base;
                for value in array.iter() {
                    self.location = location;
                    self.tick()?;
                    self.push(accumulator)?;
                    self.push(value.clone())?;
                    self.execute(&body, depth + 1)?;
                    self.location = location;
                    if self.stack.len() != base + 1 {
                        return self.fail("fold quotation must leave exactly one value");
                    }
                    accumulator = self.pop()?;
                }
                self.floor = saved_floor;
                self.push(accumulator)?;
            }
            b"map" | b"filter" | b"each" => {
                let body = self.quote()?;
                let a = self.collection()?;
                let checked = name != b"each";
                let saved_floor = self.floor;
                let base = self.stack.len();
                let mut result = Vec::new();
                if checked {
                    self.charge_array(a.len())?;
                    self.floor = base;
                }
                for value in a.iter() {
                    self.location = location;
                    self.tick()?;
                    self.push(value.clone())?;
                    self.execute(&body, depth + 1)?;
                    if checked {
                        self.location = location;
                        if self.stack.len() != base + 1 {
                            return self.fail(format!(
                                "{} quotation must leave exactly one value",
                                String::from_utf8_lossy(name)
                            ));
                        }
                        if name == b"filter" {
                            if self.boolean()? {
                                result.push(value.clone());
                            }
                        } else {
                            result.push(self.pop()?);
                        }
                    }
                }
                self.floor = saved_floor;
                if checked {
                    let a = self.array(result);
                    self.push(Value::Array(a))?;
                }
            }
            b"call" => {
                let q = self.quote()?;
                self.execute(&q, depth + 1)?;
            }
            b"dip" => {
                let q = self.quote()?;
                let saved = self.pop()?;
                self.execute(&q, depth + 1)?;
                self.location = location;
                self.push(saved)?;
            }
            b"if" => {
                let otherwise = self.quote()?;
                let then = self.quote()?;
                let condition = self.boolean()?;
                self.execute(if condition { &then } else { &otherwise }, depth + 1)?;
            }
            b"times" => {
                let q = self.quote()?;
                let n = self.int()?;
                if n < 0 {
                    return self.fail("times requires a nonnegative count");
                }
                for _ in 0..n {
                    self.location = location;
                    self.tick()?;
                    self.execute(&q, depth + 1)?;
                }
            }
            b"while" => {
                let body = self.quote()?;
                let condition = self.quote()?;
                loop {
                    self.location = location;
                    self.tick()?;
                    self.execute(&condition, depth + 1)?;
                    self.location = location;
                    if !self.boolean()? {
                        break;
                    }
                    self.execute(&body, depth + 1)?;
                }
            }
            b"+" | b"-" | b"*" | b"/" | b"%" => {
                let b = self.int()?;
                let a = self.int()?;
                if (name == b"/" || name == b"%") && b == 0 {
                    return self.fail("division by zero");
                }
                let result = match name {
                    b"+" => a.checked_add(b),
                    b"-" => a.checked_sub(b),
                    b"*" => a.checked_mul(b),
                    b"/" => a.checked_div(b),
                    _ => a.checked_rem(b),
                }
                .ok_or_else(|| self.error("integer overflow"))?;
                self.push(Value::Integer(result))?;
            }
            b"=" | b"!=" => {
                self.need(2)?;
                let b = self.pop()?;
                let a = self.pop()?;
                let equal = match (&a, &b) {
                    (Value::Integer(a), Value::Integer(b)) => a == b,
                    (Value::Boolean(a), Value::Boolean(b)) => a == b,
                    (Value::String(a), Value::String(b)) => a == b,
                    (Value::Array(_), Value::Array(_)) => {
                        return self.fail("array equality is not supported")
                    }
                    (Value::Quotation(_), Value::Quotation(_)) => {
                        return self.fail("quotation equality is not supported")
                    }
                    _ => false,
                };
                self.push(Value::Boolean(if name == b"=" { equal } else { !equal }))?;
            }
            b"<" | b"<=" | b">" | b">=" => {
                let b = self.int()?;
                let a = self.int()?;
                self.push(Value::Boolean(match name {
                    b"<" => a < b,
                    b"<=" => a <= b,
                    b">" => a > b,
                    _ => a >= b,
                }))?;
            }
            b"not" => {
                let b = self.boolean()?;
                self.push(Value::Boolean(!b))?;
            }
            b"and" | b"or" => {
                let b = self.boolean()?;
                let a = self.boolean()?;
                self.push(Value::Boolean(if name == b"and" { a && b } else { a || b }))?;
            }
            b"tcp-request" | b"try-tcp-request" => {
                let timeout = self.int()?;
                let port = self.int()?;
                let host = self.text()?;
                let request = self.text()?;
                if !(1..=65535).contains(&port) {
                    return self.fail("TCP port must be in 1..65535");
                }
                if !(1..=60000).contains(&timeout) {
                    return self.fail("TCP timeout must be in 1..60000 ms");
                }
                let result = tcp_exchange(&request, &host, port as u16, timeout as u64);
                let success = result.is_ok();
                let text = match result {
                    Ok(bytes) => self.string(&bytes)?,
                    Err(_) if name == b"tcp-request" => return self.fail("TCP request failed"),
                    Err(_) => Rc::from(&b""[..]),
                };
                self.push(Value::String(text))?;
                if name == b"try-tcp-request" {
                    self.push(Value::Boolean(success))?;
                }
            }
            b"read-line" => {
                let mut bytes = Vec::new();
                // Leave buffered bytes after LF in the shared stdin buffer.
                // The adapter caps temporary storage even without a newline.
                io::stdin()
                    .lock()
                    .take((TEXT_LIMIT + 1) as u64)
                    .read_until(b'\n', &mut bytes)
                    .map_err(|_| self.error("cannot read standard input"))?;
                let present = !bytes.is_empty();
                if bytes.last() == Some(&b'\n') {
                    bytes.pop();
                }
                if bytes.len() > TEXT_LIMIT {
                    return self.fail("line exceeds 1048576 byte limit");
                }
                if bytes.contains(&0) {
                    return self.fail("NUL byte in line");
                }
                let text = self.string(&bytes)?;
                self.push(Value::String(text))?;
                self.push(Value::Boolean(present))?;
            }
            b"read-file" | b"try-read-file" => {
                let path = self.text()?;
                let result = read_file(&path);
                let success = result.is_ok();
                let text = match result {
                    Ok(bytes) => self.string(&bytes)?,
                    Err(message) if name == b"read-file" => return self.fail(message),
                    Err(_) => Rc::from(&b""[..]),
                };
                self.push(Value::String(text))?;
                if name == b"try-read-file" {
                    self.push(Value::Boolean(success))?;
                }
            }
            b"write-file" | b"try-write-file" | b"append-file" | b"try-append-file" => {
                let path = self.text()?;
                let text = self.text()?;
                let recoverable = name.starts_with(b"try-");
                let append = name.ends_with(b"append-file");
                let result = write_file(&path, &text, append);
                if recoverable {
                    self.push(Value::Boolean(result.is_ok()))?;
                } else if let Err(message) = result {
                    return self.fail(message);
                }
            }
            b"split" => {
                let separator = self.text()?;
                let text = self.text()?;
                if separator.is_empty() {
                    return self.fail("split requires a nonempty delimiter");
                }
                if text.len() > TEXT_LIMIT {
                    return self.fail("split input exceeds 1 MiB limit");
                }
                let mut ranges = Vec::new();
                let mut start = 0;
                while let Some(offset) = text[start..]
                    .windows(separator.len())
                    .position(|w| w == &*separator)
                {
                    if ranges.len() == ARRAY_LIMIT - 1 {
                        return self.fail("split exceeds 4095 element limit");
                    }
                    let end = start + offset;
                    ranges.push(start..end);
                    start = end + separator.len();
                }
                ranges.push(start..text.len());
                self.charge_array(ranges.len())?;
                let mut values = Vec::with_capacity(ranges.len());
                for range in ranges {
                    values.push(Value::String(self.string(&text[range])?));
                }
                let array = self.array(values);
                self.push(Value::Array(array))?;
            }
            b"join" => {
                let separator = self.text()?;
                let a = self.collection()?;
                let mut length = 0;
                for (i, v) in a.iter().enumerate() {
                    let Value::String(s) = v else {
                        return self.fail("join requires string elements");
                    };
                    if i > 0 {
                        if separator.len() > TEXT_LIMIT - length {
                            return self.fail("joined string exceeds 1 MiB limit");
                        }
                        length += separator.len();
                    }
                    if s.len() > TEXT_LIMIT - length {
                        return self.fail("joined string exceeds 1 MiB limit");
                    }
                    length += s.len();
                }
                let mut bytes = Vec::with_capacity(length);
                for (i, v) in a.iter().enumerate() {
                    if i > 0 {
                        bytes.extend_from_slice(&separator);
                    }
                    if let Value::String(s) = v {
                        bytes.extend_from_slice(s);
                    }
                }
                let text = self.string(&bytes)?;
                self.push(Value::String(text))?;
            }
            b"concat" => {
                let right = self.text()?;
                let left = self.text()?;
                if left.len() > TEXT_LIMIT || right.len() > TEXT_LIMIT - left.len() {
                    return self.fail("concatenated string exceeds 1 MiB limit");
                }
                let mut bytes = left.to_vec();
                bytes.extend_from_slice(&right);
                let text = self.string(&bytes)?;
                self.push(Value::String(text))?;
            }
            b"string-bytes" => {
                let text = self.text()?;
                if text.len() > ARRAY_LIMIT {
                    return self.fail("string-bytes exceeds 4095 element limit");
                }
                self.charge_array(text.len())?;
                let array = self.array(
                    text.iter()
                        .map(|&byte| Value::Integer(byte as i64))
                        .collect(),
                );
                self.push(Value::Array(array))?;
            }
            b"bytes-string" => {
                let array = self.collection()?;
                let mut bytes = Vec::with_capacity(array.len());
                for value in array.iter() {
                    let Value::Integer(byte) = value else {
                        return self.fail("bytes-string requires integer elements");
                    };
                    if !(1..=255).contains(byte) {
                        return self.fail("bytes-string byte must be in 1..255");
                    }
                    bytes.push(*byte as u8);
                }
                let text = self.string(&bytes)?;
                self.push(Value::String(text))?;
            }
            b"byte-length" => {
                let text = self.text()?;
                self.push(Value::Integer(text.len() as i64))?;
            }
            b"byte-at" => {
                let i = self.int()?;
                let text = self.text()?;
                if i < 0 || i as u64 >= text.len() as u64 {
                    return self.fail("byte index out of range");
                }
                self.push(Value::Integer(text[i as usize] as i64))?;
            }
            b"byte-find-any" | b"byte-skip-any" => {
                let start = self.int()?;
                let set = self.text()?;
                let text = self.text()?;
                if start < 0 || start as u64 > text.len() as u64 {
                    return self.fail("byte scan start out of range");
                }
                if text.len() as u64 > i64::MAX as u64 {
                    return self.fail("string length out of range");
                }
                let mut members = [false; 256];
                for byte in set.iter() {
                    members[*byte as usize] = true;
                }
                let skip = name == b"byte-skip-any";
                let mut index = start as usize;
                while index < text.len() && members[text[index] as usize] == skip {
                    index += 1;
                }
                let result = if !skip && index == text.len() {
                    -1
                } else {
                    index as i64
                };
                self.push(Value::Integer(result))?;
            }
            b"byte-slice" => {
                let count = self.int()?;
                let start = self.int()?;
                let text = self.text()?;
                if start < 0
                    || count < 0
                    || start as u64 > text.len() as u64
                    || count as u64 > (text.len() - start as usize) as u64
                {
                    return self.fail("byte slice out of range");
                }
                if count as u64 > TEXT_LIMIT as u64 {
                    return self.fail("byte slice exceeds 1 MiB limit");
                }
                let bytes = self.string(&text[start as usize..start as usize + count as usize])?;
                self.push(Value::String(bytes))?;
            }
            b"format-int" => {
                let number = self.int()?;
                let text = self.string(number.to_string().as_bytes())?;
                self.push(Value::String(text))?;
            }
            b"parse-int" | b"try-parse-int" => {
                let text = self.text()?;
                let value = parse_integer(&text);
                if value.is_none() && name == b"parse-int" {
                    return self.fail("invalid integer string: expected signed 64-bit decimal");
                }
                self.push(Value::Integer(value.unwrap_or(0)))?;
                if name == b"try-parse-int" {
                    self.push(Value::Boolean(value.is_some()))?;
                }
            }
            b"arg-count" => self.push(Value::Integer(self.arguments.len() as i64))?,
            b"arg" => {
                let index = self.int()?;
                if index < 0 || index as u64 >= self.arguments.len() as u64 {
                    return self.fail("argument index out of range");
                }
                self.push(Value::String(self.arguments[index as usize].clone()))?;
            }
            b"fail" => {
                let message = self.text()?;
                return self.fail(String::from_utf8_lossy(&message).into_owned());
            }
            b"flush" => {
                if io::stdout().flush().is_err() || self.output_failed {
                    return self.fail("cannot write standard output");
                }
            }
            b"say" | b"print" => {
                let value = self.pop()?;
                let mut out = io::stdout().lock();
                self.output_failed |= value.display(&mut out).is_err();
                if name == b"say" {
                    self.output_failed |= out.write_all(b"\n").is_err();
                }
            }
            b".s" => {
                let mut out = io::stdout().lock();
                for (i, value) in self.stack[self.floor..].iter().enumerate() {
                    if i > 0 {
                        self.output_failed |= out.write_all(b" ").is_err();
                    }
                    self.output_failed |= value.display(&mut out).is_err();
                }
                self.output_failed |= out.write_all(b"\n").is_err();
            }
            _ => {
                let body = self
                    .words
                    .iter()
                    .find(|(n, _)| &**n == name)
                    .map(|(_, body)| body.clone());
                if let Some(body) = body {
                    self.execute(&body, depth + 1)?;
                } else {
                    return self.fail(format!("unknown word '{}'", String::from_utf8_lossy(name)));
                }
            }
        }
        Ok(())
    }
}

fn integer_token(text: &[u8]) -> bool {
    let digits = if text.starts_with(b"+") || text.starts_with(b"-") {
        &text[1..]
    } else {
        text
    };
    !digits.is_empty() && digits.iter().all(u8::is_ascii_digit)
}
fn parse_integer(text: &[u8]) -> Option<i64> {
    if !integer_token(text) {
        return None;
    }
    std::str::from_utf8(text).ok()?.parse().ok()
}
fn builtin(name: &[u8]) -> bool {
    BUILTINS
        .split_whitespace()
        .any(|word| word.as_bytes() == name)
}
fn space(c: u8) -> bool {
    matches!(c, b' ' | b'\t' | b'\n' | b'\r' | 11 | 12)
}
struct Parser<'a> {
    source: &'a [u8],
    cursor: usize,
    location: Location,
    rt: &'a mut Runtime,
}
impl Parser<'_> {
    fn peek(&self) -> u8 {
        self.source.get(self.cursor).copied().unwrap_or(0)
    }
    fn advance(&mut self) -> u8 {
        let c = self.peek();
        self.cursor += 1;
        if c == b'\n' {
            self.location.line += 1;
            self.location.column = 1;
        } else {
            self.location.column += 1;
        }
        c
    }
    fn skip(&mut self) {
        loop {
            while space(self.peek()) {
                self.advance();
            }
            if !self.source[self.cursor..].starts_with(b"//") {
                break;
            }
            while self.peek() != 0 && self.peek() != b'\n' {
                self.advance();
            }
        }
        self.rt.location = self.location;
    }
    fn token(&mut self) -> Result<Bytes> {
        let start = self.cursor;
        while !matches!(self.peek(), 0 | b'{' | b'}' | b'"') && !space(self.peek()) {
            if self.source[self.cursor..].starts_with(b"//") {
                break;
            }
            self.advance();
        }
        if self.cursor == start {
            return self.rt.fail("expected a word");
        }
        self.rt.string(&self.source[start..self.cursor])
    }
    fn string(&mut self) -> Result<Value> {
        self.advance();
        let mut end = self.cursor;
        while end < self.source.len() && self.source[end] != b'"' {
            if self.source[end] == b'\\' && end + 1 < self.source.len() {
                end += 1;
            }
            end += 1;
        }
        if end == self.source.len() {
            return self.rt.fail("unterminated string");
        }
        let mut bytes = Vec::new();
        while self.cursor < end {
            let mut c = self.advance();
            if c == b'\\' {
                self.rt.location = self.location;
                c = match self.advance() {
                    b'n' => b'\n',
                    b'r' => b'\r',
                    b't' => b'\t',
                    b'\\' => b'\\',
                    b'"' => b'"',
                    _ => return self.rt.fail("unknown string escape"),
                };
            }
            bytes.push(c);
        }
        self.advance();
        Ok(Value::String(self.rt.string(&bytes)?))
    }
    fn definition(&mut self) -> Result<()> {
        self.skip();
        let name = self.token()?;
        let valid = (name[0].is_ascii_alphabetic() || name[0] == b'_')
            && name[1..]
                .iter()
                .all(|c| c.is_ascii_alphanumeric() || *c == b'_' || *c == b'-');
        if !valid || builtin(&name) || matches!(&*name, b"define" | b"true" | b"false") {
            return self.rt.fail(format!(
                "invalid or reserved definition name '{}'",
                String::from_utf8_lossy(&name)
            ));
        }
        if self.rt.words.iter().any(|(n, _)| n == &name) {
            return self.rt.fail(format!(
                "duplicate definition '{}'",
                String::from_utf8_lossy(&name)
            ));
        }
        if self.rt.words.len() == 256 {
            return self.rt.fail("too many definitions");
        }
        self.skip();
        if self.peek() != b'{' {
            return self.rt.fail("expected '{' after definition name");
        }
        self.advance();
        let body = self.sequence(1)?;
        self.rt.words.push((name, body));
        Ok(())
    }
    fn sequence(&mut self, depth: usize) -> Result<Code> {
        if depth > DEPTH_LIMIT {
            return self.rt.fail("quotation nesting limit exceeded");
        }
        let mut nodes = Vec::new();
        loop {
            self.skip();
            match self.peek() {
                0 => {
                    if depth > 0 {
                        return self.rt.fail("expected '}' before end of input");
                    }
                    return Ok(nodes.into());
                }
                b'}' => {
                    if depth == 0 {
                        return self.rt.fail("unexpected '}'");
                    }
                    self.advance();
                    return Ok(nodes.into());
                }
                _ => {}
            }
            self.rt.charge(std::mem::size_of::<Node>())?;
            let location = self.location;
            let instruction = match self.peek() {
                b'{' => {
                    self.advance();
                    Instruction::Literal(Value::Quotation(self.sequence(depth + 1)?))
                }
                b'"' => Instruction::Literal(self.string()?),
                _ => {
                    let token = self.token()?;
                    if &*token == b"define" {
                        if depth > 0 {
                            return self.rt.fail("definitions are only allowed at top level");
                        }
                        self.definition()?;
                        continue;
                    }
                    if integer_token(&token) {
                        Instruction::Literal(Value::Integer(
                            parse_integer(&token)
                                .ok_or_else(|| self.rt.error("integer literal out of range"))?,
                        ))
                    } else if matches!(&*token, b"true" | b"false") {
                        Instruction::Literal(Value::Boolean(&*token == b"true"))
                    } else {
                        Instruction::Word(token)
                    }
                }
            };
            nodes.push(Node {
                instruction,
                location,
            });
        }
    }
}

fn read_text(input: &mut impl Read, kind: &str) -> std::result::Result<Vec<u8>, String> {
    let mut bytes = Vec::new();
    input
        .take((TEXT_LIMIT + 1) as u64)
        .read_to_end(&mut bytes)
        .map_err(|e| format!("cannot read {kind}: {e}"))?;
    if bytes.len() > TEXT_LIMIT {
        return Err(format!("{kind} exceeds {TEXT_LIMIT} byte limit"));
    }
    if bytes.contains(&0) {
        return Err(format!("NUL byte in {kind}"));
    }
    Ok(bytes)
}
fn close_handle(file: impl IntoRawFd) -> io::Result<()> {
    // Drop discards close errors. Transfer ownership and close exactly once
    // so recoverable I/O operations can report a failed close too. Never retry:
    // the descriptor may already have been released, including after EINTR.
    unsafe extern "C" {
        fn close(fd: std::ffi::c_int) -> std::ffi::c_int;
    }
    let fd = file.into_raw_fd();
    // SAFETY: fd is an owned, live descriptor and is neither reused nor closed elsewhere.
    if unsafe { close(fd) } == 0 {
        Ok(())
    } else {
        Err(io::Error::last_os_error())
    }
}
fn tcp_exchange(request: &[u8], host: &[u8], port: u16, timeout: u64) -> io::Result<Vec<u8>> {
    let deadline = Instant::now() + Duration::from_millis(timeout);
    let remaining = || {
        deadline
            .checked_duration_since(Instant::now())
            .filter(|d| !d.is_zero())
            .ok_or_else(|| io::Error::from(io::ErrorKind::TimedOut))
    };
    let invalid = || io::Error::from(io::ErrorKind::InvalidData);
    let host: Ipv4Addr = std::str::from_utf8(host)
        .map_err(|_| invalid())?
        .parse()
        .map_err(|_| invalid())?;
    let mut socket = TcpStream::connect_timeout(&SocketAddr::from((host, port)), remaining()?)?;
    let result = (|| {
        let mut sent = 0;
        while sent < request.len() {
            socket.set_write_timeout(Some(remaining()?))?;
            match socket.write(&request[sent..]) {
                Ok(0) => return Err(io::Error::from(io::ErrorKind::WriteZero)),
                Ok(n) => sent += n,
                Err(e) if e.kind() == io::ErrorKind::Interrupted => continue,
                Err(e) => return Err(e),
            }
        }
        socket.shutdown(Shutdown::Write)?;
        let mut response = Vec::new();
        let mut buffer = [0; 8192];
        loop {
            socket.set_read_timeout(Some(remaining()?))?;
            let capacity = buffer.len().min(TEXT_LIMIT + 1 - response.len());
            match socket.read(&mut buffer[..capacity]) {
                Ok(0) => return Ok(response),
                Ok(n) => {
                    if buffer[..n].contains(&0) || response.len() + n > TEXT_LIMIT {
                        return Err(invalid());
                    }
                    response.extend_from_slice(&buffer[..n]);
                }
                Err(e) if e.kind() == io::ErrorKind::Interrupted => continue,
                Err(e) => return Err(e),
            }
        }
    })();
    let closed = close_handle(socket); // Also close on failure, before runtime allocation.
    let response = result?;
    closed?;
    Ok(response)
}
fn read_file(path: &[u8]) -> std::result::Result<Vec<u8>, String> {
    let mut file =
        File::open(OsStr::from_bytes(path)).map_err(|e| format!("cannot open file: {e}"))?;
    let result = read_text(&mut file, "file");
    let closed = close_handle(file).map_err(|e| format!("cannot close file: {e}"));
    let bytes = result?;
    closed?;
    Ok(bytes)
}
fn write_file(path: &[u8], text: &[u8], append: bool) -> std::result::Result<(), String> {
    let mut file = OpenOptions::new()
        .write(true)
        .create(true)
        .append(append)
        .truncate(!append)
        .open(OsStr::from_bytes(path))
        .map_err(|e| format!("cannot open file: {e}"))?;
    let result = file
        .write_all(text)
        .map_err(|e| format!("cannot write file: {e}"));
    let closed = close_handle(file).map_err(|e| format!("cannot close file: {e}"));
    result?;
    closed
}
fn usage(out: &mut impl Write) -> io::Result<()> {
    out.write_all(b"Usage: kitten-rs [-e PROGRAM | FILE | -] [ARG ...]\nRun a program from a file, -e text, or standard input (default).\nArguments after the program are available through arg-count and arg.\n")
}
fn run(rt: &mut Runtime, args: &[OsString], filename: &mut String) -> Result<()> {
    let first;
    let source;
    if args.len() >= 3 && args[1] == "-e" {
        first = 3;
        *filename = "<command>".into();
        source = args[2].as_bytes().to_vec();
        if source.len() > TEXT_LIMIT {
            return rt.fail("source exceeds 1 MiB limit");
        }
    } else {
        first = if args.len() > 1 { 2 } else { 1 };
        *filename = "<stdin>".into();
        source = if args.len() > 1 && args[1] != "-" {
            *filename = args[1].to_string_lossy().into_owned();
            let mut file =
                File::open(&args[1]).map_err(|e| rt.error(format!("cannot open file: {e}")))?;
            let result = read_text(&mut file, "source");
            let closed = close_handle(file);
            let text = result.map_err(|e| rt.error(e))?;
            closed.map_err(|_| rt.error("cannot close input file"))?;
            text
        } else {
            read_text(&mut io::stdin().lock(), "source").map_err(|e| rt.error(e))?
        };
    }
    rt.charge(source.len() + 1)?;
    rt.arguments = args[first..]
        .iter()
        .map(|arg| Rc::from(arg.as_bytes()))
        .collect();
    let program = Parser {
        source: &source,
        cursor: 0,
        location: rt.location,
        rt,
    }
    .sequence(0)?;
    rt.execute(&program, 0)?;
    if io::stdout().flush().is_err() || rt.output_failed {
        return rt.fail("cannot write standard output");
    }
    Ok(())
}
fn main() {
    let args: Vec<OsString> = std::env::args_os().collect();
    if args.len() == 2 && args[1] == "--help" {
        let mut out = io::stdout().lock();
        if usage(&mut out).and_then(|_| out.flush()).is_err() {
            let _ = writeln!(
                io::stderr(),
                "<input>:1:1: error: cannot write standard output"
            );
            std::process::exit(1);
        }
        return;
    }
    if args.len() > 1
        && args[1].as_bytes().starts_with(b"-")
        && args[1] != "-"
        && !(args[1] == "-e" && args.len() >= 3)
    {
        let _ = usage(&mut io::stderr());
        std::process::exit(2);
    }
    let mut rt = Runtime::new();
    let mut filename = "<input>".to_string();
    let result = run(&mut rt, &args, &mut filename);
    if let Err(error) = result {
        let _ = io::stdout().flush();
        let _ = writeln!(
            io::stderr(),
            "{}:{}:{}: error: {}",
            filename,
            error.location.line,
            error.location.column,
            error.message
        );
        drop(rt);
        std::process::exit(1);
    }
}
