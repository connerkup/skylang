//! Zero-dependency Clay (Language Y) parser, 16-register VM disassembler, and fuel-bounded interpreter.

use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write;

use skylang_e3::json::{parse_json, to_canonical_json, JsonValue};

#[derive(Debug, Clone)]
pub struct ClayError {
    pub code: &'static str,
    pub message: String,
    pub line: usize,
    pub col: usize,
}

#[derive(Debug, Clone)]
pub enum ClayExpr {
    Int(i128),
    Bool(bool),
    Str(String),
    Name(String),
    Unary(String, Box<ClayExpr>),
    Binary(Box<ClayExpr>, String, Box<ClayExpr>),
    Call(String, Vec<ClayExpr>),
    Index(Box<ClayExpr>, Box<ClayExpr>),
}

#[derive(Debug, Clone)]
pub enum ClayStmt {
    Let { name: String, value: ClayExpr, line: usize },
    Assign { name: String, op: String, value: ClayExpr, line: usize },
    If { cond: ClayExpr, then_body: Vec<ClayStmt>, else_body: Vec<ClayStmt>, line: usize },
    While { cond: ClayExpr, body: Vec<ClayStmt>, line: usize },
    Ensure { cond: ClayExpr, code: String, line: usize },
    Return { value: Option<ClayExpr>, line: usize },
    Expr { expr: ClayExpr, line: usize },
}

#[derive(Debug, Clone)]
pub struct ClayFn {
    pub name: String,
    pub params: Vec<(String, String)>,
    pub return_type: Option<String>,
    pub body: Vec<ClayStmt>,
    pub line: usize,
    pub col: usize,
}

#[derive(Debug, Clone)]
pub struct ClayProgram {
    pub adts: Vec<(String, usize)>,
    pub functions: Vec<ClayFn>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
enum TokKind {
    Ident(String),
    Int(i128),
    Str(String),
    Sym(String),
    Eof,
}

#[derive(Debug, Clone)]
struct Tok {
    kind: TokKind,
    line: usize,
    col: usize,
}

fn tokenize(src: &str) -> Result<Vec<Tok>, ClayError> {
    let bytes = src.as_bytes();
    let mut i = 0usize;
    let mut line = 1usize;
    let mut col = 1usize;
    let mut toks = Vec::new();
    while i < bytes.len() {
        let b = bytes[i];
        if b == b'\n' {
            line += 1;
            col = 1;
            i += 1;
            continue;
        }
        if b.is_ascii_whitespace() {
            col += 1;
            i += 1;
            continue;
        }
        if b == b'#' || (b == b'/' && bytes.get(i + 1) == Some(&b'/')) {
            while i < bytes.len() && bytes[i] != b'\n' {
                i += 1;
            }
            continue;
        }
        if b == b'/' && bytes.get(i + 1) == Some(&b'*') {
            i += 2;
            col += 2;
            while i + 1 < bytes.len() && !(bytes[i] == b'*' && bytes[i + 1] == b'/') {
                if bytes[i] == b'\n' {
                    line += 1;
                    col = 1;
                } else {
                    col += 1;
                }
                i += 1;
            }
            if i + 1 >= bytes.len() {
                return Err(ClayError { code: "LYC001", message: "unterminated block comment".to_string(), line, col });
            }
            i += 2;
            col += 2;
            continue;
        }
        if b == b'"' {
            let (sl, sc) = (line, col);
            i += 1;
            col += 1;
            let mut s = String::new();
            while i < bytes.len() && bytes[i] != b'"' {
                if bytes[i] == b'\\' && i + 1 < bytes.len() {
                    let esc = match bytes[i + 1] {
                        b'n' => '\n',
                        b't' => '\t',
                        b'r' => '\r',
                        other => other as char,
                    };
                    s.push(esc);
                    i += 2;
                    col += 2;
                } else {
                    if bytes[i] == b'\n' {
                        return Err(ClayError { code: "LYC001", message: "unterminated string literal".to_string(), line: sl, col: sc });
                    }
                    s.push(bytes[i] as char);
                    i += 1;
                    col += 1;
                }
            }
            if i >= bytes.len() {
                return Err(ClayError { code: "LYC001", message: "unterminated string literal".to_string(), line: sl, col: sc });
            }
            i += 1;
            col += 1;
            toks.push(Tok { kind: TokKind::Str(s), line: sl, col: sc });
            continue;
        }
        if b.is_ascii_digit() {
            let (sl, sc) = (line, col);
            let start = i;
            if b == b'0' && matches!(bytes.get(i + 1), Some(b'x' | b'X')) {
                i += 2;
                while i < bytes.len() && bytes[i].is_ascii_hexdigit() {
                    i += 1;
                }
                let hex = &src[start + 2..i];
                let v = i128::from_str_radix(hex, 16).map_err(|_| ClayError {
                    code: "LYC001",
                    message: format!("invalid hex literal {hex}"),
                    line: sl,
                    col: sc,
                })?;
                col += i - start;
                toks.push(Tok { kind: TokKind::Int(v), line: sl, col: sc });
            } else {
                while i < bytes.len() && bytes[i].is_ascii_digit() {
                    i += 1;
                }
                let v: i128 = src[start..i].parse().map_err(|_| ClayError {
                    code: "LYC001",
                    message: format!("invalid integer literal {}", &src[start..i]),
                    line: sl,
                    col: sc,
                })?;
                col += i - start;
                toks.push(Tok { kind: TokKind::Int(v), line: sl, col: sc });
            }
            continue;
        }
        if b.is_ascii_alphabetic() || b == b'_' {
            let (sl, sc) = (line, col);
            let start = i;
            while i < bytes.len() && (bytes[i].is_ascii_alphanumeric() || bytes[i] == b'_') {
                i += 1;
            }
            col += i - start;
            toks.push(Tok { kind: TokKind::Ident(src[start..i].to_string()), line: sl, col: sc });
            continue;
        }
        let two = bytes.get(i + 1).copied().map(|n| [b, n]);
        let sym = match two {
            Some(p) if matches!(&p, b"->" | b"||" | b"&&" | b"<<" | b">>" | b"==" | b"!=" | b">=" | b"<=" | b"+=" | b"-=" | b"*=" | b"/=") => {
                let s = std::str::from_utf8(&p).unwrap().to_string();
                let (sl, sc) = (line, col);
                i += 2;
                col += 2;
                Tok { kind: TokKind::Sym(s), line: sl, col: sc }
            }
            _ => {
                let (sl, sc) = (line, col);
                i += 1;
                col += 1;
                Tok { kind: TokKind::Sym((b as char).to_string()), line: sl, col: sc }
            }
        };
        toks.push(sym);
    }
    toks.push(Tok { kind: TokKind::Eof, line, col });
    Ok(toks)
}

struct Parser {
    toks: Vec<Tok>,
    pos: usize,
}

impl Parser {
    fn peek(&self) -> &Tok {
        self.toks.get(self.pos).unwrap_or_else(|| self.toks.last().unwrap())
    }
    fn next(&mut self) -> Tok {
        let t = self.peek().clone();
        if self.pos + 1 < self.toks.len() {
            self.pos += 1;
        }
        t
    }
    fn at_sym(&self, s: &str) -> bool {
        matches!(&self.peek().kind, TokKind::Sym(x) if x == s)
    }
    fn eat_sym(&mut self, s: &str) -> bool {
        if self.at_sym(s) { self.next(); true } else { false }
    }
    fn at_ident(&self, s: &str) -> bool {
        matches!(&self.peek().kind, TokKind::Ident(x) if x == s)
    }
    fn eat_ident(&mut self, s: &str) -> bool {
        if self.at_ident(s) { self.next(); true } else { false }
    }
    fn err(&self, msg: impl Into<String>) -> ClayError {
        let t = self.peek();
        ClayError { code: "LYC001", message: msg.into(), line: t.line, col: t.col }
    }
    fn expect_sym(&mut self, s: &str) -> Result<(), ClayError> {
        if self.eat_sym(s) { Ok(()) } else { Err(self.err(format!("expected `{s}`"))) }
    }
    fn expect_ident(&mut self) -> Result<(String, usize, usize), ClayError> {
        match self.next() {
            Tok { kind: TokKind::Ident(s), line, col } => Ok((s, line, col)),
            other => Err(ClayError { code: "LYC001", message: format!("expected identifier, got {:?}", other.kind), line: other.line, col: other.col }),
        }
    }
    fn parse_type(&mut self) -> Result<String, ClayError> {
        let (mut name, _, _) = self.expect_ident()?;
        if self.eat_sym("<") {
            let mut inner = Vec::new();
            while !self.at_sym(">") && !matches!(self.peek().kind, TokKind::Eof) {
                inner.push(self.parse_type()?);
                if !self.eat_sym(",") { break; }
            }
            self.expect_sym(">")?;
            name = format!("{name}<{}>", inner.join(", "));
        }
        Ok(name)
    }

