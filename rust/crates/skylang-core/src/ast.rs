//! AST types for the zero-dependency Rust Loom parser and constructive E3 prover.

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Span {
    pub line: usize,
    pub col: usize,
    pub end_line: usize,
    pub end_col: usize,
}

impl Span {
    pub fn zero() -> Self {
        Self {
            line: 1,
            col: 1,
            end_line: 1,
            end_col: 1,
        }
    }
}

#[derive(Debug, Clone)]
pub struct Program {
    pub fabrics: Vec<String>,
    pub imports: Vec<(String, Span)>,
    pub systems: Vec<System>,
    /// Top-level `transition Name(from: A, to: B)` migrations (structure only; their
    /// proof obligations are checked by the Python compiler, so each is also `unsupported`).
    pub transitions: Vec<String>,
    /// Declarations the native subset recognised as present but does not model.
    /// The constructive prover refuses to pass a program with any of these (`LXE303`).
    pub unsupported: Vec<Unsupported>,
    /// True once `ergonomics::desugar_ergonomics` has run on this program.
    pub ergonomics_desugared: bool,
}

#[derive(Debug, Clone)]
pub struct Unsupported {
    pub construct: String,
    pub span: Span,
}

#[derive(Debug, Clone)]
pub struct System {
    pub name: String,
    pub refines: Option<String>,
    pub dof: Option<i64>,
    pub entities: Vec<Entity>,
    pub records: Vec<Record>,
    pub adts: Vec<Adt>,
    pub refinements: Vec<Refinement>,
    pub policies: Vec<Policy>,
    pub relations: Vec<Relation>,
    pub defs: Vec<Def>,
    /// Read-only `query` declarations (bodies are verified only by the Python compiler).
    pub queries: Vec<QueryDecl>,
    pub stores: Vec<Store>,
    pub streams: Vec<Stream>,
    pub stitches: Vec<Stitch>,
    pub seams: Vec<Seam>,
    pub principals: Vec<Principal>,
    pub contracts: Vec<Contract>,
    pub workflows: Vec<WorkflowDecl>,
    pub screens: Vec<ScreenDecl>,
    pub views: Vec<String>,
    pub fabrics: Vec<(String, String, Span)>,
    pub forges: Vec<(String, String, Span)>,
    /// `fn` signatures declared in `forge` / `fabric` blocks, named `Module.fn`.
    pub functions: Vec<FnSig>,
    pub errors: Vec<ErrorDecl>,
    pub guards: Vec<GuardDecl>,
    pub caller_principal: Option<String>,
    pub retry_policies: Vec<RetryPolicyDecl>,
    pub crons: Vec<CronDecl>,
    pub abstract_contracts: Vec<String>,
    pub collapses: Vec<(String, String, Span)>,
    pub span: Span,
}

/// Solidity-style typed error declaration (`error Name [= "CODE"]`).
#[derive(Debug, Clone)]
pub struct ErrorDecl {
    pub name: String,
    pub code: String,
    pub span: Span,
}

/// Guard invocation in a `uses G(...)` clause.
#[derive(Debug, Clone)]
pub struct GuardCall {
    pub name: String,
    pub positional_args: Vec<Expr>,
    pub named_args: Vec<(String, Expr)>,
    pub span: Span,
}

/// Reusable, hygienic precondition block (`guard Name(params) [uses ...] { ... }`).
#[derive(Debug, Clone)]
pub struct GuardDecl {
    pub name: String,
    pub params: Vec<Param>,
    pub guards: Vec<GuardCall>,
    pub body: Vec<Stmt>,
    pub span: Span,
}

/// Named workflow call retry/timeout policy (`retry_policy Name { retries N timeout M }`).
#[derive(Debug, Clone)]
pub struct RetryPolicyDecl {
    pub name: String,
    pub retries: Option<i64>,
    pub timeout_ms: Option<i64>,
    pub span: Span,
}

/// Scheduled trigger declaration (`cron Name "0 * * * *" { invoke|workflow Target(...) }`).
#[derive(Debug, Clone)]
pub struct CronDecl {
    pub name: String,
    pub schedule: String,
    pub action_kind: String,
    pub target: String,
    pub args: Vec<(String, Expr)>,
    pub span: Span,
}

/// Read-only query declaration (`query Name(params) -> ReturnType [uses ...] [ensures ...] { ... }`).
#[derive(Debug, Clone)]
pub struct QueryDecl {
    pub name: String,
    pub params: Vec<Param>,
    pub return_type: String,
    pub guards: Vec<GuardCall>,
    pub ensures: Vec<Expr>,
    pub body: Vec<Stmt>,
    pub span: Span,
}

