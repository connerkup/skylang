//! Zero-dependency, Wasm-safe Forge (`.z`) to IEEE WebAssembly 1.0 (`.wasm`) compiler.
//!
//! Matches the linear-memory ABI, helper exports (`alloc`, `reset_heap`, `load_u8`,
//! `store_u8`, `memory_pages`, `memory`), globals (`__heap_ptr`, `__fuel`), and
//! unbounded fuel trampoline of `src/skylang/clay/backend/wasm_compiler.py`.

use std::collections::BTreeMap;

const VALTYPE_I64: u8 = 0x7E;
const VALTYPE_I32: u8 = 0x7F;
const BLOCKTYPE_EMPTY: u8 = 0x40;

const OP_UNREACHABLE: u8 = 0x00;
const OP_BLOCK: u8 = 0x02;
const OP_LOOP: u8 = 0x03;
const OP_IF: u8 = 0x04;
const OP_ELSE: u8 = 0x05;
const OP_END: u8 = 0x0B;
const OP_BR: u8 = 0x0C;
const OP_BR_IF: u8 = 0x0D;
const OP_RETURN: u8 = 0x0F;
const OP_CALL: u8 = 0x10;
const OP_DROP: u8 = 0x1A;
const OP_LOCAL_GET: u8 = 0x20;
const OP_LOCAL_SET: u8 = 0x21;
const OP_GLOBAL_GET: u8 = 0x23;
const OP_GLOBAL_SET: u8 = 0x24;
const OP_I64_LOAD: u8 = 0x29;
const OP_I64_LOAD8_U: u8 = 0x31;
const OP_I64_STORE: u8 = 0x37;
const OP_I64_STORE8: u8 = 0x3C;
const OP_MEMORY_SIZE: u8 = 0x3F;
const OP_MEMORY_GROW: u8 = 0x40;
const OP_I32_CONST: u8 = 0x41;
const OP_I64_CONST: u8 = 0x42;
const OP_I32_EQZ: u8 = 0x45;
const OP_I32_EQ: u8 = 0x46;
const OP_I64_EQ: u8 = 0x51;
const OP_I64_NE: u8 = 0x52;
const OP_I64_LT_S: u8 = 0x53;
const OP_I64_GT_S: u8 = 0x55;
const OP_I64_LE_S: u8 = 0x57;
const OP_I64_GE_S: u8 = 0x59;
const OP_I64_ADD: u8 = 0x7C;
const OP_I64_SUB: u8 = 0x7D;
const OP_I64_MUL: u8 = 0x7E;
const OP_I64_DIV_S: u8 = 0x7F;
const OP_I64_REM_S: u8 = 0x81;
const OP_I32_WRAP_I64: u8 = 0xA7;
const OP_I64_EXTEND_I32_U: u8 = 0xAD;

const MEM_MIN_PAGES: u32 = 4;
const MEM_MAX_PAGES: u32 = 64;

fn encode_u32_leb128(mut val: u32, out: &mut Vec<u8>) {
    loop {
        let mut byte = (val & 0x7F) as u8;
        val >>= 7;
        if val != 0 {
            byte |= 0x80;
        }
        out.push(byte);
        if val == 0 {
            break;
        }
    }
}

fn encode_s64_leb128(mut val: i64, out: &mut Vec<u8>) {
    loop {
        let mut byte = (val & 0x7F) as u8;
        val >>= 7;
        let done = (val == 0 && (byte & 0x40) == 0) || (val == -1 && (byte & 0x40) != 0);
        if !done {
            byte |= 0x80;
        }
        out.push(byte);
        if done {
            break;
        }
    }
}

fn section(id: u8, payload: &[u8], out: &mut Vec<u8>) {
    out.push(id);
    encode_u32_leb128(payload.len() as u32, out);
    out.extend_from_slice(payload);
}

#[derive(Debug, Clone, PartialEq, Eq)]
enum Tok {
    Ident(String),
    Int(i64),
    LParen,
    RParen,
    LBrace,
    RBrace,
    LBracket,
    RBracket,
    Colon,
    Semi,
    Comma,
    Dot,
    DotDot,
    Arrow,
    Assign(String),
    Op(String),
    Eof,
}

fn tokenize(src: &str) -> Result<Vec<Tok>, String> {
    let bytes = src.as_bytes();
    let mut i = 0usize;
    let mut toks = Vec::new();
    while i < bytes.len() {
        let b = bytes[i];
        if b.is_ascii_whitespace() {
            i += 1;
            continue;
        }
        if b == b'/' && i + 1 < bytes.len() && bytes[i + 1] == b'/' {
            while i < bytes.len() && bytes[i] != b'\n' {
                i += 1;
            }
            continue;
        }
        if b == b'/' && i + 1 < bytes.len() && bytes[i + 1] == b'*' {
            i += 2;
            while i + 1 < bytes.len() && !(bytes[i] == b'*' && bytes[i + 1] == b'/') {
                i += 1;
            }
            if i + 1 >= bytes.len() {
                return Err("unterminated block comment in Forge module".to_string());
            }
            i += 2;
            continue;
        }
        if b.is_ascii_digit() {
            let start = i;
            if b == b'0' && i + 1 < bytes.len() && (bytes[i + 1] == b'x' || bytes[i + 1] == b'X') {
                i += 2;
                while i < bytes.len() && bytes[i].is_ascii_hexdigit() {
                    i += 1;
                }
                let s = &src[start + 2..i];
                let v = i64::from_str_radix(s, 16)
                    .map_err(|_| format!("invalid hex literal 0x{s}"))?;
                toks.push(Tok::Int(v));
            } else {
                while i < bytes.len() && bytes[i].is_ascii_digit() {
                    i += 1;
                }
                let s = &src[start..i];
                let v = s
                    .parse::<i64>()
                    .map_err(|_| format!("invalid integer literal {s}"))?;
                toks.push(Tok::Int(v));
            }
            continue;
        }
        if b.is_ascii_alphabetic() || b == b'_' {
            let start = i;
            while i < bytes.len() && (bytes[i].is_ascii_alphanumeric() || bytes[i] == b'_') {
                i += 1;
            }
            toks.push(Tok::Ident(src[start..i].to_string()));
            continue;
        }
        let next = if i + 1 < bytes.len() { bytes[i + 1] } else { 0 };
        match (b, next) {
            (b'.', b'.') => {
                toks.push(Tok::DotDot);
                i += 2;
            }
            (b'-', b'>') => {
                toks.push(Tok::Arrow);
                i += 2;
            }
            (b'=', b'=') => {
                toks.push(Tok::Op("==".to_string()));
                i += 2;
            }
            (b'!', b'=') => {
                toks.push(Tok::Op("!=".to_string()));
                i += 2;
            }
            (b'<', b'=') => {
                toks.push(Tok::Op("<=".to_string()));
                i += 2;
            }
            (b'>', b'=') => {
                toks.push(Tok::Op(">=".to_string()));
                i += 2;
            }
            (b'&', b'&') => {
                toks.push(Tok::Op("&&".to_string()));
                i += 2;
            }
            (b'|', b'|') => {
                toks.push(Tok::Op("||".to_string()));
                i += 2;
            }
            (b'+', b'=') => {
                toks.push(Tok::Assign("+=".to_string()));
                i += 2;
            }
            (b'-', b'=') => {
                toks.push(Tok::Assign("-=".to_string()));
                i += 2;
            }
            (b'*', b'=') => {
                toks.push(Tok::Assign("*=".to_string()));
                i += 2;
            }
            (b'/', b'=') => {
                toks.push(Tok::Assign("/=".to_string()));
                i += 2;
            }
            (b'%', b'=') => {
                toks.push(Tok::Assign("%=".to_string()));
                i += 2;
            }
            (b'(', _) => {
                toks.push(Tok::LParen);
                i += 1;
            }
            (b')', _) => {
                toks.push(Tok::RParen);
                i += 1;
            }
            (b'{', _) => {
                toks.push(Tok::LBrace);
                i += 1;
            }
            (b'}', _) => {
                toks.push(Tok::RBrace);
                i += 1;
            }
            (b'[', _) => {
                toks.push(Tok::LBracket);
                i += 1;
            }
            (b']', _) => {
                toks.push(Tok::RBracket);
                i += 1;
            }
            (b':', _) => {
                toks.push(Tok::Colon);
                i += 1;
            }
            (b';', _) => {
                toks.push(Tok::Semi);
                i += 1;
            }
            (b',', _) => {
                toks.push(Tok::Comma);
                i += 1;
            }
            (b'.', _) => {
                toks.push(Tok::Dot);
                i += 1;
            }
            (b'=', _) => {
                toks.push(Tok::Assign("=".to_string()));
                i += 1;
            }
            (b'+', _) | (b'-', _) | (b'*', _) | (b'/', _) | (b'%', _) | (b'<', _) | (b'>', _)
            | (b'!', _) => {
                toks.push(Tok::Op((b as char).to_string()));
                i += 1;
            }
            other => {
                return Err(format!(
                    "unexpected character '{}' in Forge module",
                    other.0 as char
                ));
            }
        }
    }
    toks.push(Tok::Eof);
    Ok(toks)
}

