//! Zero-dependency Forge (Language Z) parser, constructive verifier, Clay lowerer, and interpreter.

use std::collections::BTreeMap;
use std::fmt::Write;

use skylang_e3::json::{parse_json, to_canonical_json, JsonValue};

use crate::clay::{emit_vm_asm, parse_clay};

pub const FORGE_SAFE_MIN: i128 = -9_007_199_254_740_991;
pub const FORGE_SAFE_MAX: i128 = 9_007_199_254_740_991;

#[derive(Debug, Clone)]
pub struct ForgeError {
    pub code: &'static str,
    pub message: String,
    pub line: usize,
    pub col: usize,
}

#[derive(Debug, Clone)]
pub struct ForgeReg {
    pub name: String,
    pub ty: String,
    pub mmio_addr: Option<i128>,
    pub line: usize,
}

#[derive(Debug, Clone)]
pub struct ForgeStruct {
    pub name: String,
    pub align: Option<usize>,
    pub packed: bool,
    pub fields: Vec<(String, String, usize)>,
    pub line: usize,
}

#[derive(Debug, Clone)]
pub enum ZExpr {
    Int(i128),
    Bool(bool),
    Str(String),
    Name(String),
    Unary(String, Box<ZExpr>),
    Binary(Box<ZExpr>, String, Box<ZExpr>),
    Field(Box<ZExpr>, String),
    Index(Box<ZExpr>, Box<ZExpr>),
    Call(String, Vec<ZExpr>),
    Cast(String, Box<ZExpr>),
}

impl ZExpr {
    pub fn to_source(&self) -> String {
        match self {
            ZExpr::Int(i) => i.to_string(),
            ZExpr::Bool(b) => b.to_string(),
            ZExpr::Str(s) => format!("{s:?}"),
            ZExpr::Name(n) => n.clone(),
            ZExpr::Unary(op, e) => format!("{op}{}", e.to_source()),
            ZExpr::Binary(l, op, r) => format!("({} {op} {})", l.to_source(), r.to_source()),
            ZExpr::Field(o, f) => format!("{}.{f}", o.to_source()),
            ZExpr::Index(o, i) => format!("{}[{}]", o.to_source(), i.to_source()),
            ZExpr::Call(f, args) => {
                let s: Vec<String> = args.iter().map(ZExpr::to_source).collect();
                format!("{f}({})", s.join(", "))
            }
            ZExpr::Cast(ty, e) => format!("cast<{ty}>({})", e.to_source()),
        }
    }
}

#[derive(Debug, Clone)]
pub enum ZStmt {
    Let { name: String, ty: Option<String>, value: ZExpr, line: usize },
    Assign { target: ZExpr, is_deref: bool, op: String, value: ZExpr, line: usize },
    If { cond: ZExpr, then_body: Vec<ZStmt>, else_body: Vec<ZStmt>, line: usize },
    While { cond: ZExpr, invariants: Vec<ZExpr>, body: Vec<ZStmt>, line: usize },
    For { var: String, lo: ZExpr, hi: ZExpr, invariants: Vec<ZExpr>, body: Vec<ZStmt>, line: usize },
    Region { name: String, body: Vec<ZStmt>, line: usize },
    Unsafe { body: Vec<ZStmt>, line: usize },
    Return { value: Option<ZExpr>, line: usize },
    Break { line: usize },
    Continue { line: usize },
    Asm { line: usize },
    Expr { expr: ZExpr, line: usize },
}

#[derive(Debug, Clone)]
pub struct ForgeFn {
    pub name: String,
    pub unbounded: bool,
    pub params: Vec<(String, String)>,
    pub return_type: Option<String>,
    pub requires: Vec<ZExpr>,
    pub ensures: Vec<ZExpr>,
    pub fuel: Option<u64>,
    pub body: Vec<ZStmt>,
    pub line: usize,
    pub col: usize,
}

