//! Zero-dependency Loom parser supporting both brace (`{ }`) and Pythonic indentation (`:`) syntax.

use crate::ast::{
    AbstractContractDecl, Adt, Contract, CronDecl, Def, DofSpec, Entity, ErrorDecl, Expr,
    FabricDecl, Field, FnSig, ForgeJointDecl, GuardCall, GuardDecl, ImportPatchDecl, Invariant,
    MatchArm, MigrateStmt, OutcomeRoute, Param, PatchFabric, Pattern, Policy, Principal, Program,
    QueryDecl, Record, Refinement, Relation, RetryPolicyDecl, ScreenCollection, ScreenDecl,
    ScreenHandler, ScreenRejectCase, ScreenRoute, ScreenScope, ScreenStmt, ScreenValue,
    ScreenWhenBlock, ScreenWhenItem, Seam, SeamMatchArm, SeamStmt, Span, StateTransitions, Stmt,
    Store, Stitch, Stream, SurfaceDecl, System, TransitionDecl, UniqueConstraint, Unsupported,
    ViewBlock, ViewDecl, WorkflowDecl, WorkflowStep, INVALID_SAVE_ARGUMENTS,
};

#[derive(Debug, Clone)]
pub struct ParseError {
    pub code: String,
    pub message: String,
    pub line: usize,
    pub col: usize,
}

#[derive(Debug, Clone, PartialEq, Eq)]
enum TokKind {
    Ident(String),
    Int(i128),
    /// Exact decimal literal text (`0.00`, `1.5`); never rounded through f64.
    Decimal(String),
    Str(String),
    Sym(String),
    Newline,
    Indent,
    Dedent,
    Eof,
}

#[derive(Debug, Clone)]
struct Token {
    kind: TokKind,
    line: usize,
    col: usize,
}

/// Replace `/* ... */` block comments with spaces so columns remain accurate and
/// string literals / line comments (`//`, `#`) are left untouched.
fn strip_block_comments(raw_line: &str, in_block: &mut bool) -> String {
    if !*in_block && !raw_line.contains("/*") {
        return raw_line.to_string();
    }
    let mut out = String::with_capacity(raw_line.len());
    let mut chars = raw_line.chars().peekable();
    let mut in_str = false;
    while let Some(ch) = chars.next() {
        if *in_block {
            if ch == '*' && chars.peek() == Some(&'/') {
                chars.next();
                out.push(' ');
                out.push(' ');
                *in_block = false;
            } else {
                out.push(if ch == '\t' { '\t' } else { ' ' });
            }
            continue;
        }
        if in_str {
            out.push(ch);
            if ch == '\\' {
                if let Some(esc) = chars.next() {
                    out.push(esc);
                }
            } else if ch == '"' {
                in_str = false;
            }
            continue;
        }
        if ch == '"' {
            in_str = true;
            out.push(ch);
        } else if ch == '#' {
            out.push(ch);
            out.extend(chars);
            break;
        } else if ch == '/' && chars.peek() == Some(&'/') {
            out.push(ch);
            out.extend(chars);
            break;
        } else if ch == '/' && chars.peek() == Some(&'*') {
            chars.next();
            out.push(' ');
            out.push(' ');
            *in_block = true;
        } else {
            out.push(ch);
        }
    }
    out
}

fn tokenize(source: &str) -> Result<Vec<Token>, ParseError> {
    let mut tokens = Vec::new();
    let mut indent_stack: Vec<usize> = vec![0];
    let mut brace_depth: usize = 0;
    // Open `(` / `[` count: inside them newlines and indentation are insignificant,
    // so multi-line calls and constructions lex as one logical line.
    let mut paren_depth: usize = 0;
    let mut in_block_comment = false;

    for (idx, orig_line) in source.lines().enumerate() {
        let stripped_storage = strip_block_comments(orig_line, &mut in_block_comment);
        let raw_line = stripped_storage.as_str();
        let line_no = idx + 1;
        let trimmed = raw_line.trim();
        if trimmed.is_empty() || trimmed.starts_with('#') || trimmed.starts_with("//") {
            continue;
        }

        let leading_spaces = raw_line.chars().take_while(|c| *c == ' ').count();
        if brace_depth == 0 && paren_depth == 0 {
            let cur = *indent_stack.last().unwrap();
            if leading_spaces > cur {
                indent_stack.push(leading_spaces);
                tokens.push(Token {
                    kind: TokKind::Indent,
                    line: line_no,
                    col: 1,
                });
            } else if leading_spaces < cur {
                while let Some(&top) = indent_stack.last() {
                    if top > leading_spaces {
                        indent_stack.pop();
                        tokens.push(Token {
                            kind: TokKind::Dedent,
                            line: line_no,
                            col: 1,
                        });
                    } else {
                        break;
                    }
                }
            }
        }

        let bytes = raw_line.as_bytes();
        let mut i = 0;
        while i < bytes.len() {
            let b = bytes[i];
            if b == b' ' || b == b'\t' || b == b'\r' {
                i += 1;
                continue;
            }
            if b == b'#' || (b == b'/' && i + 1 < bytes.len() && bytes[i + 1] == b'/') {
                break;
            }
            let col = i + 1;
            if b == b'"' {
                i += 1;
                let mut s = String::new();
                let mut closed = false;
                while i < bytes.len() {
                    if bytes[i] == b'\\' && i + 1 < bytes.len() {
                        s.push(bytes[i + 1] as char);
                        i += 2;
                    } else if bytes[i] == b'"' {
                        i += 1;
                        closed = true;
                        break;
                    } else {
                        let rest = &raw_line[i..];
                        let ch = rest.chars().next().unwrap();
                        s.push(ch);
                        i += ch.len_utf8();
                    }
                }
                if !closed {
                    return Err(ParseError {
                        code: "LXP001".to_string(),
                        message: "unterminated string literal".to_string(),
                        line: line_no,
                        col,
                    });
                }
                tokens.push(Token {
                    kind: TokKind::Str(s),
                    line: line_no,
                    col,
                });
                continue;
            }
            if b.is_ascii_digit() {
                let start = i;
                while i < bytes.len() && bytes[i].is_ascii_digit() {
                    i += 1;
                }
                // `1.5` is a decimal; `1..32` (range) and `x.0`-style access are not.
                if i + 1 < bytes.len() && bytes[i] == b'.' && bytes[i + 1].is_ascii_digit() {
                    i += 1;
                    while i < bytes.len() && bytes[i].is_ascii_digit() {
                        i += 1;
                    }
                    tokens.push(Token {
                        kind: TokKind::Decimal(raw_line[start..i].to_string()),
                        line: line_no,
                        col,
                    });
                    continue;
                }
                let val: i128 = raw_line[start..i].parse().map_err(|_| ParseError {
                    code: "LXP001".to_string(),
                    message: "invalid integer literal".to_string(),
                    line: line_no,
                    col,
                })?;
                tokens.push(Token {
                    kind: TokKind::Int(val),
                    line: line_no,
                    col,
                });
                continue;
            }
            if b.is_ascii_alphabetic() || b == b'_' || b == b'@' {
                let start = i;
                i += 1;
                while i < bytes.len() && (bytes[i].is_ascii_alphanumeric() || bytes[i] == b'_') {
                    i += 1;
                }
                tokens.push(Token {
                    kind: TokKind::Ident(raw_line[start..i].to_string()),
                    line: line_no,
                    col,
                });
                continue;
            }
            // Three-character operator (`==>`) must be checked before two-character ops.
            if i + 2 < bytes.len() && &bytes[i..i + 3] == b"==>" {
                tokens.push(Token {
                    kind: TokKind::Sym("==>".to_string()),
                    line: line_no,
                    col,
                });
                i += 3;
                continue;
            }
            // Two-character operators
            let two = if i + 1 < bytes.len() {
                std::str::from_utf8(&bytes[i..i + 2]).ok()
            } else {
                None
            };
            if let Some(op) = two {
                if matches!(
                    op,
                    ">=" | "<=" | "==" | "!=" | "&&" | "||" | "+=" | "-=" | "->" | "=>"
                ) {
                    tokens.push(Token {
                        kind: TokKind::Sym(op.to_string()),
                        line: line_no,
                        col,
                    });
                    i += 2;
                    continue;
                }
            }
            let ch = b as char;
            if ch == '{' {
                brace_depth += 1;
            } else if ch == '}' {
                brace_depth = brace_depth.saturating_sub(1);
            } else if ch == '(' || ch == '[' {
                paren_depth += 1;
            } else if ch == ')' || ch == ']' {
                paren_depth = paren_depth.saturating_sub(1);
            }
            tokens.push(Token {
                kind: TokKind::Sym(ch.to_string()),
                line: line_no,
                col,
            });
            i += 1;
        }
        if paren_depth == 0 {
            tokens.push(Token {
                kind: TokKind::Newline,
                line: line_no,
                col: raw_line.len() + 1,
            });
        }
    }

    while indent_stack.len() > 1 {
        indent_stack.pop();
        tokens.push(Token {
            kind: TokKind::Dedent,
            line: source.lines().count().max(1),
            col: 1,
        });
    }
    tokens.push(Token {
        kind: TokKind::Eof,
        line: source.lines().count().max(1),
        col: 1,
    });
    Ok(tokens)
}

struct Cursor {
    toks: Vec<Token>,
    pos: usize,
    unsupported: Vec<Unsupported>,
    /// `name:` labels of the most recently *completed* call's arguments. Nested calls finish
    /// first, so right after parsing a top-level call this holds that call's labels.
    last_arg_names: Vec<Option<String>>,
}

impl Cursor {
    fn peek(&self) -> &Token {
        self.toks.get(self.pos).unwrap_or_else(|| self.toks.last().unwrap())
    }

    fn next(&mut self) -> Token {
        let t = self.peek().clone();
        if !matches!(t.kind, TokKind::Eof) {
            self.pos += 1;
        }
        t
    }

    fn skip_newlines(&mut self) {
        while matches!(self.peek().kind, TokKind::Newline) {
            self.next();
        }
    }

    fn at_sym(&self, s: &str) -> bool {
        matches!(&self.peek().kind, TokKind::Sym(x) if x == s)
    }

    fn at_ident(&self, s: &str) -> bool {
        matches!(&self.peek().kind, TokKind::Ident(x) if x == s)
    }

    fn eat_sym(&mut self, s: &str) -> bool {
        if self.at_sym(s) {
            self.next();
            true
        } else {
            false
        }
    }

    fn eat_ident(&mut self, s: &str) -> bool {
        if self.at_ident(s) {
            self.next();
            true
        } else {
            false
        }
    }

    fn expect_ident(&mut self) -> Result<(String, Span), ParseError> {
        let t = self.next();
        match t.kind {
            TokKind::Ident(s) => Ok((
                s.clone(),
                Span {
                    line: t.line,
                    col: t.col,
                    end_line: t.line,
                    end_col: t.col + s.len(),
                },
            )),
            _ => Err(ParseError {
                code: "LXP001".to_string(),
                message: format!("expected identifier, got {:?}", t.kind),
                line: t.line,
                col: t.col,
            }),
        }
    }

    fn expect_sym(&mut self, s: &str) -> Result<(), ParseError> {
        if self.eat_sym(s) {
            Ok(())
        } else {
            let t = self.peek();
            Err(ParseError {
                code: "LXP001".to_string(),
                message: format!("expected {s:?}, got {:?}", t.kind),
                line: t.line,
                col: t.col,
            })
        }
    }

    fn skip_line(&mut self) {
        while !matches!(
            self.peek().kind,
            TokKind::Newline | TokKind::Dedent | TokKind::Eof
        ) && !self.at_sym("}")
        {
            self.next();
        }
        self.skip_newlines();
    }

    fn parse_block_start(&mut self) -> Result<bool, ParseError> {
        if self.eat_sym("{") {
            self.skip_newlines();
            Ok(true) // brace block
        } else if self.eat_sym(":") {
            self.skip_newlines();
            if matches!(self.peek().kind, TokKind::Indent) {
                self.next();
                Ok(false) // indent block
            } else {
                Ok(false)
            }
        } else {
            let t = self.peek();
            Err(ParseError {
                code: "LXP001".to_string(),
                message: format!("expected '{{' or ':', got {:?}", t.kind),
                line: t.line,
                col: t.col,
            })
        }
    }

    fn at_block_end(&self, brace: bool) -> bool {
        if brace {
            self.at_sym("}") || matches!(self.peek().kind, TokKind::Eof)
        } else {
            matches!(self.peek().kind, TokKind::Dedent | TokKind::Eof)
        }
    }

    fn eat_block_end(&mut self, brace: bool) -> Result<(), ParseError> {
        self.skip_newlines();
        if brace {
            self.expect_sym("}")
        } else {
            if matches!(self.peek().kind, TokKind::Dedent) {
                self.next();
            }
            Ok(())
        }
    }

    fn parse_type_name(&mut self) -> Result<String, ParseError> {
        Ok(self.parse_type_ref()?.0)
    }

    fn parse_type_ref(&mut self) -> Result<(String, Vec<String>), ParseError> {
        let (mut base, _) = self.expect_ident()?;
        if base == "ref" {
            // `ref<Entity>` is canonicalised to `Ref<Entity>`, as in the Python frontend.
            base = "Ref".to_string();
        }
        if self.eat_sym("<") {
            let mut inner = Vec::new();
            let mut collected_args = Vec::new();
            while !self.at_sym(">") && !matches!(self.peek().kind, TokKind::Eof) {
                if let TokKind::Int(i) = self.peek().kind {
                    self.next();
                    inner.push(i.to_string());
                } else {
                    let (arg, sub_args) = self.parse_type_ref()?;
                    // Python `type_optional`/`type_list`/`type_map` keep inner `(...)` args out of the formatted type name.
                    let norm = if matches!(base.as_str(), "Optional" | "List" | "Map") {
                        if base == "Optional" && !sub_args.is_empty() {
                            collected_args = sub_args;
                        }
                        arg.split('(').next().unwrap_or(&arg).to_string()
                    } else {
                        arg
                    };
                    inner.push(norm);
                }
                if !self.eat_sym(",") {
                    break;
                }
            }
            let _ = self.eat_sym(">");
            Ok((format!("{base}<{}>", inner.join(", ")), collected_args))
        } else if self.eat_sym("(") {
            let mut inner = Vec::new();
            while !self.at_sym(")") && !matches!(self.peek().kind, TokKind::Eof) {
                match self.next().kind {
                    TokKind::Ident(s) => inner.push(s),
                    TokKind::Int(i) => inner.push(i.to_string()),
                    TokKind::Sym(s) if s == "," => {}
                    _ => {}
                }
            }
            let _ = self.eat_sym(")");
            Ok((format!("{base}({})", inner.join(", ")), inner))
        } else {
            Ok((base, Vec::new()))
        }
    }

    fn parse_expr(&mut self) -> Result<Expr, ParseError> {
        if self.eat_ident("if") {
            let condition = self.parse_implies()?;
            if !self.eat_ident("then") {
                let t = self.peek();
                return Err(ParseError {
                    code: "LXP001".to_string(),
                    message: format!("expected `then` in if-expression, got {:?}", t.kind),
                    line: t.line,
                    col: t.col,
                });
            }
            let then_expr = self.parse_expr()?;
            if !self.eat_ident("else") {
                let t = self.peek();
                return Err(ParseError {
                    code: "LXP001".to_string(),
                    message: format!("expected `else` in if-expression, got {:?}", t.kind),
                    line: t.line,
                    col: t.col,
                });
            }
            let else_expr = self.parse_expr()?;
            return Ok(Expr::IfExpr {
                condition: Box::new(condition),
                then_expr: Box::new(then_expr),
                else_expr: Box::new(else_expr),
            });
        }
        self.parse_implies()
    }

    fn parse_implies(&mut self) -> Result<Expr, ParseError> {
        let left = self.parse_or()?;
        if self.eat_sym("==>") {
            let right = self.parse_implies()?;
            return Ok(Expr::Binary(Box::new(left), "==>".to_string(), Box::new(right)));
        }
        Ok(left)
    }

    fn parse_or(&mut self) -> Result<Expr, ParseError> {
        let mut left = self.parse_and()?;
        while self.at_sym("||") || self.at_ident("or") {
            let op = match self.next().kind {
                TokKind::Sym(s) => s,
                TokKind::Ident(s) => s,
                _ => unreachable!(),
            };
            let right = self.parse_and()?;
            left = Expr::Binary(Box::new(left), op, Box::new(right));
        }
        Ok(left)
    }