#[derive(Debug, Clone)]
struct ZStruct {
    name: String,
    fields: Vec<String>,
}

#[derive(Debug, Clone)]
struct ZParam {
    name: String,
    type_name: String,
}

#[derive(Debug, Clone)]
struct ZFn {
    name: String,
    is_public: bool,
    is_unbounded: bool,
    fuel: i64,
    params: Vec<ZParam>,
    body: Vec<ZStmt>,
}

#[derive(Debug, Clone)]
enum ZExpr {
    Int(i64),
    Bool(bool),
    Name(String),
    Unary(String, Box<ZExpr>),
    Binary(Box<ZExpr>, String, Box<ZExpr>),
    Call(String, Vec<ZExpr>),
    Index(Box<ZExpr>, Box<ZExpr>),
    Field(Box<ZExpr>, String),
}

#[derive(Debug, Clone)]
enum ZStmt {
    Let {
        name: String,
        type_name: Option<String>,
        value: ZExpr,
    },
    Assign {
        target: ZExpr,
        op: String,
        value: ZExpr,
    },
    If {
        cond: ZExpr,
        then_body: Vec<ZStmt>,
        else_body: Vec<ZStmt>,
    },
    While {
        cond: ZExpr,
        body: Vec<ZStmt>,
    },
    For {
        var: String,
        start: ZExpr,
        end: ZExpr,
        body: Vec<ZStmt>,
    },
    Break,
    Continue,
    Return(Option<ZExpr>),
}

struct Parser {
    toks: Vec<Tok>,
    pos: usize,
}

impl Parser {
    fn peek(&self) -> &Tok {
        self.toks.get(self.pos).unwrap_or(&Tok::Eof)
    }

    fn next(&mut self) -> Tok {
        let t = self.peek().clone();
        if self.pos < self.toks.len() {
            self.pos += 1;
        }
        t
    }

    fn eat_ident(&mut self, kw: &str) -> bool {
        if matches!(self.peek(), Tok::Ident(s) if s == kw) {
            self.pos += 1;
            true
        } else {
            false
        }
    }

    fn expect_ident(&mut self) -> Result<String, String> {
        match self.next() {
            Tok::Ident(s) => Ok(s),
            other => Err(format!("expected identifier in Forge module, got {other:?}")),
        }
    }

    fn expect(&mut self, want: &Tok) -> Result<(), String> {
        let got = self.next();
        if &got == want {
            Ok(())
        } else {
            Err(format!("expected {want:?} in Forge module, got {got:?}"))
        }
    }

    fn parse_type(&mut self) -> Result<String, String> {
        // Strip leading pointer markers (`*StructName` -> `StructName`).
        while matches!(self.peek(), Tok::Op(op) if op == "*") {
            self.pos += 1;
        }
        let mut name = self.expect_ident()?;
        if matches!(self.peek(), Tok::LParen) {
            self.pos += 1;
            while !matches!(self.peek(), Tok::RParen | Tok::Eof) {
                self.next();
            }
            self.expect(&Tok::RParen)?;
        }
        if matches!(self.peek(), Tok::Op(op) if op == "<") {
            let mut depth = 0i32;
            while !matches!(self.peek(), Tok::Eof) {
                match self.next() {
                    Tok::Op(op) if op == "<" => depth += 1,
                    Tok::Op(op) if op == ">" => {
                        depth -= 1;
                        if depth == 0 {
                            break;
                        }
                    }
                    _ => {}
                }
            }
            name.push_str("<>");
        }
        Ok(name)
    }

    fn skip_spec_expr(&mut self) {
        while !matches!(self.peek(), Tok::Eof | Tok::LBrace) {
            if matches!(self.peek(), Tok::Ident(s) if s == "requires" || s == "ensures" || s == "fuel" || s == "invariant") {
                break;
            }
            self.next();
        }
    }

    fn parse_module(&mut self) -> Result<(Vec<ZStruct>, Vec<ZFn>), String> {
        let mut structs = Vec::new();
        let mut fns = Vec::new();
        while !matches!(self.peek(), Tok::Eof) {
            if self.eat_ident("module") {
                let _ = self.expect_ident()?;
                while matches!(self.peek(), Tok::Dot) {
                    self.pos += 1;
                    let _ = self.expect_ident()?;
                }
                let _ = matches!(self.peek(), Tok::Semi).then(|| self.pos += 1);
                continue;
            }
            if self.eat_ident("struct") {
                let name = self.expect_ident()?;
                self.expect(&Tok::LBrace)?;
                let mut fields = Vec::new();
                while !matches!(self.peek(), Tok::RBrace | Tok::Eof) {
                    let fname = self.expect_ident()?;
                    self.expect(&Tok::Colon)?;
                    let _ = self.parse_type()?;
                    fields.push(fname);
                    if matches!(self.peek(), Tok::Comma | Tok::Semi) {
                        self.pos += 1;
                    }
                }
                self.expect(&Tok::RBrace)?;
                structs.push(ZStruct { name, fields });
                continue;
            }
            let is_public = self.eat_ident("pub");
            let is_unbounded = self.eat_ident("unbounded");
            if self.eat_ident("fn") {
                let name = self.expect_ident()?;
                self.expect(&Tok::LParen)?;
                let mut params = Vec::new();
                while !matches!(self.peek(), Tok::RParen | Tok::Eof) {
                    let pname = self.expect_ident()?;
                    self.expect(&Tok::Colon)?;
                    let ptype = self.parse_type()?;
                    params.push(ZParam {
                        name: pname,
                        type_name: ptype,
                    });
                    if matches!(self.peek(), Tok::Comma) {
                        self.pos += 1;
                    }
                }
                self.expect(&Tok::RParen)?;
                if matches!(self.peek(), Tok::Arrow) {
                    self.pos += 1;
                    let _ = self.parse_type()?;
                }
                let mut fuel = 100_000i64;
                loop {
                    if self.eat_ident("requires") || self.eat_ident("ensures") {
                        self.skip_spec_expr();
                    } else if self.eat_ident("fuel") {
                        if let Tok::Int(n) = self.next() {
                            fuel = n;
                        } else {
                            return Err("expected integer fuel limit".to_string());
                        }
                    } else {
                        break;
                    }
                }
                let body = self.parse_block()?;
                fns.push(ZFn {
                    name,
                    is_public,
                    is_unbounded,
                    fuel,
                    params,
                    body,
                });
                continue;
            }
            return Err(format!("unexpected top-level token in Forge module: {:?}", self.peek()));
        }
        if fns.is_empty() {
            return Err("Forge module defines no functions".to_string());
        }
        Ok((structs, fns))
    }