/// Outcome route arm inside a workflow invoke step (`on outcome { Out => invoke C(...) }`).
#[derive(Debug, Clone)]
pub struct OutcomeRoute {
    pub outcome: String,
    pub contract: String,
    pub args: Vec<(String, Expr)>,
    pub span: Span,
}

/// Step inside a durable `workflow` declaration.
#[derive(Debug, Clone)]
pub enum WorkflowStep {
    Invoke {
        name: String,
        contract: String,
        args: Vec<(String, Expr)>,
        compensate_contract: Option<String>,
        compensate_args: Vec<(String, Expr)>,
        outcome_routes: Vec<OutcomeRoute>,
        span: Span,
    },
    Call {
        name: String,
        function: String,
        args: Vec<(String, Expr)>,
        result: Option<String>,
        policy: Option<String>,
        retries: i64,
        retries_explicit: bool,
        timeout_ms: Option<i64>,
        compensate_contract: Option<String>,
        compensate_args: Vec<(String, Expr)>,
        span: Span,
    },
    If {
        condition: Expr,
        then_steps: Vec<WorkflowStep>,
        else_steps: Vec<WorkflowStep>,
        span: Span,
    },
}

/// Durable saga workflow declaration (`workflow Name(params) { steps }`).
#[derive(Debug, Clone)]
pub struct WorkflowDecl {
    pub name: String,
    pub params: Vec<Param>,
    pub steps: Vec<WorkflowStep>,
    pub span: Span,
}

/// State or derived value inside a verified `screen` declaration.
#[derive(Debug, Clone)]
pub struct ScreenValue {
    pub name: String,
    pub type_name: String,
    pub expression: Expr,
    pub mirrors: Option<(String, String)>,
    pub scoped: bool,
    pub span: Span,
}

/// Scope declaration inside a verified `screen` (`scope field`).
#[derive(Debug, Clone)]
pub struct ScreenScope {
    pub field: String,
    pub span: Span,
}

/// Collection projection inside a verified `screen` (`collection name: ItemType`).
#[derive(Debug, Clone)]
pub struct ScreenCollection {
    pub name: String,
    pub item_type: String,
    pub span: Span,
}

/// Route mapping inside a verified `screen` (`route field { Variant => "/path" }`).
#[derive(Debug, Clone)]
pub struct ScreenRoute {
    pub field: String,
    pub arms: Vec<(String, String)>,
    pub span: Span,
}

/// Statement inside a verified `screen` handler or reject case.
#[derive(Debug, Clone)]
pub enum ScreenStmt {
    Assign {
        target: String,
        op: String,
        value: Expr,
        span: Span,
    },
    Ensure {
        condition: Expr,
        reject: String,
        reject_is_ident: bool,
        span: Span,
    },
    If {
        condition: Expr,
        then_body: Vec<ScreenStmt>,
        else_body: Vec<ScreenStmt>,
        span: Span,
    },
    Send {
        target: String,
        args: Vec<(String, Expr)>,
        span: Span,
    },
}

/// Event/response handler inside a verified `screen` declaration.
#[derive(Debug, Clone)]
pub struct ScreenHandler {
    pub kind: String, // "stitch" | "navigate" | "accept" | "reject"
    pub name: String,
    pub params: Vec<String>,
    pub body: Vec<ScreenStmt>,
    pub span: Span,
}

/// Exhaustive per-code reject handler (`on reject Target.Case { ... }`).
#[derive(Debug, Clone)]
pub struct ScreenRejectCase {
    pub target: String,
    pub code: String,
    pub code_is_ident: bool,
    pub body: Vec<ScreenStmt>,
    pub span: Span,
}

/// Item nested inside a `screen` `when <cond> { ... }` block.
#[derive(Debug, Clone)]
pub enum ScreenWhenItem {
    Handler(ScreenHandler),
    RejectCase(ScreenRejectCase),
    When(ScreenWhenBlock),
}

/// Guarded XState-style `when <cond> { ... }` block inside a `screen`.
#[derive(Debug, Clone)]
pub struct ScreenWhenBlock {
    pub condition: Expr,
    pub items: Vec<ScreenWhenItem>,
    pub span: Span,
}

/// Verified UI state machine declaration (`screen Name via Stitch { ... }`).
#[derive(Debug, Clone)]
pub struct ScreenDecl {
    pub name: String,
    pub stitch: String,
    pub state: Vec<ScreenValue>,
    pub derives: Vec<ScreenValue>,
    pub invariants: Vec<Invariant>,
    pub routes: Vec<ScreenRoute>,
    pub handlers: Vec<ScreenHandler>,
    pub when_blocks: Vec<ScreenWhenBlock>,
    pub reject_cases: Vec<ScreenRejectCase>,
    pub scopes: Vec<ScreenScope>,
    pub collections: Vec<ScreenCollection>,
    pub span: Span,
}

