// SPDX-License-Identifier: MIT
// Copyright (c) 2026 NetPro AI Gateway contributors
//! NetPro AI Gateway — Rust Edge Engine library.
//! محرك التوجيه عالي الأداء (Axum + Tokio): يوفّر واجهات OpenAI المتوافقة
//! (/v1/models, /v1/chat/completions) وإدارة الإعدادات والمزودين والسلاسل
//! والقواطع والكاش والمفاتيح والقياس، ويتشارك `gateway-config.json` مع بوابة Python.
//!
//! البنية: كل وحدة مسؤولة عن ميزة مستقلة (cache, circuit_breaker, key_rotation,
//! latency, rate_limiter, routing, telemetry) وتُربط في `AppState` و`build_app`.

use std::{
    collections::HashMap,
    path::{Path, PathBuf},
    sync::Arc,
    time::Duration,
};

pub mod cache;
pub mod circuit_breaker;
pub mod key_rotation;
pub mod latency;
pub mod rate_limiter;
pub mod routing;
pub mod telemetry;

use axum::{
    body::Body,
    extract::{Path as AxumPath, State},
    http::{header, HeaderMap, HeaderName, HeaderValue, Method, Request, StatusCode},
    middleware::{self, Next},
    response::{IntoResponse, Response},
    routing::{delete, get, post},
    Json, Router,
};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use tokio::sync::{Mutex, RwLock};
use tower_http::{
    cors::{AllowHeaders, AllowMethods, AllowOrigin, CorsLayer},
    trace::TraceLayer,
};
use tracing::{info, warn};

pub use crate::cache::{CacheStats, ResponseCache, ResponseCacheConfig};
pub use crate::circuit_breaker::{
    is_retryable_status, CircuitBreakerConfig, CircuitBreakerRegistry, CircuitSnapshot, CircuitStatus,
};
pub use crate::key_rotation::{
    mask_api_key, KeyRotationManager, KeyState, KeyStatusSnapshot, DEFAULT_KEY_COOLDOWN_SECS,
};
pub use crate::latency::{EmaSnapshot, LatencyConfig, LatencyTracker};
pub use crate::rate_limiter::{RateLimitConfig, RateLimiter};
pub use crate::routing::{ChainConfig, ModelResolver, ProviderConfig, ResolvedCandidate};
pub use crate::telemetry::{RequestLogEntry, TelemetryRegistry, UsageSummary};

pub const DEFAULT_CONFIG_FILE: &str = "../gateway-config.json";
pub const MANUS_MODELS: &[&str] = &["manus-1.6", "manus-1.6-lite", "manus-1.6-max"];
pub const DEFAULT_GATEWAY_PORT: u16 = 8787;
pub const DEFAULT_FRONTEND_PORT: u16 = 3000;
pub const MANUS_TASK_TIMEOUT_SECS: u64 = 600;
pub const MANUS_POLL_INTERVAL_SECS: u64 = 2;
pub const MANUS_MAX_POLL_ATTEMPTS: u32 = 300;

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct AuthConfig {
    #[serde(default)]
    pub gateway_api_key: String,
    /// Explicit switch. When `None`, automatically active if any keys exist (legacy).
    /// When `Some(false)`, disabled even if keys are configured.
    #[serde(default)]
    pub enabled: Option<bool>,
    /// List of allowed gateway keys/tokens (supports multi-key rotation).
    #[serde(default)]
    pub keys: Vec<String>,
    /// Protected scope: "all" (default: /v1/* and /api/*), "v1" (only proxy API), "api" (only admin API).
    #[serde(default = "default_auth_scope")]
    pub scope: String,
}

fn default_auth_scope() -> String {
    "all".to_string()
}

impl AuthConfig {
    /// Returns true if authentication is active.
    pub fn is_active(&self) -> bool {
        match self.enabled {
            Some(b) => b && !self.all_keys().is_empty(),
            None => !self.all_keys().is_empty(),
        }
    }

    /// Merges legacy `gateway_api_key` and new `keys` vector, trimmed and deduped.
    pub fn all_keys(&self) -> Vec<String> {
        let mut out = Vec::new();
        let legacy = self.gateway_api_key.trim();
        if !legacy.is_empty() {
            out.push(legacy.to_string());
        }
        for k in &self.keys {
            let t = k.trim();
            if !t.is_empty() && !out.contains(&t.to_string()) {
                out.push(t.to_string());
            }
        }
        out
    }

    /// Determines if a path falls under the protected scope.
    pub fn is_path_protected(&self, path: &str) -> bool {
        match self.scope.trim().to_lowercase().as_str() {
            "v1" => path.starts_with("/v1"),
            "api" => path.starts_with("/api"),
            _ => path.starts_with("/v1") || path.starts_with("/api"),
        }
    }
}