    fn parse_block(&mut self) -> Result<Vec<ZStmt>, String> {
        self.expect(&Tok::LBrace)?;
        let mut stmts = Vec::new();
        while !matches!(self.peek(), Tok::RBrace | Tok::Eof) {
            stmts.push(self.parse_stmt()?);
        }
        self.expect(&Tok::RBrace)?;
        Ok(stmts)
    }

    fn parse_stmt(&mut self) -> Result<ZStmt, String> {
        if self.eat_ident("let") {
            let _is_mut = self.eat_ident("mut");
            let name = self.expect_ident()?;
            let type_name = if matches!(self.peek(), Tok::Colon) {
                self.pos += 1;
                Some(self.parse_type()?)
            } else {
                None
            };
            if !matches!(self.peek(), Tok::Assign(op) if op == "=") {
                return Err(format!("expected '=' in let statement, got {:?}", self.peek()));
            }
            self.pos += 1;
            let value = self.parse_expr()?;
            if matches!(self.peek(), Tok::Semi) {
                self.pos += 1;
            }
            return Ok(ZStmt::Let {
                name,
                type_name,
                value,
            });
        }
        if self.eat_ident("if") {
            let cond = self.parse_expr()?;
            let then_body = self.parse_block()?;
            let else_body = if self.eat_ident("else") {
                if matches!(self.peek(), Tok::Ident(s) if s == "if") {
                    vec![self.parse_stmt()?]
                } else {
                    self.parse_block()?
                }
            } else {
                Vec::new()
            };
            return Ok(ZStmt::If {
                cond,
                then_body,
                else_body,
            });
        }
        if self.eat_ident("while") {
            let cond = self.parse_expr()?;
            while self.eat_ident("invariant") {
                self.skip_spec_expr();
            }
            let body = self.parse_block()?;
            return Ok(ZStmt::While { cond, body });
        }
        if self.eat_ident("for") {
            let var = self.expect_ident()?;
            if !self.eat_ident("in") {
                return Err("expected 'in' in Forge for loop".to_string());
            }
            let start = self.parse_expr()?;
            self.expect(&Tok::DotDot)?;
            let end = self.parse_expr()?;
            while self.eat_ident("invariant") {
                self.skip_spec_expr();
            }
            let body = self.parse_block()?;
            return Ok(ZStmt::For {
                var,
                start,
                end,
                body,
            });
        }
        if self.eat_ident("break") {
            if matches!(self.peek(), Tok::Semi) {
                self.pos += 1;
            }
            return Ok(ZStmt::Break);
        }
        if self.eat_ident("continue") {
            if matches!(self.peek(), Tok::Semi) {
                self.pos += 1;
            }
            return Ok(ZStmt::Continue);
        }
        if self.eat_ident("return") {
            let val = if matches!(self.peek(), Tok::Semi | Tok::RBrace) {
                None
            } else {
                Some(self.parse_expr()?)
            };
            if matches!(self.peek(), Tok::Semi) {
                self.pos += 1;
            }
            return Ok(ZStmt::Return(val));
        }
        let target = self.parse_expr()?;
        if let Tok::Assign(op) = self.next() {
            let value = self.parse_expr()?;
            if matches!(self.peek(), Tok::Semi) {
                self.pos += 1;
            }
            Ok(ZStmt::Assign { target, op, value })
        } else {
            Err(format!("expected assignment operator after {target:?} in Forge module"))
        }
    }

    fn parse_expr(&mut self) -> Result<ZExpr, String> {
        self.parse_or()
    }

    fn parse_or(&mut self) -> Result<ZExpr, String> {
        let mut left = self.parse_and()?;
        while matches!(self.peek(), Tok::Op(op) if op == "||") {
            self.pos += 1;
            let right = self.parse_and()?;
            left = ZExpr::Binary(Box::new(left), "||".to_string(), Box::new(right));
        }
        Ok(left)
    }

    fn parse_and(&mut self) -> Result<ZExpr, String> {
        let mut left = self.parse_eq()?;
        while matches!(self.peek(), Tok::Op(op) if op == "&&") {
            self.pos += 1;
            let right = self.parse_eq()?;
            left = ZExpr::Binary(Box::new(left), "&&".to_string(), Box::new(right));
        }
        Ok(left)
    }

    fn parse_eq(&mut self) -> Result<ZExpr, String> {
        let mut left = self.parse_cmp()?;
        while matches!(self.peek(), Tok::Op(op) if op == "==" || op == "!=") {
            let Tok::Op(op) = self.next() else { unreachable!() };
            let right = self.parse_cmp()?;
            left = ZExpr::Binary(Box::new(left), op, Box::new(right));
        }
        Ok(left)
    }

    fn parse_cmp(&mut self) -> Result<ZExpr, String> {
        let mut left = self.parse_add()?;
        while matches!(self.peek(), Tok::Op(op) if matches!(op.as_str(), "<" | "<=" | ">" | ">=")) {
            let Tok::Op(op) = self.next() else { unreachable!() };
            let right = self.parse_add()?;
            left = ZExpr::Binary(Box::new(left), op, Box::new(right));
        }
        Ok(left)
    }

    fn parse_add(&mut self) -> Result<ZExpr, String> {
        let mut left = self.parse_mul()?;
        while matches!(self.peek(), Tok::Op(op) if op == "+" || op == "-") {
            let Tok::Op(op) = self.next() else { unreachable!() };
            let right = self.parse_mul()?;
            left = ZExpr::Binary(Box::new(left), op, Box::new(right));
        }
        Ok(left)
    }

    fn parse_mul(&mut self) -> Result<ZExpr, String> {
        let mut left = self.parse_unary()?;
        while matches!(self.peek(), Tok::Op(op) if matches!(op.as_str(), "*" | "/" | "%")) {
            let Tok::Op(op) = self.next() else { unreachable!() };
            let right = self.parse_unary()?;
            left = ZExpr::Binary(Box::new(left), op, Box::new(right));
        }
        Ok(left)
    }

