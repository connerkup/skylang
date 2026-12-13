#![allow(dead_code)]

use std::collections::BTreeMap;
use std::future::Future;
use std::path::Path;
use std::time::{SystemTime, UNIX_EPOCH};

use axum::async_trait;
use axum::extract::FromRequestParts;
use axum::http::request::Parts;
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::Json;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine as _;
use hmac::{Hmac, Mac};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};
use sqlx::{PgPool, Postgres, Row, Transaction};
use uuid::Uuid;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct Operator {
    pub id: String,
    pub org_id: String,
    pub role: String,
}

#[derive(Debug)]
pub struct HttpError {
    pub status: StatusCode,
    pub code: String,
}

impl HttpError {
    pub fn new(status: StatusCode, code: impl Into<String>) -> Self {
        Self {
            status,
            code: code.into(),
        }
    }

    pub fn from_sqlx(err: sqlx::Error) -> Self {
        if let sqlx::Error::Database(ref db_err) = err {
            if db_err.code().as_deref() == Some("23505") {
                return Self::new(StatusCode::CONFLICT, "DUPLICATE_RESOURCE");
            }
        }
        Self::new(StatusCode::INTERNAL_SERVER_ERROR, "INTERNAL_ERROR")
    }
}

impl IntoResponse for HttpError {
    fn into_response(self) -> Response {
        (self.status, Json(serde_json::json!({ "error": self.code }))).into_response()
    }
}

pub fn is_uuid_v1_to_v5(s: &str) -> bool {
    let Ok(u) = Uuid::parse_str(s) else {
        return false;
    };
    if s.len() != 36 {
        return false;
    }
    let ver = u.get_version_num();
    let var = u.get_variant();
    (1..=5).contains(&ver) && var == uuid::Variant::RFC4122
}

pub fn req_uuid(val: Option<&Value>, code: &str) -> Result<Uuid, HttpError> {
    let s = val
        .and_then(Value::as_str)
        .filter(|x| is_uuid_v1_to_v5(x))
        .ok_or_else(|| HttpError::new(StatusCode::BAD_REQUEST, code))?;
    Uuid::parse_str(s).map_err(|_| HttpError::new(StatusCode::BAD_REQUEST, code))
}

pub fn req_int(val: Option<&Value>, lo: i64, hi: i64, code: &str) -> Result<i64, HttpError> {
    let n = val
        .and_then(|v| {
            if let Some(i) = v.as_i64() {
                Some(i)
            } else if let Some(u) = v.as_u64() {
                i64::try_from(u).ok()
            } else {
                None
            }
        })
        .ok_or_else(|| HttpError::new(StatusCode::BAD_REQUEST, code))?;
    if n < lo || n > hi {
        return Err(HttpError::new(StatusCode::BAD_REQUEST, code));
    }
    Ok(n)
}

fn canonicalize_value(v: &Value) -> Value {
    match v {
        Value::Array(xs) => Value::Array(xs.iter().map(canonicalize_value).collect()),
        Value::Object(map) => {
            let sorted: BTreeMap<String, Value> = map
                .iter()
                .map(|(k, val)| (k.clone(), canonicalize_value(val)))
                .collect();
            let mut out = serde_json::Map::new();
            for (k, val) in sorted {
                out.insert(k, val);
            }
            Value::Object(out)
        }
        other => other.clone(),
    }
}

pub fn canonical_json(v: &Value) -> String {
    serde_json::to_string(&canonicalize_value(v)).unwrap_or_default()
}