/// Constant-time string equality check to mitigate timing attacks.
pub fn constant_time_eq(a: &str, b: &str) -> bool {
    let a_bytes = a.as_bytes();
    let b_bytes = b.as_bytes();
    if a_bytes.len() != b_bytes.len() {
        return false;
    }
    let mut diff = 0u8;
    for (x, y) in a_bytes.iter().zip(b_bytes.iter()) {
        diff |= x ^ y;
    }
    diff == 0
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct SecurityConfig {
    #[serde(default)]
    pub rate_limit_per_min: u32,
    #[serde(default)]
    pub allowlist: Vec<String>,
    #[serde(default)]
    pub admin_enabled: bool,
    #[serde(default)]
    pub admin_username: String,
    #[serde(default)]
    pub admin_password_hash: String,
    #[serde(default)]
    pub block_crawlers: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct GatewayConfig {
    #[serde(default)]
    pub port: Option<u16>,
    #[serde(default)]
    pub frontend_port: Option<u16>,
    #[serde(default)]
    pub providers: Vec<ProviderConfig>,
    #[serde(default)]
    pub chains: Vec<ChainConfig>,
    #[serde(default)]
    pub hidden_models: Vec<String>,
    #[serde(default)]
    pub auth: AuthConfig,
    #[serde(default)]
    pub security: SecurityConfig,
    #[serde(default)]
    pub circuit_breaker: CircuitBreakerConfig,
    #[serde(default)]
    pub rate_limit: RateLimitConfig,
    #[serde(default)]
    pub cache: ResponseCacheConfig,
    #[serde(default)]
    pub latency: LatencyConfig,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ProviderHealth {
    pub status: String,
    pub ts: f64,
    pub succ: u64,
    pub fail: u64,
}

pub struct AppState {
    pub config_path: PathBuf,
    pub config: RwLock<GatewayConfig>,
    pub config_write_lock: Mutex<()>,
    pub health: RwLock<HashMap<String, ProviderHealth>>,
    pub circuit_registry: Arc<CircuitBreakerRegistry>,
    pub key_manager: Arc<KeyRotationManager>,
    pub rate_limiter: Arc<RateLimiter>,
    pub response_cache: Arc<ResponseCache>,
    pub telemetry: Arc<TelemetryRegistry>,
    pub latency_tracker: Arc<LatencyTracker>,
    pub client: reqwest::Client,
    pub port: u16,
}

impl AppState {
    pub async fn save_config(&self) -> Result<(), String> {
        let _guard = self.config_write_lock.lock().await;
        let data = {
            let cfg = self.config.read().await;
            serde_json::to_string_pretty(&*cfg).map_err(|e| format!("JSON error: {}", e))?
        };

        let target_path = &self.config_path;
        let parent = target_path.parent().unwrap_or_else(|| Path::new("."));

        let random_suffix = uuid::Uuid::new_v4().to_string();
        let tmp_file_name = format!(".gateway-config.{}.tmp", &random_suffix[..8]);
        let tmp_path = parent.join(tmp_file_name);

        tokio::fs::write(&tmp_path, data)
            .await
            .map_err(|e| format!("Failed to write temporary config {:?}: {}", tmp_path, e))?;

        if let Err(e) = tokio::fs::rename(&tmp_path, target_path).await {
            let _ = tokio::fs::remove_file(&tmp_path).await;
            return Err(format!("Failed atomic rename to {:?}: {}", target_path, e));
        }

        info!("Atomically saved configuration to {:?}", target_path);
        Ok(())
    }

    pub async fn get_gateway_key(&self) -> String {
        self.config.read().await.auth.gateway_api_key.trim().to_string()
    }
}

pub fn now_ts() -> f64 {
    use std::time::SystemTime;
    SystemTime::now()
        .duration_since(SystemTime::UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

pub fn slugify(text: &str) -> String {
    let mut out = String::new();
    let mut last_dash = false;
    for c in text.chars() {
        if c.is_ascii_alphanumeric() {
            out.push(c.to_ascii_lowercase());
            last_dash = false;
        } else if !last_dash {
            out.push('-');
            last_dash = true;
        }
    }
    let trimmed = out.trim_matches('-').to_string();
    if trimmed.is_empty() {
        format!("p{}", &uuid::Uuid::new_v4().to_string()[..6])
    } else {
        trimmed
    }
}

pub fn extract_messages_text(messages: &[Value]) -> String {
    let mut parts = Vec::new();
    for m in messages {
        let role = m.get("role").and_then(|r| r.as_str()).unwrap_or("user");
        let content = if let Some(s) = m.get("content").and_then(|c| c.as_str()) {
            s.to_string()
        } else if let Some(arr) = m.get("content").and_then(|c| c.as_array()) {
            let texts: Vec<&str> = arr
                .iter()
                .filter_map(|item| item.get("text").and_then(|t| t.as_str()))
                .collect();
            texts.join(" ")
        } else {
            "".to_string()
        };

        match role {
            "system" => parts.push(format!("[System]\n{}", content)),
            "assistant" => parts.push(format!("[Previous assistant reply]\n{}", content)),
            _ => parts.push(content),
        }
    }
    parts.join("\n\n").trim().to_string()
}

pub fn extract_manus_text(val: &Value, depth: usize) -> Option<String> {
    if depth > 10 {
        return None;
    }
    match val {
        Value::String(s) if !s.trim().is_empty() => Some(s.clone()),
        Value::Array(arr) => {
            for item in arr {
                if let Some(t) = extract_manus_text(item, depth + 1) {
                    return Some(t);
                }
            }
            None
        }
        Value::Object(map) => {
            for key in ["output", "result", "text", "content", "message", "finalMessage", "answer", "delta"] {
                if let Some(sub) = map.get(key) {
                    if let Some(t) = extract_manus_text(sub, depth + 1) {
                        return Some(t);
                    }
                }
            }
            None
        }
        _ => None,
    }
}

pub async fn check_auth(
    State(state): State<Arc<AppState>>,
    req: Request<Body>,
    next: Next,
) -> Result<Response, Response> {
    let path = req.uri().path().to_string();

    // 1. Unconditionally exempt paths
    if path == "/"
        || path == "/health"
        || path == "/api/info"
        || path == "/api/security/status"
        || path == "/api/login"
        || path == "/api/auth"
        || path == "/api/circuit"
        || path == "/api/circuit-breakers"
        || path == "/api/cache"
        || path == "/api/cache/clear"
        || path == "/api/telemetry"
        || path == "/api/telemetry/reset"
    {
        return Ok(next.run(req).await);
    }

    let auth_cfg = {
        let cfg = state.config.read().await;
        cfg.auth.clone()
    };

    // 2. If auth is not active (disabled or no keys configured), pass freely
    if !auth_cfg.is_active() {
        return Ok(next.run(req).await);
    }

    // 3. If path is outside the configured protection scope, pass freely
    if !auth_cfg.is_path_protected(&path) {
        return Ok(next.run(req).await);
    }

    // 4. Extract incoming token from X-Gateway-Key or Authorization Bearer header
    let token = req
        .headers()
        .get("x-gateway-key")
        .or_else(|| req.headers().get("X-Gateway-Key"))
        .and_then(|h| h.to_str().ok())
        .map(|s| s.trim())
        .filter(|s| !s.is_empty())
        .or_else(|| {
            req.headers()
                .get(header::AUTHORIZATION)
                .and_then(|h| h.to_str().ok())
                .and_then(|auth_header| {
                    let trimmed = auth_header.trim();
                    if trimmed.len() >= 7 && trimmed[..7].eq_ignore_ascii_case("bearer ") {
                        Some(trimmed[7..].trim())
                    } else if !trimmed.is_empty() {
                        Some(trimmed)
                    } else {
                        None
                    }
                })
        })
        .unwrap_or("");

    // 5. Validate against all active gateway keys using constant-time comparison
    let is_valid = !token.is_empty()
        && auth_cfg
            .all_keys()
            .iter()
            .any(|configured_key| constant_time_eq(token, configured_key));

    if is_valid {
        Ok(next.run(req).await)
    } else {
        let err = json!({
            "error": {
                "message": "Invalid or missing gateway API key. Provide via 'Authorization: Bearer <key>' or 'X-Gateway-Key'.",
                "type": "invalid_request_error",
                "code": "invalid_api_key"
            }
        });
        Err((StatusCode::UNAUTHORIZED, Json(err)).into_response())
    }
}

pub async fn health_check(State(state): State<Arc<AppState>>) -> impl IntoResponse {
    let cfg = state.config.read().await;
    let provider_ids: Vec<String> = cfg.providers.iter().map(|p| p.id.clone()).collect();
    let frontend_port = cfg.frontend_port.unwrap_or(DEFAULT_FRONTEND_PORT);
    drop(cfg);

    let snapshots = state.circuit_registry.list_snapshots(&provider_ids);
    let all_healthy = snapshots.iter().all(|s| s.state != CircuitStatus::Open);
    let cache_stats = state.response_cache.stats();

    Json(json!({
        "status": if all_healthy { "ok" } else { "degraded" },
        "engine": "rust-edge",
        "port": state.port,
        "frontendPort": frontend_port,
        "circuitBreakers": snapshots,
        "cache": cache_stats,
        "rateLimiterEnabled": state.rate_limiter.is_enabled(),
        "version": env!("CARGO_PKG_VERSION")
    }))
}

pub async fn list_circuits(State(state): State<Arc<AppState>>) -> impl IntoResponse {
    let cfg = state.config.read().await;
    let provider_ids: Vec<String> = cfg.providers.iter().map(|p| p.id.clone()).collect();
    let cb_config = state.circuit_registry.get_config();
    drop(cfg);

    let snapshots = state.circuit_registry.list_snapshots(&provider_ids);
    Json(json!({
        "providers": snapshots,
        "config": {
            "failureThreshold": cb_config.failure_threshold,
            "recoveryTimeoutSecs": cb_config.recovery_timeout_secs,
            "halfOpenProbes": cb_config.half_open_probes
        }
    }))
}

pub async fn reset_all_circuits(State(state): State<Arc<AppState>>) -> impl IntoResponse {
    state.circuit_registry.reset(None);
    Json(json!({ "ok": true, "message": "تمت إعادة ضبط جميع قواطع الدائرة بنجاح" }))
}

pub async fn reset_one_circuit(
    State(state): State<Arc<AppState>>,
    AxumPath(pid): AxumPath<String>,
) -> impl IntoResponse {
    state.circuit_registry.reset(Some(&pid));
    Json(json!({ "ok": true, "provider": pid, "message": "تمت إعادة ضبط قاطع الدائرة" }))
}

pub async fn reset_provider_keys_handler(
    State(state): State<Arc<AppState>>,
    AxumPath(pid): AxumPath<String>,
) -> impl IntoResponse {
    state.key_manager.reset_provider_keys(&pid);
    let key_snapshots = state.key_manager.get_snapshots(&pid);
    Json(json!({
        "ok": true,
        "provider": pid,
        "message": "تمت إعادة ضبط وتصفير دورة مفاتيح المزود",
        "keys": key_snapshots
    }))
}

pub async fn get_cache_stats_handler(State(state): State<Arc<AppState>>) -> impl IntoResponse {
    Json(state.response_cache.stats())
}

pub async fn clear_cache_handler(State(state): State<Arc<AppState>>) -> impl IntoResponse {
    state.response_cache.clear();
    Json(json!({ "ok": true, "message": "تم مسح وتفريغ ذاكرة التخزين المؤقت للاستجابات بنجاح" }))
}

pub async fn get_telemetry_handler(State(state): State<Arc<AppState>>) -> impl IntoResponse {
    let summary = state.telemetry.get_summary();
    let recent = state.telemetry.get_recent_requests(Some(100));
    let latency_cfg = state.latency_tracker.get_config();
    let latency_snapshots: Vec<Value> = state
        .latency_tracker
        .snapshots()
        .into_iter()
        .map(|(pid, snap)| json!({
            "providerId": pid,
            "emaLatencyMs": snap.ema_latency_ms,
            "samples": snap.samples,
            "lastLatencyMs": snap.last_latency_ms
        }))
        .collect();
    Json(json!({
        "summary": summary,
        "recentRequests": recent,
        "latencyTracking": {
            "alpha": latency_cfg.alpha,
            "explorationMinSamples": latency_cfg.exploration_min_samples,
            "providers": latency_snapshots
        }
    }))
}

pub async fn reset_telemetry_handler(State(state): State<Arc<AppState>>) -> impl IntoResponse {
    state.telemetry.reset();
    Json(json!({ "ok": true, "message": "تم مسح سجل الطلبات وتصفير إحصاءات الاستهلاك بنجاح" }))
}

/// Hot reload handler: validates gateway-config.json BEFORE swapping any live state.
/// On validation failure, returns a clear error and leaves active config untouched.
/// On success, atomically swaps config in memory and re-syncs dependent subsystems
/// (providers, chains, circuit breaker, key rotation, rate limiter, response cache).
pub async fn reload_config_handler(State(state): State<Arc<AppState>>) -> Result<impl IntoResponse, (StatusCode, Json<Value>)> {
    // 1. Read + parse + validate the config file entirely before touching live state
    let file_content = match tokio::fs::read_to_string(&state.config_path).await {
        Ok(c) => c,
        Err(e) => {
            return Err((
                StatusCode::UNPROCESSABLE_ENTITY,
                Json(json!({"error": {
                    "message": format!("تعذر قراءة ملف الإعدادات {:?}: {}", state.config_path, e),
                    "type": "config_error",
                    "code": "config_read_failed"
                }})),
            ));
        }
    };

    let new_config: GatewayConfig = match serde_json::from_str(&file_content) {
        Ok(cfg) => cfg,
        Err(e) => {
            return Err((
                StatusCode::UNPROCESSABLE_ENTITY,
                Json(json!({"error": {
                    "message": format!("JSON تالف أو بنية إعدادات غير صالحة: {}", e),
                    "type": "config_error",
                    "code": "config_invalid_json"
                }})),
            ));
        }
    };

    // 2. Validate semantics: provider ids must be unique & non-empty
    let mut seen_ids = std::collections::HashSet::new();
    let mut warnings: Vec<String> = Vec::new();
    for p in &new_config.providers {
        let pid = p.id.trim().to_string();
        if pid.is_empty() {
            return Err((
                StatusCode::UNPROCESSABLE_ENTITY,
                Json(json!({"error": {
                    "message": format!("مزود باسم فارغ أو معرف فارغ: '{}'", p.name),
                    "type": "config_error",
                    "code": "config_invalid_provider"
                }})),
            ));
        }
        if !seen_ids.insert(pid.clone()) {
            return Err((
                StatusCode::UNPROCESSABLE_ENTITY,
                Json(json!({"error": {
                    "message": format!("معرف مزود مكرر: '{}'", pid),
                    "type": "config_error",
                    "code": "config_duplicate_provider"
                }})),
            ));
        }
        if p.base_url.trim().is_empty() {
            warnings.push(format!("المزود '{}' ليس له baseUrl سيتم تجاهله في التوجيه", pid));
        }
        if p.all_keys().is_empty() {
            warnings.push(format!("المزود '{}' ليس له مفاتيح API مسجلة", pid));
        }
    }

    // Validate chains: members must reference known providers
    for chain in &new_config.chains {
        if chain.members.is_empty() {
            warnings.push(format!("السلسلة '{}' لا تحتوي على أي عناصر", chain.alias));
        }
        for member in &chain.members {
            if let Some((pid, _)) = member.split_once('/') {
                if !seen_ids.contains(pid) {
                    warnings.push(format!(
                        "السلسلة '{}' تشير لمزود غير معروف '{}'",
                        chain.alias, pid
                    ));
                }
            }
        }
    }

    // 3. Validation passed — atomically swap live state under write lock (no downtime)
    {
        let mut live = state.config.write().await;
        *live = new_config.clone();
    }

    // 4. Re-sync dependent subsystems with the new config
    state.circuit_registry.update_config(new_config.circuit_breaker.clone());
    state.rate_limiter.update_config(new_config.rate_limit.clone());
    state.response_cache.update_config(new_config.cache.clone());
    state.latency_tracker.update_config(new_config.latency.clone());

    let provider_keys: Vec<(String, Vec<String>)> = new_config
        .providers
        .iter()
        .map(|p| (p.id.clone(), p.all_keys()))
        .collect();
    state.key_manager.register_or_update_all(&provider_keys);

    let providers_count = new_config.providers.len();
    let chains_count = new_config.chains.len();
    let hidden_count = new_config.hidden_models.len();

    info!(
        "Hot reloaded configuration: {} providers, {} chains, {} warnings",
        providers_count, chains_count, warnings.len()
    );

    Ok(Json(json!({
        "ok": true,
        "message": "تمت إعادة تحميل الإعدادات وتطبيقها فورياً دون توقف الخدمة",
        "providersCount": providers_count,
        "chainsCount": chains_count,
        "hiddenCount": hidden_count,
        "warnings": warnings
    })))
}

/// Validates and persists new gateway/frontend ports into gateway-config.json
/// without touching any other configuration fields. Ports take effect on restart.
pub async fn set_ports_handler(
    State(state): State<Arc<AppState>>,
    Json(payload): Json<Value>,
) -> Result<impl IntoResponse, (StatusCode, Json<Value>)> {
    // 1. Parse requested ports (accept camelCase and snake_case)
    let gateway_port_raw = payload
        .get("gatewayPort")
        .or_else(|| payload.get("gateway_port"))
        .and_then(|v| v.as_u64());
    let frontend_port_raw = payload
        .get("frontendPort")
        .or_else(|| payload.get("frontend_port"))
        .and_then(|v| v.as_u64());

    let parse_port = |v: u64| -> Result<u16, (StatusCode, Json<Value>)> {
        if v < 1024 || v > 65535 {
            return Err((
                StatusCode::UNPROCESSABLE_ENTITY,
                Json(json!({
                    "error": {
                        "message": format!("المنفذ {} خارج النطاق المسموح (1024..=65535)", v),
                        "type": "invalid_request_error",
                        "code": "invalid_port_range"
                    }
                })),
            ));
        }
        Ok(v as u16)
    };

    let new_gateway_port = match gateway_port_raw {
        Some(v) => parse_port(v)?,
        None => {
            return Err((
                StatusCode::BAD_REQUEST,
                Json(json!({"error": {
                    "message": "حقل gatewayPort مطلوب",
                    "type": "invalid_request_error",
                    "code": "missing_field"
                }})),
            ))
        }
    };

    let new_frontend_port = match frontend_port_raw {
        Some(v) => parse_port(v)?,
        None => {
            return Err((
                StatusCode::BAD_REQUEST,
                Json(json!({"error": {
                    "message": "حقل frontendPort مطلوب",
                    "type": "invalid_request_error",
                    "code": "missing_field"
                }})),
            ))
        }
    };

    // 2. Reject identical ports to avoid collisions
    if new_gateway_port == new_frontend_port {
        return Err((
            StatusCode::UNPROCESSABLE_ENTITY,
            Json(json!({"error": {
                "message": format!("لا يمكن تطابق منفذي المحرك والواجهة على نفس القيمة ({})", new_gateway_port),
                "type": "invalid_request_error",
                "code": "ports_identical"
            }})),
        ));
    }

    // 3. Persist into gateway-config.json under a write lock (atomic save,
    //    all other fields untouched)
    let (current_gateway_port, current_frontend_port) = {
        let mut cfg = state.config.write().await;
        cfg.port = Some(new_gateway_port);
        cfg.frontend_port = Some(new_frontend_port);
        (new_gateway_port, new_frontend_port)
    };

    if let Err(e) = state.save_config().await {
        return Err((
            StatusCode::INTERNAL_SERVER_ERROR,
            Json(json!({"error": {
                "message": format!("فشل حفظ الإعدادات: {}", e),
                "type": "internal_error",
                "code": "config_save_failed"
            }})),
        ));
    }

    info!(
        "Ports updated: gateway {} -> {}, frontend {} -> {} (restart required)",
        state.port, current_gateway_port, DEFAULT_FRONTEND_PORT, current_frontend_port
    );

    Ok(Json(json!({
        "ok": true,
        "message": "تم حفظ المنافذ الجديدة بنجاح. يتطلب تطبيقها إعادة تشغيل المنظومة عبر restart-stack.bat",
        "gatewayPort": current_gateway_port,
        "frontendPort": current_frontend_port,
        "previousGatewayPort": state.port,
        "restartRequired": true,
        "newGatewayUrl": format!("http://127.0.0.1:{}", current_gateway_port),
        "newFrontendUrl": format!("http://localhost:{}", current_frontend_port)
    })))
}

pub async fn list_chains(State(state): State<Arc<AppState>>) -> impl IntoResponse {
    let cfg = state.config.read().await;
    Json(json!({ "chains": cfg.chains }))
}

pub async fn get_info(State(state): State<Arc<AppState>>) -> impl IntoResponse {
    let cfg = state.config.read().await;
    let auth_active = cfg.auth.is_active();
    let primary_key = cfg.auth.all_keys().into_iter().next().unwrap_or_default();
    let masked = if auth_active {
        mask_api_key(&primary_key)
    } else {
        "anykey".to_string()
    };
    let frontend_port = cfg.frontend_port.unwrap_or(DEFAULT_FRONTEND_PORT);

    let mut models_count = 0usize;
    for p in &cfg.providers {
        if p.api_type == "manus" {
            models_count += MANUS_MODELS.len();
        } else {
            models_count += 1;
        }
    }

    Json(json!({
        "baseUrl": format!("http://127.0.0.1:{}/v1", state.port),
        "apiKeySet": auth_active,
        "apiKeyMasked": masked,
        "authEnabled": auth_active,
        "authScope": cfg.auth.scope,
        "gatewayPort": state.port,
        "frontendPort": frontend_port,
        "frontendUrl": format!("http://localhost:{}", frontend_port),
        "api": "openai-completions",
        "providersCount": cfg.providers.len(),
        "chainsCount": cfg.chains.len(),
        "modelsCount": models_count,
        "modelsTotal": models_count,
        "hiddenCount": cfg.hidden_models.len(),
        "rateLimitEnabled": state.rate_limiter.is_enabled(),
        "cacheEnabled": state.response_cache.is_enabled(),
        "version": "3.0.0-edge-rust",
        "port": state.port
    }))
}

pub async fn list_providers(State(state): State<Arc<AppState>>) -> impl IntoResponse {
    let cfg = state.config.read().await;
    let health_map = state.health.read().await;

    let items: Vec<Value> = cfg
        .providers
        .iter()
        .map(|p| {
            let h = health_map.get(&p.id).cloned().unwrap_or(ProviderHealth {
                status: "unknown".to_string(),
                ts: 0.0,
                succ: 0,
                fail: 0,
            });

            let (sample, count) = if p.api_type == "manus" {
                (MANUS_MODELS.to_vec(), MANUS_MODELS.len())
            } else {
                (vec![], 0)
            };

            let circuit_status = state.circuit_registry.get_status(&p.id);
            let key_snapshots = state.key_manager.get_snapshots(&p.id);
            let total_keys = key_snapshots.len().max(p.all_keys().len());
            let primary_masked = mask_api_key(&p.primary_key());

            json!({
                "id": p.id,
                "name": p.name,
                "baseUrl": p.base_url,
                "apiType": p.api_type,
                "authStyle": p.auth_style,
                "apiKeyMasked": primary_masked,
                "keysCount": total_keys,
                "keysStatus": key_snapshots,
                "modelsCount": count,
                "modelsSample": sample,
                "health": h,
                "circuitState": circuit_status
            })
        })
        .collect();

    Json(json!({ "providers": items }))
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CreateProviderReq {
    pub id: Option<String>,
    pub name: Option<String>,
    pub base_url: String,
    #[serde(default, alias = "api_key")]
    pub api_key: Option<String>,
    #[serde(default, alias = "api_keys")]
    pub api_keys: Option<Vec<String>>,
    pub api_type: Option<String>,
    pub auth_style: Option<String>,
}

pub async fn add_provider(
    State(state): State<Arc<AppState>>,
    Json(payload): Json<CreateProviderReq>,
) -> Result<impl IntoResponse, (StatusCode, Json<Value>)> {
    if payload.base_url.trim().is_empty() {
        return Err((
            StatusCode::BAD_REQUEST,
            Json(json!({"error": {"message": "baseUrl مطلوب"}})),
        ));
    }

    let mut cfg = state.config.write().await;
    let name = payload.name.unwrap_or_else(|| "provider".to_string());
    let raw_id = payload.id.unwrap_or_else(|| slugify(&name));
    let mut id = slugify(&raw_id);

    let existing_ids: Vec<String> = cfg.providers.iter().map(|p| p.id.clone()).collect();
    if existing_ids.contains(&id) {
        let mut idx = 2;
        while existing_ids.contains(&format!("{}-{}", id, idx)) {
            idx += 1;
        }
        id = format!("{}-{}", id, idx);
    }

    let api_type = payload.api_type.unwrap_or_else(|| "openai".to_string());
    let auth_style = payload.auth_style.unwrap_or_else(|| {
        if api_type == "manus" {
            "api_key".to_string()
        } else {
            "bearer".to_string()
        }
    });

    let primary_key = payload.api_key.unwrap_or_default();
    let multiple_keys = payload.api_keys.unwrap_or_default();

    let new_provider = ProviderConfig {
        id: id.clone(),
        name,
        base_url: payload.base_url.trim_end_matches('/').to_string(),
        api_key: primary_key,
        api_keys: multiple_keys,
        api_type,
        auth_style,
    };

    state.key_manager.register_or_update(&id, new_provider.all_keys());

    cfg.providers.push(new_provider.clone());
    drop(cfg);

    if let Err(e) = state.save_config().await {
        return Err((
            StatusCode::INTERNAL_SERVER_ERROR,
            Json(json!({"error": {"message": format!("فشل حفظ الإعدادات: {}", e)}})),
        ));
    }

    let masked_primary = mask_api_key(&new_provider.primary_key());
    let keys_count = new_provider.all_keys().len();

    Ok((
        StatusCode::CREATED,
        Json(json!({
            "id": new_provider.id,
            "name": new_provider.name,
            "baseUrl": new_provider.base_url,
            "apiType": new_provider.api_type,
            "authStyle": new_provider.auth_style,
            "apiKeyMasked": masked_primary,
            "keysCount": keys_count
        })),
    ))
}

pub async fn delete_provider(
    State(state): State<Arc<AppState>>,
    AxumPath(pid): AxumPath<String>,
) -> Result<impl IntoResponse, (StatusCode, Json<Value>)> {
    let mut cfg = state.config.write().await;
    let original_len = cfg.providers.len();
    cfg.providers.retain(|p| p.id != pid);

    if cfg.providers.len() == original_len {
        return Err((
            StatusCode::NOT_FOUND,
            Json(json!({"error": {"message": "المزود غير موجود"}})),
        ));
    }

    state.key_manager.remove_provider(&pid);

    drop(cfg);
    if let Err(e) = state.save_config().await {
        return Err((
            StatusCode::INTERNAL_SERVER_ERROR,
            Json(json!({"error": {"message": format!("فشل تحديث الإعدادات: {}", e)}})),
        ));
    }

    Ok(Json(json!({ "deleted": pid })))
}

pub async fn list_models(State(state): State<Arc<AppState>>) -> impl IntoResponse {
    let cfg = state.config.read().await;
    let mut models = Vec::new();

    for p in &cfg.providers {
        if p.api_type == "manus" {
            for m in MANUS_MODELS {
                models.push(json!({
                    "id": format!("{}/{}", p.id, m),
                    "object": "model",
                    "created": 1700000000,
                    "owned_by": p.id
                }));
            }
        } else {
            models.push(json!({
                "id": format!("{}/default", p.id),
                "object": "model",
                "created": 1700000000,
                "owned_by": p.id
            }));
        }
    }

    for c in &cfg.chains {
        models.push(json!({
            "id": c.alias,
            "object": "model",
            "created": 1700000000,
            "owned_by": "chain"
        }));
    }

    Json(json!({ "object": "list", "data": models }))
}

pub async fn chat_completions(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    Json(body): Json<Value>,
) -> Result<Response, (StatusCode, Json<Value>)> {
    let request_start = std::time::Instant::now();

    // 1. Rate Limiting Check (by client identifier or gateway key)
    if state.rate_limiter.is_enabled() {
        let client_key = headers
            .get(header::AUTHORIZATION)
            .and_then(|h| h.to_str().ok())
            .unwrap_or("global_client");

        if let Err(retry_after) = state.rate_limiter.check_allowed(client_key) {
            let err_resp = Response::builder()
                .status(StatusCode::TOO_MANY_REQUESTS)
                .header(header::RETRY_AFTER, retry_after.to_string())
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(
                    json!({
                        "error": {
                            "message": format!("Rate limit exceeded. Try again in {} seconds.", retry_after),
                            "type": "rate_limit_error",
                            "code": 429
                        }
                    })
                    .to_string(),
                ))
                .unwrap();

            let elapsed = request_start.elapsed().as_millis() as u64;
            state.telemetry.log_request(
                "/v1/chat/completions",
                body.get("model").and_then(|m| m.as_str()).unwrap_or(""),
                "rate-limited",
                "rate-limited",
                "gateway-key",
                "BYPASS",
                429,
                elapsed,
                0,
                0,
            );

            return Ok(err_resp);
        }
    }

    let requested_model = body
        .get("model")
        .and_then(|m| m.as_str())
        .unwrap_or("")
        .to_string();

    let is_streaming = body
        .get("stream")
        .and_then(|v| v.as_bool())
        .unwrap_or(false);

    // 2. Response Cache Lookup (if enabled, non-streaming, deterministic)
    let cache_key = if state.response_cache.is_cacheable_request(&body) {
        Some(state.response_cache.compute_key(&requested_model, &body))
    } else {
        None
    };

    if let Some(ref ckey) = cache_key {
        if let Some((cached_bytes, ctype)) = state.response_cache.get(ckey) {
            let elapsed = request_start.elapsed().as_millis() as u64;
            state.telemetry.log_request(
                "/v1/chat/completions",
                &requested_model,
                "cache",
                &requested_model,
                "cached-response",
                "HIT",
                200,
                elapsed,
                0,
                0,
            );

            let resp = Response::builder()
                .status(StatusCode::OK)
                .header(header::CONTENT_TYPE, ctype)
                .header(HeaderName::from_static("x-gateway-cache"), "HIT")
                .body(Body::from(cached_bytes))
                .unwrap();
            return Ok(resp);
        }
    }

    let (providers, chains) = {
        let cfg = state.config.read().await;
        (cfg.providers.clone(), cfg.chains.clone())
    };

    let candidates = ModelResolver::resolve_candidates(
        &requested_model,
        &providers,
        &chains,
        &state.circuit_registry,
        state.latency_tracker.as_ref(),
    );

    if candidates.is_empty() {
        return Err((
            StatusCode::NOT_FOUND,
            Json(json!({"error": {
                "message": format!("لا يوجد مزود صالح للموديل أو السلسلة: {}", requested_model),
                "type": "invalid_request_error",
                "param": "model",
                "code": "model_not_found"
            }})),
        ));
    }

    let mut attempts = 0u32;
    let mut last_error_message = String::new();

    for candidate in &candidates {
        attempts += 1;
        let provider_id = &candidate.provider.id;

        if !state.circuit_registry.is_allowed(provider_id) {
            warn!("Skipping provider {} because Circuit Breaker is OPEN", provider_id);
            continue;
        }

        let total_keys = candidate.provider.all_keys().len().max(1);
        let mut key_attempts = 0usize;

        while key_attempts < total_keys {
            key_attempts += 1;

            let (active_key, key_idx) = match state.key_manager.acquire_key(provider_id) {
                Some(pair) => pair,
                None => (candidate.provider.primary_key(), 0),
            };

            let result = if candidate.provider.api_type == "manus" {
                execute_manus_chat(&state, &candidate.provider, &active_key, &candidate.target_model, &body).await
            } else {
                execute_openai_proxy(&state, &candidate.provider, &active_key, &candidate.target_model, &body, is_streaming).await
            };

            match result {
                Ok(mut resp) => {
                    state.circuit_registry.record_success(provider_id);
                    record_provider_health(&state, provider_id, true).await;

                    let elapsed = request_start.elapsed().as_millis() as u64;
                    let masked_key_str = mask_api_key(&active_key);
                    let chain_alpha = chains
                        .iter()
                        .find(|c| c.alias == requested_model)
                        .and_then(|c| c.alpha);
                    state.latency_tracker.record_success_with_alpha(provider_id, elapsed, chain_alpha);

                    // If request is cacheable and successful (and not streaming), store response
                    if let Some(ref ckey) = cache_key {
                        if !is_streaming {
                            let (parts, body_stream) = resp.into_parts();
                            let bytes = axum::body::to_bytes(body_stream, usize::MAX)
                                .await
                                .unwrap_or_default();

                            state.response_cache.put(ckey, bytes.to_vec(), "application/json");

                            let mut new_resp = Response::from_parts(parts, Body::from(bytes));
                            let headers = new_resp.headers_mut();
                            headers.insert(HeaderName::from_static("x-gateway-cache"), HeaderValue::from_static("MISS"));
                            if let Ok(val) = HeaderValue::from_str(provider_id) {
                                headers.insert(HeaderName::from_static("x-gateway-provider"), val);
                            }
                            if let Ok(val) = HeaderValue::from_str(&candidate.target_model) {
                                headers.insert(HeaderName::from_static("x-gateway-model"), val);
                            }
                            if let Ok(val) = HeaderValue::from_str(&attempts.to_string()) {
                                headers.insert(HeaderName::from_static("x-gateway-fallback-attempts"), val);
                            }
                            if let Ok(val) = HeaderValue::from_str(&masked_key_str) {
                                headers.insert(HeaderName::from_static("x-gateway-key-masked"), val);
                            }

                            state.telemetry.log_request(
                                "/v1/chat/completions",
                                &requested_model,
                                provider_id,
                                &candidate.target_model,
                                &masked_key_str,
                                "MISS",
                                200,
                                elapsed,
                                0,
                                0,
                            );

                            return Ok(new_resp);
                        }
                    }

                    let headers = resp.headers_mut();
                    headers.insert(HeaderName::from_static("x-gateway-cache"), HeaderValue::from_static("MISS"));
                    if let Ok(val) = HeaderValue::from_str(provider_id) {
                        headers.insert(HeaderName::from_static("x-gateway-provider"), val);
                    }
                    if let Ok(val) = HeaderValue::from_str(&candidate.target_model) {
                        headers.insert(HeaderName::from_static("x-gateway-model"), val);
                    }
                    if let Ok(val) = HeaderValue::from_str(&attempts.to_string()) {
                        headers.insert(HeaderName::from_static("x-gateway-fallback-attempts"), val);
                    }
                    if let Ok(val) = HeaderValue::from_str(&masked_key_str) {
                        headers.insert(HeaderName::from_static("x-gateway-key-masked"), val);
                    }

                    state.telemetry.log_request(
                        "/v1/chat/completions",
                        &requested_model,
                        provider_id,
                        &candidate.target_model,
                        &masked_key_str,
                        "MISS",
                        200,
                        elapsed,
                        0,
                        0,
                    );

                    return Ok(resp);
                }
                Err((status, err_json)) => {
                    let code = status.as_u16();
                    let err_msg = err_json["error"]["message"].as_str().unwrap_or("Upstream error").to_string();
                    last_error_message = err_msg;

                    if code == 429 || code == 401 || code == 403 {
                        warn!(
                            "Key index {} on provider {} hit HTTP {}. Triggering key rotation...",
                            key_idx, provider_id, code
                        );
                        state.key_manager.mark_key_failed(provider_id, key_idx);
                        continue;
                    } else if is_retryable_status(code) {
                        break;
                    } else {
                        let elapsed = request_start.elapsed().as_millis() as u64;
                        state.telemetry.log_request(
                            "/v1/chat/completions",
                            &requested_model,
                            provider_id,
                            &candidate.target_model,
                            &mask_api_key(&active_key),
                            "MISS",
                            code,
                            elapsed,
                            0,
                            0,
                        );
                        return Err((status, err_json));
                    }
                }
            }
        }

        // If all keys for this provider failed, record circuit failure
        state.circuit_registry.record_failure(provider_id);
        record_provider_health(&state, provider_id, false).await;
    }

    let elapsed = request_start.elapsed().as_millis() as u64;
    state.telemetry.log_request(
        "/v1/chat/completions",
        &requested_model,
        "failed",
        "failed",
        "none",
        "MISS",
        503,
        elapsed,
        0,
        0,
    );

    Err((
        StatusCode::SERVICE_UNAVAILABLE,
        Json(json!({
            "error": {
                "message": format!("All candidates for model '{}' failed. Last error: {}", requested_model, last_error_message),
                "type": "upstream_error",
                "param": Value::Null,
                "code": "all_fallbacks_exhausted"
            }
        })),
    ))
}

pub async fn record_provider_health(state: &AppState, pid: &str, ok: bool) {
    let mut hm = state.health.write().await;
    let entry = hm.entry(pid.to_string()).or_insert(ProviderHealth {
        status: if ok { "ok".to_string() } else { "fail".to_string() },
        ts: now_ts(),
        succ: 0,
        fail: 0,
    });
    entry.status = if ok { "ok".to_string() } else { "fail".to_string() };
    entry.ts = now_ts();
    if ok {
        entry.succ += 1;
    } else {
        entry.fail += 1;
    }
}

pub async fn execute_manus_chat(
    state: &AppState,
    provider: &ProviderConfig,
    active_key: &str,
    model: &str,
    body: &Value,
) -> Result<Response, (StatusCode, Json<Value>)> {
    let messages = body
        .get("messages")
        .and_then(|m| m.as_array())
        .cloned()
        .unwrap_or_default();
    let prompt = extract_messages_text(&messages);

    let base = provider.base_url.trim_end_matches('/');
    let create_url = format!("{}/v1/tasks", base);

    let payload = json!({
        "prompt": &prompt[..prompt.len().min(120000)],
        "model": model
    });

    let mut req_builder = state
        .client
        .post(&create_url)
        .json(&payload)
        .header(header::ACCEPT, "application/json");

    if provider.auth_style == "api_key" {
        req_builder = req_builder.header("API_KEY", active_key);
    } else {
        req_builder = req_builder.header(header::AUTHORIZATION, format!("Bearer {}", active_key));
    }

    let resp = req_builder.send().await.map_err(|e| {
        (
            StatusCode::BAD_GATEWAY,
            Json(json!({"error": {
                "message": format!("فشل الاتصال بـ Manus: {}", e),
                "type": "upstream_error",
                "param": Value::Null,
                "code": "upstream_connect_failed"
            }})),
        )
    })?;

    let status = resp.status();
    let raw_text = resp.text().await.unwrap_or_default();

    if !status.is_success() {
        return Err((
            StatusCode::from_u16(status.as_u16()).unwrap_or(StatusCode::BAD_GATEWAY),
            Json(json!({
                "error": {
                    "message": format!("Manus create task failed (HTTP {}): {}", status.as_u16(), raw_text),
                    "type": "upstream_error",
                    "param": Value::Null,
                    "code": "create_task_failed"
                }
            })),
        ));
    }

    let created: Value = serde_json::from_str(&raw_text).map_err(|_| {
        (
            StatusCode::BAD_GATEWAY,
            Json(json!({"error": {
                "message": "Manus create response is not valid JSON",
                "type": "upstream_error",
                "param": Value::Null,
                "code": "invalid_upstream_json"
            }})),
        )
    })?;

    let task_id = created
        .get("task_id")
        .or_else(|| created.get("id"))
        .or_else(|| created.get("taskId"))
        .or_else(|| created.get("data").and_then(|d| d.get("task_id")))
        .or_else(|| created.get("data").and_then(|d| d.get("id")))
        .and_then(|v| v.as_str())
        .ok_or_else(|| {
            (
                StatusCode::BAD_GATEWAY,
                Json(json!({"error": {
                    "message": format!("Manus لم ترجع معرف المهمة: {}", raw_text),
                    "type": "upstream_error",
                    "param": Value::Null,
                    "code": "missing_task_id"
                }})),
            )
        })?
        .to_string();

    let poll_url = format!("{}/v1/tasks/{}", base, task_id);
    let deadline = std::time::Instant::now() + Duration::from_secs(MANUS_TASK_TIMEOUT_SECS);
    let mut final_text = String::new();
    let mut attempts = 0u32;
    let mut poll_error: Option<String> = None;

    while std::time::Instant::now() < deadline && attempts < MANUS_MAX_POLL_ATTEMPTS {
        attempts += 1;
        tokio::time::sleep(Duration::from_secs(MANUS_POLL_INTERVAL_SECS)).await;

        let mut p_req = state
            .client
            .get(&poll_url)
            .header(header::ACCEPT, "application/json");

        if provider.auth_style == "api_key" {
            p_req = p_req.header("API_KEY", active_key);
        } else {
            p_req = p_req.header(header::AUTHORIZATION, format!("Bearer {}", active_key));
        }

        match p_req.send().await {
            Ok(p_res) => {
                let p_status = p_res.status();
                if p_status.is_success() {
                    if let Ok(p_val) = p_res.json::<Value>().await {
                        let task_obj = p_val.get("data").unwrap_or(&p_val);
                        let state_str = task_obj
                            .get("status")
                            .or_else(|| task_obj.get("state"))
                            .and_then(|s| s.as_str())
                            .unwrap_or("")
                            .to_lowercase();

                        if matches!(
                            state_str.as_str(),
                            "finished" | "completed" | "success" | "succeeded" | "done" | "complete"
                        ) {
                            if let Some(t) = extract_manus_text(task_obj, 0) {
                                final_text = t;
                                break;
                            }
                        } else if matches!(
                            state_str.as_str(),
                            "failed" | "error" | "cancelled" | "canceled" | "stopped"
                        ) {
                            return Err((
                                StatusCode::BAD_GATEWAY,
                                Json(json!({"error": {
                                    "message": format!("فشلت مهمة Manus: status={}", state_str),
                                    "type": "upstream_error",
                                    "param": "status",
                                    "code": "task_failed"
                                }})),
                            ));
                        }
                    }
                } else {
                    poll_error = Some(format!("HTTP {}", p_status.as_u16()));
                }
            }
            Err(e) => {
                poll_error = Some(e.to_string());
            }
        }
    }

    if final_text.is_empty() {
        let msg = if let Some(err) = poll_error {
            format!("انتهت مهلة استطلاع Manus أو تعذر استخراج النص (آخر خطأ: {})", err)
        } else {
            format!("انتهت مهلة انتظار مهمة Manus بعد {} ثانية و {} محاولة", MANUS_TASK_TIMEOUT_SECS, attempts)
        };
        return Err((
            StatusCode::GATEWAY_TIMEOUT,
            Json(json!({"error": {
                "message": msg,
                "type": "timeout_error",
                "param": Value::Null,
                "code": "task_timeout"
            }})),
        ));
    }

    let is_streaming = body.get("stream").and_then(|v| v.as_bool()).unwrap_or(false);

    if is_streaming {
        let chunk_id = format!("chatcmpl-manus-{}", task_id);
        let first_chunk = json!({
            "id": chunk_id,
            "object": "chat.completion.chunk",
            "model": model,
            "choices": [{
                "index": 0,
                "delta": { "role": "assistant" },
                "finish_reason": Value::Null
            }]
        });
        let content_chunk = json!({
            "id": chunk_id,
            "object": "chat.completion.chunk",
            "model": model,
            "choices": [{
                "index": 0,
                "delta": { "content": final_text },
                "finish_reason": Value::Null
            }]
        });
        let last_chunk = json!({
            "id": chunk_id,
            "object": "chat.completion.chunk",
            "model": model,
            "choices": [{
                "index": 0,
                "delta": {},
                "finish_reason": "stop"
            }]
        });

        let sse_body = format!(
            "data: {}\n\ndata: {}\n\ndata: {}\n\ndata: [DONE]\n\n",
            first_chunk, content_chunk, last_chunk
        );

        let response = Response::builder()
            .status(StatusCode::OK)
            .header(header::CONTENT_TYPE, "text/event-stream")
            .header(header::CACHE_CONTROL, "no-cache, no-transform")
            .header(HeaderName::from_static("x-accel-buffering"), "no")
            .body(Body::from(sse_body))
            .unwrap();

        Ok(response)
    } else {
        let res_obj = json!({
            "id": format!("chatcmpl-manus-{}", task_id),
            "object": "chat.completion",
            "created": chrono::Utc::now().timestamp(),
            "model": model,
            "choices": [{
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": final_text
                },
                "finish_reason": "stop"
            }],
            "usage": {
                "prompt_tokens": prompt.len().max(1) / 4,
                "completion_tokens": final_text.len().max(1) / 4,
                "total_tokens": (prompt.len() + final_text.len()).max(1) / 4
            },
            "manusTaskId": task_id
        });

        Ok((StatusCode::OK, Json(res_obj)).into_response())
    }
}

pub async fn execute_openai_proxy(
    state: &AppState,
    provider: &ProviderConfig,
    active_key: &str,
    inner_model: &str,
    body: &Value,
    is_streaming: bool,
) -> Result<Response, (StatusCode, Json<Value>)> {
    let mut rewritten = body.clone();
    if let Some(obj) = rewritten.as_object_mut() {
        obj.insert("model".to_string(), Value::String(inner_model.to_string()));
    }

    let url = format!("{}/chat/completions", provider.base_url.trim_end_matches('/'));

    let mut req_builder = state
        .client
        .post(&url)
        .json(&rewritten);

    if is_streaming {
        req_builder = req_builder.header(header::ACCEPT, "text/event-stream");
    } else {
        req_builder = req_builder.header(header::ACCEPT, "application/json");
    }

    if provider.auth_style == "api_key" {
        req_builder = req_builder.header("API_KEY", active_key);
    } else if provider.auth_style == "x_api_key" {
        req_builder = req_builder.header("X-API-Key", active_key);
    } else {
        req_builder = req_builder.header(header::AUTHORIZATION, format!("Bearer {}", active_key));
    }

    let res = req_builder.send().await.map_err(|e| {
        (
            StatusCode::BAD_GATEWAY,
            Json(json!({"error": {
                "message": format!("Upstream request failed: {}", e),
                "type": "upstream_error",
                "param": Value::Null,
                "code": "upstream_connect_failed"
            }})),
        )
    })?;

    let status = res.status();
    if !status.is_success() {
        let err_body = res.text().await.unwrap_or_default();
        return Err((
            StatusCode::from_u16(status.as_u16()).unwrap_or(StatusCode::BAD_GATEWAY),
            Json(json!({
                "error": {
                    "message": format!("Upstream returned error (HTTP {}): {}", status.as_u16(), err_body),
                    "type": "upstream_error",
                    "param": Value::Null,
                    "code": format!("upstream_{}", status.as_u16())
                }
            })),
        ));
    }

    let mut resp_builder = Response::builder().status(status);

    if is_streaming {
        resp_builder = resp_builder
            .header(header::CONTENT_TYPE, "text/event-stream")
            .header(header::CACHE_CONTROL, "no-cache, no-transform")
            .header(HeaderName::from_static("x-accel-buffering"), "no");

        let stream = res.bytes_stream();
        let body = Body::from_stream(stream);
        let response = resp_builder.body(body).unwrap();
        Ok(response)
    } else {
        resp_builder = resp_builder.header(header::CONTENT_TYPE, "application/json");
        let body_bytes = res.bytes().await.unwrap_or_default();
        let response = resp_builder.body(Body::from(body_bytes)).unwrap();
        Ok(response)
    }
}

pub fn build_app(state: Arc<AppState>) -> Router {
    let allowed_origins = [
        "http://localhost:3000".parse::<HeaderValue>().unwrap(),
        "http://127.0.0.1:3000".parse::<HeaderValue>().unwrap(),
    ];

    let cors = CorsLayer::new()
        .allow_origin(AllowOrigin::list(allowed_origins))
        .allow_methods(AllowMethods::list([
            Method::GET,
            Method::POST,
            Method::PUT,
            Method::DELETE,
            Method::OPTIONS,
        ]))
        .allow_headers(AllowHeaders::list([
            header::AUTHORIZATION,
            header::CONTENT_TYPE,
            header::ACCEPT,
            header::HeaderName::from_static("x-admin-session"),
            header::HeaderName::from_static("x-requested-with"),
        ]))
        .max_age(Duration::from_secs(86400));

    Router::new()
        // Health / Info / Circuit Breakers
        .route("/health", get(health_check))
        .route("/api/info", get(get_info))
        .route("/api/circuit", get(list_circuits))
        .route("/api/circuit/reset", post(reset_all_circuits))
        .route("/api/circuit/:id", delete(reset_one_circuit))
        .route("/api/circuit-breakers", get(list_circuits))
        // Cache Stats & Clear
        .route("/api/cache", get(get_cache_stats_handler))
        .route("/api/cache/clear", post(clear_cache_handler))
        // Telemetry & Usage Metrics
        .route("/api/telemetry", get(get_telemetry_handler))
        .route("/api/telemetry/reset", post(reset_telemetry_handler))
        // Hot Config Reload (validate-before-swap)
        .route("/api/config/reload", post(reload_config_handler))
        // Port configuration (takes effect on restart)
        .route("/api/config/ports", post(set_ports_handler))
        // Providers & Key rotation reset
        .route("/api/providers", get(list_providers).post(add_provider))
        .route("/api/providers/:id", delete(delete_provider))
        .route("/api/providers/:id/keys/reset", post(reset_provider_keys_handler))
        // Chains
        .route("/api/chains", get(list_chains))
        // OpenAI-compatible
        .route("/v1/models", get(list_models))
        .route("/v1/chat/completions", post(chat_completions))
        // Layer stack
        .layer(middleware::from_fn_with_state(state.clone(), check_auth))
        .layer(TraceLayer::new_for_http())
        .layer(cors)
        .with_state(state)
}