    fn parse_and(&mut self) -> Result<Expr, ParseError> {
        let mut left = self.parse_cmp()?;
        while self.at_sym("&&") || self.at_ident("and") {
            let op = match self.next().kind {
                TokKind::Sym(s) => s,
                TokKind::Ident(s) => s,
                _ => unreachable!(),
            };
            let right = self.parse_cmp()?;
            left = Expr::Binary(Box::new(left), op, Box::new(right));
        }
        Ok(left)
    }

    fn parse_cmp(&mut self) -> Result<Expr, ParseError> {
        let mut left = self.parse_add()?;
        while self.at_sym(">=")
            || self.at_sym("<=")
            || self.at_sym(">")
            || self.at_sym("<")
            || self.at_sym("==")
            || self.at_sym("!=")
        {
            let op = match self.next().kind {
                TokKind::Sym(s) => s,
                _ => unreachable!(),
            };
            let right = self.parse_add()?;
            left = Expr::Binary(Box::new(left), op, Box::new(right));
        }
        Ok(left)
    }

    fn parse_add(&mut self) -> Result<Expr, ParseError> {
        let mut left = self.parse_mul()?;
        while self.at_sym("+") || self.at_sym("-") {
            let op = match self.next().kind {
                TokKind::Sym(s) => s,
                _ => unreachable!(),
            };
            let right = self.parse_mul()?;
            left = Expr::Binary(Box::new(left), op, Box::new(right));
        }
        Ok(left)
    }

    fn parse_mul(&mut self) -> Result<Expr, ParseError> {
        let mut left = self.parse_unary()?;
        while self.at_sym("*") || self.at_sym("/") || self.at_sym("%") {
            let op = match self.next().kind {
                TokKind::Sym(s) => s,
                _ => unreachable!(),
            };
            let right = self.parse_unary()?;
            left = Expr::Binary(Box::new(left), op, Box::new(right));
        }
        Ok(left)
    }

    fn parse_unary(&mut self) -> Result<Expr, ParseError> {
        if self.at_sym("-") || self.at_sym("!") || self.at_ident("not") {
            let op = match self.next().kind {
                TokKind::Sym(s) => s,
                TokKind::Ident(s) => s,
                _ => unreachable!(),
            };
            let inner = self.parse_unary()?;
            return Ok(Expr::Unary(op, Box::new(inner)));
        }
        self.parse_postfix()
    }

    fn parse_call_or_quantifier(&mut self, fname: String) -> Result<Expr, ParseError> {
        if matches!(fname.as_str(), "sum" | "count") && !self.at_sym(")") {
            let save_pos = self.pos;
            let save_names = self.last_arg_names.clone();
            if let Ok(first_expr) = self.parse_expr() {
                if self.eat_ident("for") {
                    let (var, _) = self.expect_ident()?;
                    if !self.eat_ident("in") {
                        let t = self.peek();
                        return Err(ParseError {
                            code: "LXP001".to_string(),
                            message: format!("expected `in` in comprehension, got {:?}", t.kind),
                            line: t.line,
                            col: t.col,
                        });
                    }
                    let collection = self.parse_expr()?;
                    let filter = if self.eat_ident("if") {
                        Some(Box::new(self.parse_expr()?))
                    } else {
                        None
                    };
                    self.expect_sym(")")?;
                    self.last_arg_names = vec![None];
                    return Ok(Expr::Comprehension {
                        kind: fname,
                        expr: Box::new(first_expr),
                        var,
                        collection: Box::new(collection),
                        filter,
                    });
                }
            }
            self.pos = save_pos;
            self.last_arg_names = save_names;
        }
        let (args, lambdas) = self.parse_call_args_ext()?;
        if matches!(fname.as_str(), "forall" | "exists" | "sum" | "count")
            && args.len() == 2
            && lambdas.len() == 2
            && lambdas[0].is_none()
        {
            if let Some((var, body)) = &lambdas[1] {
                return Ok(Expr::Quantifier {
                    kind: fname,
                    collection: Box::new(args[0].clone()),
                    var: var.clone(),
                    body: Box::new(body.clone()),
                });
            }
        }
        Ok(Expr::Call(fname, args))
    }

    fn parse_postfix(&mut self) -> Result<Expr, ParseError> {
        let mut expr = self.parse_primary()?;
        loop {
            if self.eat_sym(".") {
                let (fld, _) = self.expect_ident()?;
                if self.eat_sym("(") {
                    let fname = format!("{}.{fld}", expr.to_source());
                    expr = self.parse_call_or_quantifier(fname)?;
                } else {
                    expr = Expr::Field(Box::new(expr), fld);
                }
            } else if self.eat_sym("[") {
                let idx = self.parse_expr()?;
                self.expect_sym("]")?;
                expr = Expr::Index(Box::new(expr), Box::new(idx));
            } else if self.eat_sym("(") {
                let fname = expr.to_source();
                expr = self.parse_call_or_quantifier(fname)?;
            } else {
                break;
            }
        }
        Ok(expr)
    }

    fn parse_call_args_ext(&mut self) -> Result<(Vec<Expr>, Vec<Option<(String, Expr)>>), ParseError> {
        let mut args = Vec::new();
        let mut names = Vec::new();
        let mut lambdas = Vec::new();
        while !self.at_sym(")") && !matches!(self.peek().kind, TokKind::Eof) {
            // Lambda argument `x => expr` (used by quantifiers and Db.where).
            if matches!(self.peek().kind, TokKind::Ident(_))
                && matches!(self.toks.get(self.pos + 1).map(|t| &t.kind), Some(TokKind::Sym(s)) if s == "=>")
            {
                let (var, _) = self.expect_ident()?;
                self.next(); // '=>'
                let body = self.parse_expr()?;
                args.push(Expr::Binary(Box::new(Expr::Name(var.clone())), "=>".to_string(), Box::new(body.clone())));
                names.push(None);
                lambdas.push(Some((var, body)));
                if !self.eat_sym(",") {
                    break;
                }
                continue;
            }
            // Named-arg prefix `name:` (construction fields); kept for Stmt::Construct.
            let mut name = None;
            if matches!(self.peek().kind, TokKind::Ident(_))
                && matches!(self.toks.get(self.pos + 1).map(|t| &t.kind), Some(TokKind::Sym(s)) if s == ":")
            {
                if let TokKind::Ident(n) = self.next().kind {
                    name = Some(n);
                }
                self.next();
            }
            args.push(self.parse_expr()?);
            names.push(name);
            lambdas.push(None);
            if !self.eat_sym(",") {
                break;
            }
        }
        self.expect_sym(")")?;
        self.last_arg_names = names;
        Ok((args, lambdas))
    }

    fn parse_dof_bound(&mut self) -> Result<DofSpec, ParseError> {
        let t = self.next();
        match t.kind {
            TokKind::Int(v) if v >= 0 => Ok(DofSpec::Bound(v as i64)),
            TokKind::Ident(s) if s == "open" => Ok(DofSpec::Open),
            other => Err(ParseError {
                code: "LXP001".to_string(),
                message: format!("dof must be a non-negative integer or 'open', got {other:?}"),
                line: t.line,
                col: t.col,
            }),
        }
    }

    fn parse_pattern(&mut self) -> Result<Pattern, ParseError> {
        let t = self.next();
        match t.kind {
            TokKind::Int(i) => Ok(Pattern::IntLit(i)),
            TokKind::Decimal(d) => Ok(Pattern::DecimalLit(d)),
            TokKind::Str(s) => Ok(Pattern::StrLit(s)),
            TokKind::Ident(s) if s == "_" => Ok(Pattern::Wildcard),
            TokKind::Ident(name) => {
                if self.eat_sym("(") {
                    let mut args = Vec::new();
                    while !self.at_sym(")") && !matches!(self.peek().kind, TokKind::Eof) {
                        args.push(self.parse_pattern()?);
                        if !self.eat_sym(",") {
                            break;
                        }
                    }
                    self.expect_sym(")")?;
                    Ok(Pattern::Constructor { name, args })
                } else {
                    Ok(Pattern::Var(name))
                }
            }
            other => Err(ParseError {
                code: "LXP001".to_string(),
                message: format!("unexpected token in match pattern: {other:?}"),
                line: t.line,
                col: t.col,
            }),
        }
    }

    fn parse_match_expr(&mut self) -> Result<Expr, ParseError> {
        let subject = self.parse_expr()?;
        self.skip_newlines();
        let brace = self.parse_block_start()?;
        let mut arms = Vec::new();
        while !self.at_block_end(brace) {
            self.skip_newlines();
            if self.at_block_end(brace) {
                break;
            }
            let atok = self.peek().clone();
            let pattern = self.parse_pattern()?;
            let guard = if self.eat_ident("if") {
                Some(self.parse_expr()?)
            } else {
                None
            };
            self.expect_sym("=>")?;
            let body = self.parse_expr()?;
            let _ = self.eat_sym(",");
            arms.push(MatchArm {
                pattern,
                guard,
                body,
                span: Self::tok_span(&atok, 1),
            });
        }
        self.eat_block_end(brace)?;
        Ok(Expr::Match {
            expr: Box::new(subject),
            arms,
        })
    }

    fn parse_patch_fabrics_block(&mut self) -> Result<Vec<PatchFabric>, ParseError> {
        self.skip_newlines();
        let brace = self.parse_block_start()?;
        let mut patches = Vec::new();
        while !self.at_block_end(brace) {
            self.skip_newlines();
            if self.at_block_end(brace) {
                break;
            }
            let (fabric, fspan) = self.expect_ident()?;
            let (code, path) = if self.eat_ident("from") {
                let pt = self.next();
                match pt.kind {
                    TokKind::Str(p) => (None, Some(p)),
                    other => {
                        return Err(ParseError {
                            code: "LXP001".to_string(),
                            message: format!("expected path string after `from` in patch `{fabric}`, got {other:?}"),
                            line: pt.line,
                            col: pt.col,
                        });
                    }
                }
            } else {
                let ct = self.next();
                match ct.kind {
                    TokKind::Str(c) => (Some(c), None),
                    other => {
                        return Err(ParseError {
                            code: "LXP001".to_string(),
                            message: format!("expected code string or `from \"path\"` in patch `{fabric}`, got {other:?}"),
                            line: ct.line,
                            col: ct.col,
                        });
                    }
                }
            };
            patches.push(PatchFabric {
                fabric,
                code,
                path,
                span: fspan,
            });
        }
        self.eat_block_end(brace)?;
        if patches.is_empty() {
            let t = self.peek();
            return Err(ParseError {
                code: "LXP001".to_string(),
                message: "patch block must declare at least one fabric implementation".to_string(),
                line: t.line,
                col: t.col,
            });
        }
        Ok(patches)
    }

    fn parse_primary(&mut self) -> Result<Expr, ParseError> {
        let t = self.next();
        match t.kind {
            TokKind::Int(i) => Ok(Expr::IntLit(i)),
            TokKind::Decimal(d) => Ok(Expr::DecimalLit(d)),
            TokKind::Str(s) => Ok(Expr::StrLit(s)),
            TokKind::Ident(s) => match s.as_str() {
                // Exactly the Python front end's literals (parser.py `name`): anything
                // else, including `null` / `None` / `True`, is an identifier.
                "true" => Ok(Expr::BoolLit(true)),
                "false" => Ok(Expr::BoolLit(false)),
                "none" => Ok(Expr::NullLit),
                "match"
                    if matches!(
                        self.peek().kind,
                        TokKind::Ident(_)
                            | TokKind::Int(_)
                            | TokKind::Decimal(_)
                            | TokKind::Str(_)
                    ) || self.at_sym("(")
                        || self.at_sym("-")
                        || self.at_sym("!") =>
                {
                    self.parse_match_expr()
                }
                "patch" if {
                    let mut look = self.pos;
                    while matches!(self.toks.get(look).map(|tok| &tok.kind), Some(TokKind::Newline)) {
                        look += 1;
                    }
                    matches!(self.toks.get(look).map(|tok| &tok.kind), Some(TokKind::Sym(sym)) if sym == "{")
                } =>
                {
                    let patches = self.parse_patch_fabrics_block()?;
                    Ok(Expr::Patch { patches })
                }
                _ => Ok(Expr::Name(s)),
            },
            TokKind::Sym(s) if s == "(" => {
                let inner = self.parse_expr()?;
                self.expect_sym(")")?;
                Ok(inner)
            }
            other => Err(ParseError {
                code: "LXP001".to_string(),
                message: format!("unexpected token in expression: {other:?}"),
                line: t.line,
                col: t.col,
            }),
        }
    }

    fn parse_program(&mut self) -> Result<Program, ParseError> {
        let mut fabrics = Vec::new();
        let mut imports = Vec::new();
        let mut systems = Vec::new();
        let mut transitions = Vec::new();
        loop {
            self.skip_newlines();
            if matches!(self.peek().kind, TokKind::Eof) {
                break;
            }
            if self.at_ident("fabrics")
                && matches!(self.toks.get(self.pos + 1).map(|t| &t.kind), Some(TokKind::Ident(_)))
            {
                self.next();
                fabrics.push(self.expect_ident()?.0);
                while self.eat_sym(",") {
                    fabrics.push(self.expect_ident()?.0);
                }
                self.skip_line();
            } else if self.eat_ident("import") {
                let t = self.next();
                if let TokKind::Str(path) = t.kind {
                    imports.push((
                        path,
                        Span {
                            line: t.line,
                            col: t.col,
                            end_line: t.line,
                            end_col: t.col + 1,
                        },
                    ));
                }
                self.skip_line();
            } else if self.at_ident("system") {
                systems.push(self.parse_system()?);
            } else if self.at_ident("transition") {
                transitions.push(self.parse_transition()?);
            } else {
                // Top-level declarations outside the native subset (e.g. `transition`).
                let before = self.pos;
                self.record_unsupported("top-level");
                self.skip_block_or_line()?;
                if self.pos == before {
                    // A stray closer (`}` / dedent) at top level: the skip leaves enclosing
                    // closers alone, so consume it here to guarantee progress.
                    self.next();
                }
            }
        }
        Ok(Program {
            fabrics,
            imports,
            systems,
            transitions,
            unsupported: std::mem::take(&mut self.unsupported),
            ergonomics_desugared: false,
        })
    }