#[derive(Debug, Clone)]
pub struct ForgeModule {
    pub module_name: Option<String>,
    pub regs: Vec<ForgeReg>,
    pub structs: Vec<ForgeStruct>,
    pub consts: Vec<(String, ZExpr, usize)>,
    pub functions: Vec<ForgeFn>,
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

fn tokenize(src: &str) -> Result<Vec<Tok>, ForgeError> {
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
        if b == b'/' && bytes.get(i + 1) == Some(&b'/') {
            while i < bytes.len() && bytes[i] != b'\n' {
                i += 1;
            }
            continue;
        }
        if b == b'/' && bytes.get(i + 1) == Some(&b'*') {
            i += 2;
            col += 2;
            while i + 1 < bytes.len() && !(bytes[i] == b'*' && bytes[i + 1] == b'/') {
                if bytes[i] == b'\n' { line += 1; col = 1; } else { col += 1; }
                i += 1;
            }
            if i + 1 >= bytes.len() {
                return Err(ForgeError { code: "LZF001", message: "unterminated block comment".into(), line, col });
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
                    s.push(match bytes[i + 1] {
                        b'n' => '\n',
                        b't' => '\t',
                        b'r' => '\r',
                        other => other as char,
                    });
                    i += 2;
                    col += 2;
                } else {
                    if bytes[i] == b'\n' {
                        return Err(ForgeError { code: "LZF001", message: "unterminated string literal".into(), line: sl, col: sc });
                    }
                    s.push(bytes[i] as char);
                    i += 1;
                    col += 1;
                }
            }
            if i >= bytes.len() {
                return Err(ForgeError { code: "LZF001", message: "unterminated string literal".into(), line: sl, col: sc });
            }
            i += 1;
            col += 1;
            toks.push(Tok { kind: TokKind::Str(s), line: sl, col: sc });
            continue;
        }
        if b == b'@' || b == b'#' {
            // Skip '#' comment or preserve '@ident'
            if b == b'#' {
                while i < bytes.len() && bytes[i] != b'\n' { i += 1; }
                continue;
            }
            let (sl, sc) = (line, col);
            i += 1;
            col += 1;
            let start = i;
            while i < bytes.len() && (bytes[i].is_ascii_alphanumeric() || bytes[i] == b'_') {
                i += 1;
            }
            col += i - start;
            toks.push(Tok { kind: TokKind::Sym(format!("@{}", &src[start..i])), line: sl, col: sc });
            continue;
        }
        if b.is_ascii_digit() {
            let (sl, sc) = (line, col);
            let start = i;
            if b == b'0' && matches!(bytes.get(i + 1), Some(b'x' | b'X')) {
                i += 2;
                while i < bytes.len() && bytes[i].is_ascii_hexdigit() { i += 1; }
                let hex = &src[start + 2..i];
                let v = i128::from_str_radix(hex, 16).map_err(|_| ForgeError {
                    code: "LZF001", message: format!("invalid hex literal {hex}"), line: sl, col: sc,
                })?;
                col += i - start;
                toks.push(Tok { kind: TokKind::Int(v), line: sl, col: sc });
            } else {
                while i < bytes.len() && bytes[i].is_ascii_digit() { i += 1; }
                let v: i128 = src[start..i].parse().map_err(|_| ForgeError {
                    code: "LZF001", message: format!("invalid integer literal {}", &src[start..i]), line: sl, col: sc,
                })?;
                col += i - start;
                toks.push(Tok { kind: TokKind::Int(v), line: sl, col: sc });
            }
            continue;
        }
        if b.is_ascii_alphabetic() || b == b'_' {
            let (sl, sc) = (line, col);
            let start = i;
            while i < bytes.len() && (bytes[i].is_ascii_alphanumeric() || bytes[i] == b'_') { i += 1; }
            let word = &src[start..i];
            col += i - start;
            if word == "asm" && bytes.get(i) == Some(&b'!') {
                i += 1;
                col += 1;
                toks.push(Tok { kind: TokKind::Ident("asm!".into()), line: sl, col: sc });
            } else {
                toks.push(Tok { kind: TokKind::Ident(word.into()), line: sl, col: sc });
            }
            continue;
        }
        let two = bytes.get(i + 1).copied().map(|n| [b, n]);
        let tok = match two {
            Some(p) if matches!(&p, b".." | b"->" | b"||" | b"&&" | b"<<" | b">>" | b"==" | b"!=" | b">=" | b"<=" | b"+=" | b"-=" | b"*=" | b"/=" | b"&=" | b"|=" | b"^=" ) => {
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
        toks.push(tok);
    }
    toks.push(Tok { kind: TokKind::Eof, line, col });
    Ok(toks)
}

struct Parser {
    toks: Vec<Tok>,
    pos: usize,
}

impl Parser {
    fn peek(&self) -> &Tok { self.toks.get(self.pos).unwrap_or_else(|| self.toks.last().unwrap()) }
    fn next(&mut self) -> Tok {
        let t = self.peek().clone();
        if self.pos + 1 < self.toks.len() { self.pos += 1; }
        t
    }
    fn at_sym(&self, s: &str) -> bool { matches!(&self.peek().kind, TokKind::Sym(x) if x == s) }
    fn eat_sym(&mut self, s: &str) -> bool { if self.at_sym(s) { self.next(); true } else { false } }
    fn at_ident(&self, s: &str) -> bool { matches!(&self.peek().kind, TokKind::Ident(x) if x == s) }
    fn eat_ident(&mut self, s: &str) -> bool { if self.at_ident(s) { self.next(); true } else { false } }
    fn err(&self, msg: impl Into<String>) -> ForgeError {
        let t = self.peek();
        ForgeError { code: "LZF001", message: msg.into(), line: t.line, col: t.col }
    }
    fn expect_sym(&mut self, s: &str) -> Result<(), ForgeError> {
        if self.eat_sym(s) { Ok(()) } else { Err(self.err(format!("expected `{s}`"))) }
    }
    fn expect_ident(&mut self) -> Result<(String, usize, usize), ForgeError> {
        match self.next() {
            Tok { kind: TokKind::Ident(s), line, col } => Ok((s, line, col)),
            other => Err(ForgeError { code: "LZF001", message: format!("expected identifier, got {:?}", other.kind), line: other.line, col: other.col }),
        }
    }
    fn parse_type(&mut self) -> Result<String, ForgeError> {
        if self.eat_sym("*") {
            let mut_s = if self.eat_ident("mut") { "mut " } else { "" };
            return Ok(format!("*{mut_s}{}", self.parse_type()?));
        }
        if self.eat_sym("[") {
            let elem = self.parse_type()?;
            self.expect_sym(";")?;
            let n = match self.next().kind {
                TokKind::Int(v) => v,
                _ => return Err(self.err("expected array size integer")),
            };
            self.expect_sym("]")?;
            return Ok(format!("[{elem}; {n}]"));
        }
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

    fn parse_module(&mut self) -> Result<ForgeModule, ForgeError> {
        let mut module_name = None;
        if self.eat_ident("module") {
            let (mut parts, _, _) = self.expect_ident()?;
            while self.eat_sym(".") {
                parts.push('.');
                parts.push_str(&self.expect_ident()?.0);
            }
            module_name = Some(parts);
        }
        let mut regs = Vec::new();
        let mut structs = Vec::new();
        let mut consts = Vec::new();
        let mut functions = Vec::new();

        while !matches!(self.peek().kind, TokKind::Eof) {
            let mut align = None;
            let mut packed = false;
            let mut mmio = None;
            loop {
                if self.eat_sym("@align") {
                    self.expect_sym("(")?;
                    if let TokKind::Int(n) = self.next().kind { align = Some(n.max(1) as usize); }
                    self.expect_sym(")")?;
                } else if self.eat_sym("@packed") {
                    packed = true;
                } else if self.eat_sym("@mmio") {
                    self.expect_sym("(")?;
                    if let TokKind::Int(addr) = self.next().kind { mmio = Some(addr); }
                    self.expect_sym(")")?;
                } else if self.eat_sym("@register") {
                    self.expect_sym("(")?;
                    let _ = self.next();
                    self.expect_sym(")")?;
                } else {
                    break;
                }
            }
            let _ = self.eat_ident("pub") || self.eat_ident("priv");
            if self.eat_ident("register") || self.eat_ident("reg") {
                let (name, line, _) = self.expect_ident()?;
                self.expect_sym(":")?;
                let ty = self.parse_type()?;
                if self.eat_sym("@mmio") {
                    self.expect_sym("(")?;
                    if let TokKind::Int(addr) = self.next().kind { mmio = Some(addr); }
                    self.expect_sym(")")?;
                } else if self.eat_sym("@register") {
                    self.expect_sym("(")?;
                    let _ = self.next();
                    self.expect_sym(")")?;
                }
                let _ = self.eat_sym(";");
                regs.push(ForgeReg { name, ty, mmio_addr: mmio, line });
            } else if self.eat_ident("struct") || self.eat_ident("joint") {
                let (name, line, _) = self.expect_ident()?;
                if self.eat_sym("@align") {
                    self.expect_sym("(")?;
                    if let TokKind::Int(n) = self.next().kind { align = Some(n.max(1) as usize); }
                    self.expect_sym(")")?;
                } else if self.eat_sym("@packed") {
                    packed = true;
                }
                self.expect_sym("{")?;
                let mut fields = Vec::new();
                while !self.at_sym("}") && !matches!(self.peek().kind, TokKind::Eof) {
                    let _ = self.eat_ident("pub") || self.eat_ident("priv");
                    let (fn_, _, _) = self.expect_ident()?;
                    self.expect_sym(":")?;
                    let fty = self.parse_type()?;
                    let _ = self.eat_sym(",") || self.eat_sym(";");
                    let off = fields.len() * 8;
                    fields.push((fn_, fty, off));
                }
                self.expect_sym("}")?;
                structs.push(ForgeStruct { name, align, packed, fields, line });
            } else if self.eat_ident("const") {
                let (name, line, _) = self.expect_ident()?;
                self.expect_sym(":")?;
                let _ = self.parse_type()?;
                self.expect_sym("=")?;
                let _ = self.eat_ident("forge");
                let val = self.parse_expr()?;
                let _ = self.eat_sym(";");
                consts.push((name, val, line));
            } else {
                let unbounded = self.eat_ident("unbounded");
                let _ = self.eat_ident("forge");
                if !self.eat_ident("fn") {
                    return Err(self.err("expected `fn`, `struct`, `register`, or `const`"));
                }
                let (name, line, col) = self.expect_ident()?;
                self.expect_sym("(")?;
                let mut params = Vec::new();
                while !self.at_sym(")") && !matches!(self.peek().kind, TokKind::Eof) {
                    let (pn, _, _) = self.expect_ident()?;
                    self.expect_sym(":")?;
                    let pt = self.parse_type()?;
                    params.push((pn, pt));
                    if !self.eat_sym(",") { break; }
                }
                self.expect_sym(")")?;
                let return_type = if self.eat_sym("->") { Some(self.parse_type()?) } else { None };
                let mut requires = Vec::new();
                let mut ensures = Vec::new();
                let mut fuel = None;
                loop {
                    if self.eat_ident("requires") {
                        requires.push(self.parse_expr()?);
                    } else if self.eat_ident("ensures") {
                        ensures.push(self.parse_expr()?);
                    } else if self.eat_ident("fuel") {
                        if let TokKind::Int(n) = self.next().kind { fuel = Some(n.clamp(1, 200_000) as u64); }
                    } else {
                        break;
                    }
                }
                let body = self.parse_block()?;
                functions.push(ForgeFn { name, unbounded, params, return_type, requires, ensures, fuel, body, line, col });
            }
        }
        Ok(ForgeModule { module_name, regs, structs, consts, functions })
    }

    fn parse_block(&mut self) -> Result<Vec<ZStmt>, ForgeError> {
        self.expect_sym("{")?;
        let mut out = Vec::new();
        while !self.at_sym("}") && !matches!(self.peek().kind, TokKind::Eof) {
            out.push(self.parse_stmt()?);
        }
        self.expect_sym("}")?;
        Ok(out)
    }

    fn parse_stmt(&mut self) -> Result<ZStmt, ForgeError> {
        let line = self.peek().line;
        if self.eat_ident("linear") || self.at_ident("let") {
            let _ = self.eat_ident("let");
            let _ = self.eat_ident("mut");
            let (name, _, _) = self.expect_ident()?;
            let ty = if self.eat_sym(":") { Some(self.parse_type()?) } else { None };
            self.expect_sym("=")?;
            let value = self.parse_expr()?;
            let _ = self.eat_sym(";");
            return Ok(ZStmt::Let { name, ty, value, line });
        }
        if self.eat_ident("if") { return self.parse_if(line); }
        if self.eat_ident("while") {
            let cond = self.parse_expr()?;
            let mut invariants = Vec::new();
            while self.eat_ident("invariant") || self.eat_ident("decreases") {
                invariants.push(self.parse_expr()?);
            }
            let body = self.parse_block()?;
            return Ok(ZStmt::While { cond, invariants, body, line });
        }
        if self.eat_ident("for") {
            let (var, _, _) = self.expect_ident()?;
            if !self.eat_ident("in") { return Err(self.err("expected `in`")); }
            let lo = self.parse_expr()?;
            self.expect_sym("..")?;
            let hi = self.parse_expr()?;
            let mut invariants = Vec::new();
            while self.eat_ident("invariant") || self.eat_ident("decreases") {
                invariants.push(self.parse_expr()?);
            }
            let body = self.parse_block()?;
            return Ok(ZStmt::For { var, lo, hi, invariants, body, line });
        }
        if self.eat_ident("region") {
            let (name, _, _) = self.expect_ident()?;
            let body = self.parse_block()?;
            return Ok(ZStmt::Region { name, body, line });
        }
        if self.eat_ident("unsafe") {
            let body = self.parse_block()?;
            return Ok(ZStmt::Unsafe { body, line });
        }
        if self.eat_ident("return") {
            let value = if self.at_sym(";") || self.at_sym("}") { None } else { Some(self.parse_expr()?) };
            let _ = self.eat_sym(";");
            return Ok(ZStmt::Return { value, line });
        }
        if self.eat_ident("break") { let _ = self.eat_sym(";"); return Ok(ZStmt::Break { line }); }
        if self.eat_ident("continue") { let _ = self.eat_sym(";"); return Ok(ZStmt::Continue { line }); }
        if self.eat_ident("asm!") {
            self.expect_sym("(")?;
            let _ = self.next();
            self.expect_sym(")")?;
            let _ = self.eat_sym(";");
            return Ok(ZStmt::Asm { line });
        }
        let is_deref = self.eat_sym("*");
        let lhs = if is_deref { self.parse_postfix()? } else { self.parse_expr()? };
        if matches!(&self.peek().kind, TokKind::Sym(s) if matches!(s.as_str(), "=" | "+=" | "-=" | "*=" | "/=" | "&=" | "|=" | "^=")) {
            let TokKind::Sym(op) = self.next().kind else { unreachable!() };
            let value = self.parse_expr()?;
            let _ = self.eat_sym(";");
            return Ok(ZStmt::Assign { target: lhs, is_deref, op, value, line });
        }
        let _ = self.eat_sym(";");
        Ok(ZStmt::Expr { expr: lhs, line })
    }

    fn parse_if(&mut self, line: usize) -> Result<ZStmt, ForgeError> {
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
        Ok(ZStmt::If { cond, then_body, else_body, line })
    }

    fn parse_expr(&mut self) -> Result<ZExpr, ForgeError> { self.parse_or() }
    fn parse_or(&mut self) -> Result<ZExpr, ForgeError> {
        let mut l = self.parse_and()?;
        while self.eat_sym("||") { l = ZExpr::Binary(Box::new(l), "||".into(), Box::new(self.parse_and()?)); }
        Ok(l)
    }
    fn parse_and(&mut self) -> Result<ZExpr, ForgeError> {
        let mut l = self.parse_bitor()?;
        while self.eat_sym("&&") { l = ZExpr::Binary(Box::new(l), "&&".into(), Box::new(self.parse_bitor()?)); }
        Ok(l)
    }
    fn parse_bitor(&mut self) -> Result<ZExpr, ForgeError> {
        let mut l = self.parse_bitxor()?;
        while self.eat_sym("|") { l = ZExpr::Binary(Box::new(l), "|".into(), Box::new(self.parse_bitxor()?)); }
        Ok(l)
    }
    fn parse_bitxor(&mut self) -> Result<ZExpr, ForgeError> {
        let mut l = self.parse_bitand()?;
        while self.eat_sym("^") { l = ZExpr::Binary(Box::new(l), "^".into(), Box::new(self.parse_bitand()?)); }
        Ok(l)
    }
    fn parse_bitand(&mut self) -> Result<ZExpr, ForgeError> {
        let mut l = self.parse_shift()?;
        while self.eat_sym("&") { l = ZExpr::Binary(Box::new(l), "&".into(), Box::new(self.parse_shift()?)); }
        Ok(l)
    }
    fn parse_shift(&mut self) -> Result<ZExpr, ForgeError> {
        let mut l = self.parse_cmp()?;
        while matches!(&self.peek().kind, TokKind::Sym(s) if matches!(s.as_str(), "<<" | ">>")) {
            let TokKind::Sym(op) = self.next().kind else { unreachable!() };
            l = ZExpr::Binary(Box::new(l), op, Box::new(self.parse_cmp()?));
        }
        Ok(l)
    }
    fn parse_cmp(&mut self) -> Result<ZExpr, ForgeError> {
        let mut l = self.parse_add()?;
        while matches!(&self.peek().kind, TokKind::Sym(s) if matches!(s.as_str(), "==" | "!=" | "<" | "<=" | ">" | ">=")) {
            let TokKind::Sym(op) = self.next().kind else { unreachable!() };
            l = ZExpr::Binary(Box::new(l), op, Box::new(self.parse_add()?));
        }
        Ok(l)
    }
    fn parse_add(&mut self) -> Result<ZExpr, ForgeError> {
        let mut l = self.parse_mul()?;
        while matches!(&self.peek().kind, TokKind::Sym(s) if matches!(s.as_str(), "+" | "-")) {
            let TokKind::Sym(op) = self.next().kind else { unreachable!() };
            l = ZExpr::Binary(Box::new(l), op, Box::new(self.parse_mul()?));
        }
        Ok(l)
    }
    fn parse_mul(&mut self) -> Result<ZExpr, ForgeError> {
        let mut l = self.parse_unary()?;
        while matches!(&self.peek().kind, TokKind::Sym(s) if matches!(s.as_str(), "*" | "/" | "%")) {
            let TokKind::Sym(op) = self.next().kind else { unreachable!() };
            l = ZExpr::Binary(Box::new(l), op, Box::new(self.parse_unary()?));
        }
        Ok(l)
    }
    fn parse_unary(&mut self) -> Result<ZExpr, ForgeError> {
        if self.eat_sym("-") { return Ok(ZExpr::Unary("-".into(), Box::new(self.parse_unary()?))); }
        if self.eat_sym("!") { return Ok(ZExpr::Unary("!".into(), Box::new(self.parse_unary()?))); }
        if self.eat_sym("*") { return Ok(ZExpr::Unary("*".into(), Box::new(self.parse_unary()?))); }
        if self.eat_sym("&") { return Ok(ZExpr::Unary("&".into(), Box::new(self.parse_unary()?))); }
        self.parse_postfix()
    }
    fn parse_postfix(&mut self) -> Result<ZExpr, ForgeError> {
        let mut e = self.parse_atom()?;
        loop {
            if self.eat_sym(".") {
                let (f, _, _) = self.expect_ident()?;
                e = ZExpr::Field(Box::new(e), f);
            } else if self.eat_sym("[") {
                let idx = self.parse_expr()?;
                self.expect_sym("]")?;
                e = ZExpr::Index(Box::new(e), Box::new(idx));
            } else if self.eat_sym("(") {
                let mut args = Vec::new();
                while !self.at_sym(")") && !matches!(self.peek().kind, TokKind::Eof) {
                    args.push(self.parse_expr()?);
                    if !self.eat_sym(",") { break; }
                }
                self.expect_sym(")")?;
                let cname = match e {
                    ZExpr::Name(n) => n,
                    _ => return Err(self.err("call target must be function name")),
                };
                e = ZExpr::Call(cname, args);
            } else {
                break;
            }
        }
        Ok(e)
    }
    fn parse_atom(&mut self) -> Result<ZExpr, ForgeError> {
        if self.eat_ident("cast") {
            self.expect_sym("<")?;
            let ty = self.parse_type()?;
            self.expect_sym(">")?;
            self.expect_sym("(")?;
            let inner = self.parse_expr()?;
            self.expect_sym(")")?;
            return Ok(ZExpr::Cast(ty, Box::new(inner)));
        }
        match self.next() {
            Tok { kind: TokKind::Int(i), .. } => Ok(ZExpr::Int(i)),
            Tok { kind: TokKind::Str(s), .. } => Ok(ZExpr::Str(s)),
            Tok { kind: TokKind::Ident(n), .. } if n == "true" => Ok(ZExpr::Bool(true)),
            Tok { kind: TokKind::Ident(n), .. } if n == "false" => Ok(ZExpr::Bool(false)),
            Tok { kind: TokKind::Ident(n), .. } => Ok(ZExpr::Name(n)),
            Tok { kind: TokKind::Sym(s), .. } if s == "(" => {
                let inner = self.parse_expr()?;
                self.expect_sym(")")?;
                Ok(inner)
            }
            other => Err(ForgeError { code: "LZF001", message: format!("unexpected token {:?}", other.kind), line: other.line, col: other.col }),
        }
    }
}

pub fn parse_forge(src: &str) -> Result<ForgeModule, ForgeError> {
    let toks = tokenize(src)?;
    Parser { toks, pos: 0 }.parse_module()
}

// --- Constructive Interval & Ratio Verifier ---

#[derive(Debug, Clone, Copy)]
struct Iv {
    lo: Option<i128>,
    hi: Option<i128>,
}

impl Iv {
    fn safe() -> Self { Self { lo: Some(FORGE_SAFE_MIN), hi: Some(FORGE_SAFE_MAX) } }
    fn exact(v: i128) -> Self { Self { lo: Some(v), hi: Some(v) } }
    fn intersect(self, o: Self) -> Self {
        let lo = match (self.lo, o.lo) { (None, x) | (x, None) => x, (Some(a), Some(b)) => Some(a.max(b)) };
        let hi = match (self.hi, o.hi) { (None, x) | (x, None) => x, (Some(a), Some(b)) => Some(a.min(b)) };
        Self { lo, hi }
    }
    fn join(self, o: Self) -> Self {
        Self {
            lo: self.lo.zip(o.lo).map(|(a, b)| a.min(b)),
            hi: self.hi.zip(o.hi).map(|(a, b)| a.max(b)),
        }
    }
    fn add(self, o: Self) -> Self {
        Self { lo: self.lo.zip(o.lo).and_then(|(a, b)| a.checked_add(b)), hi: self.hi.zip(o.hi).and_then(|(a, b)| a.checked_add(b)) }
    }
    fn sub(self, o: Self) -> Self {
        Self { lo: self.lo.zip(o.hi).and_then(|(a, b)| a.checked_sub(b)), hi: self.hi.zip(o.lo).and_then(|(a, b)| a.checked_sub(b)) }
    }
    fn mul(self, o: Self) -> Self {
        if let (Some(al), Some(ah), Some(bl), Some(bh)) = (self.lo, self.hi, o.lo, o.hi) {
            let ps = [al.checked_mul(bl), al.checked_mul(bh), ah.checked_mul(bl), ah.checked_mul(bh)];
            if ps.iter().all(Option::is_some) {
                return Self { lo: ps.iter().flatten().copied().min(), hi: ps.iter().flatten().copied().max() };
            }
        }
        Self { lo: None, hi: None }
    }
    fn nonneg(self) -> bool { self.lo.is_some_and(|l| l >= 0) }
    fn within(self, lo: i128, hi: i128) -> bool {
        self.lo.is_some_and(|l| l >= lo) && self.hi.is_some_and(|h| h <= hi)
    }
}

#[derive(Debug, Clone)]
enum Sym {
    Const(i128),
    Var(String),
    Prod(String, String),
    Ratio(Box<Sym>, Box<Sym>),
    Diff(Box<Sym>, Box<Sym>),
    Other,
}

#[derive(Debug, Clone, Default)]
struct FEnv {
    ivs: BTreeMap<String, Iv>,
    diffs: BTreeMap<(String, String), i128>, // a - b >= c
    syms: BTreeMap<String, Sym>,
    has_loops_or_ptrs: bool,
}

impl FEnv {
    fn key(e: &ZExpr) -> Option<String> {
        match e {
            ZExpr::Name(n) => Some(n.clone()),
            _ => None,
        }
    }
    fn sym(&self, e: &ZExpr) -> Sym {
        match e {
            ZExpr::Int(c) => Sym::Const(*c),
            ZExpr::Name(n) => self.syms.get(n).cloned().unwrap_or_else(|| Sym::Var(n.clone())),
            ZExpr::Binary(l, op, r) if op == "*" => {
                if let (Some(a), Some(b)) = (Self::key(l), Self::key(r)) {
                    Sym::Prod(a, b)
                } else { Sym::Other }
            }
            ZExpr::Binary(l, op, r) if op == "/" => Sym::Ratio(Box::new(self.sym(l)), Box::new(self.sym(r))),
            ZExpr::Binary(l, op, r) if op == "-" => Sym::Diff(Box::new(self.sym(l)), Box::new(self.sym(r))),
            _ => Sym::Other,
        }
    }
    fn sym_name<'a>(&self, s: &'a Sym) -> Option<&'a str> {
        match s {
            Sym::Var(v) => Some(v.as_str()),
            _ => None,
        }
    }
    fn ge(&self, a: &ZExpr, b: &ZExpr) -> Option<bool> {
        let ia = self.eval_iv(a);
        let ib = self.eval_iv(b);
        if let (Some(al), Some(bh)) = (ia.lo, ib.hi) {
            if al >= bh { return Some(true); }
        }
        if let (Some(ah), Some(bl)) = (ia.hi, ib.lo) {
            if ah < bl { return Some(false); }
        }
        if let (Some(ka), Some(kb)) = (Self::key(a), Self::key(b)) {
            if self.diffs.get(&(ka, kb)).is_some_and(|d| *d >= 0) {
                return Some(true);
            }
        }
        // Check `gross - discount <= units * unit_price_minor` when `gross == units * unit_price_minor` and `discount >= 0`.
        if let ZExpr::Binary(bl, op, br) = b {
            if op == "*" {
                if let (Some(x), Some(y)) = (Self::key(bl), Self::key(br)) {
                    let sa = self.sym(a);
                    if self.le_prod(&sa, &x, &y) {
                        return Some(true);
                    }
                }
            }
        }
        None
    }
    fn le_sym(&self, small: &Sym, big: &Sym) -> bool {
        if let (Some(a), Some(b)) = (self.sym_name(small), self.sym_name(big)) {
            if a == b || self.diffs.get(&(b.to_string(), a.to_string())).is_some_and(|d| *d >= 0) {
                return true;
            }
        }
        if let Sym::Ratio(num, den) = small {
            if let Sym::Prod(px, py) = num.as_ref() {
                let d_iv = match den.as_ref() {
                    Sym::Const(c) => Iv::exact(*c),
                    Sym::Var(v) => self.ivs.get(v).copied().unwrap_or(Iv { lo: None, hi: None }),
                    _ => Iv { lo: None, hi: None },
                };
                if let Some(dlo) = d_iv.lo {
                    if dlo >= 1 {
                        if let Some(big_name) = self.sym_name(big) {
                            let match_x = big_name == px && self.ivs.get(px).is_some_and(|i| i.nonneg())
                                && self.ivs.get(py).is_some_and(|i| i.nonneg() && i.hi.is_some_and(|h| h <= dlo));
                            let match_y = big_name == py && self.ivs.get(py).is_some_and(|i| i.nonneg())
                                && self.ivs.get(px).is_some_and(|i| i.nonneg() && i.hi.is_some_and(|h| h <= dlo));
                            if match_x || match_y { return true; }
                        }
                    }
                }
            }
        }
        false
    }
    fn sym_nonneg(&self, s: &Sym) -> bool {
        match s {
            Sym::Const(c) => *c >= 0,
            Sym::Var(v) => self.ivs.get(v).is_some_and(|i| i.nonneg()),
            Sym::Prod(a, b) => {
                self.ivs.get(a).is_some_and(|i| i.nonneg())
                    && self.ivs.get(b).is_some_and(|i| i.nonneg())
            }
            Sym::Ratio(num, den) => {
                let d_pos = match den.as_ref() {
                    Sym::Const(c) => *c >= 1,
                    Sym::Var(v) => self.ivs.get(v).is_some_and(|i| i.lo.is_some_and(|l| l >= 1)),
                    _ => false,
                };
                self.sym_nonneg(num) && d_pos
            }
            _ => false,
        }
    }
    fn le_prod(&self, s: &Sym, x: &str, y: &str) -> bool {
        match s {
            Sym::Prod(a, b) => (a == x && b == y) || (a == y && b == x),
            Sym::Diff(l, r) => {
                let l_ok = match l.as_ref() {
                    Sym::Var(v) => matches!(self.syms.get(v), Some(Sym::Prod(a, b)) if (a == x && b == y) || (a == y && b == x)),
                    p @ Sym::Prod(_, _) => matches!(p, Sym::Prod(a, b) if (a == x && b == y) || (a == y && b == x)),
                    _ => false,
                };
                l_ok && self.sym_nonneg(r)
            }
            _ => false,
        }
    }