    fn parse_program(&mut self) -> Result<ClayProgram, ClayError> {
        let mut adts = Vec::new();
        let mut functions = Vec::new();
        while !matches!(self.peek().kind, TokKind::Eof) {
            if self.eat_ident("type") {
                let (name, line, _) = self.expect_ident()?;
                self.expect_sym("=")?;
                while self.eat_sym("|") {
                    let _ = self.expect_ident()?;
                    if self.eat_sym("(") {
                        while !self.at_sym(")") && !matches!(self.peek().kind, TokKind::Eof) {
                            let _ = self.next();
                        }
                        self.expect_sym(")")?;
                    }
                }
                adts.push((name, line));
            } else if self.eat_ident("fn") {
                functions.push(self.parse_fn()?);
            } else {
                return Err(self.err("expected `fn` or `type` declaration"));
            }
        }
        Ok(ClayProgram { adts, functions })
    }

    fn parse_fn(&mut self) -> Result<ClayFn, ClayError> {
        let (name, line, col) = self.expect_ident()?;
        self.expect_sym("(")?;
        let mut params = Vec::new();
        while !self.at_sym(")") && !matches!(self.peek().kind, TokKind::Eof) {
            let (pn, _, _) = self.expect_ident()?;
            let pt = if self.eat_sym(":") { self.parse_type()? } else { "i64".to_string() };
            params.push((pn, pt));
            if !self.eat_sym(",") { break; }
        }
        self.expect_sym(")")?;
        let return_type = if self.eat_sym("->") { Some(self.parse_type()?) } else { None };
        let body = self.parse_block()?;
        Ok(ClayFn { name, params, return_type, body, line, col })
    }

    fn parse_block(&mut self) -> Result<Vec<ClayStmt>, ClayError> {
        self.expect_sym("{")?;
        let mut stmts = Vec::new();
        while !self.at_sym("}") && !matches!(self.peek().kind, TokKind::Eof) {
            stmts.push(self.parse_stmt()?);
        }
        self.expect_sym("}")?;
        Ok(stmts)
    }