    fn parse_system(&mut self) -> Result<System, ParseError> {
        let sys_tok = self.next(); // 'system'
        let (name, name_span) = self.expect_ident()?;
        let refines = if self.eat_ident("refines") {
            Some(self.expect_ident()?.0)
        } else {
            None
        };
        let brace = self.parse_block_start()?;
        let mut sys = System {
            name,
            refines,
            dof: None,
            dof_open: false,
            entities: Vec::new(),
            records: Vec::new(),
            adts: Vec::new(),
            refinements: Vec::new(),
            policies: Vec::new(),
            relations: Vec::new(),
            defs: Vec::new(),
            queries: Vec::new(),
            stores: Vec::new(),
            streams: Vec::new(),
            stitches: Vec::new(),
            seams: Vec::new(),
            principals: Vec::new(),
            contracts: Vec::new(),
            workflows: Vec::new(),
            screens: Vec::new(),
            views: Vec::new(),
            surfaces: Vec::new(),
            fabrics: Vec::new(),
            forges: Vec::new(),
            functions: Vec::new(),
            errors: Vec::new(),
            guards: Vec::new(),
            caller_principal: None,
            retry_policies: Vec::new(),
            crons: Vec::new(),
            abstract_contracts: Vec::new(),
            import_patches: Vec::new(),
            collapses: Vec::new(),
            span: Span {
                line: sys_tok.line,
                col: sys_tok.col,
                end_line: name_span.end_line,
                end_col: name_span.end_col,
            },
        };

        while !self.at_block_end(brace) {
            self.skip_newlines();
            if self.at_block_end(brace) {
                break;
            }
            if self.eat_ident("dof") {
                let _ = self.eat_sym(":");
                match self.parse_dof_bound()? {
                    DofSpec::Bound(v) => {
                        sys.dof = Some(v);
                        sys.dof_open = false;
                    }
                    DofSpec::Open => {
                        sys.dof = None;
                        sys.dof_open = true;
                    }
                }
                self.skip_newlines();
            } else if self.at_ident("entity") {
                sys.entities.push(self.parse_entity()?);
            } else if self.at_ident("record") {
                sys.records.push(self.parse_record()?);
            } else if self.at_ident("type") {
                sys.adts.push(self.parse_adt()?);
            } else if self.at_ident("refine") {
                let r = self.parse_refinement()?;
                sys.refinements.push(r);
            } else if self.at_ident("policy") {
                let p = self.parse_policy()?;
                sys.policies.push(p);
            } else if self.at_ident("relation") {
                let r = self.parse_relation()?;
                self.unsupported.push(Unsupported {
                    construct: format!("relation `{}` is verified only by the Python compiler", r.name),
                    span: r.span,
                });
                sys.relations.push(r);
            } else if self.at_ident("def") {
                sys.defs.push(self.parse_def()?);
            } else if self.at_ident("query") {
                sys.queries.push(self.parse_query()?);
            } else if self.at_ident("principal") {
                sys.principals.push(self.parse_principal()?);
            } else if self.at_ident("store") {
                sys.stores.push(self.parse_store()?);
            } else if self.at_ident("stream") {
                sys.streams.push(self.parse_stream()?);
            } else if self.at_ident("stitch") {
                sys.stitches.push(self.parse_stitch()?);
            } else if self.at_ident("screen") {
                sys.screens.push(self.parse_screen()?);
            } else if self.at_ident("seam") {
                let sm = self.parse_seam()?;
                self.unsupported.push(Unsupported {
                    construct: format!("seam `{}` is verified only by the Python compiler", sm.name),
                    span: sm.span,
                });
                sys.seams.push(sm);
            } else if self.at_ident("error")
                && matches!(self.toks.get(self.pos + 1).map(|t| &t.kind), Some(TokKind::Ident(_)))
            {
                let tok = self.next();
                let (ename, _) = self.expect_ident()?;
                let code = if self.eat_sym("=") {
                    let ct = self.next();
                    match ct.kind {
                        TokKind::Str(s) => s,
                        other => {
                            return Err(ParseError {
                                code: "LXP001".to_string(),
                                message: format!("expected string error code for `{ename}`, got {other:?}"),
                                line: ct.line,
                                col: ct.col,
                            });
                        }
                    }
                } else {
                    ename.clone()
                };
                self.skip_line();
                sys.errors.push(ErrorDecl {
                    name: ename,
                    code,
                    span: Self::tok_span(&tok, 5),
                });
            } else if self.at_ident("guard") {
                sys.guards.push(self.parse_guard()?);
            } else if self.at_ident("default")
                && matches!(self.toks.get(self.pos + 1).map(|t| &t.kind), Some(TokKind::Ident(s)) if s == "principal")
            {
                let tok = self.next();
                self.next(); // 'principal'
                let (pname, _) = self.expect_ident()?;
                if let Some(ref prev) = sys.caller_principal {
                    if prev != &pname {
                        return Err(ParseError {
                            code: "LXR001".to_string(),
                            message: format!("conflicting default principal declarations ('{prev}' vs '{pname}')"),
                            line: tok.line,
                            col: tok.col,
                        });
                    }
                }
                sys.caller_principal = Some(pname);
            } else if self.at_ident("retry_policy") {
                sys.retry_policies.push(self.parse_retry_policy()?);
            } else if self.at_ident("cron") {
                sys.crons.push(self.parse_cron()?);
            } else if self.at_ident("abstract")
                && matches!(self.toks.get(self.pos + 1).map(|t| &t.kind), Some(TokKind::Ident(s)) if s == "contract")
            {
                sys.abstract_contracts.push(self.parse_abstract_contract()?);
            } else if self.at_ident("import")
                && matches!(self.toks.get(self.pos + 1).map(|t| &t.kind), Some(TokKind::Ident(s)) if s == "patch")
            {
                sys.import_patches.push(self.parse_import_patch()?);
            } else if self.at_ident("collapse") {
                let tok = self.next();
                let (cname, _) = self.expect_ident()?;
                if !self.eat_ident("using") {
                    let t = self.peek();
                    return Err(ParseError {
                        code: "LXP001".to_string(),
                        message: format!("expected `using` in collapse `{cname}`, got {:?}", t.kind),
                        line: t.line,
                        col: t.col,
                    });
                }
                let (target, _) = self.expect_ident()?;
                self.skip_line();
                sys.collapses.push((cname, target, Self::tok_span(&tok, 8)));
            } else if self.at_ident("@unsafe") || self.at_ident("@override") || self.at_ident("@target") {
                let mut modifiers = Vec::new();
                while self.at_ident("@unsafe") || self.at_ident("@override") || self.at_ident("@target") {
                    let (m, _) = self.expect_ident()?;
                    if m == "@target" {
                        self.expect_sym("(")?;
                        let (tgt, _) = self.expect_ident()?;
                        self.expect_sym(")")?;
                        modifiers.push(format!("@target({tgt})"));
                    } else {
                        modifiers.push(m);
                    }
                    self.skip_newlines();
                }
                if self.at_ident("contract") {
                    sys.contracts.push(self.parse_contract_with_modifiers(modifiers)?);
                } else {
                    self.record_unsupported("system member");
                    self.skip_block_or_line()?;
                }
            } else if self.at_ident("contract") {
                sys.contracts.push(self.parse_contract()?);
            } else if self.at_ident("workflow") {
                sys.workflows.push(self.parse_workflow()?);
            } else if self.at_ident("view") {
                sys.views.push(self.parse_view()?);
            } else if self.at_ident("surface") {
                sys.surfaces.push(self.parse_surface()?);
            } else if self.eat_ident("fabric") {
                let (name, span) = self.expect_ident()?;
                let opts = self.parse_fabric_header()?;
                let functions = self.parse_fn_sigs(&name, &mut sys.functions)?;
                sys.fabrics.push(FabricDecl {
                    name,
                    lang: opts.0,
                    path: opts.1,
                    timeout_ms: opts.2,
                    manifest_path: opts.3,
                    pool_size: opts.4,
                    memory_mb: opts.5,
                    max_payload_kb: opts.6,
                    breaker_failures: opts.7,
                    breaker_cooldown_ms: opts.8,
                    functions,
                    span,
                });
            } else if self.eat_ident("forge") {
                if let Ok((fname, fspan)) = self.expect_ident() {
                    let mut fpath = String::new();
                    while !self.at_sym("{") && !self.at_sym(":") && !matches!(self.peek().kind, TokKind::Newline | TokKind::Eof) {
                        if let TokKind::Str(s) = self.next().kind {
                            if fpath.is_empty() {
                                fpath = s;
                            }
                        }
                    }
                    let functions = if self.at_sym("{") || self.at_sym(":") {
                        self.parse_fn_sigs(&fname, &mut sys.functions)?
                    } else {
                        self.skip_newlines();
                        Vec::new()
                    };
                    sys.forges.push(ForgeJointDecl {
                        name: fname,
                        path: fpath,
                        functions,
                        span: fspan,
                    });
                }
            } else {
                self.record_unsupported("system member");
                self.skip_block_or_line()?;
            }
        }
        self.eat_block_end(brace)?;
        Ok(sys)
    }

    /// Skip one declaration the native subset does not model, without disturbing the
    /// enclosing block: the rest of the logical line (balancing `()`, `[]`, `{}` across
    /// newlines), then an indented body if one follows. Indent/Dedent stay balanced, so an
    /// unknown member can never close the enclosing `system:` block early.
    fn skip_block_or_line(&mut self) -> Result<(), ParseError> {
        let mut depth = 0usize;
        loop {
            match &self.peek().kind {
                TokKind::Eof => return Ok(()),
                TokKind::Newline if depth == 0 => break,
                TokKind::Dedent if depth == 0 => return Ok(()),
                TokKind::Sym(s) if matches!(s.as_str(), "(" | "[" | "{") => depth += 1,
                TokKind::Sym(s) if matches!(s.as_str(), ")" | "]" | "}") => {
                    if depth == 0 {
                        // Closing brace of the enclosing block: leave it for the caller.
                        return Ok(());
                    }
                    depth -= 1;
                }
                _ => {}
            }
            self.next();
        }
        self.skip_newlines();
        if matches!(self.peek().kind, TokKind::Indent) {
            self.next();
            let mut level = 1usize;
            while level > 0 && !matches!(self.peek().kind, TokKind::Eof) {
                match self.next().kind {
                    TokKind::Indent => level += 1,
                    TokKind::Dedent => level -= 1,
                    _ => {}
                }
            }
            self.skip_newlines();
        }
        Ok(())
    }

    fn record_unsupported(&mut self, context: &str) {
        let t = self.peek().clone();
        let word = match &t.kind {
            TokKind::Ident(s) => s.clone(),
            TokKind::Sym(s) => s.clone(),
            other => format!("{other:?}"),
        };
        self.unsupported.push(Unsupported {
            construct: format!("{context} `{word}` is outside the native (Rust/Wasm) subset"),
            span: Span {
                line: t.line,
                col: t.col,
                end_line: t.line,
                end_col: t.col + word.len().max(1),
            },
        });
    }

    fn tok_span(t: &Token, len: usize) -> Span {
        Span {
            line: t.line,
            col: t.col,
            end_line: t.line,
            end_col: t.col + len.max(1),
        }
    }

    /// A construct the parser models structurally but whose proof obligations only the
    /// Python compiler discharges: recorded so the native prover fails closed (`LXE303`).
    fn push_unverified(&mut self, what: String, at: &Token) {
        self.unsupported.push(Unsupported {
            construct: format!("{what} is verified only by the Python compiler"),
            span: Self::tok_span(at, what.len()),
        });
    }

    /// `( a, b, c )` -> `["a", "b", "c"]`
    fn parse_ident_list(&mut self) -> Result<Vec<String>, ParseError> {
        self.expect_sym("(")?;
        let mut out = Vec::new();
        while !self.at_sym(")") && !matches!(self.peek().kind, TokKind::Eof) {
            out.push(self.expect_ident()?.0);
            if !self.eat_sym(",") {
                break;
            }
        }
        self.expect_sym(")")?;
        Ok(out)
    }

    /// Fields of a `record` / ADT variant / principal body: `name: Type`, optionally
    /// comma-separated, until the block ends.
    fn parse_field_block(&mut self, brace: bool) -> Result<Vec<Field>, ParseError> {
        let mut fields = Vec::new();
        while !self.at_block_end(brace) {
            self.skip_newlines();
            if self.at_block_end(brace) {
                break;
            }
            let (fname, fspan) = self.expect_ident()?;
            self.expect_sym(":")?;
            let (tname, targs) = self.parse_type_ref()?;
            fields.push(Field {
                name: fname,
                type_name: tname,
                type_args: targs,
                span: fspan,
            });
            let _ = self.eat_sym(",");
            if matches!(self.peek().kind, TokKind::Newline) {
                self.skip_newlines();
            }
        }
        self.eat_block_end(brace)?;
        Ok(fields)
    }

    fn parse_record(&mut self) -> Result<Record, ParseError> {
        let tok = self.next(); // 'record'
        let (name, _) = self.expect_ident()?;
        let brace = self.parse_block_start()?;
        let fields = self.parse_field_block(brace)?;
        self.skip_newlines();
        Ok(Record {
            span: Self::tok_span(&tok, 6),
            name,
            fields,
        })
    }

    /// `type Name = | A(f: T) | B` (variants may sit on indented continuation lines).
    fn parse_adt(&mut self) -> Result<Adt, ParseError> {
        let tok = self.next(); // 'type'
        let (name, _) = self.expect_ident()?;
        self.expect_sym("=")?;
        self.skip_newlines();
        let indented = matches!(self.peek().kind, TokKind::Indent);
        if indented {
            self.next();
        }
        let mut variants = Vec::new();
        loop {
            self.skip_newlines();
            let _ = self.eat_sym("|");
            if !matches!(self.peek().kind, TokKind::Ident(_)) {
                break;
            }
            let (vname, _) = self.expect_ident()?;
            let mut vfields = Vec::new();
            if self.eat_sym("(") {
                while !self.at_sym(")") && !matches!(self.peek().kind, TokKind::Eof) {
                    let (fname, fspan) = self.expect_ident()?;
                    self.expect_sym(":")?;
                    let (tname, targs) = self.parse_type_ref()?;
                    vfields.push(Field {
                        name: fname,
                        type_name: tname,
                        type_args: targs,
                        span: fspan,
                    });
                    if !self.eat_sym(",") {
                        break;
                    }
                }
                self.expect_sym(")")?;
            }
            variants.push((vname, vfields));
            // Another variant follows only after `|` (same line or next continuation line).
            let mut look = self.pos;
            while matches!(self.toks.get(look).map(|t| &t.kind), Some(TokKind::Newline)) {
                look += 1;
            }
            if !matches!(self.toks.get(look).map(|t| &t.kind), Some(TokKind::Sym(s)) if s == "|") {
                break;
            }
        }
        self.skip_newlines();
        if indented && matches!(self.peek().kind, TokKind::Dedent) {
            self.next();
        }
        Ok(Adt {
            span: Self::tok_span(&tok, 4),
            name,
            variants,
        })
    }

    /// `refine Name: Base where <predicate>`
    fn parse_refinement(&mut self) -> Result<Refinement, ParseError> {
        let tok = self.next(); // 'refine'
        let (name, _) = self.expect_ident()?;
        self.expect_sym(":")?;
        let base_type = self.parse_type_name()?;
        if !self.eat_ident("where") {
            let t = self.peek();
            return Err(ParseError {
                code: "LXP001".to_string(),
                message: format!("expected `where` in refinement {name}, got {:?}", t.kind),
                line: t.line,
                col: t.col,
            });
        }
        let predicate = self.parse_expr()?;
        self.skip_line();
        Ok(Refinement {
            span: Self::tok_span(&tok, 6),
            name,
            base_type,
            predicate,
        })
    }

    /// `policy Name on [create|update|read|delete] Entity[.field]: <expr>`
    fn parse_policy(&mut self) -> Result<Policy, ParseError> {
        let tok = self.next(); // 'policy'
        let (name, _) = self.expect_ident()?;
        if !self.eat_ident("on") {
            let t = self.peek();
            return Err(ParseError {
                code: "LXP001".to_string(),
                message: format!("expected `on` in policy {name}, got {:?}", t.kind),
                line: t.line,
                col: t.col,
            });
        }
        let action = if (self.at_ident("create")
            || self.at_ident("update")
            || self.at_ident("read")
            || self.at_ident("delete"))
            && matches!(self.toks.get(self.pos + 1).map(|t| &t.kind), Some(TokKind::Ident(_)))
        {
            Some(self.expect_ident()?.0)
        } else {
            None
        };
        let (entity, _) = self.expect_ident()?;
        let field = if self.eat_sym(".") {
            Some(self.expect_ident()?.0)
        } else {
            None
        };
        self.expect_sym(":")?;
        let expr = self.parse_expr()?;
        self.skip_line();
        Ok(Policy {
            span: Self::tok_span(&tok, 6),
            name,
            entity,
            field,
            expr,
            action,
        })
    }

    /// `relation Name on [create|update] Entity(a -> B, ...): <expr>` (expression may be on an indented line)
    fn parse_relation(&mut self) -> Result<Relation, ParseError> {
        let tok = self.next(); // 'relation'
        let (name, _) = self.expect_ident()?;
        if !self.eat_ident("on") {
            let t = self.peek();
            return Err(ParseError {
                code: "LXP001".to_string(),
                message: format!("expected `on` in relation {name}, got {:?}", t.kind),
                line: t.line,
                col: t.col,
            });
        }
        let scope = if (self.at_ident("create") || self.at_ident("update"))
            && matches!(self.toks.get(self.pos + 1).map(|t| &t.kind), Some(TokKind::Ident(_)))
        {
            Some(self.expect_ident()?.0)
        } else {
            None
        };
        if scope.is_some() {
            self.push_unverified(format!("scoped relation {name}"), &tok);
        }
        let (entity, _) = self.expect_ident()?;
        self.expect_sym("(")?;
        let mut bindings = Vec::new();
        while !self.at_sym(")") && !matches!(self.peek().kind, TokKind::Eof) {
            let (field, _) = self.expect_ident()?;
            self.expect_sym("->")?;
            let (target, _) = self.expect_ident()?;
            bindings.push((field, target));
            if !self.eat_sym(",") {
                break;
            }
        }
        self.expect_sym(")")?;
        self.expect_sym(":")?;
        // The predicate may sit on the next line: indented (Indent .. Dedent) in an
        // indent-style system, or a plain continuation line in a brace-style one.
        self.skip_newlines();
        let indented = matches!(self.peek().kind, TokKind::Indent);
        if indented {
            self.next();
        }
        let predicate = self.parse_expr()?;
        self.skip_line();
        if indented && matches!(self.peek().kind, TokKind::Dedent) {
            self.next();
        }
        Ok(Relation {
            span: Self::tok_span(&tok, 8),
            name,
            entity,
            bindings,
            expr: predicate,
            scope,
        })
    }