    fn refine(&mut self, expr: &ZExpr) {
        match expr {
            ZExpr::Binary(l, op, r) if op == "&&" => {
                self.refine(l);
                self.refine(r);
            }
            ZExpr::Binary(l, op, r) if matches!(op.as_str(), ">=" | ">" | "<=" | "<" | "==") => {
                let bound = |c_op: &str, iv: Iv| -> Iv {
                    match c_op {
                        ">=" => Iv { lo: iv.lo, hi: None },
                        ">" => Iv { lo: iv.lo.and_then(|v| v.checked_add(1)), hi: None },
                        "<=" => Iv { lo: None, hi: iv.hi },
                        "<" => Iv { lo: None, hi: iv.hi.and_then(|v| v.checked_sub(1)) },
                        "==" => iv,
                        _ => Iv { lo: None, hi: None },
                    }
                };
                if let Some(k) = Self::key(l) {
                    let riv = self.eval_iv(r);
                    let cur = self.ivs.get(&k).copied().unwrap_or(Iv::safe());
                    self.ivs.insert(k.clone(), cur.intersect(bound(op, riv)));
                    if let Some(rk) = Self::key(r) {
                        match op.as_str() {
                            ">=" => { self.diffs.insert((k, rk), 0); }
                            ">" => { self.diffs.insert((k, rk), 1); }
                            "<=" => { self.diffs.insert((rk, k), 0); }
                            "<" => { self.diffs.insert((rk, k), 1); }
                            "==" => { self.diffs.insert((k.clone(), rk.clone()), 0); self.diffs.insert((rk, k), 0); }
                            _ => {}
                        }
                    }
                }
                if let Some(k) = Self::key(r) {
                    let flip = match op.as_str() {
                        ">=" => "<=",
                        ">" => "<",
                        "<=" => ">=",
                        "<" => ">",
                        "==" => "==",
                        o => o,
                    };
                    let liv = self.eval_iv(l);
                    let cur = self.ivs.get(&k).copied().unwrap_or(Iv::safe());
                    self.ivs.insert(k, cur.intersect(bound(flip, liv)));
                }
            }
            _ => {}
        }
    }