/// A foreign function's declared contract (`fn f(..) -> T requires .. ensures ..`).
#[derive(Debug, Clone)]
pub struct FnSig {
    pub name: String,
    pub params: Vec<Param>,
    pub return_type: String,
    pub requires: Vec<Expr>,
    pub ensures: Vec<Expr>,
}

#[derive(Debug, Clone)]
pub struct Entity {
    pub name: String,
    pub fields: Vec<Field>,
    pub invariants: Vec<Invariant>,
    pub uniques: Vec<Vec<String>>,
    pub indexes: Vec<Vec<String>>,
    pub transitions: Vec<StateTransitions>,
    pub span: Span,
}

/// `transitions <field> { From -> To | To2 ... }`: allowed Enum state changes.
#[derive(Debug, Clone)]
pub struct StateTransitions {
    pub field: String,
    pub rules: Vec<(String, Vec<String>)>,
    pub span: Span,
}

#[derive(Debug, Clone)]
pub struct Record {
    pub name: String,
    pub fields: Vec<Field>,
    pub span: Span,
}

/// `type Name = | Variant(field: T, ...) | ...`
#[derive(Debug, Clone)]
pub struct Adt {
    pub name: String,
    pub variants: Vec<(String, Vec<Field>)>,
    pub span: Span,
}

/// `refine Name: Base where <predicate over self>`
#[derive(Debug, Clone)]
pub struct Refinement {
    pub name: String,
    pub base_type: String,
    pub predicate: Expr,
    pub span: Span,
}

/// `policy Name on [create|update|read] Entity[.field]: <expr>`
#[derive(Debug, Clone)]
pub struct Policy {
    pub name: String,
    pub entity: String,
    pub field: Option<String>,
    pub expr: Expr,
    pub action: Option<String>,
    pub span: Span,
}

/// `relation Name on [create|update] Entity(a -> B, ...): <expr>`
#[derive(Debug, Clone)]
pub struct Relation {
    pub name: String,
    pub entity: String,
    pub bindings: Vec<(String, String)>,
    pub expr: Expr,
    pub scope: Option<String>,
    pub span: Span,
}

/// `def name(params) -> T: <body>`; the body is kept opaque (calls are unknown to E3).
#[derive(Debug, Clone)]
pub struct Def {
    pub name: String,
    pub params: Vec<Param>,
    pub return_type: String,
    pub span: Span,
}

#[derive(Debug, Clone)]
pub struct Field {
    pub name: String,
    pub type_name: String,
    pub span: Span,
}

#[derive(Debug, Clone)]
pub struct Invariant {
    pub name: String,
    pub expr: Expr,
    pub scope: Option<String>,
    pub source: String,
    pub span: Span,
}

#[derive(Debug, Clone)]
pub struct Store {
    pub name: String,
    pub kind: String,
    pub entity: String,
    pub span: Span,
}

#[derive(Debug, Clone)]
pub struct Stream {
    pub name: String,
    pub kind: String,
    pub payload: String,
    pub span: Span,
}

#[derive(Debug, Clone)]
pub struct Stitch {
    pub name: String,
    pub items: Vec<(String, Vec<Param>)>,
    pub span: Span,
}

#[derive(Debug, Clone)]
pub struct Seam {
    pub name: String,
    pub params: Vec<Param>,
    pub binds: Option<String>,
    pub guarantees: Vec<String>,
    pub has_on_stitch: bool,
    pub has_on_run: bool,
    pub span: Span,
}

#[derive(Debug, Clone)]
pub struct Principal {
    pub name: String,
    pub fields: Vec<Field>,
    pub span: Span,
}

#[derive(Debug, Clone)]
pub struct Param {
    pub name: String,
    pub type_name: String,
}

#[derive(Debug, Clone)]
pub struct Contract {
    pub name: String,
    pub modifiers: Vec<String>,
    pub params: Vec<Param>,
    pub guards: Vec<GuardCall>,
    pub guarantees: Vec<String>,
    pub outcomes: Vec<String>,
    pub ensures: Vec<Expr>,
    pub body: Vec<Stmt>,
    pub span: Span,
}