    fn parse_stmt(&mut self) -> Result<ClayStmt, ClayError> {
        let line = self.peek().line;
        if self.eat_ident("let") {
            let _ = self.eat_ident("mut");
            let (name, _, _) = self.expect_ident()?;
            if self.eat_sym(":") {
                let _ = self.parse_type()?;
            }
            self.expect_sym("=")?;
            let value = self.parse_expr()?;
            let _ = self.eat_sym(";");
            return Ok(ClayStmt::Let { name, value, line });
        }
        if self.eat_ident("if") {
            return self.parse_if(line);
        }
        if self.eat_ident("while") {
            let cond = self.parse_expr()?;
            let body = self.parse_block()?;
            return Ok(ClayStmt::While { cond, body, line });
        }
        if self.eat_ident("ensure") {
            let cond = self.parse_expr()?;
            let mut code = "ENSURE_FAILED".to_string();
            if self.eat_ident("else") {
                let _ = self.eat_ident("reject");
                let had_p = self.eat_sym("(");
                if let TokKind::Str(s) = self.peek().kind.clone() {
                    self.next();
                    code = s;
                }
                if had_p {
                    self.expect_sym(")")?;
                }
            }
            let _ = self.eat_sym(";");
            return Ok(ClayStmt::Ensure { cond, code, line });
        }
        if self.eat_ident("return") {
            let value = if self.at_sym(";") || self.at_sym("}") {
                None
            } else {
                Some(self.parse_expr()?)
            };
            let _ = self.eat_sym(";");
            return Ok(ClayStmt::Return { value, line });
        }
        if let TokKind::Ident(id) = self.peek().kind.clone() {
            if matches!(
                self.toks.get(self.pos + 1).map(|t| &t.kind),
                Some(TokKind::Sym(op)) if matches!(op.as_str(), "=" | "+=" | "-=" | "*=" | "/=")
            ) {
                self.next();
                let TokKind::Sym(op) = self.next().kind else { unreachable!() };
                let value = self.parse_expr()?;
                let _ = self.eat_sym(";");
                return Ok(ClayStmt::Assign { name: id, op, value, line });
            }
        }
        let expr = self.parse_expr()?;
        let _ = self.eat_sym(";");
        Ok(ClayStmt::Expr { expr, line })
    }

    fn parse_if(&mut self, line: usize) -> Result<ClayStmt, ClayError> {
        let cond = self.parse_expr()?;
        let then_body = self.parse_block()?;
        let else_body = if self.eat_ident("else") {
            if self.eat_ident("if") {
                let el = self.peek().line;
                vec![self.parse_if(el)?]
            } else {
                self.parse_block()?
            }
        } else {
            Vec::new()
        };
        Ok(ClayStmt::If { cond, then_body, else_body, line })
    }