    fn parse_unary(&mut self) -> Result<ZExpr, String> {
        if matches!(self.peek(), Tok::Op(op) if op == "-" || op == "!") {
            let Tok::Op(op) = self.next() else { unreachable!() };
            let operand = self.parse_unary()?;
            return Ok(ZExpr::Unary(op, Box::new(operand)));
        }
        self.parse_postfix()
    }

    fn parse_postfix(&mut self) -> Result<ZExpr, String> {
        let mut expr = match self.next() {
            Tok::Int(n) => ZExpr::Int(n),
            Tok::Ident(s) if s == "true" => ZExpr::Bool(true),
            Tok::Ident(s) if s == "false" => ZExpr::Bool(false),
            Tok::Ident(s) => {
                if matches!(self.peek(), Tok::LParen) {
                    self.pos += 1;
                    let mut args = Vec::new();
                    while !matches!(self.peek(), Tok::RParen | Tok::Eof) {
                        args.push(self.parse_expr()?);
                        if matches!(self.peek(), Tok::Comma) {
                            self.pos += 1;
                        }
                    }
                    self.expect(&Tok::RParen)?;
                    ZExpr::Call(s, args)
                } else {
                    ZExpr::Name(s)
                }
            }
            Tok::LParen => {
                let inner = self.parse_expr()?;
                self.expect(&Tok::RParen)?;
                inner
            }
            other => return Err(format!("unexpected token in Forge expression: {other:?}")),
        };
        loop {
            match self.peek() {
                Tok::LBracket => {
                    self.pos += 1;
                    let idx = self.parse_expr()?;
                    self.expect(&Tok::RBracket)?;
                    expr = ZExpr::Index(Box::new(expr), Box::new(idx));
                }
                Tok::Dot => {
                    self.pos += 1;
                    let fld = self.expect_ident()?;
                    expr = ZExpr::Field(Box::new(expr), fld);
                }
                _ => break,
            }
        }
        Ok(expr)
    }
}

fn compile_unbounded_trampoline(arity: usize, fuel: i64, body_idx: u32) -> Vec<u8> {
    let mut code = Vec::new();
    code.push(OP_I64_CONST);
    encode_s64_leb128(fuel, &mut code);
    code.push(OP_GLOBAL_SET);
    encode_u32_leb128(1, &mut code);
    for i in 0..arity {
        code.push(OP_LOCAL_GET);
        encode_u32_leb128(i as u32, &mut code);
    }
    code.push(OP_CALL);
    encode_u32_leb128(body_idx, &mut code);
    code.push(OP_END);
    let mut out = Vec::new();
    encode_u32_leb128(0, &mut out);
    out.extend_from_slice(&code);
    out
}

fn compile_alloc_helper() -> Vec<u8> {
    let mut code = Vec::new();
    // if n_bytes < 0 -> unreachable
    code.extend_from_slice(&[OP_LOCAL_GET, 0, OP_I64_CONST]);
    encode_s64_leb128(0, &mut code);
    code.extend_from_slice(&[OP_I64_LT_S, OP_IF, BLOCKTYPE_EMPTY, OP_UNREACHABLE, OP_END]);
    // ptr = __heap_ptr
    code.extend_from_slice(&[OP_GLOBAL_GET, 0, OP_LOCAL_SET, 1]);
    // next_ptr = ptr + ((n_bytes + 7) / 8) * 8
    code.extend_from_slice(&[OP_LOCAL_GET, 1, OP_LOCAL_GET, 0, OP_I64_CONST]);
    encode_s64_leb128(7, &mut code);
    code.extend_from_slice(&[OP_I64_ADD, OP_I64_CONST]);
    encode_s64_leb128(8, &mut code);
    code.extend_from_slice(&[OP_I64_DIV_S, OP_I64_CONST]);
    encode_s64_leb128(8, &mut code);
    code.extend_from_slice(&[OP_I64_MUL, OP_I64_ADD, OP_LOCAL_SET, 2]);
    // cur_bytes = (memory.size 0 as i64) * 65536
    code.extend_from_slice(&[OP_MEMORY_SIZE, 0x00, OP_I64_EXTEND_I32_U, OP_I64_CONST]);
    encode_s64_leb128(65536, &mut code);
    code.extend_from_slice(&[OP_I64_MUL, OP_LOCAL_SET, 3]);
    // if next_ptr > cur_bytes: grow
    code.extend_from_slice(&[OP_LOCAL_GET, 2, OP_LOCAL_GET, 3, OP_I64_GT_S, OP_IF, BLOCKTYPE_EMPTY]);
    code.extend_from_slice(&[OP_LOCAL_GET, 2, OP_LOCAL_GET, 3, OP_I64_SUB, OP_I64_CONST]);
    encode_s64_leb128(65535, &mut code);
    code.extend_from_slice(&[OP_I64_ADD, OP_I64_CONST]);
    encode_s64_leb128(65536, &mut code);
    code.extend_from_slice(&[OP_I64_DIV_S, OP_I32_WRAP_I64, OP_MEMORY_GROW, 0x00]);
    code.extend_from_slice(&[OP_I32_CONST, 0x7F, OP_I32_EQ, OP_IF, BLOCKTYPE_EMPTY, OP_UNREACHABLE, OP_END]);
    code.push(OP_END);
    code.extend_from_slice(&[OP_LOCAL_GET, 2, OP_GLOBAL_SET, 0, OP_LOCAL_GET, 1, OP_END]);
    let mut out = Vec::new();
    encode_u32_leb128(1, &mut out);
    encode_u32_leb128(3, &mut out);
    out.push(VALTYPE_I64);
    out.extend_from_slice(&code);
    out
}

fn compile_reset_heap_helper() -> Vec<u8> {
    let mut code = Vec::new();
    code.push(OP_I64_CONST);
    encode_s64_leb128(1024, &mut code);
    code.extend_from_slice(&[OP_GLOBAL_SET, 0, OP_I64_CONST]);
    encode_s64_leb128(1024, &mut code);
    code.push(OP_END);
    let mut out = vec![0];
    out.extend_from_slice(&code);
    out
}

fn compile_mem_load_helper() -> Vec<u8> {
    let mut code = Vec::new();
    code.extend_from_slice(&[OP_LOCAL_GET, 0, OP_I64_CONST]);
    encode_s64_leb128(0, &mut code);
    code.extend_from_slice(&[OP_I64_LT_S, OP_IF, BLOCKTYPE_EMPTY, OP_UNREACHABLE, OP_END]);
    code.extend_from_slice(&[OP_LOCAL_GET, 0, OP_MEMORY_SIZE, 0x00, OP_I64_EXTEND_I32_U, OP_I64_CONST]);
    encode_s64_leb128(65536, &mut code);
    code.extend_from_slice(&[OP_I64_MUL, OP_I64_CONST]);
    encode_s64_leb128(8, &mut code);
    code.extend_from_slice(&[OP_I64_SUB, OP_I64_GT_S, OP_IF, BLOCKTYPE_EMPTY, OP_UNREACHABLE, OP_END]);
    code.extend_from_slice(&[OP_LOCAL_GET, 0, OP_I32_WRAP_I64, OP_I64_LOAD, 0x03, 0x00, OP_END]);
    let mut out = vec![0];
    out.extend_from_slice(&code);
    out
}