    /// `def name(params) -> T: <body>` / `{ <body> }`
    fn parse_def(&mut self) -> Result<Def, ParseError> {
        let tok = self.next(); // 'def'
        let (name, _) = self.expect_ident()?;
        let params = self.parse_param_list()?;
        self.expect_sym("->")?;
        let return_type = self.parse_type_name()?;
        self.skip_newlines();
        let body = if self.eat_sym("{") {
            self.skip_newlines();
            let expr = self.parse_expr()?;
            self.skip_newlines();
            self.expect_sym("}")?;
            Some(expr)
        } else if self.eat_sym(":") {
            self.skip_newlines();
            if matches!(self.peek().kind, TokKind::Indent) {
                self.next();
                self.skip_newlines();
                let expr = self.parse_expr()?;
                self.skip_newlines();
                if matches!(self.peek().kind, TokKind::Dedent) {
                    self.next();
                }
                Some(expr)
            } else {
                let expr = self.parse_expr()?;
                self.skip_line();
                Some(expr)
            }
        } else {
            let t = self.peek();
            return Err(ParseError {
                code: "LXP001".to_string(),
                message: format!("expected '{{' or ':' in def `{name}`, got {:?}", t.kind),
                line: t.line,
                col: t.col,
            });
        };
        Ok(Def {
            span: Self::tok_span(&tok, 3),
            name,
            params,
            return_type,
            body,
        })
    }

    #[allow(clippy::type_complexity)]
    fn parse_fabric_header(
        &mut self,
    ) -> Result<
        (
            String,
            String,
            Option<i64>,
            Option<String>,
            Option<i64>,
            Option<i64>,
            Option<i64>,
            Option<i64>,
            Option<i64>,
        ),
        ParseError,
    > {
        self.expect_sym("(")?;
        let (lang, _) = self.expect_ident()?;
        self.expect_sym(")")?;
        let from = self.next();
        if !matches!(from.kind, TokKind::Ident(ref s) if s == "from") {
            return Err(ParseError {
                code: "LXP001".into(),
                message: "expected 'from' in fabric declaration".into(),
                line: from.line,
                col: from.col,
            });
        }
        let path = self.next();
        let TokKind::Str(source_path) = path.kind else {
            return Err(ParseError {
                code: "LXP001".into(),
                message: "fabric source must be a string".into(),
                line: path.line,
                col: path.col,
            });
        };
        let mut timeout_ms = None;
        let mut manifest_path = None;
        let mut pool_size = None;
        let mut memory_mb = None;
        let mut max_payload_kb = None;
        let mut breaker_failures = None;
        let mut breaker_cooldown_ms = None;
        self.skip_newlines();
        while let TokKind::Ident(key) = self.peek().kind.clone() {
            let option = self.next();
            let value = self.next();
            let message = match key.as_str() {
                "manifest" => match value.kind {
                    TokKind::Str(s) => {
                        manifest_path = Some(s);
                        None
                    }
                    _ => Some(("LXP001", "fabric manifest must be a string".into())),
                },
                "timeout" | "pool_size" | "memory_mb" | "max_payload_kb" | "breaker_failures" | "breaker_cooldown_ms" => {
                    match value.kind {
                        TokKind::Int(n) if n > 0 => {
                            let v = Some(n as i64);
                            match key.as_str() {
                                "timeout" => timeout_ms = v,
                                "pool_size" => pool_size = v,
                                "memory_mb" => memory_mb = v,
                                "max_payload_kb" => max_payload_kb = v,
                                "breaker_failures" => breaker_failures = v,
                                "breaker_cooldown_ms" => breaker_cooldown_ms = v,
                                _ => {}
                            }
                            None
                        }
                        _ => Some(("LXP001", format!("fabric {key} must be a positive integer"))),
                    }
                }
                _ => Some(("LXF001", format!(
                    "unknown fabric option '{key}'; hint: use manifest or one of timeout, pool_size, memory_mb, max_payload_kb, breaker_failures, breaker_cooldown_ms"
                ))),
            };
            if let Some((code, message)) = message {
                return Err(ParseError { code: code.into(), message, line: option.line, col: option.col });
            }
            self.skip_newlines();
        }
        Ok((
            lang,
            source_path,
            timeout_ms,
            manifest_path,
            pool_size,
            memory_mb,
            max_payload_kb,
            breaker_failures,
            breaker_cooldown_ms,
        ))
    }

    /// The `fn` signatures of a `forge` / `fabric` block (brace or indented). A signature's
    /// `requires` / `ensures` clauses may continue on indented lines.
    fn parse_fn_sigs(&mut self, module: &str, out: &mut Vec<FnSig>) -> Result<Vec<FnSig>, ParseError> {
        let brace = self.parse_block_start()?;
        let mut local = Vec::new();
        while !self.at_block_end(brace) {
            self.skip_newlines();
            if self.at_block_end(brace) {
                break;
            }
            let is_unbounded = self.eat_ident("unbounded");
            let is_effect = if self.at_ident("effect") {
                self.record_unsupported("forge/fabric function modifier");
                self.eat_ident("effect")
            } else {
                false
            };
            if !self.eat_ident("fn") {
                self.record_unsupported("forge/fabric member");
                self.skip_block_or_line()?;
                continue;
            }
            let (name, _) = self.expect_ident()?;
            self.expect_sym("(")?;
            let mut params = Vec::new();
            while !self.at_sym(")") && !matches!(self.peek().kind, TokKind::Eof) {
                let (pname, _) = self.expect_ident()?;
                self.expect_sym(":")?;
                let (pt, pargs) = self.parse_type_ref()?;
                params.push(Param { name: pname, type_name: pt, type_args: pargs });
                if !self.eat_sym(",") {
                    break;
                }
            }
            self.expect_sym(")")?;
            self.expect_sym("->")?;
            // The Python front end keeps the return type without arguments (`Currency`).
            let return_type = self.parse_type_name()?.split('(').next().unwrap_or("").to_string();
            let (mut requires, mut ensures, mut depth) = (Vec::new(), Vec::new(), 0usize);
            loop {
                self.skip_newlines();
                if matches!(self.peek().kind, TokKind::Indent) {
                    self.next();
                    depth += 1;
                } else if self.eat_ident("requires") {
                    requires.push(self.parse_expr()?);
                } else if self.eat_ident("ensures") {
                    ensures.push(self.parse_expr()?);
                } else {
                    break;
                }
            }
            while depth > 0 && matches!(self.peek().kind, TokKind::Dedent) {
                self.next();
                depth -= 1;
            }
            local.push(FnSig {
                name: name.clone(),
                params: params.clone(),
                return_type: return_type.clone(),
                requires: requires.clone(),
                ensures: ensures.clone(),
                is_unbounded,
                is_effect,
            });
            out.push(FnSig {
                name: format!("{module}.{name}"),
                params,
                return_type,
                requires,
                ensures,
                is_unbounded,
                is_effect,
            });
        }
        self.eat_block_end(brace)?;
        Ok(local)
    }

    /// `transitions field { From -> To | To2 ... }` (brace or indented block)
    fn parse_state_transitions(&mut self) -> Result<StateTransitions, ParseError> {
        let tok = self.next(); // 'transitions'
        let (field, _) = self.expect_ident()?;
        let brace = self.parse_block_start()?;
        let mut rules = Vec::new();
        while !self.at_block_end(brace) {
            self.skip_newlines();
            if self.at_block_end(brace) {
                break;
            }
            let (from, _) = self.expect_ident()?;
            self.expect_sym("->")?;
            let mut tos = vec![self.expect_ident()?.0];
            while self.eat_sym("|") {
                tos.push(self.expect_ident()?.0);
            }
            rules.push((from, tos));
            self.skip_line();
        }
        self.eat_block_end(brace)?;
        self.skip_newlines();
        Ok(StateTransitions {
            span: Self::tok_span(&tok, 11),
            field,
            rules,
        })
    }

    fn parse_entity(&mut self) -> Result<Entity, ParseError> {
        let tok = self.next(); // 'entity'
        let (name, _) = self.expect_ident()?;
        let brace = self.parse_block_start()?;
        let mut fields = Vec::new();
        let mut invariants = Vec::new();
        let mut uniques = Vec::new();
        let mut indexes = Vec::new();
        let mut transitions = Vec::new();
        while !self.at_block_end(brace) {
            self.skip_newlines();
            if self.at_block_end(brace) {
                break;
            }
            if self.at_ident("transitions") {
                let st = self.parse_state_transitions()?;
                transitions.push(st);
            } else if self.eat_ident("invariant") {
                let (iname, ispan) = self.expect_ident()?;
                let mut pairwise_vars = None;
                let scope = if self.eat_ident("pairwise") {
                    let vars = self.parse_ident_list()?;
                    if vars.len() != 2 || vars[0] == vars[1] {
                        return Err(ParseError {
                            code: "LXP001".to_string(),
                            message: format!("pairwise invariant {iname} requires two distinct variables"),
                            line: ispan.line,
                            col: ispan.col,
                        });
                    }
                    pairwise_vars = Some((vars[0].clone(), vars[1].clone()));
                    self.push_unverified(format!("pairwise invariant {name}.{iname}"), &tok);
                    Some("pairwise".to_string())
                } else if self.eat_ident("on") {
                    let (sc, sspan) = self.expect_ident()?;
                    if !matches!(sc.as_str(), "create" | "update") {
                        return Err(ParseError {
                            code: "LXP001".to_string(),
                            message: format!("expected `create` or `update` in invariant {iname}, got {sc:?}"),
                            line: sspan.line,
                            col: sspan.col,
                        });
                    }
                    self.push_unverified(format!("scoped invariant {name}.{iname}"), &tok);
                    Some(sc)
                } else {
                    None
                };
                self.expect_sym(":")?;
                let expr = self.parse_expr()?;
                let source = expr.to_source();
                invariants.push(Invariant {
                    name: iname,
                    expr,
                    scope,
                    pairwise_vars,
                    source,
                    span: ispan,
                });
                self.skip_line();
            } else if self.at_ident("unique")
                && matches!(self.toks.get(self.pos + 1).map(|t| &t.kind), Some(TokKind::Sym(s)) if s == "(")
            {
                let utok = self.next();
                let ufields = self.parse_ident_list()?;
                let where_expr = if self.eat_ident("where") {
                    Some(self.parse_expr()?)
                } else {
                    None
                };
                uniques.push(UniqueConstraint {
                    fields: ufields,
                    where_expr,
                    span: Self::tok_span(&utok, 6),
                });
                self.skip_line();
            } else if self.at_ident("index")
                && matches!(self.toks.get(self.pos + 1).map(|t| &t.kind), Some(TokKind::Sym(s)) if s == "(")
            {
                self.next();
                indexes.push(self.parse_ident_list()?);
                self.skip_line();
            } else if matches!(self.peek().kind, TokKind::Ident(_)) {
                let (fname, fspan) = self.expect_ident()?;
                self.expect_sym(":")?;
                let (tname, targs) = self.parse_type_ref()?;
                fields.push(Field {
                    name: fname,
                    type_name: tname,
                    type_args: targs,
                    span: fspan,
                });
                self.skip_line();
            } else {
                self.record_unsupported("entity member");
                self.skip_block_or_line()?;
            }
        }
        self.eat_block_end(brace)?;
        Ok(Entity {
            name,
            fields,
            invariants,
            uniques,
            indexes,
            transitions,
            span: Span {
                line: tok.line,
                col: tok.col,
                end_line: tok.line,
                end_col: tok.col + 6,
            },
        })
    }

    fn parse_principal(&mut self) -> Result<Principal, ParseError> {
        let tok = self.next(); // 'principal'
        let (name, _) = self.expect_ident()?;
        let brace = self.parse_block_start()?;
        let mut fields = Vec::new();
        while !self.at_block_end(brace) {
            self.skip_newlines();
            if self.at_block_end(brace) {
                break;
            }
            if matches!(self.peek().kind, TokKind::Ident(_)) {
                let (fname, fspan) = self.expect_ident()?;
                self.expect_sym(":")?;
                let (tname, targs) = self.parse_type_ref()?;
                fields.push(Field {
                    name: fname,
                    type_name: tname,
                    type_args: targs,
                    span: fspan,
                });
                self.skip_line();
            } else {
                self.record_unsupported("principal member");
                self.skip_block_or_line()?;
            }
        }
        self.eat_block_end(brace)?;
        Ok(Principal {
            name,
            fields,
            span: Span {
                line: tok.line,
                col: tok.col,
                end_line: tok.line,
                end_col: tok.col + 9,
            },
        })
    }

    fn parse_store(&mut self) -> Result<Store, ParseError> {
        let tok = self.next(); // 'store'
        let (name, _) = self.expect_ident()?;
        self.expect_sym(":")?;
        let tname = self.parse_type_name()?;
        let (kind, entity) = if let Some((k, rest)) = tname.split_once('<') {
            (k.to_string(), rest.trim_end_matches('>').trim().to_string())
        } else {
            // `store S: Kind` without type arguments: a store kind with no entities, as in
            // the Python frontend (which then rejects unknown kinds, LXR002).
            (tname, String::new())
        };
        self.skip_line();
        Ok(Store {
            name,
            kind,
            entity,
            span: Span {
                line: tok.line,
                col: tok.col,
                end_line: tok.line,
                end_col: tok.col + 5,
            },
        })
    }

    fn parse_optional_guard_uses(&mut self) -> Result<Vec<GuardCall>, ParseError> {
        if !self.eat_ident("uses") {
            return Ok(Vec::new());
        }
        let mut calls = Vec::new();
        loop {
            let (gname, gspan) = self.expect_ident()?;
            self.expect_sym("(")?;
            let mut positional_args = Vec::new();
            let mut named_args = Vec::new();
            while !self.at_sym(")") && !matches!(self.peek().kind, TokKind::Eof) {
                if matches!(self.peek().kind, TokKind::Ident(_))
                    && matches!(self.toks.get(self.pos + 1).map(|t| &t.kind), Some(TokKind::Sym(s)) if s == ":")
                {
                    let (aname, _) = self.expect_ident()?;
                    self.next(); // ':'
                    named_args.push((aname, self.parse_expr()?));
                } else {
                    positional_args.push(self.parse_expr()?);
                }
                if !self.eat_sym(",") {
                    break;
                }
            }
            self.expect_sym(")")?;
            calls.push(GuardCall {
                name: gname,
                positional_args,
                named_args,
                span: gspan,
            });
            if !self.eat_sym(",") {
                break;
            }
        }
        Ok(calls)
    }

    fn parse_guard(&mut self) -> Result<GuardDecl, ParseError> {
        let tok = self.next(); // 'guard'
        let (name, _) = self.expect_ident()?;
        let params = self.parse_param_list()?;
        let guards = self.parse_optional_guard_uses()?;
        let brace = self.parse_block_start()?;
        let mut body = Vec::new();
        while !self.at_block_end(brace) {
            self.skip_newlines();
            if self.at_block_end(brace) {
                break;
            }
            body.push(self.parse_stmt()?);
        }
        self.eat_block_end(brace)?;
        Ok(GuardDecl {
            name,
            params,
            guards,
            body,
            span: Self::tok_span(&tok, 5),
        })
    }

    fn parse_retry_policy(&mut self) -> Result<RetryPolicyDecl, ParseError> {
        let tok = self.next(); // 'retry_policy'
        let (name, _) = self.expect_ident()?;
        let brace = self.parse_block_start()?;
        let mut retries: Option<i64> = None;
        let mut timeout_ms: Option<i64> = None;
        while !self.at_block_end(brace) {
            self.skip_newlines();
            if self.at_block_end(brace) {
                break;
            }
            let (opt, ospan) = self.expect_ident()?;
            let _ = self.eat_sym(":");
            let vt = self.next();
            let TokKind::Int(v) = vt.kind else {
                return Err(ParseError {
                    code: "LXP001".to_string(),
                    message: format!("expected integer for retry_policy `{name}.{opt}`, got {:?}", vt.kind),
                    line: vt.line,
                    col: vt.col,
                });
            };
            match opt.as_str() {
                "retries" => {
                    if retries.is_some() {
                        return Err(ParseError {
                            code: "LXP001".to_string(),
                            message: format!("duplicate retries option in retry_policy '{name}'"),
                            line: ospan.line,
                            col: ospan.col,
                        });
                    }
                    retries = Some(v as i64);
                }
                "timeout" => {
                    if timeout_ms.is_some() {
                        return Err(ParseError {
                            code: "LXP001".to_string(),
                            message: format!("duplicate timeout option in retry_policy '{name}'"),
                            line: ospan.line,
                            col: ospan.col,
                        });
                    }
                    timeout_ms = Some(v as i64);
                }
                other => {
                    return Err(ParseError {
                        code: "LXP001".to_string(),
                        message: format!("unknown retry_policy option '{other}'"),
                        line: ospan.line,
                        col: ospan.col,
                    });
                }
            }
        }
        self.eat_block_end(brace)?;
        Ok(RetryPolicyDecl {
            name,
            retries,
            timeout_ms,
            span: Self::tok_span(&tok, 12),
        })
    }