    fn parse_expr(&mut self) -> Result<ClayExpr, ClayError> { self.parse_or() }
    fn parse_or(&mut self) -> Result<ClayExpr, ClayError> {
        let mut l = self.parse_and()?;
        while self.eat_sym("||") { l = ClayExpr::Binary(Box::new(l), "||".into(), Box::new(self.parse_and()?)); }
        Ok(l)
    }
    fn parse_and(&mut self) -> Result<ClayExpr, ClayError> {
        let mut l = self.parse_bitor()?;
        while self.eat_sym("&&") { l = ClayExpr::Binary(Box::new(l), "&&".into(), Box::new(self.parse_bitor()?)); }
        Ok(l)
    }
    fn parse_bitor(&mut self) -> Result<ClayExpr, ClayError> {
        let mut l = self.parse_bitxor()?;
        while self.eat_sym("|") { l = ClayExpr::Binary(Box::new(l), "|".into(), Box::new(self.parse_bitxor()?)); }
        Ok(l)
    }
    fn parse_bitxor(&mut self) -> Result<ClayExpr, ClayError> {
        let mut l = self.parse_bitand()?;
        while self.eat_sym("^") { l = ClayExpr::Binary(Box::new(l), "^".into(), Box::new(self.parse_bitand()?)); }
        Ok(l)
    }
    fn parse_bitand(&mut self) -> Result<ClayExpr, ClayError> {
        let mut l = self.parse_cmp()?;
        while self.eat_sym("&") { l = ClayExpr::Binary(Box::new(l), "&".into(), Box::new(self.parse_cmp()?)); }
        Ok(l)
    }
    fn parse_cmp(&mut self) -> Result<ClayExpr, ClayError> {
        let mut l = self.parse_shift()?;
        while matches!(&self.peek().kind, TokKind::Sym(s) if matches!(s.as_str(), "==" | "!=" | "<" | "<=" | ">" | ">=")) {
            let TokKind::Sym(op) = self.next().kind else { unreachable!() };
            l = ClayExpr::Binary(Box::new(l), op, Box::new(self.parse_shift()?));
        }
        Ok(l)
    }
    fn parse_shift(&mut self) -> Result<ClayExpr, ClayError> {
        let mut l = self.parse_add()?;
        while matches!(&self.peek().kind, TokKind::Sym(s) if matches!(s.as_str(), "<<" | ">>")) {
            let TokKind::Sym(op) = self.next().kind else { unreachable!() };
            l = ClayExpr::Binary(Box::new(l), op, Box::new(self.parse_add()?));
        }
        Ok(l)
    }
    fn parse_add(&mut self) -> Result<ClayExpr, ClayError> {
        let mut l = self.parse_mul()?;
        while matches!(&self.peek().kind, TokKind::Sym(s) if matches!(s.as_str(), "+" | "-")) {
            let TokKind::Sym(op) = self.next().kind else { unreachable!() };
            l = ClayExpr::Binary(Box::new(l), op, Box::new(self.parse_mul()?));
        }
        Ok(l)
    }
    fn parse_mul(&mut self) -> Result<ClayExpr, ClayError> {
        let mut l = self.parse_unary()?;
        while matches!(&self.peek().kind, TokKind::Sym(s) if matches!(s.as_str(), "*" | "/" | "%")) {
            let TokKind::Sym(op) = self.next().kind else { unreachable!() };
            l = ClayExpr::Binary(Box::new(l), op, Box::new(self.parse_unary()?));
        }
        Ok(l)
    }
    fn parse_unary(&mut self) -> Result<ClayExpr, ClayError> {
        if self.eat_sym("-") { return Ok(ClayExpr::Unary("-".into(), Box::new(self.parse_unary()?))); }
        if self.eat_sym("!") { return Ok(ClayExpr::Unary("!".into(), Box::new(self.parse_unary()?))); }
        self.parse_postfix()
    }
    fn parse_postfix(&mut self) -> Result<ClayExpr, ClayError> {
        let mut e = self.parse_atom()?;
        loop {
            if self.eat_sym("[") {
                let idx = self.parse_expr()?;
                self.expect_sym("]")?;
                e = ClayExpr::Index(Box::new(e), Box::new(idx));
            } else if self.eat_sym("(") {
                let mut args = Vec::new();
                while !self.at_sym(")") && !matches!(self.peek().kind, TokKind::Eof) {
                    args.push(self.parse_expr()?);
                    if !self.eat_sym(",") { break; }
                }
                self.expect_sym(")")?;
                let cname = match e {
                    ClayExpr::Name(n) => n,
                    _ => return Err(self.err("call target must be a function name")),
                };
                e = ClayExpr::Call(cname, args);
            } else {
                break;
            }
        }
        Ok(e)
    }
    fn parse_atom(&mut self) -> Result<ClayExpr, ClayError> {
        match self.next() {
            Tok { kind: TokKind::Int(i), .. } => Ok(ClayExpr::Int(i)),
            Tok { kind: TokKind::Str(s), .. } => Ok(ClayExpr::Str(s)),
            Tok { kind: TokKind::Ident(n), .. } if n == "true" => Ok(ClayExpr::Bool(true)),
            Tok { kind: TokKind::Ident(n), .. } if n == "false" => Ok(ClayExpr::Bool(false)),
            Tok { kind: TokKind::Ident(n), .. } => Ok(ClayExpr::Name(n)),
            Tok { kind: TokKind::Sym(s), .. } if s == "(" => {
                let inner = self.parse_expr()?;
                self.expect_sym(")")?;
                Ok(inner)
            }
            other => Err(ClayError {
                code: "LYC001",
                message: format!("unexpected token {:?}", other.kind),
                line: other.line,
                col: other.col,
            }),
        }
    }
}

pub fn parse_clay(src: &str) -> Result<ClayProgram, ClayError> {
    let toks = tokenize(src)?;
    Parser { toks, pos: 0 }.parse_program()
}

fn count_locals(stmts: &[ClayStmt], locals: &mut BTreeSet<String>) {
    for s in stmts {
        match s {
            ClayStmt::Let { name, .. } => { locals.insert(name.clone()); }
            ClayStmt::If { then_body, else_body, .. } => {
                count_locals(then_body, locals);
                count_locals(else_body, locals);
            }
            ClayStmt::While { body, .. } => count_locals(body, locals),
            _ => {}
        }
    }
}

fn emit_expr_asm(out: &mut String, expr: &ClayExpr, reg: &str, env: &BTreeMap<String, &str>, lbl: &mut usize) {
    match expr {
        ClayExpr::Int(i) => { let _ = writeln!(out, "  LOAD_IMM {reg}, {i}"); }
        ClayExpr::Bool(b) => { let _ = writeln!(out, "  LOAD_IMM {reg}, {}", if *b { 1 } else { 0 }); }
        ClayExpr::Str(_) => { let _ = writeln!(out, "  LOAD_IMM {reg}, 0  ; str"); }
        ClayExpr::Name(n) => {
            if let Some(src_r) = env.get(n.as_str()) {
                if *src_r != reg {
                    let _ = writeln!(out, "  ADD_IMM {reg}, {src_r}, 0");
                }
            } else {
                let _ = writeln!(out, "  LOAD {reg}, [r13 + {n}]");
            }
        }
        ClayExpr::Unary(op, inner) => {
            emit_expr_asm(out, inner, reg, env, lbl);
            if op == "-" {
                let _ = writeln!(out, "  LOAD_IMM r10, 0");
                let _ = writeln!(out, "  SUB {reg}, r10, {reg}");
            } else {
                let _ = writeln!(out, "  JEQ {reg}, r0, .not_{}", *lbl);
                *lbl += 1;
            }
        }
        ClayExpr::Binary(l, op, r) => {
            let tmp = if reg == "r5" { "r6" } else { "r5" };
            emit_expr_asm(out, l, reg, env, lbl);
            emit_expr_asm(out, r, tmp, env, lbl);
            match op.as_str() {
                "+" => { let _ = writeln!(out, "  ADD {reg}, {reg}, {tmp}"); }
                "-" => { let _ = writeln!(out, "  SUB {reg}, {reg}, {tmp}"); }
                _ => { let _ = writeln!(out, "  ; op `{op}` {reg}, {tmp}"); }
            }
        }
        ClayExpr::Call(name, args) => {
            for (idx, a) in args.iter().enumerate() {
                let target = if idx < 3 { format!("r{}", idx + 1) } else { "r10".to_string() };
                emit_expr_asm(out, a, &target, env, lbl);
            }
            match name.as_str() {
                "print" => { let _ = writeln!(out, "  SYSCALL r11=0x01  ; SYS_PRINT"); }
                "mem_alloc" => { let _ = writeln!(out, "  SYSCALL r11=0x04  ; SYS_ALLOC"); }
                "peek" => { let _ = writeln!(out, "  LOAD {reg}, [r1 + r2]"); }
                "poke" => { let _ = writeln!(out, "  STORE [r1 + r2], r3"); }
                _ => { let _ = writeln!(out, "  CALL @{name}"); }
            }
            if reg != "r0" && !matches!(name.as_str(), "poke" | "print") {
                let _ = writeln!(out, "  ADD_IMM {reg}, r0, 0");
            }
        }
        ClayExpr::Index(arr, idx) => {
            emit_expr_asm(out, arr, reg, env, lbl);
            emit_expr_asm(out, idx, "r6", env, lbl);
            let _ = writeln!(out, "  LOAD {reg}, [{reg} + r6]");
        }
    }
}

fn emit_stmts_asm(out: &mut String, stmts: &[ClayStmt], env: &BTreeMap<String, &str>, lbl: &mut usize) {
    for s in stmts {
        match s {
            ClayStmt::Let { name, value, .. } | ClayStmt::Assign { name, value, .. } => {
                let dst = env.get(name.as_str()).copied().unwrap_or("r7");
                emit_expr_asm(out, value, dst, env, lbl);
                if !env.contains_key(name.as_str()) {
                    let _ = writeln!(out, "  STORE [r13 + {name}], {dst}");
                }
            }
            ClayStmt::If { cond, then_body, else_body, .. } => {
                let id = *lbl;
                *lbl += 1;
                emit_expr_asm(out, cond, "r5", env, lbl);
                let _ = writeln!(out, "  LOAD_IMM r6, 0");
                let _ = writeln!(out, "  JEQ r5, r6, .else_{id}");
                emit_stmts_asm(out, then_body, env, lbl);
                let _ = writeln!(out, "  JUMP .endif_{id}");
                let _ = writeln!(out, ".else_{id}:");
                emit_stmts_asm(out, else_body, env, lbl);
                let _ = writeln!(out, ".endif_{id}:");
            }
            ClayStmt::While { cond, body, .. } => {
                let id = *lbl;
                *lbl += 1;
                let _ = writeln!(out, ".loop_{id}:");
                emit_expr_asm(out, cond, "r5", env, lbl);
                let _ = writeln!(out, "  LOAD_IMM r6, 0");
                let _ = writeln!(out, "  JEQ r5, r6, .endloop_{id}");
                emit_stmts_asm(out, body, env, lbl);
                let _ = writeln!(out, "  JUMP .loop_{id}");
                let _ = writeln!(out, ".endloop_{id}:");
            }
            ClayStmt::Ensure { cond, code, .. } => {
                let id = *lbl;
                *lbl += 1;
                emit_expr_asm(out, cond, "r5", env, lbl);
                let _ = writeln!(out, "  LOAD_IMM r6, 0");
                let _ = writeln!(out, "  JEQ r5, r6, .reject_{id}  ; {code}");
                let _ = writeln!(out, "  SYSCALL r11=0x03  ; SYS_ASSERT");
                let _ = writeln!(out, ".reject_{id}:");
            }
            ClayStmt::Return { value, .. } => {
                if let Some(v) = value {
                    emit_expr_asm(out, v, "r0", env, lbl);
                }
                let _ = writeln!(out, "  RET");
            }
            ClayStmt::Expr { expr, .. } => emit_expr_asm(out, expr, "r0", env, lbl),
        }
    }
}

/// Emit readable 16-register SkyLang VM assembly (`r0`..`r15` ISA).
pub fn emit_vm_asm(prog: &ClayProgram) -> String {
    let mut out = String::from("; SkyLang 16-Register VM Assembly (sp=r12, fp=r13, lr=r14, pc=r15)\n");
    let mut lbl = 0usize;
    let arg_regs = ["r1", "r2", "r3"];
    for f in &prog.functions {
        let mut env = BTreeMap::new();
        for (i, (pn, _)) in f.params.iter().take(3).enumerate() {
            env.insert(pn.clone(), arg_regs[i]);
        }
        let _ = writeln!(out, "@{}:", f.name);
        emit_stmts_asm(&mut out, &f.body, &env, &mut lbl);
        if !matches!(f.body.last(), Some(ClayStmt::Return { .. })) {
            let _ = writeln!(out, "  RET");
        }
    }
    out
}

fn obj(pairs: Vec<(&str, JsonValue)>) -> JsonValue {
    JsonValue::Object(pairs.into_iter().map(|(k, v)| (k.to_string(), v)).collect())
}

pub fn analyze_clay_to_json(source: &str) -> String {
    match parse_clay(source) {
        Err(err) => {
            let d = obj(vec![
                ("code", JsonValue::Str(err.code.to_string())),
                ("message", JsonValue::Str(err.message)),
                ("line", JsonValue::Int(err.line as i128)),
                ("col", JsonValue::Int(err.col as i128)),
            ]);
            to_canonical_json(&obj(vec![
                ("passed", JsonValue::Bool(false)),
                ("halted", JsonValue::Bool(true)),
                ("diagnostics", JsonValue::Array(vec![d])),
                ("functions", JsonValue::Array(Vec::new())),
                ("symbols", JsonValue::Array(Vec::new())),
                ("emitted_vm_asm", JsonValue::Str(String::new())),
            ]))
        }
        Ok(prog) => {
            let fns = prog
                .functions
                .iter()
                .map(|f| {
                    let mut locals = BTreeSet::new();
                    count_locals(&f.body, &mut locals);
                    let params = f
                        .params
                        .iter()
                        .map(|(n, t)| obj(vec![("name", JsonValue::Str(n.clone())), ("type_name", JsonValue::Str(t.clone()))]))
                        .collect();
                    obj(vec![
                        ("name", JsonValue::Str(f.name.clone())),
                        ("params", JsonValue::Array(params)),
                        ("return_type", f.return_type.clone().map(JsonValue::Str).unwrap_or(JsonValue::Null)),
                        ("line", JsonValue::Int(f.line as i128)),
                        ("thin_frame_ok", JsonValue::Bool(f.params.len() <= 3 && locals.len() <= 3)),
                    ])
                })
                .collect();
            let syms = prog
                .functions
                .iter()
                .map(|f| {
                    obj(vec![
                        ("name", JsonValue::Str(f.name.clone())),
                        ("kind", JsonValue::Str("fn".to_string())),
                        ("line", JsonValue::Int(f.line as i128)),
                        ("col", JsonValue::Int(f.col as i128)),
                    ])
                })
                .collect();
            to_canonical_json(&obj(vec![
                ("passed", JsonValue::Bool(true)),
                ("halted", JsonValue::Bool(false)),
                ("diagnostics", JsonValue::Array(Vec::new())),
                ("functions", JsonValue::Array(fns)),
                ("symbols", JsonValue::Array(syms)),
                ("emitted_vm_asm", JsonValue::Str(emit_vm_asm(&prog))),
            ]))
        }
    }
}

struct VmErr {
    kind: &'static str,
    code: Option<String>,
    message: String,
}

impl VmErr {
    fn new(kind: &'static str, message: impl Into<String>) -> Self {
        Self { kind, code: None, message: message.into() }
    }
}

struct Vm<'a> {
    fns: BTreeMap<String, &'a ClayFn>,
    heap: Vec<i128>,
    stdout: Vec<String>,
    trace: Vec<JsonValue>,
    fuel_left: u64,
    fuel_used: u64,
}