fn compile_mem_store_helper() -> Vec<u8> {
    let mut code = Vec::new();
    code.extend_from_slice(&[OP_LOCAL_GET, 0, OP_I64_CONST]);
    encode_s64_leb128(0, &mut code);
    code.extend_from_slice(&[OP_I64_LT_S, OP_IF, BLOCKTYPE_EMPTY, OP_UNREACHABLE, OP_END]);
    code.extend_from_slice(&[OP_LOCAL_GET, 0, OP_MEMORY_SIZE, 0x00, OP_I64_EXTEND_I32_U, OP_I64_CONST]);
    encode_s64_leb128(65536, &mut code);
    code.extend_from_slice(&[OP_I64_MUL, OP_I64_CONST]);
    encode_s64_leb128(8, &mut code);
    code.extend_from_slice(&[OP_I64_SUB, OP_I64_GT_S, OP_IF, BLOCKTYPE_EMPTY, OP_UNREACHABLE, OP_END]);
    code.extend_from_slice(&[OP_LOCAL_GET, 0, OP_I32_WRAP_I64, OP_LOCAL_GET, 1, OP_I64_STORE, 0x03, 0x00]);
    code.extend_from_slice(&[OP_I64_CONST, 0, OP_END]);
    let mut out = vec![0];
    out.extend_from_slice(&code);
    out
}

fn compile_mem_load_u8_helper() -> Vec<u8> {
    let mut code = Vec::new();
    code.extend_from_slice(&[OP_LOCAL_GET, 0, OP_I64_CONST]);
    encode_s64_leb128(0, &mut code);
    code.extend_from_slice(&[OP_I64_LT_S, OP_IF, BLOCKTYPE_EMPTY, OP_UNREACHABLE, OP_END]);
    code.extend_from_slice(&[OP_LOCAL_GET, 0, OP_MEMORY_SIZE, 0x00, OP_I64_EXTEND_I32_U, OP_I64_CONST]);
    encode_s64_leb128(65536, &mut code);
    code.extend_from_slice(&[OP_I64_MUL, OP_I64_GE_S, OP_IF, BLOCKTYPE_EMPTY, OP_UNREACHABLE, OP_END]);
    code.extend_from_slice(&[OP_LOCAL_GET, 0, OP_I32_WRAP_I64, OP_I64_LOAD8_U, 0x00, 0x00, OP_END]);
    let mut out = vec![0];
    out.extend_from_slice(&code);
    out
}

fn compile_mem_store_u8_helper() -> Vec<u8> {
    let mut code = Vec::new();
    code.extend_from_slice(&[OP_LOCAL_GET, 0, OP_I64_CONST]);
    encode_s64_leb128(0, &mut code);
    code.extend_from_slice(&[OP_I64_LT_S, OP_IF, BLOCKTYPE_EMPTY, OP_UNREACHABLE, OP_END]);
    code.extend_from_slice(&[OP_LOCAL_GET, 0, OP_MEMORY_SIZE, 0x00, OP_I64_EXTEND_I32_U, OP_I64_CONST]);
    encode_s64_leb128(65536, &mut code);
    code.extend_from_slice(&[OP_I64_MUL, OP_I64_GE_S, OP_IF, BLOCKTYPE_EMPTY, OP_UNREACHABLE, OP_END]);
    code.extend_from_slice(&[OP_LOCAL_GET, 0, OP_I32_WRAP_I64, OP_LOCAL_GET, 1, OP_I64_STORE8, 0x00, 0x00]);
    code.extend_from_slice(&[OP_I64_CONST, 0, OP_END]);
    let mut out = vec![0];
    out.extend_from_slice(&code);
    out
}

fn compile_memory_pages_helper() -> Vec<u8> {
    vec![0, OP_MEMORY_SIZE, 0x00, OP_I64_EXTEND_I32_U, OP_END]
}

struct FnEmitter<'a> {
    code: Vec<u8>,
    locals_map: BTreeMap<String, u32>,
    var_types: BTreeMap<String, String>,
    num_locals: u32,
    ctrl_depth: u32,
    loop_stack: Vec<(u32, u32)>,
    fn_indices: &'a BTreeMap<String, u32>,
    structs: &'a BTreeMap<String, Vec<(String, i64)>>,
    struct_strides: &'a BTreeMap<String, i64>,
    unbounded: bool,
}

impl<'a> FnEmitter<'a> {
    fn local_idx(&mut self, name: &str) -> u32 {
        if let Some(&idx) = self.locals_map.get(name) {
            return idx;
        }
        let idx = self.num_locals;
        self.locals_map.insert(name.to_string(), idx);
        self.num_locals += 1;
        idx
    }

    fn emit_fuel_tick(&mut self) {
        if !self.unbounded {
            return;
        }
        self.code.extend_from_slice(&[OP_GLOBAL_GET, 1, OP_I64_CONST]);
        encode_s64_leb128(1, &mut self.code);
        self.code.extend_from_slice(&[OP_I64_SUB, OP_GLOBAL_SET, 1, OP_GLOBAL_GET, 1, OP_I64_CONST]);
        encode_s64_leb128(0, &mut self.code);
        self.code.extend_from_slice(&[OP_I64_LE_S, OP_IF, BLOCKTYPE_EMPTY, OP_UNREACHABLE, OP_END]);
    }

    fn resolve_addr(&mut self, expr: &ZExpr) -> Result<(), String> {
        match expr {
            ZExpr::Index(target, index) => {
                self.emit_i64(target)?;
                self.emit_i64(index)?;
                let mut stride = 8i64;
                if let ZExpr::Name(n) = target.as_ref() {
                    if let Some(tn) = self.var_types.get(n) {
                        if let Some(&s) = self.struct_strides.get(tn) {
                            stride = s;
                        }
                    }
                }
                self.code.push(OP_I64_CONST);
                encode_s64_leb128(stride, &mut self.code);
                self.code.push(OP_I64_MUL);
                self.code.push(OP_I64_ADD);
                Ok(())
            }
            ZExpr::Field(target, field) => {
                let mut field_offset = None;
                let base_name = match target.as_ref() {
                    ZExpr::Index(arr, _) => match arr.as_ref() {
                        ZExpr::Name(n) => Some(n.as_str()),
                        _ => None,
                    },
                    ZExpr::Name(n) => Some(n.as_str()),
                    _ => None,
                };
                if let Some(bn) = base_name {
                    if let Some(tn) = self.var_types.get(bn) {
                        if let Some(layout) = self.structs.get(tn) {
                            for (fname, off) in layout {
                                if fname == field {
                                    field_offset = Some(*off);
                                    break;
                                }
                            }
                        }
                    }
                }
                let Some(off) = field_offset else {
                    return Err(format!("cannot resolve struct offset for .{field}"));
                };
                if matches!(target.as_ref(), ZExpr::Index(_, _)) {
                    self.resolve_addr(target)?;
                } else {
                    self.emit_i64(target)?;
                }
                self.code.push(OP_I64_CONST);
                encode_s64_leb128(off, &mut self.code);
                self.code.push(OP_I64_ADD);
                Ok(())
            }
            other => Err(format!("cannot take memory address of {other:?}")),
        }
    }