    fn parse_named_args(&mut self) -> Result<Vec<(String, Expr)>, ParseError> {
        self.expect_sym("(")?;
        let mut args = Vec::new();
        while !self.at_sym(")") && !matches!(self.peek().kind, TokKind::Eof) {
            let (aname, _) = self.expect_ident()?;
            self.expect_sym(":")?;
            let val = self.parse_expr()?;
            args.push((aname, val));
            if !self.eat_sym(",") {
                break;
            }
        }
        self.expect_sym(")")?;
        Ok(args)
    }

    fn parse_query(&mut self) -> Result<QueryDecl, ParseError> {
        let tok = self.next(); // 'query'
        let (name, _) = self.expect_ident()?;
        let params = self.parse_param_list()?;
        self.expect_sym("->")?;
        let return_type = self.parse_type_name()?;
        let guards = self.parse_optional_guard_uses()?;
        let mut ensures = Vec::new();
        loop {
            self.skip_newlines();
            if self.eat_ident("ensures") {
                ensures.push(self.parse_expr()?);
            } else {
                break;
            }
        }
        let brace = if self.at_sym("{") || self.at_sym(":") {
            self.parse_block_start()?
        } else {
            let t = self.peek();
            return Err(ParseError {
                code: "LXP001".to_string(),
                message: format!("expected '{{' or ':' in query `{name}`, got {:?}", t.kind),
                line: t.line,
                col: t.col,
            });
        };
        let mut body = Vec::new();
        while !self.at_block_end(brace) {
            self.skip_newlines();
            if self.at_block_end(brace) {
                break;
            }
            if body.is_empty() && self.eat_ident("ensures") {
                ensures.push(self.parse_expr()?);
                self.skip_line();
            } else {
                body.push(self.parse_stmt()?);
            }
        }
        self.eat_block_end(brace)?;
        self.push_unverified(format!("query `{name}`"), &tok);
        Ok(QueryDecl {
            name,
            params,
            return_type,
            guards,
            ensures,
            body,
            span: Self::tok_span(&tok, 5),
        })
    }

    fn workflow_integer(&mut self, what: &str) -> Result<i64, ParseError> {
        let vt = self.next();
        match vt.kind {
            TokKind::Int(v) if (0..=2_147_483_647).contains(&v) => Ok(v as i64),
            _ => Err(ParseError {
                code: "LXP001".to_string(),
                message: format!("workflow {what} must be a non-negative 32-bit integer"),
                line: vt.line,
                col: vt.col,
            }),
        }
    }

    fn peek_workflow_clause(&self) -> Option<(usize, usize)> {
        let mut idx = self.pos;
        let mut indents = 0usize;
        while let Some(tok) = self.toks.get(idx) {
            match &tok.kind {
                TokKind::Newline => idx += 1,
                TokKind::Indent => {
                    idx += 1;
                    indents += 1;
                }
                _ => break,
            }
        }
        let is_clause = match self.toks.get(idx).map(|t| &t.kind) {
            Some(TokKind::Ident(s)) => {
                matches!(s.as_str(), "compensate" | "policy" | "retries" | "timeout")
                    || (s == "on"
                        && matches!(self.toks.get(idx + 1).map(|t| &t.kind), Some(TokKind::Ident(n)) if n == "outcome"))
            }
            Some(TokKind::Sym(s)) => s == "->",
            _ => false,
        };
        if is_clause {
            Some((idx, indents))
        } else {
            None
        }
    }

    fn parse_workflow(&mut self) -> Result<WorkflowDecl, ParseError> {
        let tok = self.next(); // 'workflow'
        let (name, _) = self.expect_ident()?;
        let params = self.parse_param_list()?;
        let brace = self.parse_block_start()?;
        let mut steps = Vec::new();
        while !self.at_block_end(brace) {
            self.skip_newlines();
            if self.at_block_end(brace) {
                break;
            }
            steps.push(self.parse_workflow_step()?);
        }
        self.eat_block_end(brace)?;
        Ok(WorkflowDecl {
            name,
            params,
            steps,
            span: Self::tok_span(&tok, 8),
        })
    }

    fn parse_workflow_if_tail(&mut self, span: Span) -> Result<WorkflowStep, ParseError> {
        let condition = self.parse_expr()?;
        let brace = self.parse_block_start()?;
        let mut then_steps = Vec::new();
        while !self.at_block_end(brace) {
            self.skip_newlines();
            if self.at_block_end(brace) {
                break;
            }
            then_steps.push(self.parse_workflow_step()?);
        }
        self.eat_block_end(brace)?;
        self.skip_newlines();
        let mut else_steps = Vec::new();
        if self.eat_ident("elif") {
            let etok = self.peek().clone();
            else_steps.push(self.parse_workflow_if_tail(Self::tok_span(&etok, 4))?);
        } else if self.eat_ident("else") {
            if self.eat_ident("if") {
                let etok = self.peek().clone();
                else_steps.push(self.parse_workflow_if_tail(Self::tok_span(&etok, 2))?);
            } else {
                let ebrace = self.parse_block_start()?;
                while !self.at_block_end(ebrace) {
                    self.skip_newlines();
                    if self.at_block_end(ebrace) {
                        break;
                    }
                    else_steps.push(self.parse_workflow_step()?);
                }
                self.eat_block_end(ebrace)?;
            }
        }
        Ok(WorkflowStep::If {
            condition,
            then_steps,
            else_steps,
            span,
        })
    }

    fn parse_workflow_step(&mut self) -> Result<WorkflowStep, ParseError> {
        if self.at_ident("if") {
            let tok = self.next();
            return self.parse_workflow_if_tail(Self::tok_span(&tok, 2));
        }
        let (step_name, step_span) = self.expect_ident()?;
        self.expect_sym(":")?;
        let (kind, kspan) = self.expect_ident()?;
        match kind.as_str() {
            "invoke" => {
                let (contract, _) = self.expect_ident()?;
                let args = self.parse_named_args()?;
                let mut compensate_contract = None;
                let mut compensate_args = Vec::new();
                let mut outcome_routes = Vec::new();
                let mut extra_indents = 0usize;
                while let Some((next_pos, crossed)) = self.peek_workflow_clause() {
                    let saved = self.pos;
                    self.pos = next_pos;
                    if self.eat_ident("compensate") {
                        extra_indents += crossed;
                        let (cc, _) = self.expect_ident()?;
                        let ca = self.parse_named_args()?;
                        compensate_contract = Some(cc);
                        compensate_args = ca;
                    } else if self.eat_ident("on") && self.eat_ident("outcome") {
                        extra_indents += crossed;
                        let obrace = self.parse_block_start()?;
                        while !self.at_block_end(obrace) {
                            self.skip_newlines();
                            if self.at_block_end(obrace) {
                                break;
                            }
                            let (outcome, ospan) = self.expect_ident()?;
                            self.expect_sym("=>")?;
                            if !self.eat_ident("invoke") {
                                let t = self.peek();
                                return Err(ParseError {
                                    code: "LXP001".to_string(),
                                    message: format!("expected `invoke` in outcome route `{outcome}`, got {:?}", t.kind),
                                    line: t.line,
                                    col: t.col,
                                });
                            }
                            let (rc, _) = self.expect_ident()?;
                            let ra = self.parse_named_args()?;
                            outcome_routes.push(OutcomeRoute {
                                outcome,
                                contract: rc,
                                args: ra,
                                span: ospan,
                            });
                        }
                        self.eat_block_end(obrace)?;
                    } else {
                        self.pos = saved;
                        break;
                    }
                }
                self.skip_newlines();
                while extra_indents > 0 && matches!(self.peek().kind, TokKind::Dedent) {
                    self.next();
                    extra_indents -= 1;
                }
                Ok(WorkflowStep::Invoke {
                    name: step_name,
                    contract,
                    args,
                    compensate_contract,
                    compensate_args,
                    outcome_routes,
                    span: step_span,
                })
            }
            "call" => {
                let (mut function, _) = self.expect_ident()?;
                if self.eat_sym(".") {
                    let (fn_name, _) = self.expect_ident()?;
                    function = format!("{function}.{fn_name}");
                }
                let args = self.parse_named_args()?;
                let mut result = None;
                let mut policy = None;
                let mut retries = 0i64;
                let mut retries_explicit = false;
                let mut timeout_ms = None;
                let mut compensate_contract = None;
                let mut compensate_args = Vec::new();
                let mut extra_indents = 0usize;
                while let Some((next_pos, crossed)) = self.peek_workflow_clause() {
                    let saved = self.pos;
                    self.pos = next_pos;
                    if self.eat_sym("->") {
                        extra_indents += crossed;
                        result = Some(self.expect_ident()?.0);
                    } else if self.eat_ident("policy") {
                        extra_indents += crossed;
                        policy = Some(self.expect_ident()?.0);
                    } else if self.eat_ident("retries") {
                        extra_indents += crossed;
                        retries = self.workflow_integer("retries")?;
                        retries_explicit = true;
                    } else if self.eat_ident("timeout") {
                        extra_indents += crossed;
                        timeout_ms = Some(self.workflow_integer("timeout")?);
                    } else if self.eat_ident("compensate") {
                        extra_indents += crossed;
                        let (cc, _) = self.expect_ident()?;
                        let ca = self.parse_named_args()?;
                        compensate_contract = Some(cc);
                        compensate_args = ca;
                    } else {
                        self.pos = saved;
                        break;
                    }
                }
                self.skip_newlines();
                while extra_indents > 0 && matches!(self.peek().kind, TokKind::Dedent) {
                    self.next();
                    extra_indents -= 1;
                }
                Ok(WorkflowStep::Call {
                    name: step_name,
                    function,
                    args,
                    result,
                    policy,
                    retries,
                    retries_explicit,
                    timeout_ms,
                    compensate_contract,
                    compensate_args,
                    span: step_span,
                })
            }
            other => Err(ParseError {
                code: "LXP001".to_string(),
                message: format!("expected `invoke` or `call` in workflow step `{step_name}`, got `{other}`"),
                line: kspan.line,
                col: kspan.col,
            }),
        }
    }

    fn parse_cron(&mut self) -> Result<CronDecl, ParseError> {
        let tok = self.next(); // 'cron'
        let (name, _) = self.expect_ident()?;
        let st = self.next();
        let TokKind::Str(schedule) = st.kind else {
            return Err(ParseError {
                code: "LXP001".to_string(),
                message: format!("expected schedule string for cron `{name}`, got {:?}", st.kind),
                line: st.line,
                col: st.col,
            });
        };
        let brace = self.parse_block_start()?;
        let (action_kind, kspan) = self.expect_ident()?;
        if !matches!(action_kind.as_str(), "invoke" | "workflow") {
            return Err(ParseError {
                code: "LXP001".to_string(),
                message: format!("expected `invoke` or `workflow` in cron `{name}`, got `{action_kind}`"),
                line: kspan.line,
                col: kspan.col,
            });
        }
        let (target, _) = self.expect_ident()?;
        self.expect_sym("(")?;
        let mut args = Vec::new();
        while !self.at_sym(")") && !matches!(self.peek().kind, TokKind::Eof) {
            let (aname, _) = self.expect_ident()?;
            self.expect_sym(":")?;
            let val = self.parse_expr()?;
            args.push((aname, val));
            if !self.eat_sym(",") {
                break;
            }
        }
        self.expect_sym(")")?;
        self.skip_line();
        self.eat_block_end(brace)?;
        Ok(CronDecl {
            name,
            schedule,
            action_kind,
            target,
            args,
            span: Self::tok_span(&tok, 4),
        })
    }

    fn parse_abstract_contract(&mut self) -> Result<AbstractContractDecl, ParseError> {
        let tok = self.next(); // 'abstract'
        self.next(); // 'contract'
        let (name, _) = self.expect_ident()?;
        let params = self.parse_param_list()?;
        self.skip_newlines();
        let brace = self.parse_block_start()?;
        let mut requires = Vec::new();
        let mut ensures = Vec::new();
        let mut dof_spec = None;
        let mut outcomes = Vec::new();
        while !self.at_block_end(brace) {
            self.skip_newlines();
            if self.at_block_end(brace) {
                break;
            }
            if self.eat_ident("requires") {
                requires.push(self.parse_expr()?);
            } else if self.eat_ident("ensures") {
                ensures.push(self.parse_expr()?);
            } else if self.eat_ident("dof") {
                self.expect_sym(":")?;
                dof_spec = Some(self.parse_dof_bound()?);
            } else if self.eat_ident("outcomes") {
                self.expect_sym(":")?;
                while !matches!(
                    self.peek().kind,
                    TokKind::Newline | TokKind::Dedent | TokKind::Eof
                ) && !self.at_sym("}")
                    && !self.at_ident("requires")
                    && !self.at_ident("ensures")
                    && !self.at_ident("dof")
                    && !self.at_ident("outcomes")
                {
                    if self.eat_sym(",") {
                        continue;
                    }
                    if matches!(self.peek().kind, TokKind::Ident(_)) {
                        outcomes.push(self.expect_ident()?.0);
                    } else {
                        break;
                    }
                }
            } else {
                let t = self.peek();
                return Err(ParseError {
                    code: "LXP001".to_string(),
                    message: format!("unexpected clause in abstract contract `{name}`: {:?}", t.kind),
                    line: t.line,
                    col: t.col,
                });
            }
        }
        self.eat_block_end(brace)?;
        self.push_unverified(format!("abstract contract `{name}`"), &tok);
        Ok(AbstractContractDecl {
            name,
            params,
            requires,
            ensures,
            dof_spec,
            outcomes,
            span: Self::tok_span(&tok, 8),
        })
    }

    fn parse_import_patch(&mut self) -> Result<ImportPatchDecl, ParseError> {
        let tok = self.next(); // 'import'
        self.next(); // 'patch'
        let (name, _) = self.expect_ident()?;
        let patches = self.parse_patch_fabrics_block()?;
        self.push_unverified(format!("import patch `{name}`"), &tok);
        Ok(ImportPatchDecl {
            name,
            patches,
            span: Self::tok_span(&tok, 6),
        })
    }

    fn parse_surface(&mut self) -> Result<SurfaceDecl, ParseError> {
        let tok = self.next(); // 'surface'
        let (name, _) = self.expect_ident()?;
        self.expect_sym(":")?;
        let (media, _) = self.expect_ident()?;
        self.skip_newlines();
        let brace = self.parse_block_start()?;
        let mut props = Vec::new();
        while !self.at_block_end(brace) {
            self.skip_newlines();
            if self.at_block_end(brace) {
                break;
            }
            let (k, _) = self.expect_ident()?;
            self.expect_sym(":")?;
            let vt = self.next();
            let v = match vt.kind {
                TokKind::Str(s) | TokKind::Ident(s) => s,
                other => {
                    return Err(ParseError {
                        code: "LXP001".to_string(),
                        message: format!("expected string or identifier for surface `{name}.{k}`, got {other:?}"),
                        line: vt.line,
                        col: vt.col,
                    });
                }
            };
            props.push((k, v));
        }
        self.eat_block_end(brace)?;
        let get_prop = |key: &str| {
            props
                .iter()
                .rev()
                .find(|(k, _)| k == key)
                .map(|(_, v)| v.clone())
        };
        let path = get_prop("path").unwrap_or_default();
        let mode = get_prop("mode").unwrap_or_else(|| "ImportExport".to_string());
        let authority = get_prop("authority").unwrap_or_else(|| "Shared".to_string());
        Ok(SurfaceDecl {
            name,
            media,
            path,
            mode,
            authority,
            props,
            span: Self::tok_span(&tok, 7),
        })
    }

    fn parse_view_props(&mut self) -> Result<Vec<(String, Expr)>, ParseError> {
        self.skip_newlines();
        let brace = self.parse_block_start()?;
        let mut props = Vec::new();
        while !self.at_block_end(brace) {
            self.skip_newlines();
            if self.at_block_end(brace) {
                break;
            }
            let (pname, _) = self.expect_ident()?;
            self.expect_sym(":")?;
            let val = self.parse_expr()?;
            props.push((pname, val));
        }
        self.eat_block_end(brace)?;
        Ok(props)
    }