#[derive(Debug, Clone)]
pub enum Stmt {
    Lookup {
        binding: String,
        entity: String,
        key: Expr,
        reject: Option<String>,
        reject_is_ident: bool,
        span: Span,
    },
    Ensure {
        condition: Expr,
        source: String,
        reject: Option<String>,
        reject_is_ident: bool,
        span: Span,
    },
    Let {
        binding: String,
        type_ref: Option<String>,
        value: Expr,
        source: String,
        span: Span,
    },
    Assign {
        target: Expr,
        op: String,
        value: Expr,
        source: String,
        span: Span,
    },
    Construct {
        binding: String,
        entity: String,
        fields: Vec<(String, Expr, String)>,
        span: Span,
    },
    If {
        condition: Expr,
        source: String,
        then_body: Vec<Stmt>,
        else_body: Vec<Stmt>,
        span: Span,
    },
    For {
        var: String,
        iterable: Expr,
        body: Vec<Stmt>,
        span: Span,
    },
    While {
        condition: Expr,
        invariants: Vec<Expr>,
        decreases: Vec<Expr>,
        body: Vec<Stmt>,
        span: Span,
    },
    Emit {
        stream: String,
        value: Expr,
        span: Span,
    },
    Save {
        bindings: Vec<String>,
        span: Span,
    },
    Delete {
        store: String,
        targets: Vec<Expr>,
        span: Span,
    },
    Where {
        binding: String,
        store: String,
        entity: String,
        row_var: String,
        predicate: Expr,
        limit: Option<i128>,
        includes: Vec<String>,
        order_by: Vec<(String, String)>,
        span: Span,
    },
    Aggregate {
        binding: String,
        store: String,
        method: String,
        entity: String,
        row_var: String,
        predicate: Expr,
        field: Option<String>,
        group_by: Option<String>,
        group_limit: Option<i128>,
        group_count: bool,
        span: Span,
    },
    Return {
        value: Expr,
        span: Span,
    },
    Outcome {
        span: Span,
    },
    Other {
        kind: String,
        span: Span,
    },
}

pub(crate) const INVALID_SAVE_ARGUMENTS: &str = "save arguments must be binding names";

impl Stmt {
    pub fn written_binding(&self) -> Option<&str> {
        match self {
            Self::Lookup { binding, .. }
            | Self::Let { binding, .. }
            | Self::Construct { binding, .. }
            | Self::Where { binding, .. }
            | Self::Aggregate { binding, .. } => Some(binding),
            Self::Assign { target, .. } => match target {
                Expr::Name(name) => Some(name),
                Expr::Field(row, _) => match row.as_ref() {
                    Expr::Name(name) => Some(name),
                    _ => None,
                },
                _ => None,
            },
            _ => None,
        }
    }
}

#[derive(Debug, Clone)]
pub enum Expr {
    IntLit(i128),
    /// Exact decimal literal text. The constructive prover treats it as unknown
    /// (defers to Z3), matching the Python kernel outside typed `Currency` contexts.
    DecimalLit(String),
    StrLit(String),
    BoolLit(bool),
    NullLit,
    Name(String),
    Field(Box<Expr>, String),
    Unary(String, Box<Expr>),
    Binary(Box<Expr>, String, Box<Expr>),
    Call(String, Vec<Expr>),
    IfExpr {
        condition: Box<Expr>,
        then_expr: Box<Expr>,
        else_expr: Box<Expr>,
    },
    Index(Box<Expr>, Box<Expr>),
    Quantifier {
        kind: String,
        collection: Box<Expr>,
        var: String,
        body: Box<Expr>,
    },
    Comprehension {
        kind: String,
        expr: Box<Expr>,
        var: String,
        collection: Box<Expr>,
        filter: Option<Box<Expr>>,
    },
}

impl Expr {
    pub fn to_source(&self) -> String {
        match self {
            Expr::IntLit(i) => i.to_string(),
            Expr::DecimalLit(d) => d.clone(),
            Expr::StrLit(s) => format!("{s:?}"),
            Expr::BoolLit(b) => if *b { "true" } else { "false" }.to_string(),
            Expr::NullLit => "null".to_string(),
            Expr::Name(n) => n.clone(),
            Expr::Field(obj, f) => format!("{}.{f}", obj.to_source()),
            Expr::Unary(op, inner) => format!("{op}{}", inner.to_source()),
            Expr::Binary(l, op, r) => format!("({} {op} {})", l.to_source(), r.to_source()),
            Expr::Call(name, args) => {
                let a: Vec<String> = args.iter().map(Expr::to_source).collect();
                format!("{name}({})", a.join(", "))
            }
            Expr::IfExpr { condition, then_expr, else_expr } => format!(
                "(if {} then {} else {})",
                condition.to_source(),
                then_expr.to_source(),
                else_expr.to_source()
            ),
            Expr::Index(arr, idx) => format!("{}[{}]", arr.to_source(), idx.to_source()),
            Expr::Quantifier { kind, collection, var, body } => {
                format!("{kind}({}, {var} => {})", collection.to_source(), body.to_source())
            }
            Expr::Comprehension { kind, expr, var, collection, filter } => match filter {
                Some(flt) => format!("{kind}({} for {var} in {} if {})", expr.to_source(), collection.to_source(), flt.to_source()),
                None => format!("{kind}({} for {var} in {})", expr.to_source(), collection.to_source()),
            },
        }
    }
}