    fn is_cond_op(op: &str) -> bool {
        matches!(op, "==" | "!=" | "<" | "<=" | ">" | ">=" | "&&" | "||")
    }

    fn emit_cond(&mut self, expr: &ZExpr) -> Result<(), String> {
        match expr {
            ZExpr::Bool(b) => {
                self.code.push(OP_I32_CONST);
                encode_s64_leb128(if *b { 1 } else { 0 }, &mut self.code);
                Ok(())
            }
            ZExpr::Unary(op, inner) if op == "!" => {
                self.emit_cond(inner)?;
                self.code.push(OP_I32_EQZ);
                Ok(())
            }
            ZExpr::Binary(l, op, r) if Self::is_cond_op(op) => {
                if op == "&&" {
                    self.emit_cond(l)?;
                    self.code.extend_from_slice(&[OP_IF, VALTYPE_I32]);
                    self.emit_cond(r)?;
                    self.code.extend_from_slice(&[OP_ELSE, OP_I32_CONST, 0, OP_END]);
                    return Ok(());
                }
                if op == "||" {
                    self.emit_cond(l)?;
                    self.code.extend_from_slice(&[OP_IF, VALTYPE_I32, OP_I32_CONST, 1, OP_ELSE]);
                    self.emit_cond(r)?;
                    self.code.push(OP_END);
                    return Ok(());
                }
                self.emit_i64(l)?;
                self.emit_i64(r)?;
                let opc = match op.as_str() {
                    "==" => OP_I64_EQ,
                    "!=" => OP_I64_NE,
                    "<" => OP_I64_LT_S,
                    "<=" => OP_I64_LE_S,
                    ">" => OP_I64_GT_S,
                    ">=" => OP_I64_GE_S,
                    _ => unreachable!(),
                };
                self.code.push(opc);
                Ok(())
            }
            other => {
                self.emit_i64(other)?;
                self.code.push(OP_I64_CONST);
                encode_s64_leb128(0, &mut self.code);
                self.code.push(OP_I64_NE);
                Ok(())
            }
        }
    }

    fn emit_i64(&mut self, expr: &ZExpr) -> Result<(), String> {
        match expr {
            ZExpr::Int(n) => {
                self.code.push(OP_I64_CONST);
                encode_s64_leb128(*n, &mut self.code);
                Ok(())
            }
            ZExpr::Bool(b) => {
                self.code.push(OP_I64_CONST);
                encode_s64_leb128(if *b { 1 } else { 0 }, &mut self.code);
                Ok(())
            }
            ZExpr::Name(n) => {
                let idx = self.local_idx(n);
                self.code.push(OP_LOCAL_GET);
                encode_u32_leb128(idx, &mut self.code);
                Ok(())
            }
            ZExpr::Unary(op, inner) => match op.as_str() {
                "-" => {
                    self.code.push(OP_I64_CONST);
                    encode_s64_leb128(0, &mut self.code);
                    self.emit_i64(inner)?;
                    self.code.push(OP_I64_SUB);
                    Ok(())
                }
                "!" => {
                    self.emit_cond(expr)?;
                    self.code.push(OP_I64_EXTEND_I32_U);
                    Ok(())
                }
                other => Err(format!("unsupported Forge Wasm unary op {other}")),
            },
            ZExpr::Binary(l, op, r) => {
                if Self::is_cond_op(op) {
                    self.emit_cond(expr)?;
                    self.code.push(OP_I64_EXTEND_I32_U);
                    return Ok(());
                }
                self.emit_i64(l)?;
                self.emit_i64(r)?;
                let opc = match op.as_str() {
                    "+" => OP_I64_ADD,
                    "-" => OP_I64_SUB,
                    "*" => OP_I64_MUL,
                    "/" => OP_I64_DIV_S,
                    "%" => OP_I64_REM_S,
                    other => return Err(format!("unsupported Forge Wasm binary op {other}")),
                };
                self.code.push(opc);
                Ok(())
            }
            ZExpr::Index(_, _) | ZExpr::Field(_, _) => {
                self.resolve_addr(expr)?;
                let idx = self.fn_indices["mem_load"];
                self.code.push(OP_CALL);
                encode_u32_leb128(idx, &mut self.code);
                Ok(())
            }
            ZExpr::Call(name, args) => {
                let Some(&fidx) = self.fn_indices.get(name) else {
                    return Err(format!("unknown Forge Wasm callee '{name}'"));
                };
                if name == "mem_alloc" {
                    let count = args.first().ok_or_else(|| "mem_alloc requires 1 arg".to_string())?;
                    self.emit_i64(count)?;
                    self.code.push(OP_I64_CONST);
                    encode_s64_leb128(8, &mut self.code);
                    self.code.push(OP_I64_MUL);
                    self.code.push(OP_CALL);
                    encode_u32_leb128(self.fn_indices["alloc"], &mut self.code);
                    return Ok(());
                }
                for a in args {
                    self.emit_i64(a)?;
                }
                self.code.push(OP_CALL);
                encode_u32_leb128(fidx, &mut self.code);
                Ok(())
            }
        }
    }