    fn parse_view(&mut self) -> Result<ViewDecl, ParseError> {
        let tok = self.next(); // 'view'
        let (name, _) = self.expect_ident()?;
        if !self.eat_ident("binds") {
            let t = self.peek();
            return Err(ParseError {
                code: "LXP001".to_string(),
                message: format!("expected `binds` in view `{name}`, got {:?}", t.kind),
                line: t.line,
                col: t.col,
            });
        }
        let (binds, _) = self.expect_ident()?;
        self.skip_newlines();
        let brace = self.parse_block_start()?;
        let mut layout = None;
        let mut style = None;
        let mut inputs = Vec::new();
        let mut actions = Vec::new();
        let mut errors = Vec::new();
        let mut outcomes = Vec::new();
        while !self.at_block_end(brace) {
            self.skip_newlines();
            if self.at_block_end(brace) {
                break;
            }
            if self.eat_ident("layout") {
                self.expect_sym(":")?;
                layout = Some(self.expect_ident()?.0);
            } else if self.eat_ident("style") {
                self.expect_sym(":")?;
                let (mut sname, _) = self.expect_ident()?;
                while self.eat_sym(".") {
                    let (seg, _) = self.expect_ident()?;
                    sname.push('.');
                    sname.push_str(&seg);
                }
                style = Some(sname);
            } else if self.at_ident("input") {
                let itok = self.next();
                let (iname, _) = self.expect_ident()?;
                let props = self.parse_view_props()?;
                inputs.push(ViewBlock {
                    name: iname,
                    props,
                    span: Self::tok_span(&itok, 5),
                });
            } else if self.at_ident("action") {
                let atok = self.next();
                let (aname, _) = self.expect_ident()?;
                let props = self.parse_view_props()?;
                actions.push(ViewBlock {
                    name: aname,
                    props,
                    span: Self::tok_span(&atok, 6),
                });
            } else if self.at_ident("onError") {
                let etok = self.next();
                self.expect_sym("(")?;
                let (code, _) = self.expect_ident()?;
                self.expect_sym(")")?;
                let props = self.parse_view_props()?;
                errors.push(ViewBlock {
                    name: code,
                    props,
                    span: Self::tok_span(&etok, 7),
                });
            } else if self.at_ident("onOutcome") {
                let otok = self.next();
                self.expect_sym("(")?;
                let (oname, _) = self.expect_ident()?;
                self.expect_sym(")")?;
                let props = self.parse_view_props()?;
                outcomes.push(ViewBlock {
                    name: oname,
                    props,
                    span: Self::tok_span(&otok, 9),
                });
            } else {
                let t = self.peek();
                return Err(ParseError {
                    code: "LXP001".to_string(),
                    message: format!("unexpected item in view `{name}`: {:?}", t.kind),
                    line: t.line,
                    col: t.col,
                });
            }
        }
        self.eat_block_end(brace)?;
        Ok(ViewDecl {
            name,
            binds,
            layout,
            style,
            inputs,
            actions,
            errors,
            outcomes,
            span: Self::tok_span(&tok, 4),
        })
    }

    fn parse_migrate_stmt(&mut self) -> Result<MigrateStmt, ParseError> {
        let tok = self.peek().clone();
        if self.eat_ident("for") {
            if !self.eat_ident("each") {
                let t = self.peek();
                return Err(ParseError {
                    code: "LXP001".to_string(),
                    message: format!("expected `each` after `for` in transition, got {:?}", t.kind),
                    line: t.line,
                    col: t.col,
                });
            }
            let (entity, _) = self.expect_ident()?;
            let (binding, _) = self.expect_ident()?;
            self.skip_newlines();
            let brace = self.parse_block_start()?;
            let mut body = Vec::new();
            while !self.at_block_end(brace) {
                self.skip_newlines();
                if self.at_block_end(brace) {
                    break;
                }
                body.push(self.parse_migrate_stmt()?);
            }
            self.eat_block_end(brace)?;
            return Ok(MigrateStmt::ForEach {
                entity,
                binding,
                body,
                span: Self::tok_span(&tok, 3),
            });
        }
        if self.eat_ident("patch") {
            let patches = self.parse_patch_fabrics_block()?;
            return Ok(MigrateStmt::Patch {
                patches,
                span: Self::tok_span(&tok, 5),
            });
        }
        let (target, tspan) = self.expect_ident()?;
        self.expect_sym(".")?;
        let (field, _) = self.expect_ident()?;
        let op_tok = self.next();
        let op = match op_tok.kind {
            TokKind::Sym(s) if matches!(s.as_str(), "=" | "+=" | "-=") => s,
            other => {
                return Err(ParseError {
                    code: "LXP001".to_string(),
                    message: format!("expected assignment operator in migration, got {other:?}"),
                    line: op_tok.line,
                    col: op_tok.col,
                });
            }
        };
        let value = self.parse_expr()?;
        Ok(MigrateStmt::Assign {
            target,
            field,
            op,
            value,
            span: tspan,
        })
    }

    fn parse_transition(&mut self) -> Result<TransitionDecl, ParseError> {
        let tok = self.next(); // 'transition'
        let (name, _) = self.expect_ident()?;
        self.expect_sym("(")?;
        let (k1, _) = self.expect_ident()?;
        if k1 != "from" {
            return Err(ParseError {
                code: "LXP001".to_string(),
                message: format!("expected `from:` in transition `{name}`, got `{k1}`"),
                line: tok.line,
                col: tok.col,
            });
        }
        self.expect_sym(":")?;
        let (from_system, _) = self.expect_ident()?;
        self.expect_sym(",")?;
        let (k2, _) = self.expect_ident()?;
        if k2 != "to" {
            return Err(ParseError {
                code: "LXP001".to_string(),
                message: format!("expected `to:` in transition `{name}`, got `{k2}`"),
                line: tok.line,
                col: tok.col,
            });
        }
        self.expect_sym(":")?;
        let (to_system, _) = self.expect_ident()?;
        self.expect_sym(")")?;
        self.skip_newlines();
        let brace = self.parse_block_start()?;
        let mut body = Vec::new();
        while !self.at_block_end(brace) {
            self.skip_newlines();
            if self.at_block_end(brace) {
                break;
            }
            if !self.eat_ident("onMigrate") {
                let t = self.peek();
                return Err(ParseError {
                    code: "LXP001".to_string(),
                    message: format!("expected `onMigrate` in transition `{name}`, got {:?}", t.kind),
                    line: t.line,
                    col: t.col,
                });
            }
            self.skip_newlines();
            let mbrace = self.parse_block_start()?;
            while !self.at_block_end(mbrace) {
                self.skip_newlines();
                if self.at_block_end(mbrace) {
                    break;
                }
                body.push(self.parse_migrate_stmt()?);
            }
            self.eat_block_end(mbrace)?;
        }
        self.eat_block_end(brace)?;
        self.push_unverified(format!("migration `transition {name}`"), &tok);
        Ok(TransitionDecl {
            name,
            from_system,
            to_system,
            body,
            span: Self::tok_span(&tok, 10),
        })
    }

    fn parse_contract(&mut self) -> Result<Contract, ParseError> {
        self.parse_contract_with_modifiers(Vec::new())
    }

    fn parse_contract_with_modifiers(&mut self, modifiers: Vec<String>) -> Result<Contract, ParseError> {
        let tok = self.next(); // 'contract'
        let (name, _) = self.expect_ident()?;
        let params = self.parse_param_list()?;
        let guards = self.parse_optional_guard_uses()?;
        self.skip_newlines();
        let brace = self.parse_block_start()?;
        let mut guarantees = Vec::new();
        let mut idempotency = None;
        let mut dof_spec = None;
        let mut outcomes = Vec::new();
        let mut ensures = Vec::new();
        let mut body = Vec::new();

        while !self.at_block_end(brace) {
            self.skip_newlines();
            if self.at_block_end(brace) {
                break;
            }
            if self.eat_ident("guarantee") {
                let _ = self.eat_sym(":");
                while !matches!(
                    self.peek().kind,
                    TokKind::Newline | TokKind::Dedent | TokKind::Eof
                ) && !self.at_sym("}")
                    && !self.at_sym("{")
                    && !self.at_ident("onExecute")
                    && !self.at_ident("outcomes")
                    && !self.at_ident("ensures")
                    && !self.at_ident("dof")
                    && !self.at_ident("idempotency")
                {
                    if self.eat_sym(",") {
                        continue;
                    }
                    if matches!(self.peek().kind, TokKind::Ident(_)) {
                        if let TokKind::Ident(g) = self.next().kind {
                            guarantees.push(g);
                        }
                    } else {
                        break;
                    }
                }
                self.skip_newlines();
            } else if self.eat_ident("outcomes") {
                let _ = self.eat_sym(":");
                while !matches!(
                    self.peek().kind,
                    TokKind::Newline | TokKind::Dedent | TokKind::Eof
                ) && !self.at_sym("}")
                    && !self.at_sym("{")
                    && !self.at_ident("onExecute")
                    && !self.at_ident("guarantee")
                    && !self.at_ident("ensures")
                    && !self.at_ident("dof")
                    && !self.at_ident("idempotency")
                {
                    if self.eat_sym(",") {
                        continue;
                    }
                    if let TokKind::Ident(o) = self.next().kind {
                        outcomes.push(o);
                    } else {
                        break;
                    }
                }
                self.skip_newlines();
            } else if self.eat_ident("ensures") {
                let ens_expr = self.parse_expr()?;
                self.push_unverified(format!("contract {name} ensures"), &tok);
                ensures.push(ens_expr);
                self.skip_line();
            } else if self.eat_ident("idempotency") {
                let _ = self.eat_sym(":");
                idempotency = Some(self.expect_ident()?.0);
                self.skip_newlines();
            } else if self.eat_ident("dof") {
                let _ = self.eat_sym(":");
                dof_spec = Some(self.parse_dof_bound()?);
                self.skip_newlines();
            } else if self.eat_ident("onExecute") {
                let obrace = self.parse_block_start()?;
                while !self.at_block_end(obrace) {
                    self.skip_newlines();
                    if self.at_block_end(obrace) {
                        break;
                    }
                    body.push(self.parse_stmt()?);
                }
                self.eat_block_end(obrace)?;
            } else {
                body.push(self.parse_stmt()?);
            }
        }
        self.eat_block_end(brace)?;
        Ok(Contract {
            name,
            modifiers,
            params,
            guards,
            guarantees,
            idempotency,
            dof_spec,
            outcomes,
            ensures,
            body,
            span: Span {
                line: tok.line,
                col: tok.col,
                end_line: tok.line,
                end_col: tok.col + 8,
            },
        })
    }

    fn parse_optional_reject(&mut self) -> (Option<String>, bool) {
        if !self.at_ident("else") {
            return (None, false);
        }
        let next1 = self.toks.get(self.pos + 1).map(|t| &t.kind);
        if !matches!(next1, Some(TokKind::Str(_)) | Some(TokKind::Ident(_))) {
            return (None, false);
        }
        self.next(); // 'else'
        let ate_reject = self.eat_ident("reject");
        let ate_paren = ate_reject && self.eat_sym("(");
        let res = match self.peek().kind.clone() {
            TokKind::Str(s) => {
                self.next();
                (Some(s), false)
            }
            TokKind::Ident(id) => {
                self.next();
                (Some(id), true)
            }
            _ => (None, false),
        };
        if ate_paren {
            let _ = self.eat_sym(")");
        }
        res
    }

    fn parse_where_stmt(
        &mut self,
        binding: String,
        store: String,
        span: Span,
    ) -> Result<Stmt, ParseError> {
        let (entity, _) = self.expect_ident()?;
        self.expect_sym(",")?;
        let (row_var, _) = self.expect_ident()?;
        self.expect_sym("=>")?;
        let predicate = self.parse_expr()?;
        let mut limit: Option<i128> = None;
        let mut includes: Vec<String> = Vec::new();
        let mut order_by: Vec<(String, String)> = Vec::new();
        while self.eat_sym(",") {
            if self.at_sym(")") {
                break;
            }
            let (opt, ospan) = self.expect_ident()?;
            self.expect_sym(":")?;
            match opt.as_str() {
                "limit" => {
                    let vt = self.next();
                    if let TokKind::Int(n) = vt.kind {
                        limit = Some(n);
                    } else {
                        return Err(ParseError {
                            code: "LXP001".to_string(),
                            message: "Db.where limit must be an integer".to_string(),
                            line: vt.line,
                            col: vt.col,
                        });
                    }
                }
                "include" => {
                    self.expect_sym("[")?;
                    while !self.at_sym("]") && !matches!(self.peek().kind, TokKind::Eof) {
                        let (fld, _) = self.expect_ident()?;
                        includes.push(fld);
                        if !self.eat_sym(",") {
                            break;
                        }
                    }
                    self.expect_sym("]")?;
                }
                "order_by" => {
                    self.expect_sym("[")?;
                    while !self.at_sym("]") && !matches!(self.peek().kind, TokKind::Eof) {
                        let (fld, _) = self.expect_ident()?;
                        let (dir, dspan) = self.expect_ident()?;
                        if !matches!(dir.as_str(), "asc" | "desc") {
                            return Err(ParseError {
                                code: "LXP001".to_string(),
                                message: format!("Db.where order_by direction must be `asc` or `desc`, got `{dir}`"),
                                line: dspan.line,
                                col: dspan.col,
                            });
                        }
                        order_by.push((fld, dir));
                        if !self.eat_sym(",") {
                            break;
                        }
                    }
                    self.expect_sym("]")?;
                }
                other => {
                    return Err(ParseError {
                        code: "LXP001".to_string(),
                        message: format!("unknown Db.where option '{other}'"),
                        line: ospan.line,
                        col: ospan.col,
                    });
                }
            }
        }
        self.expect_sym(")")?;
        self.skip_line();
        Ok(Stmt::Where {
            binding,
            store,
            entity,
            row_var,
            predicate,
            limit,
            includes,
            order_by,
            span,
        })
    }

    fn parse_stream(&mut self) -> Result<Stream, ParseError> {
        let tok = self.next(); // 'stream'
        let (name, _) = self.expect_ident()?;
        self.expect_sym(":")?;
        let tname = self.parse_type_name()?;
        let (kind, payload) = if let Some((k, rest)) = tname.split_once('<') {
            (k.to_string(), rest.trim_end_matches('>').trim().to_string())
        } else {
            (tname, String::new())
        };
        self.skip_line();
        Ok(Stream {
            name,
            kind,
            payload,
            span: Self::tok_span(&tok, 6),
        })
    }

    fn parse_param_list(&mut self) -> Result<Vec<Param>, ParseError> {
        self.expect_sym("(")?;
        let mut params = Vec::new();
        while !self.at_sym(")") && !matches!(self.peek().kind, TokKind::Eof) {
            let (pname, _) = self.expect_ident()?;
            self.expect_sym(":")?;
            let (pt, pargs) = self.parse_type_ref()?;
            params.push(Param { name: pname, type_name: pt, type_args: pargs });
            if !self.eat_sym(",") {
                break;
            }
        }
        self.expect_sym(")")?;
        Ok(params)
    }

    fn parse_stitch(&mut self) -> Result<Stitch, ParseError> {
        let tok = self.next(); // 'stitch'
        let (name, _) = self.expect_ident()?;
        let brace = self.parse_block_start()?;
        let mut items = Vec::new();
        while !self.at_block_end(brace) {
            self.skip_newlines();
            if self.at_block_end(brace) {
                break;
            }
            let _ = self.eat_sym("|");
            if !matches!(self.peek().kind, TokKind::Ident(_)) {
                self.skip_line();
                continue;
            }
            let (iname, _) = self.expect_ident()?;
            let params = if self.at_sym("(") {
                self.parse_param_list()?
            } else {
                Vec::new()
            };
            items.push((iname, params));
            self.skip_line();
        }
        self.eat_block_end(brace)?;
        Ok(Stitch {
            name,
            items,
            span: Self::tok_span(&tok, 6),
        })
    }

    fn parse_screen_ident_params(&mut self) -> Result<Vec<String>, ParseError> {
        self.expect_sym("(")?;
        let mut params = Vec::new();
        while !self.at_sym(")") && !matches!(self.peek().kind, TokKind::Eof) {
            params.push(self.expect_ident()?.0);
            if !self.eat_sym(",") {
                break;
            }
        }
        self.expect_sym(")")?;
        Ok(params)
    }

    fn parse_screen_block(&mut self) -> Result<Vec<ScreenStmt>, ParseError> {
        let brace = self.parse_block_start()?;
        let mut body = Vec::new();
        while !self.at_block_end(brace) {
            self.skip_newlines();
            if self.at_block_end(brace) {
                break;
            }
            body.push(self.parse_screen_stmt()?);
        }
        self.eat_block_end(brace)?;
        Ok(body)
    }

    fn parse_screen_if_tail(&mut self, span: Span) -> Result<ScreenStmt, ParseError> {
        let condition = self.parse_expr()?;
        let then_body = self.parse_screen_block()?;
        self.skip_newlines();
        let mut else_body = Vec::new();
        if self.eat_ident("elif") {
            let etok = self.peek().clone();
            else_body.push(self.parse_screen_if_tail(Self::tok_span(&etok, 4))?);
        } else if self.eat_ident("else") {
            if self.eat_ident("if") {
                let etok = self.peek().clone();
                else_body.push(self.parse_screen_if_tail(Self::tok_span(&etok, 2))?);
            } else {
                else_body = self.parse_screen_block()?;
            }
        }
        Ok(ScreenStmt::If {
            condition,
            then_body,
            else_body,
            span,
        })
    }