pub fn verify_jwt_hs256(token: &str, secret: &str) -> Result<Operator, HttpError> {
    let parts: Vec<&str> = token.split('.').collect();
    if parts.len() != 3 {
        return Err(HttpError::new(StatusCode::UNAUTHORIZED, "UNAUTHORIZED"));
    }
    let (h, b, s) = (parts[0], parts[1], parts[2]);
    let hdr_bytes = URL_SAFE_NO_PAD
        .decode(h)
        .map_err(|_| HttpError::new(StatusCode::UNAUTHORIZED, "UNAUTHORIZED"))?;
    let body_bytes = URL_SAFE_NO_PAD
        .decode(b)
        .map_err(|_| HttpError::new(StatusCode::UNAUTHORIZED, "UNAUTHORIZED"))?;
    let hdr: Value = serde_json::from_slice(&hdr_bytes)
        .map_err(|_| HttpError::new(StatusCode::UNAUTHORIZED, "UNAUTHORIZED"))?;
    let claims: Value = serde_json::from_slice(&body_bytes)
        .map_err(|_| HttpError::new(StatusCode::UNAUTHORIZED, "UNAUTHORIZED"))?;
    let hdr_obj = hdr
        .as_object()
        .ok_or_else(|| HttpError::new(StatusCode::UNAUTHORIZED, "UNAUTHORIZED"))?;
    if hdr_obj.get("alg").and_then(Value::as_str) != Some("HS256") {
        return Err(HttpError::new(StatusCode::UNAUTHORIZED, "UNAUTHORIZED"));
    }
    let claims_obj = claims
        .as_object()
        .ok_or_else(|| HttpError::new(StatusCode::UNAUTHORIZED, "UNAUTHORIZED"))?;

    let mut mac = Hmac::<Sha256>::new_from_slice(secret.as_bytes())
        .map_err(|_| HttpError::new(StatusCode::UNAUTHORIZED, "UNAUTHORIZED"))?;
    mac.update(format!("{h}.{b}").as_bytes());
    let actual_sig = URL_SAFE_NO_PAD
        .decode(s)
        .map_err(|_| HttpError::new(StatusCode::UNAUTHORIZED, "UNAUTHORIZED"))?;
    mac.verify_slice(&actual_sig)
        .map_err(|_| HttpError::new(StatusCode::UNAUTHORIZED, "UNAUTHORIZED"))?;

    let now_sec = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs() as f64)
        .unwrap_or(0.0);
    if let Some(exp_v) = claims_obj.get("exp") {
        let Some(exp) = exp_v.as_f64() else {
            return Err(HttpError::new(StatusCode::UNAUTHORIZED, "UNAUTHORIZED"));
        };
        if !exp.is_finite() || exp < now_sec {
            return Err(HttpError::new(StatusCode::UNAUTHORIZED, "UNAUTHORIZED"));
        }
    }
    if let Some(nbf_v) = claims_obj.get("nbf") {
        let Some(nbf) = nbf_v.as_f64() else {
            return Err(HttpError::new(StatusCode::UNAUTHORIZED, "UNAUTHORIZED"));
        };
        if !nbf.is_finite() || nbf > now_sec {
            return Err(HttpError::new(StatusCode::UNAUTHORIZED, "UNAUTHORIZED"));
        }
    }

    let id = claims_obj
        .get("id")
        .and_then(Value::as_str)
        .filter(|x| is_uuid_v1_to_v5(x))
        .ok_or_else(|| HttpError::new(StatusCode::UNAUTHORIZED, "UNAUTHORIZED"))?
        .to_string();
    let org_id = claims_obj
        .get("org_id")
        .and_then(Value::as_str)
        .filter(|x| is_uuid_v1_to_v5(x))
        .ok_or_else(|| HttpError::new(StatusCode::UNAUTHORIZED, "UNAUTHORIZED"))?
        .to_string();
    let role = claims_obj
        .get("role")
        .and_then(Value::as_str)
        .filter(|r| matches!(*r, "Agent" | "Approver" | "Admin"))
        .ok_or_else(|| HttpError::new(StatusCode::UNAUTHORIZED, "UNAUTHORIZED"))?
        .to_string();

    Ok(Operator { id, org_id, role })
}

#[derive(Clone)]
pub struct AppState {
    pub pool: PgPool,
    pub jwt_secret: String,
}

#[async_trait]
impl FromRequestParts<AppState> for Operator {
    type Rejection = HttpError;

    async fn from_request_parts(parts: &mut Parts, state: &AppState) -> Result<Self, Self::Rejection> {
        let auth = parts
            .headers
            .get(axum::http::header::AUTHORIZATION)
            .and_then(|v| v.to_str().ok())
            .ok_or_else(|| HttpError::new(StatusCode::UNAUTHORIZED, "UNAUTHORIZED"))?;
        let token = auth
            .strip_prefix("Bearer ")
            .map(str::trim)
            .ok_or_else(|| HttpError::new(StatusCode::UNAUTHORIZED, "UNAUTHORIZED"))?;
        verify_jwt_hs256(token, &state.jwt_secret)
    }
}