    fn emit_stmt(&mut self, stmt: &ZStmt) -> Result<(), String> {
        match stmt {
            ZStmt::Let {
                name,
                type_name,
                value,
            } => {
                if let Some(tn) = type_name {
                    self.var_types.insert(name.clone(), tn.clone());
                }
                self.emit_i64(value)?;
                let idx = self.local_idx(name);
                self.code.push(OP_LOCAL_SET);
                encode_u32_leb128(idx, &mut self.code);
                Ok(())
            }
            ZStmt::Assign { target, op, value } => match target {
                ZExpr::Index(_, _) | ZExpr::Field(_, _) => {
                    let tmp_name = format!("__addr_{}", self.num_locals);
                    let addr_tmp = self.local_idx(&tmp_name);
                    self.resolve_addr(target)?;
                    self.code.push(OP_LOCAL_SET);
                    encode_u32_leb128(addr_tmp, &mut self.code);
                    self.code.push(OP_LOCAL_GET);
                    encode_u32_leb128(addr_tmp, &mut self.code);
                    if op == "=" {
                        self.emit_i64(value)?;
                    } else {
                        self.code.push(OP_LOCAL_GET);
                        encode_u32_leb128(addr_tmp, &mut self.code);
                        self.code.push(OP_CALL);
                        encode_u32_leb128(self.fn_indices["mem_load"], &mut self.code);
                        self.emit_i64(value)?;
                        let opc = match op.as_str() {
                            "+=" => OP_I64_ADD,
                            "-=" => OP_I64_SUB,
                            "*=" => OP_I64_MUL,
                            "/=" => OP_I64_DIV_S,
                            "%=" => OP_I64_REM_S,
                            other => return Err(format!("unsupported assign op {other}")),
                        };
                        self.code.push(opc);
                    }
                    self.code.push(OP_CALL);
                    encode_u32_leb128(self.fn_indices["mem_store"], &mut self.code);
                    self.code.push(OP_DROP);
                    Ok(())
                }
                ZExpr::Name(n) => {
                    let idx = self.local_idx(n);
                    if op == "=" {
                        self.emit_i64(value)?;
                    } else {
                        let bin = op.trim_end_matches('=').to_string();
                        let rhs = ZExpr::Binary(Box::new(ZExpr::Name(n.clone())), bin, Box::new(value.clone()));
                        self.emit_i64(&rhs)?;
                    }
                    self.code.push(OP_LOCAL_SET);
                    encode_u32_leb128(idx, &mut self.code);
                    Ok(())
                }
                other => Err(format!("invalid Forge Wasm assignment target {other:?}")),
            },
            ZStmt::If {
                cond,
                then_body,
                else_body,
            } => {
                self.emit_cond(cond)?;
                self.code.extend_from_slice(&[OP_IF, BLOCKTYPE_EMPTY]);
                self.ctrl_depth += 1;
                for s in then_body {
                    self.emit_stmt(s)?;
                }
                if !else_body.is_empty() {
                    self.code.push(OP_ELSE);
                    for s in else_body {
                        self.emit_stmt(s)?;
                    }
                }
                self.code.push(OP_END);
                self.ctrl_depth -= 1;
                Ok(())
            }
            ZStmt::While { cond, body } => {
                self.code.extend_from_slice(&[OP_BLOCK, BLOCKTYPE_EMPTY]);
                self.ctrl_depth += 1;
                let break_depth = self.ctrl_depth;
                self.code.extend_from_slice(&[OP_LOOP, BLOCKTYPE_EMPTY]);
                self.ctrl_depth += 1;
                let continue_depth = self.ctrl_depth;
                self.emit_cond(cond)?;
                self.code.extend_from_slice(&[OP_I32_EQZ, OP_BR_IF]);
                encode_u32_leb128(self.ctrl_depth - break_depth, &mut self.code);
                self.emit_fuel_tick();
                self.loop_stack.push((break_depth, continue_depth));
                for s in body {
                    self.emit_stmt(s)?;
                }
                self.loop_stack.pop();
                self.code.push(OP_BR);
                encode_u32_leb128(self.ctrl_depth - continue_depth, &mut self.code);
                self.code.push(OP_END);
                self.ctrl_depth -= 1;
                self.code.push(OP_END);
                self.ctrl_depth -= 1;
                Ok(())
            }
            ZStmt::For {
                var,
                start,
                end,
                body,
            } => {
                let idx = self.local_idx(var);
                let end_name = format!("__end_{var}_{}", self.num_locals);
                let end_tmp = self.local_idx(&end_name);
                self.emit_i64(start)?;
                self.code.push(OP_LOCAL_SET);
                encode_u32_leb128(idx, &mut self.code);
                self.emit_i64(end)?;
                self.code.push(OP_LOCAL_SET);
                encode_u32_leb128(end_tmp, &mut self.code);
                self.code.extend_from_slice(&[OP_BLOCK, BLOCKTYPE_EMPTY]);
                self.ctrl_depth += 1;
                let break_depth = self.ctrl_depth;
                self.code.extend_from_slice(&[OP_LOOP, BLOCKTYPE_EMPTY]);
                self.ctrl_depth += 1;
                let loop_depth = self.ctrl_depth;
                self.code.push(OP_LOCAL_GET);
                encode_u32_leb128(idx, &mut self.code);
                self.code.push(OP_LOCAL_GET);
                encode_u32_leb128(end_tmp, &mut self.code);
                self.code.extend_from_slice(&[OP_I64_GE_S, OP_BR_IF]);
                encode_u32_leb128(self.ctrl_depth - break_depth, &mut self.code);
                self.emit_fuel_tick();
                self.code.extend_from_slice(&[OP_BLOCK, BLOCKTYPE_EMPTY]);
                self.ctrl_depth += 1;
                let cont_block_depth = self.ctrl_depth;
                self.loop_stack.push((break_depth, cont_block_depth));
                for s in body {
                    self.emit_stmt(s)?;
                }
                self.loop_stack.pop();
                self.code.push(OP_END);
                self.ctrl_depth -= 1;
                self.code.push(OP_LOCAL_GET);
                encode_u32_leb128(idx, &mut self.code);
                self.code.push(OP_I64_CONST);
                encode_s64_leb128(1, &mut self.code);
                self.code.push(OP_I64_ADD);
                self.code.push(OP_LOCAL_SET);
                encode_u32_leb128(idx, &mut self.code);
                self.code.push(OP_BR);
                encode_u32_leb128(self.ctrl_depth - loop_depth, &mut self.code);
                self.code.push(OP_END);
                self.ctrl_depth -= 1;
                self.code.push(OP_END);
                self.ctrl_depth -= 1;
                Ok(())
            }
            ZStmt::Break => {
                let Some(&(bd, _)) = self.loop_stack.last() else {
                    return Err("break outside loop in Forge module".to_string());
                };
                self.code.push(OP_BR);
                encode_u32_leb128(self.ctrl_depth - bd, &mut self.code);
                Ok(())
            }
            ZStmt::Continue => {
                let Some(&(_, cd)) = self.loop_stack.last() else {
                    return Err("continue outside loop in Forge module".to_string());
                };
                self.code.push(OP_BR);
                encode_u32_leb128(self.ctrl_depth - cd, &mut self.code);
                Ok(())
            }
            ZStmt::Return(val) => {
                if let Some(e) = val {
                    self.emit_i64(e)?;
                } else {
                    self.code.push(OP_I64_CONST);
                    encode_s64_leb128(0, &mut self.code);
                }
                self.code.push(OP_RETURN);
                Ok(())
            }
        }
    }
}

fn compile_fn(
    zfn: &ZFn,
    fn_indices: &BTreeMap<String, u32>,
    structs: &BTreeMap<String, Vec<(String, i64)>>,
    struct_strides: &BTreeMap<String, i64>,
    unbounded: bool,
) -> Result<Vec<u8>, String> {
    let mut locals_map = BTreeMap::new();
    let mut var_types = BTreeMap::new();
    for (i, p) in zfn.params.iter().enumerate() {
        locals_map.insert(p.name.clone(), i as u32);
        var_types.insert(p.name.clone(), p.type_name.clone());
    }
    let num_params = zfn.params.len() as u32;
    let mut em = FnEmitter {
        code: Vec::new(),
        locals_map,
        var_types,
        num_locals: num_params,
        ctrl_depth: 0,
        loop_stack: Vec::new(),
        fn_indices,
        structs,
        struct_strides,
        unbounded,
    };
    em.emit_fuel_tick();
    for s in &zfn.body {
        em.emit_stmt(s)?;
    }
    em.code.push(OP_I64_CONST);
    encode_s64_leb128(0, &mut em.code);
    em.code.push(OP_END);

    let extra_locals = em.num_locals - num_params;
    let mut out = Vec::new();
    if extra_locals > 0 {
        encode_u32_leb128(1, &mut out);
        encode_u32_leb128(extra_locals, &mut out);
        out.push(VALTYPE_I64);
    } else {
        encode_u32_leb128(0, &mut out);
    }
    out.extend_from_slice(&em.code);
    Ok(out)
}