impl<'a> Vm<'a> {
    fn burn(&mut self) -> Result<(), VmErr> {
        if self.fuel_left == 0 {
            return Err(VmErr::new("out_of_fuel", "Clay execution exhausted fuel limit"));
        }
        self.fuel_left -= 1;
        self.fuel_used += 1;
        Ok(())
    }

    fn log(&mut self, line: usize, kind: &str, detail: String) {
        if self.trace.len() < 200 {
            self.trace.push(obj(vec![
                ("line", JsonValue::Int(line as i128)),
                ("kind", JsonValue::Str(kind.to_string())),
                ("detail", JsonValue::Str(detail)),
            ]));
        }
    }

    fn check_i64(v: i128) -> Result<i128, VmErr> {
        if (i64::MIN as i128..=i64::MAX as i128).contains(&v) {
            Ok(v)
        } else {
            Err(VmErr::new("overflow", format!("64-bit integer overflow: {v}")))
        }
    }

    fn call_fn(&mut self, name: &str, args: Vec<i128>) -> Result<i128, VmErr> {
        self.burn()?;
        let Some(&f) = self.fns.get(name) else {
            return Err(VmErr::new("runtime_error", format!("unknown Clay function `{name}`")));
        };
        if args.len() != f.params.len() {
            return Err(VmErr::new(
                "arg_validation",
                format!("`{name}` expects {} arg(s), got {}", f.params.len(), args.len()),
            ));
        }
        let mut vars = BTreeMap::new();
        for ((pn, _), v) in f.params.iter().zip(args) {
            vars.insert(pn.clone(), v);
        }
        self.log(f.line, "call", format!("{name}({:?})", vars.values().collect::<Vec<_>>()));
        Ok(self.exec_block(&f.body, &mut vars)?.unwrap_or(0))
    }