pub async fn run_migrations(pool: &PgPool, migrations_dir: &Path) -> Result<Vec<String>, sqlx::Error> {
    sqlx::query(
        "CREATE TABLE IF NOT EXISTS _migrations (name TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())",
    )
    .execute(pool)
    .await?;
    let rows = sqlx::query("SELECT name FROM _migrations").fetch_all(pool).await?;
    let seen: std::collections::BTreeSet<String> = rows
        .into_iter()
        .filter_map(|r| r.try_get::<String, _>("name").ok())
        .collect();
    let mut files: Vec<_> = std::fs::read_dir(migrations_dir)
        .into_iter()
        .flatten()
        .filter_map(|e| e.ok().map(|x| x.path()))
        .filter(|p| p.extension().and_then(|e| e.to_str()) == Some("sql"))
        .collect();
    files.sort();

    let mut applied = Vec::new();
    for path in files {
        let Some(fname) = path.file_name().and_then(|s| s.to_str()).map(str::to_string) else {
            continue;
        };
        if seen.contains(&fname) {
            continue;
        }
        let sql = std::fs::read_to_string(&path).map_err(sqlx::Error::Io)?;
        let mut tx = pool.begin().await?;
        sqlx::raw_sql(&sql).execute(&mut *tx).await?;
        sqlx::query("INSERT INTO _migrations (name) VALUES ($1) ON CONFLICT DO NOTHING")
            .bind(&fname)
            .execute(&mut *tx)
            .await?;
        tx.commit().await?;
        applied.push(fname);
    }
    Ok(applied)
}

pub async fn with_idempotent_tx<F, Fut>(
    pool: &PgPool,
    endpoint: &str,
    request_id: Uuid,
    actor: &Operator,
    raw_body: &Value,
    f: F,
) -> Result<(StatusCode, Value), HttpError>
where
    F: FnOnce(&mut Transaction<'_, Postgres>) -> Fut,
    Fut: Future<Output = Result<Value, HttpError>>,
{
    let hash_input = serde_json::json!({
        "actor": { "id": actor.id, "org_id": actor.org_id, "role": actor.role },
        "body": raw_body,
    });
    let mut hasher = Sha256::new();
    hasher.update(canonical_json(&hash_input).as_bytes());
    let req_hash = hex::encode(hasher.finalize());

    let mut tx = pool.begin().await.map_err(HttpError::from_sqlx)?;
    let ins = sqlx::query(
        "INSERT INTO idempotency_keys (endpoint, request_id, request_hash)
         VALUES ($1, $2, $3)
         ON CONFLICT (endpoint, request_id) DO NOTHING
         RETURNING request_hash",
    )
    .bind(endpoint)
    .bind(request_id)
    .bind(&req_hash)
    .fetch_optional(&mut *tx)
    .await
    .map_err(HttpError::from_sqlx)?;

    if ins.is_none() {
        let prior = sqlx::query(
            "SELECT request_hash, http_status, response FROM idempotency_keys
             WHERE endpoint = $1 AND request_id = $2 FOR UPDATE",
        )
        .bind(endpoint)
        .bind(request_id)
        .fetch_optional(&mut *tx)
        .await
        .map_err(HttpError::from_sqlx)?
        .ok_or_else(|| HttpError::new(StatusCode::CONFLICT, "IDEMPOTENCY_LOST"))?;

        let stored_hash: String = prior.try_get("request_hash").map_err(HttpError::from_sqlx)?;
        if stored_hash != req_hash {
            return Err(HttpError::new(StatusCode::CONFLICT, "IDEMPOTENCY_KEY_REUSED"));
        }
        let status_opt: Option<i32> = prior.try_get("http_status").map_err(HttpError::from_sqlx)?;
        if let Some(st) = status_opt {
            let resp: Option<Value> = prior.try_get("response").map_err(HttpError::from_sqlx)?;
            tx.commit().await.map_err(HttpError::from_sqlx)?;
            let code = StatusCode::from_u16(st as u16).unwrap_or(StatusCode::OK);
            return Ok((code, resp.unwrap_or(Value::Null)));
        }
    }

    let out = f(&mut tx).await?;
    sqlx::query(
        "UPDATE idempotency_keys SET http_status = 200, response = $3
         WHERE endpoint = $1 AND request_id = $2",
    )
    .bind(endpoint)
    .bind(request_id)
    .bind(&out)
    .execute(&mut *tx)
    .await
    .map_err(HttpError::from_sqlx)?;
    tx.commit().await.map_err(HttpError::from_sqlx)?;
    Ok((StatusCode::OK, out))
}