/// Compile a Forge (`.z`) source module directly to a standalone IEEE WebAssembly 1.0 binary.
pub fn compile_forge_source_to_wasm(source: &str) -> Result<Vec<u8>, String> {
    let toks = tokenize(source)?;
    let mut parser = Parser { toks, pos: 0 };
    let (zstructs, fns) = parser.parse_module()?;

    let mut structs: BTreeMap<String, Vec<(String, i64)>> = BTreeMap::new();
    let mut struct_strides: BTreeMap<String, i64> = BTreeMap::new();
    for st in &zstructs {
        let layout: Vec<(String, i64)> = st
            .fields
            .iter()
            .enumerate()
            .map(|(i, f)| (f.clone(), (i as i64) * 8))
            .collect();
        let stride = (st.fields.len() as i64 * 8).max(8);
        structs.insert(st.name.clone(), layout);
        struct_strides.insert(st.name.clone(), stride);
    }

    let mut fn_indices: BTreeMap<String, u32> = BTreeMap::new();
    for (i, f) in fns.iter().enumerate() {
        fn_indices.insert(f.name.clone(), i as u32);
    }
    let mut next_idx = fns.len() as u32;
    let alloc_idx = next_idx;
    next_idx += 1;
    let reset_heap_idx = next_idx;
    next_idx += 1;
    let mem_load_idx = next_idx;
    next_idx += 1;
    let mem_store_idx = next_idx;
    next_idx += 1;
    let load_u8_idx = next_idx;
    next_idx += 1;
    let store_u8_idx = next_idx;
    next_idx += 1;
    let mem_pages_idx = next_idx;
    next_idx += 1;

    fn_indices.insert("alloc".to_string(), alloc_idx);
    fn_indices.insert("reset_heap".to_string(), reset_heap_idx);
    fn_indices.insert("mem_alloc".to_string(), alloc_idx);
    fn_indices.insert("mem_load".to_string(), mem_load_idx);
    fn_indices.insert("mem_store".to_string(), mem_store_idx);
    fn_indices.insert("load_u8".to_string(), load_u8_idx);
    fn_indices.insert("store_u8".to_string(), store_u8_idx);
    fn_indices.insert("memory_pages".to_string(), mem_pages_idx);

    let mut unbounded_body_indices: BTreeMap<String, u32> = BTreeMap::new();
    let mut call_targets = fn_indices.clone();
    for f in &fns {
        if f.is_unbounded {
            let bidx = next_idx;
            next_idx += 1;
            unbounded_body_indices.insert(f.name.clone(), bidx);
            call_targets.insert(f.name.clone(), bidx);
        }
    }

    let mut arity_to_type: BTreeMap<usize, u32> = BTreeMap::new();
    let mut types: Vec<usize> = Vec::new();
    let mut type_for = |arity: usize| -> u32 {
        if let Some(&ti) = arity_to_type.get(&arity) {
            return ti;
        }
        let ti = types.len() as u32;
        types.push(arity);
        arity_to_type.insert(arity, ti);
        ti
    };

    let mut fn_type_indices: Vec<u32> = fns.iter().map(|f| type_for(f.params.len())).collect();
    for ar in [1, 0, 1, 2, 1, 2, 0] {
        fn_type_indices.push(type_for(ar));
    }
    for f in &fns {
        if unbounded_body_indices.contains_key(&f.name) {
            fn_type_indices.push(type_for(f.params.len()));
        }
    }

    let mut bodies: Vec<Vec<u8>> = Vec::new();
    let mut extra_bodies: Vec<Vec<u8>> = Vec::new();
    for f in &fns {
        if let Some(&bidx) = unbounded_body_indices.get(&f.name) {
            bodies.push(compile_unbounded_trampoline(f.params.len(), f.fuel, bidx));
            extra_bodies.push(compile_fn(f, &call_targets, &structs, &struct_strides, true)?);
        } else {
            bodies.push(compile_fn(f, &call_targets, &structs, &struct_strides, false)?);
        }
    }
    bodies.push(compile_alloc_helper());
    bodies.push(compile_reset_heap_helper());
    bodies.push(compile_mem_load_helper());
    bodies.push(compile_mem_store_helper());
    bodies.push(compile_mem_load_u8_helper());
    bodies.push(compile_mem_store_u8_helper());
    bodies.push(compile_memory_pages_helper());
    bodies.extend(extra_bodies);

    let mut wasm = vec![0x00, b'a', b's', b'm', 0x01, 0x00, 0x00, 0x00];

    let mut type_payload = Vec::new();
    encode_u32_leb128(types.len() as u32, &mut type_payload);
    for arity in types {
        type_payload.push(0x60);
        encode_u32_leb128(arity as u32, &mut type_payload);
        for _ in 0..arity {
            type_payload.push(VALTYPE_I64);
        }
        encode_u32_leb128(1, &mut type_payload);
        type_payload.push(VALTYPE_I64);
    }
    section(1, &type_payload, &mut wasm);

    let mut fn_payload = Vec::new();
    encode_u32_leb128(fn_type_indices.len() as u32, &mut fn_payload);
    for ti in fn_type_indices {
        encode_u32_leb128(ti, &mut fn_payload);
    }
    section(3, &fn_payload, &mut wasm);

    let mut mem_payload = Vec::new();
    encode_u32_leb128(1, &mut mem_payload);
    mem_payload.push(0x01);
    encode_u32_leb128(MEM_MIN_PAGES, &mut mem_payload);
    encode_u32_leb128(MEM_MAX_PAGES, &mut mem_payload);
    section(5, &mem_payload, &mut wasm);

    let mut glob_payload = Vec::new();
    encode_u32_leb128(2, &mut glob_payload);
    for init_val in [1024i64, 100_000i64] {
        glob_payload.push(VALTYPE_I64);
        glob_payload.push(0x01);
        glob_payload.push(OP_I64_CONST);
        encode_s64_leb128(init_val, &mut glob_payload);
        glob_payload.push(OP_END);
    }
    section(6, &glob_payload, &mut wasm);

    let mut exports: Vec<(Vec<u8>, u8, u32)> = Vec::new();
    let any_public = fns.iter().any(|f| f.is_public);
    for (i, f) in fns.iter().enumerate() {
        if f.is_public || !any_public {
            exports.push((f.name.as_bytes().to_vec(), 0x00, i as u32));
        }
    }
    for (name, idx) in [
        ("alloc", alloc_idx),
        ("reset_heap", reset_heap_idx),
        ("load_u8", load_u8_idx),
        ("store_u8", store_u8_idx),
        ("memory_pages", mem_pages_idx),
    ] {
        exports.push((name.as_bytes().to_vec(), 0x00, idx));
    }
    exports.push((b"memory".to_vec(), 0x02, 0));

    let mut exp_payload = Vec::new();
    encode_u32_leb128(exports.len() as u32, &mut exp_payload);
    for (ename, kind, idx) in exports {
        encode_u32_leb128(ename.len() as u32, &mut exp_payload);
        exp_payload.extend_from_slice(&ename);
        exp_payload.push(kind);
        encode_u32_leb128(idx, &mut exp_payload);
    }
    section(7, &exp_payload, &mut wasm);

    let mut code_payload = Vec::new();
    encode_u32_leb128(bodies.len() as u32, &mut code_payload);
    for body in bodies {
        encode_u32_leb128(body.len() as u32, &mut code_payload);
        code_payload.extend_from_slice(&body);
    }
    section(10, &code_payload, &mut wasm);

    Ok(wasm)
}