    fn exec_block(&mut self, stmts: &[ClayStmt], vars: &mut BTreeMap<String, i128>) -> Result<Option<i128>, VmErr> {
        for s in stmts {
            self.burn()?;
            match s {
                ClayStmt::Let { name, value, line } => {
                    let v = self.eval_expr(value, vars)?;
                    vars.insert(name.clone(), v);
                    self.log(*line, "let", format!("{name} = {v}"));
                }
                ClayStmt::Assign { name, op, value, line } => {
                    let rhs = self.eval_expr(value, vars)?;
                    let cur = *vars.get(name).ok_or_else(|| VmErr::new("runtime_error", format!("unbound `{name}`")))?;
                    let next = match op.as_str() {
                        "=" => rhs,
                        "+=" => Self::check_i64(cur + rhs)?,
                        "-=" => Self::check_i64(cur - rhs)?,
                        "*=" => Self::check_i64(cur * rhs)?,
                        "/=" => {
                            if rhs == 0 { return Err(VmErr::new("div_by_zero", "division by zero")); }
                            Self::check_i64(cur / rhs)?
                        }
                        _ => return Err(VmErr::new("runtime_error", format!("unsupported `{op}`"))),
                    };
                    vars.insert(name.clone(), next);
                    self.log(*line, "assign", format!("{name} -> {next}"));
                }
                ClayStmt::If { cond, then_body, else_body, line } => {
                    let c = self.eval_expr(cond, vars)? != 0;
                    self.log(*line, "if", format!("branch: {}", if c { "then" } else { "else" }));
                    let br = if c { then_body } else { else_body };
                    if let Some(rv) = self.exec_block(br, vars)? {
                        return Ok(Some(rv));
                    }
                }
                ClayStmt::While { cond, body, line } => {
                    while self.eval_expr(cond, vars)? != 0 {
                        self.burn()?;
                        if let Some(rv) = self.exec_block(body, vars)? {
                            return Ok(Some(rv));
                        }
                    }
                    self.log(*line, "while", "loop exited".to_string());
                }
                ClayStmt::Ensure { cond, code, line } => {
                    if self.eval_expr(cond, vars)? == 0 {
                        self.log(*line, "ensure", format!("rejected: {code}"));
                        return Err(VmErr {
                            kind: "reject",
                            code: Some(code.clone()),
                            message: format!("ensure failed: {code}"),
                        });
                    }
                }
                ClayStmt::Return { value, line } => {
                    let v = match value {
                        Some(e) => self.eval_expr(e, vars)?,
                        None => 0,
                    };
                    self.log(*line, "return", format!("return {v}"));
                    return Ok(Some(v));
                }
                ClayStmt::Expr { expr, line } => {
                    let v = self.eval_expr(expr, vars)?;
                    self.log(*line, "expr", format!("eval -> {v}"));
                }
            }
        }
        Ok(None)
    }