    fn parse_screen_stmt(&mut self) -> Result<ScreenStmt, ParseError> {
        if self.at_ident("if") {
            let tok = self.next();
            return self.parse_screen_if_tail(Self::tok_span(&tok, 2));
        }
        if self.at_ident("ensure") || self.at_ident("require") {
            let tok = self.next();
            let condition = self.parse_expr()?;
            let (reject_opt, reject_is_ident) = self.parse_optional_reject();
            let Some(reject) = reject_opt else {
                let t = self.peek();
                return Err(ParseError {
                    code: "LXP001".to_string(),
                    message: "expected `else reject(...)` in screen ensure".to_string(),
                    line: t.line,
                    col: t.col,
                });
            };
            self.skip_line();
            return Ok(ScreenStmt::Ensure {
                condition,
                reject,
                reject_is_ident,
                span: Self::tok_span(&tok, 6),
            });
        }
        if self.at_ident("send")
            && matches!(self.toks.get(self.pos + 1).map(|t| &t.kind), Some(TokKind::Ident(_)))
            && matches!(self.toks.get(self.pos + 2).map(|t| &t.kind), Some(TokKind::Sym(s)) if s == "(")
        {
            let tok = self.next(); // 'send'
            let (target, _) = self.expect_ident()?;
            let args = self.parse_named_args()?;
            self.skip_line();
            return Ok(ScreenStmt::Send {
                target,
                args,
                span: Self::tok_span(&tok, 4),
            });
        }
        let (target, tspan) = self.expect_ident()?;
        self.expect_sym("=")?;
        let value = self.parse_expr()?;
        self.skip_line();
        Ok(ScreenStmt::Assign {
            target,
            op: "=".to_string(),
            value,
            span: tspan,
        })
    }

    fn parse_screen_on_item(&mut self) -> Result<ScreenWhenItem, ParseError> {
        let tok = self.next(); // 'on'
        let on_span = Self::tok_span(&tok, 2);
        let (first, fspan) = self.expect_ident()?;
        match first.as_str() {
            "navigate" if self.at_sym("(") => {
                let params = self.parse_screen_ident_params()?;
                let body = self.parse_screen_block()?;
                Ok(ScreenWhenItem::Handler(ScreenHandler {
                    kind: "navigate".to_string(),
                    name: "navigate".to_string(),
                    params,
                    body,
                    span: on_span,
                }))
            }
            "accept" if matches!(self.peek().kind, TokKind::Ident(_)) => {
                let (target, _) = self.expect_ident()?;
                let params = self.parse_screen_ident_params()?;
                let body = self.parse_screen_block()?;
                Ok(ScreenWhenItem::Handler(ScreenHandler {
                    kind: "accept".to_string(),
                    name: target,
                    params,
                    body,
                    span: on_span,
                }))
            }
            "reject" if matches!(self.peek().kind, TokKind::Ident(_)) => {
                let (target, _) = self.expect_ident()?;
                if self.eat_sym(".") {
                    let ct = self.next();
                    let (code, code_is_ident) = match ct.kind {
                        TokKind::Str(s) => (s, false),
                        TokKind::Ident(id) => (id, true),
                        other => {
                            return Err(ParseError {
                                code: "LXP001".to_string(),
                                message: format!("expected error code or string in `on reject {target}.`, got {other:?}"),
                                line: ct.line,
                                col: ct.col,
                            });
                        }
                    };
                    let body = self.parse_screen_block()?;
                    Ok(ScreenWhenItem::RejectCase(ScreenRejectCase {
                        target,
                        code,
                        code_is_ident,
                        body,
                        span: on_span,
                    }))
                } else {
                    let params = self.parse_screen_ident_params()?;
                    let body = self.parse_screen_block()?;
                    Ok(ScreenWhenItem::Handler(ScreenHandler {
                        kind: "reject".to_string(),
                        name: target,
                        params,
                        body,
                        span: on_span,
                    }))
                }
            }
            _ => {
                if !self.at_sym("(") {
                    return Err(ParseError {
                        code: "LXP001".to_string(),
                        message: format!("expected '(' in screen handler `on {first}`"),
                        line: fspan.line,
                        col: fspan.col,
                    });
                }
                let params = self.parse_screen_ident_params()?;
                let body = self.parse_screen_block()?;
                Ok(ScreenWhenItem::Handler(ScreenHandler {
                    kind: "stitch".to_string(),
                    name: first,
                    params,
                    body,
                    span: on_span,
                }))
            }
        }
    }

    fn parse_screen_when(&mut self) -> Result<ScreenWhenBlock, ParseError> {
        let tok = self.next(); // 'when'
        let condition = self.parse_expr()?;
        let brace = self.parse_block_start()?;
        let mut items = Vec::new();
        while !self.at_block_end(brace) {
            self.skip_newlines();
            if self.at_block_end(brace) {
                break;
            }
            if self.at_ident("when") {
                items.push(ScreenWhenItem::When(self.parse_screen_when()?));
            } else if self.at_ident("on") {
                items.push(self.parse_screen_on_item()?);
            } else {
                let t = self.peek();
                return Err(ParseError {
                    code: "LXP001".to_string(),
                    message: format!("expected `on` or `when` inside screen when block, got {:?}", t.kind),
                    line: t.line,
                    col: t.col,
                });
            }
        }
        self.eat_block_end(brace)?;
        Ok(ScreenWhenBlock {
            condition,
            items,
            span: Self::tok_span(&tok, 4),
        })
    }

    fn parse_screen_value(&mut self, scoped: bool, span: Span) -> Result<ScreenValue, ParseError> {
        let (vname, _) = self.expect_ident()?;
        self.expect_sym(":")?;
        let (type_name, type_args) = self.parse_type_ref()?;
        self.expect_sym("=")?;
        let expression = self.parse_expr()?;
        let mirrors = if self.eat_ident("mirrors") {
            let (ent, _) = self.expect_ident()?;
            self.expect_sym(".")?;
            let (fld, _) = self.expect_ident()?;
            Some((ent, fld))
        } else {
            None
        };
        self.skip_line();
        Ok(ScreenValue {
            name: vname,
            type_name,
            type_args,
            expression,
            mirrors,
            scoped,
            span,
        })
    }

    fn parse_screen(&mut self) -> Result<ScreenDecl, ParseError> {
        let tok = self.next(); // 'screen'
        self.skip_newlines();
        let (name, _) = self.expect_ident()?;
        self.skip_newlines();
        if !self.eat_ident("via") {
            let t = self.peek();
            return Err(ParseError {
                code: "LXP001".to_string(),
                message: "expected 'via' after screen name".to_string(),
                line: t.line,
                col: t.col,
            });
        }
        self.skip_newlines();
        let (stitch, _) = self.expect_ident()?;
        self.skip_newlines();
        let brace = self.parse_block_start()?;
        let mut screen = ScreenDecl {
            name: name.clone(),
            stitch,
            state: Vec::new(),
            derives: Vec::new(),
            invariants: Vec::new(),
            routes: Vec::new(),
            handlers: Vec::new(),
            when_blocks: Vec::new(),
            reject_cases: Vec::new(),
            scopes: Vec::new(),
            collections: Vec::new(),
            span: Self::tok_span(&tok, 6),
        };
        while !self.at_block_end(brace) {
            self.skip_newlines();
            if self.at_block_end(brace) {
                break;
            }
            if self.at_ident("state") {
                let st = self.next();
                screen.state.push(self.parse_screen_value(false, Self::tok_span(&st, 5))?);
            } else if self.at_ident("scoped")
                && matches!(self.toks.get(self.pos + 1).map(|t| &t.kind), Some(TokKind::Ident(s)) if s == "state")
            {
                let st = self.next();
                self.next(); // 'state'
                screen.state.push(self.parse_screen_value(true, Self::tok_span(&st, 6))?);
            } else if self.at_ident("scope") {
                let st = self.next();
                let (field, _) = self.expect_ident()?;
                self.skip_line();
                screen.scopes.push(ScreenScope {
                    field,
                    span: Self::tok_span(&st, 5),
                });
            } else if self.at_ident("collection") {
                let st = self.next();
                let (cname, _) = self.expect_ident()?;
                self.expect_sym(":")?;
                let (item_type, _) = self.expect_ident()?;
                self.skip_line();
                screen.collections.push(ScreenCollection {
                    name: cname,
                    item_type,
                    span: Self::tok_span(&st, 10),
                });
            } else if self.at_ident("derive") {
                let st = self.next();
                let (vname, _) = self.expect_ident()?;
                self.expect_sym(":")?;
                let (type_name, type_args) = self.parse_type_ref()?;
                self.expect_sym("=")?;
                let expression = self.parse_expr()?;
                self.skip_line();
                screen.derives.push(ScreenValue {
                    name: vname,
                    type_name,
                    type_args,
                    expression,
                    mirrors: None,
                    scoped: false,
                    span: Self::tok_span(&st, 6),
                });
            } else if self.at_ident("invariant") {
                let st = self.next();
                let (iname, _) = self.expect_ident()?;
                self.expect_sym(":")?;
                let expr = self.parse_expr()?;
                let source = expr.to_source();
                self.skip_line();
                screen.invariants.push(Invariant {
                    name: iname,
                    expr,
                    scope: None,
                    pairwise_vars: None,
                    source,
                    span: Self::tok_span(&st, 9),
                });
            } else if self.at_ident("route") {
                let st = self.next();
                let (field, _) = self.expect_ident()?;
                let rbrace = self.parse_block_start()?;
                let mut arms = Vec::new();
                while !self.at_block_end(rbrace) {
                    self.skip_newlines();
                    if self.at_block_end(rbrace) {
                        break;
                    }
                    let (variant, _) = self.expect_ident()?;
                    self.expect_sym("=>")?;
                    let pt = self.next();
                    let TokKind::Str(path) = pt.kind else {
                        return Err(ParseError {
                            code: "LXP001".to_string(),
                            message: format!("expected route path string for `{variant}`, got {:?}", pt.kind),
                            line: pt.line,
                            col: pt.col,
                        });
                    };
                    arms.push((variant, path));
                    self.skip_line();
                }
                self.eat_block_end(rbrace)?;
                screen.routes.push(ScreenRoute {
                    field,
                    arms,
                    span: Self::tok_span(&st, 5),
                });
            } else if self.at_ident("when") {
                screen.when_blocks.push(self.parse_screen_when()?);
            } else if self.at_ident("on") {
                match self.parse_screen_on_item()? {
                    ScreenWhenItem::Handler(h) => screen.handlers.push(h),
                    ScreenWhenItem::RejectCase(rc) => screen.reject_cases.push(rc),
                    ScreenWhenItem::When(w) => screen.when_blocks.push(w),
                }
            } else {
                let t = self.peek();
                return Err(ParseError {
                    code: "LXP001".to_string(),
                    message: format!("unexpected token in screen `{name}`: {:?}", t.kind),
                    line: t.line,
                    col: t.col,
                });
            }
        }
        self.eat_block_end(brace)?;
        self.push_unverified(format!("screen `{name}`"), &tok);
        Ok(screen)
    }

    fn parse_seam_block(&mut self) -> Result<Vec<SeamStmt>, ParseError> {
        self.skip_newlines();
        let brace = self.parse_block_start()?;
        let mut stmts = Vec::new();
        while !self.at_block_end(brace) {
            self.skip_newlines();
            if self.at_block_end(brace) {
                break;
            }
            stmts.push(self.parse_seam_stmt()?);
        }
        self.eat_block_end(brace)?;
        Ok(stmts)
    }

    fn parse_seam_if_tail(&mut self, span: Span) -> Result<SeamStmt, ParseError> {
        let condition = self.parse_expr()?;
        let then_body = self.parse_seam_block()?;
        self.skip_newlines();
        let mut else_body = Vec::new();
        if self.eat_ident("elif") {
            let etok = self.peek().clone();
            else_body.push(self.parse_seam_if_tail(Self::tok_span(&etok, 4))?);
        } else if self.eat_ident("else") {
            if self.eat_ident("if") {
                let etok = self.peek().clone();
                else_body.push(self.parse_seam_if_tail(Self::tok_span(&etok, 2))?);
            } else {
                else_body = self.parse_seam_block()?;
            }
        }
        Ok(SeamStmt::If {
            condition,
            then_body,
            else_body,
            span,
        })
    }

    fn parse_seam_stmt(&mut self) -> Result<SeamStmt, ParseError> {
        let tok = self.peek().clone();
        let span = Self::tok_span(&tok, 1);
        if self.eat_ident("invoke") {
            let (contract, _) = self.expect_ident()?;
            let args = self.parse_named_args()?;
            self.skip_newlines();
            return Ok(SeamStmt::Invoke {
                contract,
                args,
                span: Self::tok_span(&tok, 6),
            });
        }
        if self.eat_ident("while") {
            let condition = self.parse_expr()?;
            let body = self.parse_seam_block()?;
            return Ok(SeamStmt::While {
                condition,
                body,
                span: Self::tok_span(&tok, 5),
            });
        }
        if self.eat_ident("if") {
            return self.parse_seam_if_tail(Self::tok_span(&tok, 2));
        }
        if self.eat_ident("match") {
            let subject = self.parse_expr()?;
            self.skip_newlines();
            let brace = self.parse_block_start()?;
            let mut arms = Vec::new();
            while !self.at_block_end(brace) {
                self.skip_newlines();
                if self.at_block_end(brace) {
                    break;
                }
                let atok = self.peek().clone();
                let (pattern_kind, name, bindings) = if self.eat_ident("_") {
                    ("wildcard".to_string(), None, Vec::new())
                } else {
                    let (pname, _) = self.expect_ident()?;
                    if self.eat_sym("(") {
                        let mut bs = Vec::new();
                        while !self.at_sym(")") && !matches!(self.peek().kind, TokKind::Eof) {
                            bs.push(self.expect_ident()?.0);
                            if !self.eat_sym(",") {
                                break;
                            }
                        }
                        self.expect_sym(")")?;
                        ("ctor".to_string(), Some(pname), bs)
                    } else {
                        ("bare".to_string(), Some(pname), Vec::new())
                    }
                };
                let body = if self.eat_sym("=>") {
                    self.parse_seam_block()?
                } else {
                    self.parse_seam_block()?
                };
                arms.push(SeamMatchArm {
                    pattern_kind,
                    name,
                    bindings,
                    body,
                    span: Self::tok_span(&atok, 1),
                });
            }
            self.eat_block_end(brace)?;
            return Ok(SeamStmt::Match {
                subject,
                arms,
                span: Self::tok_span(&tok, 5),
            });
        }
        if self.eat_ident("ensure") || self.eat_ident("require") {
            let condition = self.parse_expr()?;
            let (reject_opt, reject_is_ident) = self.parse_optional_reject();
            let Some(reject) = reject_opt else {
                let t = self.peek();
                return Err(ParseError {
                    code: "LXP001".to_string(),
                    message: "expected `else reject(...)` in seam ensure".to_string(),
                    line: t.line,
                    col: t.col,
                });
            };
            self.skip_line();
            return Ok(SeamStmt::Ensure {
                condition,
                reject,
                reject_is_ident,
                span: Self::tok_span(&tok, 6),
            });
        }
        let is_linear = self.at_ident("linear")
            && matches!(self.toks.get(self.pos + 1).map(|t| &t.kind), Some(TokKind::Ident(s)) if s == "let");
        if is_linear {
            self.next();
        }
        if self.eat_ident("let") {
            let (binding, _) = self.expect_ident()?;
            let type_ref = if self.eat_sym(":") {
                Some(
                    self.parse_type_name()?
                        .split('(')
                        .next()
                        .unwrap_or("")
                        .to_string(),
                )
            } else {
                None
            };
            self.expect_sym("=")?;
            let value = self.parse_expr()?;
            self.skip_line();
            return Ok(SeamStmt::Let {
                binding,
                type_ref,
                is_linear,
                value,
                span,
            });
        }
        let is_set = self.at_ident("set")
            && matches!(self.toks.get(self.pos + 1).map(|t| &t.kind), Some(TokKind::Ident(_)));
        if is_set {
            self.next();
        }
        let (target, tspan) = self.expect_ident()?;
        let op_tok = self.next();
        let op = match op_tok.kind {
            TokKind::Sym(s) if matches!(s.as_str(), "=" | "+=" | "-=") => s,
            other => {
                return Err(ParseError {
                    code: "LXP001".to_string(),
                    message: format!("expected assignment operator in seam, got {other:?}"),
                    line: op_tok.line,
                    col: op_tok.col,
                });
            }
        };
        let value = self.parse_expr()?;
        self.skip_line();
        Ok(SeamStmt::Assign {
            target,
            op,
            value,
            is_set,
            span: tspan,
        })
    }