    fn eval_iv(&self, expr: &ZExpr) -> Iv {
        match expr {
            ZExpr::Int(i) => Iv::exact(*i),
            ZExpr::Bool(b) => Iv::exact(if *b { 1 } else { 0 }),
            ZExpr::Name(n) => self.ivs.get(n).copied().unwrap_or(Iv { lo: None, hi: None }),
            ZExpr::Unary(op, inner) if op == "-" => {
                let iv = self.eval_iv(inner);
                Iv { lo: iv.hi.and_then(|h| h.checked_neg()), hi: iv.lo.and_then(|l| l.checked_neg()) }
            }
            ZExpr::Binary(l, op, r) => {
                if op == "-" {
                    if let (Some(lk), Some(rk)) = (Self::key(l), Self::key(r)) {
                        let mut res = self.eval_iv(l).sub(self.eval_iv(r));
                        if let Some(d) = self.diffs.get(&(lk, rk)) {
                            res = res.intersect(Iv { lo: Some(*d), hi: None });
                        }
                        return res;
                    }
                }
                let lv = self.eval_iv(l);
                let rv = self.eval_iv(r);
                match op.as_str() {
                    "+" => lv.add(rv),
                    "-" => lv.sub(rv),
                    "*" => lv.mul(rv),
                    "/" => {
                        if let (Some(llo), Some(lhi), Some(rlo), Some(rhi)) = (lv.lo, lv.hi, rv.lo, rv.hi) {
                            if llo >= 0 && rlo >= 1 {
                                let mut min_q = llo / rhi;
                                // Division lower-bound lemma: a >= b and b >= 1 => a / b >= 1
                                if let (Some(lk), Some(rk)) = (Self::key(l), Self::key(r)) {
                                    if self.diffs.get(&(lk, rk)).is_some_and(|d| *d >= 0) {
                                        min_q = min_q.max(1);
                                    }
                                }
                                let mut max_q = lhi / rlo;
                                // Ratio lemma: (x * f) / d <= x when x >= 0, 0 <= f <= d, d >= 1
                                if let ZExpr::Binary(pl, pop, pr) = l.as_ref() {
                                    if pop == "*" {
                                        let pl_iv = self.eval_iv(pl);
                                        let pr_iv = self.eval_iv(pr);
                                        if pl_iv.nonneg() && pr_iv.nonneg() && pr_iv.hi.is_some_and(|h| h <= rlo) {
                                            if let Some(xhi) = pl_iv.hi { max_q = max_q.min(xhi); }
                                        }
                                        if pr_iv.nonneg() && pl_iv.nonneg() && pl_iv.hi.is_some_and(|h| h <= rlo) {
                                            if let Some(xhi) = pr_iv.hi { max_q = max_q.min(xhi); }
                                        }
                                    }
                                }
                                return Iv { lo: Some(min_q), hi: Some(max_q) };
                            }
                        }
                        Iv { lo: None, hi: None }
                    }
                    _ => Iv { lo: None, hi: None },
                }
            }
            _ => Iv { lo: None, hi: None },
        }
    }
}

fn check_divs(expr: &ZExpr, env: &FEnv, fn_name: &str, out: &mut Vec<(String, String, String, String, String)>) {
    match expr {
        ZExpr::Unary(_, e) | ZExpr::Field(e, _) | ZExpr::Cast(_, e) => check_divs(e, env, fn_name, out),
        ZExpr::Index(a, b) => { check_divs(a, env, fn_name, out); check_divs(b, env, fn_name, out); }
        ZExpr::Call(_, args) => { for a in args { check_divs(a, env, fn_name, out); } }
        ZExpr::Binary(l, op, r) => {
            check_divs(l, env, fn_name, out);
            check_divs(r, env, fn_name, out);
            if op == "/" || op == "%" {
                let div = env.eval_iv(r);
                let status = if div.lo.is_some_and(|l| l > 0) || div.hi.is_some_and(|h| h < 0) {
                    "unsat"
                } else if div.lo == Some(0) && div.hi == Some(0) {
                    "sat"
                } else {
                    "needs_z3"
                };
                out.push((
                    fn_name.to_string(),
                    "div_nonzero".to_string(),
                    format!("{} != 0", r.to_source()),
                    status.to_string(),
                    if status == "unsat" { "proved_by_construction" } else { "requires_z3" }.to_string(),
                ));
            }
        }
        _ => {}
    }
}