    fn eval_expr(&mut self, expr: &ClayExpr, vars: &BTreeMap<String, i128>) -> Result<i128, VmErr> {
        match expr {
            ClayExpr::Int(i) => Ok(*i),
            ClayExpr::Bool(b) => Ok(if *b { 1 } else { 0 }),
            ClayExpr::Str(_) => Ok(0),
            ClayExpr::Name(n) => vars
                .get(n)
                .copied()
                .ok_or_else(|| VmErr::new("runtime_error", format!("unbound `{n}`"))),
            ClayExpr::Unary(op, inner) => {
                let v = self.eval_expr(inner, vars)?;
                match op.as_str() {
                    "-" => Self::check_i64(-v),
                    "!" => Ok(if v == 0 { 1 } else { 0 }),
                    _ => Err(VmErr::new("runtime_error", format!("bad unary `{op}`"))),
                }
            }
            ClayExpr::Binary(l, op, r) => {
                if op == "&&" {
                    return if self.eval_expr(l, vars)? == 0 { Ok(0) } else { Ok(if self.eval_expr(r, vars)? != 0 { 1 } else { 0 }) };
                }
                if op == "||" {
                    return if self.eval_expr(l, vars)? != 0 { Ok(1) } else { Ok(if self.eval_expr(r, vars)? != 0 { 1 } else { 0 }) };
                }
                let a = self.eval_expr(l, vars)?;
                let b = self.eval_expr(r, vars)?;
                match op.as_str() {
                    "+" => Self::check_i64(a + b),
                    "-" => Self::check_i64(a - b),
                    "*" => Self::check_i64(a * b),
                    "/" => if b == 0 { Err(VmErr::new("div_by_zero", "division by zero")) } else { Self::check_i64(a / b) },
                    "%" => if b == 0 { Err(VmErr::new("div_by_zero", "modulo by zero")) } else { Self::check_i64(a % b) },
                    "&" => Ok(a & b),
                    "|" => Ok(a | b),
                    "^" => Ok(a ^ b),
                    "<<" => Self::check_i64(a.wrapping_shl(b.clamp(0, 63) as u32)),
                    ">>" => Ok(a.wrapping_shr(b.clamp(0, 63) as u32)),
                    "==" => Ok(if a == b { 1 } else { 0 }),
                    "!=" => Ok(if a != b { 1 } else { 0 }),
                    "<" => Ok(if a < b { 1 } else { 0 }),
                    "<=" => Ok(if a <= b { 1 } else { 0 }),
                    ">" => Ok(if a > b { 1 } else { 0 }),
                    ">=" => Ok(if a >= b { 1 } else { 0 }),
                    _ => Err(VmErr::new("runtime_error", format!("unknown op `{op}`"))),
                }
            }
            ClayExpr::Index(base, idx) => {
                let ptr = self.eval_expr(base, vars)?;
                let off = self.eval_expr(idx, vars)?;
                let addr = ptr + off;
                if addr < 0 || (addr as usize) >= self.heap.len() {
                    return Err(VmErr::new("memory_oob", format!("heap read out of bounds: {addr}")));
                }
                Ok(self.heap[addr as usize])
            }
            ClayExpr::Call(name, args) => {
                if name == "print" {
                    for a in args {
                        if let ClayExpr::Str(s) = a {
                            self.stdout.push(s.clone());
                        } else {
                            let v = self.eval_expr(a, vars)?;
                            self.stdout.push(v.to_string());
                        }
                    }
                    return Ok(0);
                }
                let mut vals = Vec::with_capacity(args.len());
                for a in args {
                    vals.push(self.eval_expr(a, vars)?);
                }
                match (name.as_str(), vals.as_slice()) {
                    ("heap_ptr", []) => Ok(self.heap.len() as i128),
                    ("mem_alloc", [words]) => {
                        if *words < 0 || *words > 65_536 {
                            return Err(VmErr::new("memory_oob", format!("invalid mem_alloc({words})")));
                        }
                        let base = self.heap.len();
                        self.heap.resize(base + *words as usize, 0);
                        Ok(base as i128)
                    }
                    ("heap_reset", [cp]) => {
                        if *cp < 0 || (*cp as usize) > self.heap.len() {
                            return Err(VmErr::new("memory_oob", format!("invalid heap_reset({cp})")));
                        }
                        self.heap.truncate(*cp as usize);
                        Ok(0)
                    }
                    ("peek", [base, byte_off]) => {
                        if *byte_off < 0 || *byte_off % 8 != 0 {
                            return Err(VmErr::new("memory_oob", format!("unaligned peek offset {byte_off}")));
                        }
                        let idx = *base + (*byte_off / 8);
                        if idx < 0 || (idx as usize) >= self.heap.len() {
                            return Err(VmErr::new("memory_oob", format!("peek out of bounds at {idx}")));
                        }
                        Ok(self.heap[idx as usize])
                    }
                    ("poke", [base, byte_off, val]) => {
                        if *byte_off < 0 || *byte_off % 8 != 0 {
                            return Err(VmErr::new("memory_oob", format!("unaligned poke offset {byte_off}")));
                        }
                        let idx = *base + (*byte_off / 8);
                        if idx < 0 || (idx as usize) >= self.heap.len() {
                            return Err(VmErr::new("memory_oob", format!("poke out of bounds at {idx}")));
                        }
                        self.heap[idx as usize] = *val;
                        Ok(0)
                    }
                    _ => self.call_fn(name, vals),
                }
            }
        }
    }
}

fn clay_err_json(fn_name: &str, err: VmErr, fuel_used: u64, heap_words: usize, stdout: Vec<String>, trace: Vec<JsonValue>) -> String {
    to_canonical_json(&obj(vec![
        ("ok", JsonValue::Bool(false)),
        ("function", JsonValue::Str(fn_name.to_string())),
        ("result", JsonValue::Null),
        ("stdout", JsonValue::Array(stdout.into_iter().map(JsonValue::Str).collect())),
        ("fuel_used", JsonValue::Int(fuel_used as i128)),
        ("heap_words", JsonValue::Int(heap_words as i128)),
        ("trace", JsonValue::Array(trace)),
        ("error_kind", JsonValue::Str(err.kind.to_string())),
        ("code", err.code.map(JsonValue::Str).unwrap_or(JsonValue::Null)),
        ("error", JsonValue::Str(err.message)),
    ]))
}