    fn parse_seam(&mut self) -> Result<Seam, ParseError> {
        let tok = self.next(); // 'seam'
        let (name, _) = self.expect_ident()?;
        let params = if self.at_sym("(") {
            self.parse_param_list()?
        } else {
            Vec::new()
        };
        let binds = if self.eat_ident("binds") {
            Some(self.expect_ident()?.0)
        } else {
            None
        };
        self.skip_newlines();
        let brace = self.parse_block_start()?;
        let mut guarantees = Vec::new();
        let mut idempotency = None;
        let mut decreases = None;
        let mut waivers = Vec::new();
        let mut body = Vec::new();
        let mut stitch_param = None;
        let mut on_stitch_body = Vec::new();
        let mut has_on_stitch = false;
        let mut has_on_run = false;
        while !self.at_block_end(brace) {
            self.skip_newlines();
            if self.at_block_end(brace) {
                break;
            }
            if self.eat_ident("guarantee") {
                let _ = self.eat_sym(":");
                while !matches!(self.peek().kind, TokKind::Newline | TokKind::Dedent | TokKind::Eof)
                    && !self.at_sym("}")
                    && !self.at_ident("onRun")
                    && !self.at_ident("on")
                    && !self.at_ident("idempotency")
                    && !self.at_ident("decreases")
                    && !self.at_ident("@infinite")
                    && !self.at_ident("@unchecked")
                {
                    if self.eat_sym(",") {
                        continue;
                    }
                    if let TokKind::Ident(g) = self.next().kind {
                        guarantees.push(g);
                    } else {
                        break;
                    }
                }
                self.skip_newlines();
            } else if self.eat_ident("idempotency") {
                let _ = self.eat_sym(":");
                idempotency = Some(self.expect_ident()?.0);
                self.skip_newlines();
            } else if self.eat_ident("decreases") {
                decreases = Some(self.expect_ident()?.0);
                self.skip_newlines();
            } else if self.eat_ident("@infinite") {
                waivers.push("@infinite".to_string());
                self.skip_newlines();
            } else if self.eat_ident("@unchecked") {
                waivers.push("@unchecked".to_string());
                self.skip_newlines();
            } else if self.eat_ident("onRun") {
                has_on_run = true;
                body.extend(self.parse_seam_block()?);
            } else if self.at_ident("on")
                && matches!(self.toks.get(self.pos + 1).map(|t| &t.kind), Some(TokKind::Ident(s)) if s == "stitch")
            {
                let stok = self.next(); // 'on'
                self.next(); // 'stitch'
                if stitch_param.is_some() {
                    return Err(ParseError {
                        code: "LXP001".to_string(),
                        message: format!("duplicate 'on stitch' handler in seam {name}"),
                        line: stok.line,
                        col: stok.col,
                    });
                }
                self.expect_sym("(")?;
                let (sparam, _) = self.expect_ident()?;
                self.expect_sym(")")?;
                has_on_stitch = true;
                stitch_param = Some(sparam);
                on_stitch_body.extend(self.parse_seam_block()?);
            } else {
                // Allow indent-style metadata lines like `binds: Feeds` in legacy tests that
                // are not part of the seam body syntax.
                self.skip_block_or_line()?;
            }
        }
        self.eat_block_end(brace)?;
        Ok(Seam {
            name,
            params,
            binds,
            guarantees,
            idempotency,
            decreases,
            waivers,
            body,
            stitch_param,
            on_stitch_body,
            has_on_stitch,
            has_on_run,
            span: Self::tok_span(&tok, 4),
        })
    }

    fn parse_stmt(&mut self) -> Result<Stmt, ParseError> {
        let t = self.peek().clone();
        let span = Span {
            line: t.line,
            col: t.col,
            end_line: t.line,
            end_col: t.col + 1,
        };
        if self.eat_ident("require") || self.eat_ident("ensure") {
            let cond = self.parse_expr()?;
            let source = cond.to_source();
            let (reject, reject_is_ident) = self.parse_optional_reject();
            self.skip_line();
            return Ok(Stmt::Ensure {
                condition: cond,
                source,
                reject,
                reject_is_ident,
                span,
            });
        }
        let is_linear = self.at_ident("linear")
            && matches!(self.toks.get(self.pos + 1).map(|t| &t.kind), Some(TokKind::Ident(s)) if s == "let");
        if is_linear {
            self.next();
        }
        if self.eat_ident("let") {
            let (binding, _) = self.expect_ident()?;
            let type_ref = if self.eat_sym(":") {
                Some(
                    self.parse_type_name()?
                        .split('(')
                        .next()
                        .unwrap_or("")
                        .to_string(),
                )
            } else {
                None
            };
            self.expect_sym("=")?;
            let val = self.parse_expr()?;
            let source = val.to_source();
            self.skip_line();
            return Ok(Stmt::Let {
                binding,
                type_ref,
                is_linear,
                value: val,
                source,
                span,
            });
        }
        if self.eat_ident("if") {
            return self.parse_if_tail(span);
        }
        if self.eat_ident("for") {
            let (var, _) = self.expect_ident()?;
            if !self.eat_ident("in") {
                let tk = self.peek();
                return Err(ParseError {
                    code: "LXP001".to_string(),
                    message: format!("expected `in` in for statement, got {:?}", tk.kind),
                    line: tk.line,
                    col: tk.col,
                });
            }
            let iterable = self.parse_expr()?;
            let brace = self.parse_block_start()?;
            let mut body = Vec::new();
            while !self.at_block_end(brace) {
                self.skip_newlines();
                if self.at_block_end(brace) {
                    break;
                }
                body.push(self.parse_stmt()?);
            }
            self.eat_block_end(brace)?;
            return Ok(Stmt::For { var, iterable, body, span });
        }
        if self.eat_ident("while") {
            let condition = self.parse_expr()?;
            let mut invariants = Vec::new();
            let mut decreases = Vec::new();
            while self.at_ident("invariant") || self.at_ident("decreases") {
                if self.eat_ident("invariant") {
                    invariants.push(self.parse_expr()?);
                } else {
                    self.next();
                    decreases.push(self.parse_expr()?);
                }
            }
            let brace = self.parse_block_start()?;
            let mut body = Vec::new();
            while !self.at_block_end(brace) {
                self.skip_newlines();
                if self.at_block_end(brace) {
                    break;
                }
                if self.eat_ident("invariant") {
                    invariants.push(self.parse_expr()?);
                    self.skip_line();
                } else if self.eat_ident("decreases") {
                    decreases.push(self.parse_expr()?);
                    self.skip_line();
                } else {
                    body.push(self.parse_stmt()?);
                }
            }
            self.eat_block_end(brace)?;
            return Ok(Stmt::While { condition, invariants, decreases, body, span });
        }
        if self.eat_ident("return") {
            let value = self.parse_expr()?;
            self.skip_line();
            return Ok(Stmt::Return { value, span });
        }
        if self.eat_ident("outcome") {
            let (name, _) = self.expect_ident()?;
            self.skip_line();
            return Ok(Stmt::Outcome { name, span });
        }

        // `set x = ...` / `set x += ...` is the Pythonic assignment keyword.
        if self.at_ident("set")
            && matches!(self.toks.get(self.pos + 1).map(|t| &t.kind), Some(TokKind::Ident(_)))
        {
            self.next();
        }

        // Assignment, Lookup (`b = Db.get(Box, id)`), Construct, or `Db.save(...)`
        let expr = self.parse_postfix()?;
        if self.at_sym("=") || self.at_sym("+=") || self.at_sym("-=") {
            let op = match self.next().kind {
                TokKind::Sym(s) => s,
                _ => unreachable!(),
            };
            // Check for `b = Db.where(...)`, `b = Db.get(Entity, ...)`, `b = Db.count/...`, or `b = Entity(...)`
            if op == "=" {
                if let Expr::Name(ref binding) = expr {
                    if let (
                        Some(TokKind::Ident(store)),
                        Some(TokKind::Sym(dot)),
                        Some(TokKind::Ident(method)),
                        Some(TokKind::Sym(lparen)),
                    ) = (
                        self.toks.get(self.pos).map(|t| &t.kind),
                        self.toks.get(self.pos + 1).map(|t| &t.kind),
                        self.toks.get(self.pos + 2).map(|t| &t.kind),
                        self.toks.get(self.pos + 3).map(|t| &t.kind),
                    ) {
                        if dot == "." && method == "where" && lparen == "(" {
                            let store_name = store.clone();
                            self.pos += 4;
                            return self.parse_where_stmt(binding.clone(), store_name, span);
                        }
                    }
                    let rhs = self.parse_expr()?;
                    if let Expr::Patch { patches } = rhs {
                        self.skip_line();
                        return Ok(Stmt::Patch {
                            binding: binding.clone(),
                            patches,
                            span,
                        });
                    }
                    if let Expr::Call(ref cname, ref args) = rhs {
                        if let Some((store_name, method)) = cname.rsplit_once('.') {
                            if matches!(method, "count" | "sum" | "min" | "max" | "group") {
                                let arg_names = std::mem::take(&mut self.last_arg_names);
                                self.skip_line();
                                let mut field: Option<String> = None;
                                let mut group_by: Option<String> = None;
                                let mut group_limit: Option<i128> = None;
                                let mut group_count = false;
                                if matches!(method, "sum" | "min" | "max") {
                                    if let Some(Expr::Binary(_, arrow, sel)) = args.get(1) {
                                        if arrow == "=>" {
                                            if let Expr::Field(_, fld) = sel.as_ref() {
                                                field = Some(fld.clone());
                                            }
                                        }
                                    }
                                } else if method == "group" {
                                    for (name_opt, arg_expr) in arg_names.iter().zip(args.iter()).skip(2) {
                                        match name_opt.as_deref() {
                                            Some("by") => {
                                                if let Expr::Field(_, fld) = arg_expr {
                                                    group_by = Some(fld.clone());
                                                }
                                            }
                                            Some("limit") => {
                                                if let Expr::IntLit(n) = arg_expr {
                                                    group_limit = Some(*n);
                                                }
                                            }
                                            Some("count") => {
                                                if matches!(arg_expr, Expr::BoolLit(true)) {
                                                    group_count = true;
                                                }
                                            }
                                            Some("sum") => {
                                                if let Expr::Field(_, fld) = arg_expr {
                                                    field = Some(fld.clone());
                                                }
                                            }
                                            _ => {}
                                        }
                                    }
                                }
                                let pred_idx = if matches!(method, "sum" | "min" | "max") { 2 } else { 1 };
                                if let (Some(Expr::Name(ent_name)), Some(pred_arg)) = (args.first(), args.get(pred_idx)) {
                                    if let Expr::Binary(ref lv, ref arrow, ref pred) = pred_arg {
                                        if arrow == "=>" {
                                            if let Expr::Name(ref row_var) = **lv {
                                                return Ok(Stmt::Aggregate {
                                                    binding: binding.clone(),
                                                    store: store_name.to_string(),
                                                    method: method.to_string(),
                                                    entity: ent_name.clone(),
                                                    row_var: row_var.clone(),
                                                    predicate: (**pred).clone(),
                                                    field,
                                                    group_by,
                                                    group_limit,
                                                    group_count,
                                                    span,
                                                });
                                            }
                                        }
                                    }
                                }
                                return Ok(Stmt::Other {
                                    kind: "AggregateStatement".to_string(),
                                    span,
                                });
                            }
                        }
                        if cname.ends_with(".where") {
                            self.skip_line();
                            return Ok(Stmt::Other {
                                kind: "WhereStatement".to_string(),
                                span,
                            });
                        } else if cname.ends_with(".get") && args.len() == 2 {
                            if let (Some(Expr::Name(ent_name)), Some(key)) = (args.first(), args.get(1)) {
                                let (reject, reject_is_ident) = self.parse_optional_reject();
                                self.skip_line();
                                return Ok(Stmt::Lookup {
                                    binding: binding.clone(),
                                    entity: ent_name.clone(),
                                    key: key.clone(),
                                    reject,
                                    reject_is_ident,
                                    span,
                                });
                            }
                        } else if cname.chars().next().is_some_and(|c| c.is_ascii_uppercase()) && !cname.contains('.') {
                            // Every field must be named; otherwise the values cannot be
                            // attributed to fields, so the statement is left unmodelled.
                            let names = std::mem::take(&mut self.last_arg_names);
                            if names.len() == args.len() && names.iter().all(Option::is_some) {
                                let fields = names
                                    .into_iter()
                                    .zip(args.iter())
                                    .map(|(n, v)| (n.unwrap_or_default(), v.clone(), v.to_source()))
                                    .collect();
                                self.skip_line();
                                return Ok(Stmt::Construct {
                                    binding: binding.clone(),
                                    entity: cname.clone(),
                                    fields,
                                    span,
                                });
                            }
                            self.skip_line();
                            return Ok(Stmt::Other {
                                kind: "ConstructStatement".to_string(),
                                span,
                            });
                        }
                    }
                    let source = rhs.to_source();
                    self.skip_line();
                    return Ok(Stmt::Assign {
                        target: expr,
                        op,
                        value: rhs,
                        source,
                        span,
                    });
                }
            }
            let rhs = self.parse_expr()?;
            let source = rhs.to_source();
            self.skip_line();
            return Ok(Stmt::Assign {
                target: expr,
                op,
                value: rhs,
                source,
                span,
            });
        }
        if let Expr::Call(ref cname, ref args) = expr {
            if cname.ends_with(".emit") && args.len() == 1 {
                self.skip_line();
                return Ok(Stmt::Emit {
                    stream: cname.trim_end_matches(".emit").to_string(),
                    value: args[0].clone(),
                    span,
                });
            }
            if cname.ends_with(".delete") && !args.is_empty() {
                self.skip_line();
                return Ok(Stmt::Delete {
                    store: cname.trim_end_matches(".delete").to_string(),
                    targets: args.clone(),
                    span,
                });
            }
            if cname.ends_with(".save") {
                let bindings = args
                    .iter()
                    .map(|arg| match arg {
                        Expr::Name(name) => Some(name.clone()),
                        _ => None,
                    })
                    .collect::<Option<Vec<_>>>();
                self.skip_line();
                return Ok(match bindings {
                    Some(bindings) => Stmt::Save { bindings, span },
                    None => Stmt::Other { kind: INVALID_SAVE_ARGUMENTS.to_string(), span },
                });
            }
        }
        // Unknown statement (`for ... {`, `match ...`): skip it with its body, balanced,
        // so its closing brace cannot end the enclosing block. The prover treats
        // `Stmt::Other` as needing Z3, so this never passes silently.
        self.skip_block_or_line()?;
        Ok(Stmt::Other {
            kind: "ExprStatement".to_string(),
            span,
        })
    }

    fn parse_if_tail(&mut self, span: Span) -> Result<Stmt, ParseError> {
        let cond = self.parse_expr()?;
        let source = cond.to_source();
        let brace = self.parse_block_start()?;
        let mut then_body = Vec::new();
        while !self.at_block_end(brace) {
            self.skip_newlines();
            if self.at_block_end(brace) {
                break;
            }
            then_body.push(self.parse_stmt()?);
        }
        self.eat_block_end(brace)?;
        self.skip_newlines();
        let mut else_body = Vec::new();
        if self.eat_ident("elif") {
            let etok = self.peek().clone();
            let espan = Span { line: etok.line, col: etok.col, end_line: etok.line, end_col: etok.col + 1 };
            else_body.push(self.parse_if_tail(espan)?);
        } else if self.eat_ident("else") {
            if self.eat_ident("if") {
                let etok = self.peek().clone();
                let espan = Span { line: etok.line, col: etok.col, end_line: etok.line, end_col: etok.col + 1 };
                else_body.push(self.parse_if_tail(espan)?);
            } else {
                let ebrace = self.parse_block_start()?;
                while !self.at_block_end(ebrace) {
                    self.skip_newlines();
                    if self.at_block_end(ebrace) {
                        break;
                    }
                    else_body.push(self.parse_stmt()?);
                }
                self.eat_block_end(ebrace)?;
            }
        }
        Ok(Stmt::If {
            condition: cond,
            source,
            then_body,
            else_body,
            span,
        })
    }
}

pub fn parse_source(source: &str) -> Result<Program, ParseError> {
    let toks = tokenize(source)?;
    let mut cursor = Cursor {
        toks,
        pos: 0,
        unsupported: Vec::new(),
        last_arg_names: Vec::new(),
    };
    cursor.parse_program()
}