fn check_ens(expr: &ZExpr, env: &FEnv, res_iv: Iv, res_sym: &Sym, ret_diffs: &BTreeMap<String, i128>) -> &'static str {
    if let ZExpr::Binary(l, op, r) = expr {
        if op == "&&" {
            let ls = check_ens(l, env, res_iv, res_sym, ret_diffs);
            let rs = check_ens(r, env, res_iv, res_sym, ret_diffs);
            if ls == "sat" || rs == "sat" { return "sat"; }
            if ls == "unsat" && rs == "unsat" { return "unsat"; }
            return "needs_z3";
        }
        if matches!(op.as_str(), ">=" | "<=" | ">" | "<" | "==") {
            // Check numeric bounds or symbolic le relationships involving `result`.
            let is_res = |e: &ZExpr| matches!(e, ZExpr::Name(n) if n == "result");
            if is_res(l) {
                if let ZExpr::Int(c) = r.as_ref() {
                    let ok = match op.as_str() {
                        ">=" => res_iv.lo.map(|x| x >= *c),
                        ">" => res_iv.lo.map(|x| x > *c),
                        "<=" => res_iv.hi.map(|x| x <= *c),
                        "<" => res_iv.hi.map(|x| x < *c),
                        "==" => if res_iv.lo == Some(*c) && res_iv.hi == Some(*c) { Some(true) } else { None },
                        _ => None,
                    };
                    if ok == Some(true) { return "unsat"; }
                    let refuted = match op.as_str() {
                        ">=" => res_iv.hi.is_some_and(|h| h < *c),
                        ">" => res_iv.hi.is_some_and(|h| h <= *c),
                        "<=" => res_iv.lo.is_some_and(|l| l > *c),
                        "<" => res_iv.lo.is_some_and(|l| l >= *c),
                        _ => false,
                    };
                    if refuted { return "sat"; }
                }
                if let Some(rk) = FEnv::key(r) {
                    if op == "<=" && ret_diffs.get(&rk).is_some_and(|d| *d >= 0) {
                        return "unsat";
                    }
                    if op == "<=" && env.le_sym(res_sym, &Sym::Var(rk.clone())) {
                        return "unsat";
                    }
                    if op == "<=" {
                        if let (Some(rh), Some(blo)) = (res_iv.hi, env.ivs.get(&rk).and_then(|i| i.lo)) {
                            if rh <= blo { return "unsat"; }
                        }
                    }
                }
                if let ZExpr::Binary(pl, pop, pr) = r.as_ref() {
                    if op == "<=" && pop == "*" {
                        if let (Some(x), Some(y)) = (FEnv::key(pl), FEnv::key(pr)) {
                            if env.le_prod(res_sym, &x, &y) {
                                return "unsat";
                            }
                        }
                    }
                }
            }
            if let Some(b) = env.ge(l, r) {
                if op == ">=" { return if b { "unsat" } else { "sat" }; }
            }
        }
    }
    "needs_z3"
}