pub fn execute_clay_to_json(req_json: &str) -> String {
    let req = match parse_json(req_json) {
        Ok(v) => v,
        Err(e) => return clay_err_json("", VmErr::new("invalid_request", format!("invalid JSON: {e}")), 0, 0, Vec::new(), Vec::new()),
    };
    let source = req.get("source").and_then(JsonValue::as_str).unwrap_or("");
    let prog = match parse_clay(source) {
        Ok(p) => p,
        Err(e) => return clay_err_json("", VmErr::new("parse_error", format!("{} (Ln {})", e.message, e.line)), 0, 0, Vec::new(), Vec::new()),
    };
    let default_fn = if prog.functions.iter().any(|f| f.name == "main") {
        "main"
    } else {
        prog.functions.first().map(|f| f.name.as_str()).unwrap_or("")
    };
    let fn_name = req.get("function").and_then(JsonValue::as_str).filter(|s| !s.is_empty()).unwrap_or(default_fn);
    let Some(target) = prog.functions.iter().find(|f| f.name == fn_name) else {
        return clay_err_json(fn_name, VmErr::new("runtime_error", format!("unknown function `{fn_name}`")), 0, 0, Vec::new(), Vec::new());
    };
    let fuel = req.get("fuel").and_then(JsonValue::as_i128).unwrap_or(50_000).clamp(1, 200_000) as u64;

    let parse_int = |v: &JsonValue| -> Result<i128, VmErr> {
        match v {
            JsonValue::Int(i) => Ok(*i),
            JsonValue::Str(s) => s.trim().parse::<i128>().map_err(|_| VmErr::new("arg_validation", format!("expected integer, got {s:?}"))),
            other => Err(VmErr::new("arg_validation", format!("expected integer, got {}", other.to_display_string()))),
        }
    };
    let mut args = Vec::new();
    match req.get("args") {
        None | Some(JsonValue::Null) => {}
        Some(JsonValue::Array(arr)) => {
            for item in arr {
                match parse_int(item) {
                    Ok(v) => args.push(v),
                    Err(e) => return clay_err_json(fn_name, e, 0, 0, Vec::new(), Vec::new()),
                }
            }
        }
        Some(JsonValue::Object(map)) => {
            for (pn, _) in &target.params {
                let Some(v) = map.get(pn) else {
                    return clay_err_json(fn_name, VmErr::new("arg_validation", format!("missing parameter `{pn}`")), 0, 0, Vec::new(), Vec::new());
                };
                match parse_int(v) {
                    Ok(n) => args.push(n),
                    Err(e) => return clay_err_json(fn_name, e, 0, 0, Vec::new(), Vec::new()),
                }
            }
        }
        Some(_) => return clay_err_json(fn_name, VmErr::new("arg_validation", "args must be array or object"), 0, 0, Vec::new(), Vec::new()),
    }

    let fns = prog.functions.iter().map(|f| (f.name.clone(), f)).collect();
    let mut vm = Vm {
        fns,
        heap: Vec::new(),
        stdout: Vec::new(),
        trace: Vec::new(),
        fuel_left: fuel,
        fuel_used: 0,
    };
    match vm.call_fn(fn_name, args) {
        Ok(res) => to_canonical_json(&obj(vec![
            ("ok", JsonValue::Bool(true)),
            ("function", JsonValue::Str(fn_name.to_string())),
            ("result", JsonValue::Int(res)),
            ("stdout", JsonValue::Array(vm.stdout.into_iter().map(JsonValue::Str).collect())),
            ("fuel_used", JsonValue::Int(vm.fuel_used as i128)),
            ("heap_words", JsonValue::Int(vm.heap.len() as i128)),
            ("trace", JsonValue::Array(vm.trace)),
            ("error_kind", JsonValue::Null),
            ("code", JsonValue::Null),
            ("error", JsonValue::Null),
        ])),
        Err(err) => clay_err_json(fn_name, err, vm.fuel_used, vm.heap.len(), vm.stdout, vm.trace),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn available_call2_executes_42_and_emits_vm_asm() {
        let src = "fn available(a0, a1) {\nreturn (a0 - a1)\n}\nfn main() {\nreturn available(50, 8)\n}\n";
        let analysis = parse_json(&analyze_clay_to_json(src)).unwrap();
        assert_eq!(analysis.get("passed").and_then(JsonValue::as_bool), Some(true));
        let asm = analysis.get("emitted_vm_asm").and_then(JsonValue::as_str).unwrap();
        assert!(asm.contains("SUB") && asm.contains("CALL @available"), "{asm}");
        let req = obj(vec![("source", JsonValue::Str(src.to_string()))]);
        let res = parse_json(&execute_clay_to_json(&to_canonical_json(&req))).unwrap();
        assert_eq!(res.get("ok").and_then(JsonValue::as_bool), Some(true));
        assert_eq!(res.get("result").and_then(JsonValue::as_i128), Some(42));
    }

    #[test]
    fn while_loop_fuel_limit_ensure_and_linear_heap() {
        let loop_src = "fn sum(n) {\n  let s = 0\n  let i = 1\n  while i <= n {\n    s += i\n    i += 1\n  }\n  return s\n}\n";
        let r_sum = parse_json(&execute_clay_to_json(&to_canonical_json(&obj(vec![
            ("source", JsonValue::Str(loop_src.to_string())),
            ("function", JsonValue::Str("sum".to_string())),
            ("args", JsonValue::Array(vec![JsonValue::Int(10)])),
        ])))).unwrap();
        assert_eq!(r_sum.get("result").and_then(JsonValue::as_i128), Some(55));

        let inf = "fn spin() {\n  while 1 == 1 {\n    let x = 1\n  }\n  return 0\n}\n";
        let r_fuel = parse_json(&execute_clay_to_json(&to_canonical_json(&obj(vec![
            ("source", JsonValue::Str(inf.to_string())),
            ("fuel", JsonValue::Int(40)),
        ])))).unwrap();
        assert_eq!(r_fuel.get("ok").and_then(JsonValue::as_bool), Some(false));
        assert_eq!(r_fuel.get("error_kind").and_then(JsonValue::as_str), Some("out_of_fuel"));

        let ens = "fn check(x) {\n  ensure x >= 1 else reject(\"NONPOS\")\n  return x\n}\n";
        let r_ens = parse_json(&execute_clay_to_json(&to_canonical_json(&obj(vec![
            ("source", JsonValue::Str(ens.to_string())),
            ("args", JsonValue::Array(vec![JsonValue::Int(0)])),
        ])))).unwrap();
        assert_eq!(r_ens.get("error_kind").and_then(JsonValue::as_str), Some("reject"));
        assert_eq!(r_ens.get("code").and_then(JsonValue::as_str), Some("NONPOS"));

        let heap_src = "fn arena() {\n  let cp = heap_ptr()\n  let p = mem_alloc(3)\n  poke(p, 8, 77)\n  let v = peek(p, 8)\n  heap_reset(cp)\n  return v\n}\n";
        let r_heap = parse_json(&execute_clay_to_json(&to_canonical_json(&obj(vec![
            ("source", JsonValue::Str(heap_src.to_string())),
        ])))).unwrap();
        assert_eq!(r_heap.get("result").and_then(JsonValue::as_i128), Some(77));
        assert_eq!(r_heap.get("heap_words").and_then(JsonValue::as_i128), Some(0));
    }
}