fn verify_forge_fn(f: &ForgeFn) -> (Vec<(String, String, String, String, String)>, Vec<(String, usize, usize)>) {
    let mut env = FEnv::default();
    for (pn, _) in &f.params {
        env.ivs.insert(pn.clone(), Iv::safe());
    }
    for req in &f.requires {
        env.refine(req);
    }

    let mut obs = Vec::new();
    let mut ret_iv = Iv::safe();
    let mut ret_sym = Sym::Other;
    let mut ret_var: Option<String> = None;
    let mut ret_diffs: BTreeMap<String, i128> = BTreeMap::new();
    let mut saw_ret = false;

    fn walk_stmts(
        stmts: &[ZStmt],
        env: &mut FEnv,
        f: &ForgeFn,
        obs: &mut Vec<(String, String, String, String, String)>,
        ret_iv: &mut Iv,
        ret_sym: &mut Sym,
        ret_var: &mut Option<String>,
        ret_diffs: &mut BTreeMap<String, i128>,
        saw_ret: &mut bool,
    ) {
        for s in stmts {
            match s {
                ZStmt::Let { name, value, .. } => {
                    check_divs(value, env, &f.name, obs);
                    let iv = env.eval_iv(value);
                    let mut sym = env.sym(value);
                    if let ZExpr::Binary(l, op, r) = value {
                        if op == "/" {
                            if let ZExpr::Binary(pl, pop, pr) = l.as_ref() {
                                if pop == "*" {
                                    if let (Some(x), Some(y)) = (FEnv::key(pl), FEnv::key(pr)) {
                                        let r_iv = env.eval_iv(r);
                                        if r_iv.lo.is_some_and(|d| d >= 1) {
                                            if env.ivs.get(&x).is_some_and(|i| i.nonneg())
                                                && env.ivs.get(&y).is_some_and(|i| i.nonneg() && i.hi.is_some_and(|h| h <= r_iv.lo.unwrap()))
                                            {
                                                env.diffs.insert((x.clone(), name.clone()), 0);
                                            }
                                            if env.ivs.get(&y).is_some_and(|i| i.nonneg())
                                                && env.ivs.get(&x).is_some_and(|i| i.nonneg() && i.hi.is_some_and(|h| h <= r_iv.lo.unwrap()))
                                            {
                                                env.diffs.insert((y.clone(), name.clone()), 0);
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                    // Preserve compound ratio/product structure cleanly
                    if let Sym::Prod(a, b) = &sym {
                        env.syms.insert(name.clone(), Sym::Prod(a.clone(), b.clone()));
                    } else if let Sym::Ratio(l, r) = &sym {
                        env.syms.insert(name.clone(), Sym::Ratio(l.clone(), r.clone()));
                    } else {
                        sym = Sym::Var(name.clone());
                        env.syms.insert(name.clone(), sym);
                    }
                    env.ivs.insert(name.clone(), iv);
                }
                ZStmt::Assign { target, op, value, .. } => {
                    check_divs(value, env, &f.name, obs);
                    if op == "=" {
                        if let ZExpr::Name(n) = target {
                            let iv = env.eval_iv(value);
                            env.ivs.insert(n.clone(), iv);
                        }
                    } else {
                        env.has_loops_or_ptrs = true;
                    }
                }
                ZStmt::If { cond, then_body, else_body, .. } => {
                    check_divs(cond, env, &f.name, obs);
                    let mut tenv = env.clone();
                    let mut eenv = env.clone();
                    walk_stmts(then_body, &mut tenv, f, obs, ret_iv, ret_sym, ret_var, ret_diffs, saw_ret);
                    walk_stmts(else_body, &mut eenv, f, obs, ret_iv, ret_sym, ret_var, ret_diffs, saw_ret);
                    for (k, v) in &tenv.ivs {
                        if let Some(ev) = eenv.ivs.get(k) {
                            env.ivs.insert(k.clone(), v.join(*ev));
                        }
                    }
                }
                ZStmt::While { body, .. } | ZStmt::For { body, .. } => {
                    env.has_loops_or_ptrs = true;
                    walk_stmts(body, env, f, obs, ret_iv, ret_sym, ret_var, ret_diffs, saw_ret);
                }
                ZStmt::Region { body, .. } | ZStmt::Unsafe { body, .. } => {
                    walk_stmts(body, env, f, obs, ret_iv, ret_sym, ret_var, ret_diffs, saw_ret);
                }
                ZStmt::Return { value: Some(v), .. } => {
                    check_divs(v, env, &f.name, obs);
                    let iv = env.eval_iv(v);
                    *ret_sym = env.sym(v);
                    *ret_var = FEnv::key(v);
                    // Derive diff-bounds on return: `((units - 1) / eff_cap) + 1 <= units` and `gross - discount`
                    if let ZExpr::Binary(div_l, op_plus, one) = v {
                        if op_plus == "+" && matches!(one.as_ref(), ZExpr::Int(1)) {
                            if let ZExpr::Binary(num, op_div, den) = div_l.as_ref() {
                                if op_div == "/" && env.eval_iv(den).lo.is_some_and(|d| d >= 1) {
                                    if let ZExpr::Binary(u, op_m, one2) = num.as_ref() {
                                        if op_m == "-" && matches!(one2.as_ref(), ZExpr::Int(1)) {
                                            if let Some(uk) = FEnv::key(u) {
                                                if env.eval_iv(u).lo.is_some_and(|l| l >= 1) {
                                                    ret_diffs.insert(uk.clone(), 0);
                                                    if let Some(uhi) = env.eval_iv(u).hi {
                                                        *ret_iv = iv.intersect(Iv { lo: Some(1), hi: Some(uhi) });
                                                        *saw_ret = true;
                                                        continue;
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                    if let ZExpr::Binary(gl, op_m, dis) = v {
                        if op_m == "-" {
                            if let (Some(gk), Some(dk)) = (FEnv::key(gl), FEnv::key(dis)) {
                                if env.diffs.get(&(gk, dk)).is_some_and(|d| *d >= 0) {
                                    *ret_iv = iv.intersect(Iv { lo: Some(0), hi: None });
                                    *saw_ret = true;
                                    continue;
                                }
                            }
                        }
                    }
                    if !*saw_ret { *ret_iv = iv; } else { *ret_iv = ret_iv.join(iv); }
                    *saw_ret = true;
                }
                ZStmt::Expr { expr, .. } => check_divs(expr, env, &f.name, obs),
                _ => {}
            }
        }
    }

    walk_stmts(&f.body, &mut env, f, &mut obs, &mut ret_iv, &mut ret_sym, &mut ret_var, &mut ret_diffs, &mut saw_ret);
    if let Some(rv) = &ret_var {
        for ((big, small), d) in &env.diffs {
            if small == rv && *d >= 0 {
                ret_diffs.entry(big.clone()).or_insert(*d);
            }
        }
    }

    if env.has_loops_or_ptrs {
        ret_iv = Iv { lo: None, hi: None };
    }
    if saw_ret && !f.unbounded {
        let safe_ok = ret_iv.within(FORGE_SAFE_MIN, FORGE_SAFE_MAX);
        obs.push((
            f.name.clone(),
            "safe_bounds".to_string(),
            "return in [-9007199254740991, 9007199254740991]".to_string(),
            if safe_ok { "unsat" } else { "needs_z3" }.to_string(),
            if safe_ok { "proved_by_construction" } else { "requires_z3" }.to_string(),
        ));
    }
    for ens in &f.ensures {
        let st = if env.has_loops_or_ptrs {
            "needs_z3"
        } else {
            check_ens(ens, &env, ret_iv, &ret_sym, &ret_diffs)
        };
        obs.push((
            f.name.clone(),
            "ensures".to_string(),
            ens.to_source(),
            st.to_string(),
            if st == "unsat" { "proved_by_construction" } else { "requires_z3" }.to_string(),
        ));
    }

    let diags: Vec<(String, usize, usize)> = obs
        .iter()
        .filter(|(_, _, _, st, _)| st != "unsat")
        .map(|(fn_, kind, form, st, _)| {
            (format!("Forge obligation `{kind}` in `{fn_}` ({form}) is {st}"), f.line, f.col)
        })
        .collect();
    (obs, diags)
}

/// Lower Forge module to thin Language Y (Clay) text cleanly.
pub fn lower_forge_to_clay(m: &ForgeModule) -> String {
    let mut out = String::new();
    let mmio: BTreeMap<&str, i128> = m
        .regs
        .iter()
        .filter_map(|r| r.mmio_addr.map(|a| (r.name.as_str(), a)))
        .collect();
    let mut fn_map = BTreeMap::new();
    let mut idx = 1usize;
    for f in &m.functions {
        if f.name == "main" || f.name == "f0" {
            fn_map.insert(f.name.as_str(), f.name.clone());
        } else {
            fn_map.insert(f.name.as_str(), format!("f{idx}"));
            idx += 1;
        }
    }
    for s in &m.structs {
        let layout: Vec<String> = s.fields.iter().map(|(n, _, off)| format!("{n}@{off}")).collect();
        let _ = writeln!(out, "// struct {}{}: {}", s.name, if s.packed { " @packed" } else { "" }, layout.join(", "));
    }
    for (cname, val, _) in &m.consts {
        let _ = writeln!(out, "fn const_{cname}() {{ return {} }}", lower_expr(val, &BTreeMap::new(), &mmio, &fn_map));
    }
    for f in &m.functions {
        let target = &fn_map[f.name.as_str()];
        let mut ren = BTreeMap::new();
        let mut pnames = Vec::new();
        for (pi, (pn, _)) in f.params.iter().enumerate() {
            if pi < 2 || (pi == 2 && f.params.len() == 3) {
                let a = format!("a{pi}");
                ren.insert(pn.clone(), a.clone());
                pnames.push(a);
            } else if pi == 2 {
                pnames.push("_z_extra_args".to_string());
                ren.insert(pn.clone(), "a2".to_string());
            } else {
                ren.insert(pn.clone(), format!("a{pi}"));
            }
        }
        let _ = writeln!(out, "// forge: {}({}) -> {target}", f.name, f.params.iter().map(|(n, _)| n.as_str()).collect::<Vec<_>>().join(", "));
        let _ = writeln!(out, "fn {target}({}) {{", pnames.join(", "));
        if f.params.len() > 3 {
            for (ei, (ep, _)) in f.params[2..].iter().enumerate() {
                let target_n = &ren[ep];
                let _ = writeln!(out, "  let {target_n} = peek(_z_extra_args, {})", ei * 8);
            }
        }
        lower_stmts(&f.body, &mut out, &ren, &mmio, &fn_map, "  ");
        let _ = writeln!(out, "}}");
    }
    out
}

fn lower_expr(e: &ZExpr, ren: &BTreeMap<String, String>, mmio: &BTreeMap<&str, i128>, fn_map: &BTreeMap<&str, String>) -> String {
    match e {
        ZExpr::Int(i) => i.to_string(),
        ZExpr::Bool(b) => if *b { "1" } else { "0" }.to_string(),
        ZExpr::Str(s) => format!("{s:?}"),
        ZExpr::Name(n) => {
            if let Some(&addr) = mmio.get(n.as_str()) {
                format!("peek({addr}, 0)")
            } else {
                ren.get(n).cloned().unwrap_or_else(|| n.clone())
            }
        }
        ZExpr::Unary(op, inner) => format!("({}{})", op, lower_expr(inner, ren, mmio, fn_map)),
        ZExpr::Binary(l, op, r) => format!("({} {op} {})", lower_expr(l, ren, mmio, fn_map), lower_expr(r, ren, mmio, fn_map)),
        ZExpr::Field(o, f) => format!("peek({}, 0 /* .{f} */)", lower_expr(o, ren, mmio, fn_map)),
        ZExpr::Index(a, i) => format!("{}[{}]", lower_expr(a, ren, mmio, fn_map), lower_expr(i, ren, mmio, fn_map)),
        ZExpr::Call(f, args) => {
            let mapped = fn_map.get(f.as_str()).cloned().unwrap_or_else(|| f.clone());
            let a: Vec<String> = args.iter().map(|x| lower_expr(x, ren, mmio, fn_map)).collect();
            format!("{mapped}({})", a.join(", "))
        }
        ZExpr::Cast(_, inner) => lower_expr(inner, ren, mmio, fn_map),
    }
}

fn lower_stmts(stmts: &[ZStmt], out: &mut String, ren: &BTreeMap<String, String>, mmio: &BTreeMap<&str, i128>, fn_map: &BTreeMap<&str, String>, ind: &str) {
    for s in stmts {
        match s {
            ZStmt::Let { name, value, .. } => {
                let _ = writeln!(out, "{ind}let {name} = {}", lower_expr(value, ren, mmio, fn_map));
            }
            ZStmt::Assign { target, is_deref, op, value, .. } => {
                let v = lower_expr(value, ren, mmio, fn_map);
                if *is_deref {
                    let _ = writeln!(out, "{ind}poke({}, 0, {v})", lower_expr(target, ren, mmio, fn_map));
                } else if let ZExpr::Name(n) = target {
                    if let Some(&addr) = mmio.get(n.as_str()) {
                        let _ = writeln!(out, "{ind}poke({addr}, 0, {v})");
                    } else {
                        let t = ren.get(n).cloned().unwrap_or_else(|| n.clone());
                        let _ = writeln!(out, "{ind}{t} {op} {v}");
                    }
                } else {
                    let _ = writeln!(out, "{ind}{} {op} {v}", lower_expr(target, ren, mmio, fn_map));
                }
            }
            ZStmt::If { cond, then_body, else_body, .. } => {
                let _ = writeln!(out, "{ind}if {} {{", lower_expr(cond, ren, mmio, fn_map));
                lower_stmts(then_body, out, ren, mmio, fn_map, &format!("{ind}  "));
                if else_body.is_empty() {
                    let _ = writeln!(out, "{ind}}}");
                } else {
                    let _ = writeln!(out, "{ind}}} else {{");
                    lower_stmts(else_body, out, ren, mmio, fn_map, &format!("{ind}  "));
                    let _ = writeln!(out, "{ind}}}");
                }
            }
            ZStmt::While { cond, body, .. } => {
                let _ = writeln!(out, "{ind}while {} {{", lower_expr(cond, ren, mmio, fn_map));
                lower_stmts(body, out, ren, mmio, fn_map, &format!("{ind}  "));
                let _ = writeln!(out, "{ind}}}");
            }
            ZStmt::For { var, lo, hi, body, .. } => {
                let _ = writeln!(out, "{ind}let {var} = {}", lower_expr(lo, ren, mmio, fn_map));
                let _ = writeln!(out, "{ind}while {var} < {} {{", lower_expr(hi, ren, mmio, fn_map));
                lower_stmts(body, out, ren, mmio, fn_map, &format!("{ind}  "));
                let _ = writeln!(out, "{ind}  {var} = ({var} + 1)");
                let _ = writeln!(out, "{ind}}}");
            }
            ZStmt::Region { name, body, .. } => {
                let _ = writeln!(out, "{ind}let _region_checkpoint_{name} = heap_ptr()");
                lower_stmts(body, out, ren, mmio, fn_map, ind);
                let _ = writeln!(out, "{ind}heap_reset(_region_checkpoint_{name})");
            }
            ZStmt::Unsafe { body, .. } => lower_stmts(body, out, ren, mmio, fn_map, ind),
            ZStmt::Return { value, .. } => {
                match value {
                    Some(v) => { let _ = writeln!(out, "{ind}return {}", lower_expr(v, ren, mmio, fn_map)); }
                    None => { let _ = writeln!(out, "{ind}return 0"); }
                }
            }
            ZStmt::Break { .. } | ZStmt::Continue { .. } | ZStmt::Asm { .. } => {
                let _ = writeln!(out, "{ind}// lowered control op");
            }
            ZStmt::Expr { expr, .. } => {
                let _ = writeln!(out, "{ind}{}", lower_expr(expr, ren, mmio, fn_map));
            }
        }
    }
}

fn obj(pairs: Vec<(&str, JsonValue)>) -> JsonValue {
    JsonValue::Object(pairs.into_iter().map(|(k, v)| (k.to_string(), v)).collect())
}

pub fn analyze_forge_to_json(source: &str) -> String {
    let m = match parse_forge(source) {
        Ok(m) => m,
        Err(e) => {
            let d = obj(vec![
                ("code", JsonValue::Str(e.code.to_string())),
                ("message", JsonValue::Str(e.message)),
                ("line", JsonValue::Int(e.line as i128)),
                ("col", JsonValue::Int(e.col as i128)),
            ]);
            return to_canonical_json(&obj(vec![
                ("passed", JsonValue::Bool(false)),
                ("halted", JsonValue::Bool(true)),
                ("module", JsonValue::Null),
                ("obligations_count", JsonValue::Int(0)),
                ("obligations", JsonValue::Array(Vec::new())),
                ("diagnostics", JsonValue::Array(vec![d])),
                ("functions", JsonValue::Array(Vec::new())),
                ("structs", JsonValue::Array(Vec::new())),
                ("symbols", JsonValue::Array(Vec::new())),
                ("emitted_clay", JsonValue::Str(String::new())),
                ("emitted_vm_asm", JsonValue::Str(String::new())),
            ]));
        }
    };

    let mut all_obs = Vec::new();
    let mut all_diags = Vec::new();
    for f in &m.functions {
        let (obs, diags) = verify_forge_fn(f);
        all_obs.extend(obs);
        all_diags.extend(diags);
    }
    let passed = all_diags.is_empty();
    let clay_code = lower_forge_to_clay(&m);
    let vm_asm = parse_clay(&clay_code).map(|p| emit_vm_asm(&p)).unwrap_or_default();

    let obs_json = all_obs.iter().map(|(fn_, kind, form, st, tier)| {
        obj(vec![
            ("function", JsonValue::Str(fn_.clone())),
            ("kind", JsonValue::Str(kind.clone())),
            ("formula", JsonValue::Str(form.clone())),
            ("status", JsonValue::Str(st.clone())),
            ("proof_tier", JsonValue::Str(tier.clone())),
        ])
    }).collect();
    let diag_json = all_diags.into_iter().map(|(msg, line, col)| {
        obj(vec![
            ("code", JsonValue::Str("LZF001".to_string())),
            ("message", JsonValue::Str(msg)),
            ("line", JsonValue::Int(line as i128)),
            ("col", JsonValue::Int(col as i128)),
        ])
    }).collect();
    let fn_json = m.functions.iter().map(|f| {
        obj(vec![
            ("name", JsonValue::Str(f.name.clone())),
            ("params", JsonValue::Array(f.params.iter().map(|(n, t)| obj(vec![("name", JsonValue::Str(n.clone())), ("type_name", JsonValue::Str(t.clone()))])).collect())),
            ("return_type", f.return_type.clone().map(JsonValue::Str).unwrap_or(JsonValue::Null)),
            ("requires", JsonValue::Array(f.requires.iter().map(|r| JsonValue::Str(r.to_source())).collect())),
            ("ensures", JsonValue::Array(f.ensures.iter().map(|e| JsonValue::Str(e.to_source())).collect())),
            ("fuel", f.fuel.map(|x| JsonValue::Int(x as i128)).unwrap_or(JsonValue::Null)),
            ("line", JsonValue::Int(f.line as i128)),
        ])
    }).collect();
    let st_json = m.structs.iter().map(|s| {
        obj(vec![
            ("name", JsonValue::Str(s.name.clone())),
            ("align", s.align.map(|a| JsonValue::Int(a as i128)).unwrap_or(JsonValue::Null)),
            ("packed", JsonValue::Bool(s.packed)),
            ("size_bytes", JsonValue::Int((s.fields.len() * 8) as i128)),
            ("fields", JsonValue::Array(s.fields.iter().map(|(n, t, off)| {
                obj(vec![("name", JsonValue::Str(n.clone())), ("type_name", JsonValue::Str(t.clone())), ("offset", JsonValue::Int(*off as i128))])
            }).collect())),
            ("line", JsonValue::Int(s.line as i128)),
        ])
    }).collect();

    let mut syms: Vec<JsonValue> = m.structs.iter().map(|s| obj(vec![
        ("name", JsonValue::Str(s.name.clone())), ("kind", JsonValue::Str("struct".into())),
        ("line", JsonValue::Int(s.line as i128)), ("col", JsonValue::Int(1)),
    ])).collect();
    syms.extend(m.regs.iter().map(|r| obj(vec![
        ("name", JsonValue::Str(r.name.clone())), ("kind", JsonValue::Str("register".into())),
        ("line", JsonValue::Int(r.line as i128)), ("col", JsonValue::Int(1)),
    ])));
    syms.extend(m.functions.iter().map(|f| obj(vec![
        ("name", JsonValue::Str(f.name.clone())), ("kind", JsonValue::Str("fn".into())),
        ("line", JsonValue::Int(f.line as i128)), ("col", JsonValue::Int(f.col as i128)),
    ])));

    to_canonical_json(&obj(vec![
        ("passed", JsonValue::Bool(passed)),
        ("halted", JsonValue::Bool(!passed)),
        ("module", m.module_name.map(JsonValue::Str).unwrap_or(JsonValue::Null)),
        ("obligations_count", JsonValue::Int(all_obs.len() as i128)),
        ("obligations", JsonValue::Array(obs_json)),
        ("diagnostics", JsonValue::Array(diag_json)),
        ("functions", JsonValue::Array(fn_json)),
        ("structs", JsonValue::Array(st_json)),
        ("symbols", JsonValue::Array(syms)),
        ("emitted_clay", JsonValue::Str(clay_code)),
        ("emitted_vm_asm", JsonValue::Str(vm_asm)),
    ]))
}

// --- Fuel-Bounded Forge Interpreter ---

enum Flow { None, Break, Continue, Return(i128) }
struct ZErr { kind: &'static str, msg: String }

struct ZVm<'a> {
    fns: BTreeMap<String, &'a ForgeFn>,
    mmio: BTreeMap<String, i128>,
    heap: Vec<i128>,
    trace: Vec<JsonValue>,
    fuel_left: u64,
    fuel_used: u64,
}

impl<'a> ZVm<'a> {
    fn burn(&mut self) -> Result<(), ZErr> {
        if self.fuel_left == 0 {
            return Err(ZErr { kind: "out_of_fuel", msg: "Forge execution exhausted fuel limit".into() });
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
    fn exec_block(&mut self, stmts: &[ZStmt], vars: &mut BTreeMap<String, i128>, unb: bool) -> Result<Flow, ZErr> {
        for s in stmts {
            self.burn()?;
            match s {
                ZStmt::Let { name, value, line, .. } => {
                    let v = self.eval(value, vars, unb)?;
                    vars.insert(name.clone(), v);
                    self.log(*line, "let", format!("{name} = {v}"));
                }
                ZStmt::Assign { target, op, value, line, .. } => {
                    let rhs = self.eval(value, vars, unb)?;
                    if let ZExpr::Name(n) = target {
                        if let Some(&addr) = self.mmio.get(n) {
                            self.log(*line, "mmio", format!("poke(0x{addr:x}, {rhs})"));
                            continue;
                        }
                        let cur = *vars.get(n).ok_or_else(|| ZErr { kind: "runtime_error", msg: format!("unbound `{n}`") })?;
                        let next = match op.as_str() {
                            "=" => rhs,
                            "+=" => cur + rhs,
                            "-=" => cur - rhs,
                            "*=" => cur * rhs,
                            "/=" => if rhs == 0 { return Err(ZErr { kind: "div_by_zero", msg: "division by zero".into() }); } else { cur / rhs },
                            _ => rhs,
                        };
                        vars.insert(n.clone(), next);
                        self.log(*line, "assign", format!("{n} -> {next}"));
                    }
                }
                ZStmt::If { cond, then_body, else_body, line } => {
                    let c = self.eval(cond, vars, unb)? != 0;
                    self.log(*line, "if", format!("branch: {}", if c { "then" } else { "else" }));
                    let fl = self.exec_block(if c { then_body } else { else_body }, vars, unb)?;
                    if !matches!(fl, Flow::None) { return Ok(fl); }
                }
                ZStmt::While { cond, body, line, .. } => {
                    while self.eval(cond, vars, unb)? != 0 {
                        self.burn()?;
                        match self.exec_block(body, vars, unb)? {
                            Flow::Break => break,
                            Flow::Continue | Flow::None => {}
                            Flow::Return(v) => return Ok(Flow::Return(v)),
                        }
                    }
                    self.log(*line, "while", "loop exited".into());
                }
                ZStmt::For { var, lo, hi, body, line, .. } => {
                    let mut idx = self.eval(lo, vars, unb)?;
                    let end = self.eval(hi, vars, unb)?;
                    while idx < end {
                        self.burn()?;
                        vars.insert(var.clone(), idx);
                        match self.exec_block(body, vars, unb)? {
                            Flow::Break => break,
                            Flow::Continue | Flow::None => {}
                            Flow::Return(v) => return Ok(Flow::Return(v)),
                        }
                        idx += 1;
                    }
                    self.log(*line, "for", format!("looped {var} to {end}"));
                }
                ZStmt::Region { name, body, line } => {
                    let cp = self.heap.len();
                    let fl = self.exec_block(body, vars, unb)?;
                    self.heap.truncate(cp);
                    self.log(*line, "region", format!("unwound arena `{name}`"));
                    if !matches!(fl, Flow::None) { return Ok(fl); }
                }
                ZStmt::Unsafe { body, .. } => {
                    let fl = self.exec_block(body, vars, unb)?;
                    if !matches!(fl, Flow::None) { return Ok(fl); }
                }
                ZStmt::Return { value, line } => {
                    let v = match value { Some(e) => self.eval(e, vars, unb)?, None => 0 };
                    self.log(*line, "return", format!("return {v}"));
                    return Ok(Flow::Return(v));
                }
                ZStmt::Break { .. } => return Ok(Flow::Break),
                ZStmt::Continue { .. } => return Ok(Flow::Continue),
                ZStmt::Asm { line } => self.log(*line, "asm", "inline asm skipped in sandbox".into()),
                ZStmt::Expr { expr, line } => {
                    let v = self.eval(expr, vars, unb)?;
                    self.log(*line, "expr", format!("eval -> {v}"));
                }
            }
        }
        Ok(Flow::None)
    }

    fn eval(&mut self, e: &ZExpr, vars: &BTreeMap<String, i128>, unb: bool) -> Result<i128, ZErr> {
        let check_b = |v: i128| -> Result<i128, ZErr> {
            let (lo, hi) = if unb { (i64::MIN as i128, i64::MAX as i128) } else { (FORGE_SAFE_MIN, FORGE_SAFE_MAX) };
            if (lo..=hi).contains(&v) { Ok(v) } else { Err(ZErr { kind: "overflow", msg: format!("integer overflow: {v}") }) }
        };
        match e {
            ZExpr::Int(i) => Ok(*i),
            ZExpr::Bool(b) => Ok(if *b { 1 } else { 0 }),
            ZExpr::Str(_) => Ok(0),
            ZExpr::Name(n) => {
                if self.mmio.contains_key(n) { Ok(0) } else {
                    vars.get(n).copied().ok_or_else(|| ZErr { kind: "runtime_error", msg: format!("unbound `{n}`") })
                }
            }
            ZExpr::Cast(_, inner) => self.eval(inner, vars, unb),
            ZExpr::Unary(op, inner) => {
                let v = self.eval(inner, vars, unb)?;
                match op.as_str() {
                    "-" => check_b(-v),
                    "!" => Ok(if v == 0 { 1 } else { 0 }),
                    _ => Ok(v),
                }
            }
            ZExpr::Binary(l, op, r) => {
                if op == "&&" { return Ok(if self.eval(l, vars, unb)? != 0 && self.eval(r, vars, unb)? != 0 { 1 } else { 0 }); }
                if op == "||" { return Ok(if self.eval(l, vars, unb)? != 0 || self.eval(r, vars, unb)? != 0 { 1 } else { 0 }); }
                let a = self.eval(l, vars, unb)?;
                let b = self.eval(r, vars, unb)?;
                match op.as_str() {
                    "+" => check_b(a + b),
                    "-" => check_b(a - b),
                    "*" => check_b(a * b),
                    "/" => if b == 0 { Err(ZErr { kind: "div_by_zero", msg: "division by zero".into() }) } else { check_b(a / b) },
                    "%" => if b == 0 { Err(ZErr { kind: "div_by_zero", msg: "modulo by zero".into() }) } else { check_b(a % b) },
                    "&" => Ok(a & b),
                    "|" => Ok(a | b),
                    "^" => Ok(a ^ b),
                    "<<" => check_b(a.wrapping_shl(b.clamp(0, 63) as u32)),
                    ">>" => Ok(a.wrapping_shr(b.clamp(0, 63) as u32)),
                    "==" => Ok(if a == b { 1 } else { 0 }),
                    "!=" => Ok(if a != b { 1 } else { 0 }),
                    "<" => Ok(if a < b { 1 } else { 0 }),
                    "<=" => Ok(if a <= b { 1 } else { 0 }),
                    ">" => Ok(if a > b { 1 } else { 0 }),
                    ">=" => Ok(if a >= b { 1 } else { 0 }),
                    _ => Err(ZErr { kind: "runtime_error", msg: format!("unsupported op `{op}`") }),
                }
            }
            ZExpr::Call(f, args) => {
                let mut vs = Vec::with_capacity(args.len());
                for a in args { vs.push(self.eval(a, vars, unb)?); }
                if f == "mem_alloc" && vs.len() == 1 {
                    let w = vs[0].clamp(0, 65_536) as usize;
                    let base = self.heap.len();
                    self.heap.resize(base + w, 0);
                    return Ok(base as i128);
                }
                if let Some(&callee) = self.fns.get(f) {
                    let mut c_vars = BTreeMap::new();
                    for ((pn, _), val) in callee.params.iter().zip(vs) { c_vars.insert(pn.clone(), val); }
                    return match self.exec_block(&callee.body, &mut c_vars, callee.unbounded)? {
                        Flow::Return(rv) => Ok(rv),
                        _ => Ok(0),
                    };
                }
                Err(ZErr { kind: "runtime_error", msg: format!("unknown function `{f}`") })
            }
            _ => Err(ZErr { kind: "runtime_error", msg: "expression requires concrete pointer target".into() }),
        }
    }
}

fn forge_err_json(fn_name: &str, kind: &str, msg: String, fuel_used: u64, trace: Vec<JsonValue>) -> String {
    to_canonical_json(&obj(vec![
        ("ok", JsonValue::Bool(false)),
        ("function", JsonValue::Str(fn_name.to_string())),
        ("result", JsonValue::Null),
        ("fuel_used", JsonValue::Int(fuel_used as i128)),
        ("trace", JsonValue::Array(trace)),
        ("error_kind", JsonValue::Str(kind.to_string())),
        ("error", JsonValue::Str(msg)),
    ]))
}

pub fn execute_forge_to_json(req_json: &str) -> String {
    let req = match parse_json(req_json) {
        Ok(v) => v,
        Err(e) => return forge_err_json("", "invalid_request", format!("invalid JSON: {e}"), 0, Vec::new()),
    };
    let source = req.get("source").and_then(JsonValue::as_str).unwrap_or("");
    let m = match parse_forge(source) {
        Ok(m) => m,
        Err(e) => return forge_err_json("", "parse_error", format!("{} (Ln {})", e.message, e.line), 0, Vec::new()),
    };
    let default_fn = m.functions.first().map(|f| f.name.as_str()).unwrap_or("");
    let fn_name = req.get("function").and_then(JsonValue::as_str).filter(|s| !s.is_empty()).unwrap_or(default_fn);
    let Some(target) = m.functions.iter().find(|f| f.name == fn_name) else {
        return forge_err_json(fn_name, "runtime_error", format!("unknown function `{fn_name}`"), 0, Vec::new());
    };
    let args_map = req.get("args").and_then(JsonValue::as_object);
    let mut vars = BTreeMap::new();
    for (pn, _) in &target.params {
        let Some(raw) = args_map.and_then(|mp| mp.get(pn)) else {
            return forge_err_json(fn_name, "arg_validation", format!("missing parameter `{pn}`"), 0, Vec::new());
        };
        let n = match raw {
            JsonValue::Int(i) => *i,
            JsonValue::Str(s) => match s.trim().parse::<i128>() {
                Ok(v) => v,
                Err(_) => return forge_err_json(fn_name, "arg_validation", format!("parameter `{pn}` expects integer"), 0, Vec::new()),
            },
            other => return forge_err_json(fn_name, "arg_validation", format!("parameter `{pn}` expects integer, got {}", other.to_display_string()), 0, Vec::new()),
        };
        vars.insert(pn.clone(), n);
    }

    let fuel = req.get("fuel").and_then(JsonValue::as_i128).map(|f| f as u64).or(target.fuel).unwrap_or(50_000).clamp(1, 200_000);
    let fns = m.functions.iter().map(|f| (f.name.clone(), f)).collect();
    let mmio = m.regs.iter().filter_map(|r| r.mmio_addr.map(|a| (r.name.clone(), a))).collect();
    let mut vm = ZVm { fns, mmio, heap: Vec::new(), trace: Vec::new(), fuel_left: fuel, fuel_used: 0 };

    for r in &target.requires {
        match vm.eval(r, &vars, target.unbounded) {
            Ok(0) => return forge_err_json(fn_name, "requires", format!("precondition `{}` failed", r.to_source()), vm.fuel_used, vm.trace),
            Err(e) => return forge_err_json(fn_name, e.kind, e.msg, vm.fuel_used, vm.trace),
            _ => {}
        }
    }
    let res = match vm.exec_block(&target.body, &mut vars, target.unbounded) {
        Ok(Flow::Return(v)) => v,
        Ok(_) => 0,
        Err(e) => return forge_err_json(fn_name, e.kind, e.msg, vm.fuel_used, vm.trace),
    };
    vars.insert("result".to_string(), res);
    for ens in &target.ensures {
        match vm.eval(ens, &vars, target.unbounded) {
            Ok(0) => return forge_err_json(fn_name, "ensures", format!("postcondition `{}` failed (result={res})", ens.to_source()), vm.fuel_used, vm.trace),
            Err(e) => return forge_err_json(fn_name, e.kind, e.msg, vm.fuel_used, vm.trace),
            _ => {}
        }
    }
    to_canonical_json(&obj(vec![
        ("ok", JsonValue::Bool(true)),
        ("function", JsonValue::Str(fn_name.to_string())),
        ("result", JsonValue::Int(res)),
        ("fuel_used", JsonValue::Int(vm.fuel_used as i128)),
        ("trace", JsonValue::Array(vm.trace)),
        ("error_kind", JsonValue::Null),
        ("error", JsonValue::Null),
    ]))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn clearing_math_and_packing_prove_and_lower_and_execute() {
        let clearing = "fn settled_fee(amount: Quantity, bps: Quantity) -> Quantity\n  requires amount >= 0 && amount <= 100000 && bps >= 0 && bps <= 500\n  ensures result >= 0 && result <= amount\n{\n  let fee: Quantity = (amount * bps) / 10000;\n  return fee;\n}\n";
        let a1 = parse_json(&analyze_forge_to_json(clearing)).unwrap();
        assert_eq!(a1.get("passed").and_then(JsonValue::as_bool), Some(true), "{a1:?}");
        let clay = a1.get("emitted_clay").and_then(JsonValue::as_str).unwrap();
        assert!(clay.contains("fn f1(a0, a1)"), "{clay}");
        let r1 = parse_json(&execute_forge_to_json(&to_canonical_json(&obj(vec![
            ("source", JsonValue::Str(clearing.into())),
            ("function", JsonValue::Str("settled_fee".into())),
            ("args", obj(vec![("amount", JsonValue::Int(10000)), ("bps", JsonValue::Int(250))])),
        ])))).unwrap();
        assert_eq!(r1.get("result").and_then(JsonValue::as_i128), Some(250));

        let pack = "pub fn pack_crates(units: i64, unit_weight_kg: i64, max_crate_kg: i64) -> i64\n  requires units >= 1 && units <= 10000 && unit_weight_kg >= 1 && unit_weight_kg <= 10000 && max_crate_kg >= unit_weight_kg && max_crate_kg <= 100000\n  ensures result >= 1 && result <= units\n{\n  let eff_cap: i64 = max_crate_kg / unit_weight_kg;\n  return ((units - 1) / eff_cap) + 1;\n}\npub fn tier_quote_minor(units: i64, unit_price_minor: i64, discount_bps: i64) -> i64\n  requires units >= 1 && units <= 10000 && unit_price_minor >= 1 && unit_price_minor <= 50000000 && discount_bps >= 0 && discount_bps <= 2500\n  ensures result >= 0 && result <= units * unit_price_minor\n{\n  let gross: i64 = units * unit_price_minor;\n  let discount: i64 = (gross * discount_bps) / 10000;\n  return gross - discount;\n}\n";
        let a2 = parse_json(&analyze_forge_to_json(pack)).unwrap();
        assert_eq!(a2.get("passed").and_then(JsonValue::as_bool), Some(true), "{a2:?}");
        let r_pk = parse_json(&execute_forge_to_json(&to_canonical_json(&obj(vec![
            ("source", JsonValue::Str(pack.into())),
            ("function", JsonValue::Str("pack_crates".into())),
            ("args", obj(vec![("units", JsonValue::Int(25)), ("unit_weight_kg", JsonValue::Int(10)), ("max_crate_kg", JsonValue::Int(100))])),
        ])))).unwrap();
        assert_eq!(r_pk.get("result").and_then(JsonValue::as_i128), Some(3));
        let r_qt = parse_json(&execute_forge_to_json(&to_canonical_json(&obj(vec![
            ("source", JsonValue::Str(pack.into())),
            ("function", JsonValue::Str("tier_quote_minor".into())),
            ("args", obj(vec![("units", JsonValue::Int(10)), ("unit_price_minor", JsonValue::Int(500)), ("discount_bps", JsonValue::Int(1000))])),
        ])))).unwrap();
        assert_eq!(r_qt.get("result").and_then(JsonValue::as_i128), Some(4500));
    }

    #[test]
    fn buggy_div_fails_closed_and_region_mmio_packed_lower_accurately() {
        let buggy = "fn bad(a: i64, b: i64) -> i64\n  ensures result >= 0\n{\n  return a / b;\n}\n";
        let a_bad = parse_json(&analyze_forge_to_json(buggy)).unwrap();
        assert_eq!(a_bad.get("passed").and_then(JsonValue::as_bool), Some(false));
        assert!(a_bad.get("diagnostics").unwrap().as_array().unwrap().iter().any(|d| d.get("code").and_then(JsonValue::as_str) == Some("LZF001")));

        let hw = "module z.driver.uart\njoint PacketHeader @packed { magic: u16, length: u32, checksum: u32 }\n@mmio(0x4000C000)\npub reg UART_DR: u32;\npub fn uart_write(ch: u8) -> i64 {\n  region Frame {\n    UART_DR = ch;\n  }\n  return UART_DR;\n}\n";
        let a_hw = parse_json(&analyze_forge_to_json(hw)).unwrap();
        let st = &a_hw.get("structs").unwrap().as_array().unwrap()[0];
        assert_eq!(st.get("packed").and_then(JsonValue::as_bool), Some(true));
        assert_eq!(st.get("fields").unwrap().as_array().unwrap()[2].get("offset").and_then(JsonValue::as_i128), Some(16));
        let clay = a_hw.get("emitted_clay").and_then(JsonValue::as_str).unwrap();
        assert!(clay.contains("heap_ptr()") && clay.contains("heap_reset(") && clay.contains("poke(1073790976, 0, a0)") && clay.contains("peek(1073790976, 0)"), "{clay}");
    }
}
