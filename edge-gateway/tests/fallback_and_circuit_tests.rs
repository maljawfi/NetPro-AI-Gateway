// SPDX-License-Identifier: MIT
// Copyright (c) 2026 NetPro AI Gateway contributors
//! Integration tests for fallback chains, circuit breakers, SSE and Manus routing.
//! اختبارات تكامل مستقلة تشغّل خوادم وهمية محلية (بدون إنترنت) وتتحقق من:
//! التحويل الاحتياطي عند 429/503، عدم التحويل عند 400، فتح القاطع وتخطيه،
//! إعادة الضبط اليدوي، البث SSE، واستنفاد المرشحين.

use std::collections::HashMap;
use std::net::SocketAddr;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::Duration;

use axum::{
    extract::State as AxumState,
    http::{header, HeaderMap, StatusCode},
    response::{IntoResponse, Response},
    routing::post,
    Json, Router,
};
use edge_gateway::{
    build_app, AppState, AuthConfig, ChainConfig, CircuitBreakerConfig, CircuitBreakerRegistry,
    CircuitStatus, GatewayConfig, KeyRotationManager, LatencyConfig, LatencyTracker, ProviderConfig,
    RateLimitConfig, RateLimiter, ResponseCache, ResponseCacheConfig, SecurityConfig,
};
use serde_json::{json, Value};
use tokio::net::TcpListener;
use tokio::sync::{Mutex, RwLock};

#[derive(Clone)]
struct MockServerState {
    request_count: Arc<AtomicUsize>,
    received_keys: Arc<Mutex<Vec<String>>>,
    response_mode: Arc<Mutex<MockResponseMode>>,
}

#[derive(Clone)]
#[allow(dead_code)]
enum MockResponseMode {
    Success { content: String },
    DelayedSuccess { content: String, delay_ms: u64 },
    HttpStatus(StatusCode, String),
    FailOnKey { fail_key: String, fail_status: StatusCode },
    SseStream { chunks: Vec<String> },
}

async fn mock_chat_handler(
    AxumState(state): AxumState<MockServerState>,
    headers: HeaderMap,
    Json(body): Json<Value>,
) -> Response {
    state.request_count.fetch_add(1, Ordering::SeqCst);

    let auth_header = headers
        .get(header::AUTHORIZATION)
        .and_then(|h| h.to_str().ok())
        .map(|s| s.replace("Bearer ", "").trim().to_string())
        .or_else(|| {
            headers
                .get("API_KEY")
                .and_then(|h| h.to_str().ok())
                .map(|s| s.trim().to_string())
        })
        .unwrap_or_default();

    state.received_keys.lock().await.push(auth_header.clone());

    let mode = state.response_mode.lock().await.clone();

    match mode {
        MockResponseMode::DelayedSuccess { content, delay_ms } => {
            tokio::time::sleep(Duration::from_millis(delay_ms)).await;
            let model = body["model"].as_str().unwrap_or("mock-model");
            let resp = json!({
                "id": "chatcmpl-mock",
                "object": "chat.completion",
                "created": 1700000000,
                "model": model,
                "choices": [{
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": content
                    },
                    "finish_reason": "stop"
                }],
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 10,
                    "total_tokens": 20
                }
            });
            (StatusCode::OK, Json(resp)).into_response()
        }
        MockResponseMode::Success { content } => {
            let model = body["model"].as_str().unwrap_or("mock-model");
            let resp = json!({
                "id": "chatcmpl-mock",
                "object": "chat.completion",
                "created": 1700000000,
                "model": model,
                "choices": [{
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": content
                    },
                    "finish_reason": "stop"
                }],
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 10,
                    "total_tokens": 20
                }
            });
            (StatusCode::OK, Json(resp)).into_response()
        }
        MockResponseMode::FailOnKey { fail_key, fail_status } => {
            if auth_header == fail_key {
                let resp = json!({
                    "error": {
                        "message": "Key rate limit or auth failure",
                        "type": "mock_error",
                        "code": fail_status.as_u16()
                    }
                });
                (fail_status, Json(resp)).into_response()
            } else {
                let resp = json!({
                    "id": "chatcmpl-mock-success",
                    "object": "chat.completion",
                    "choices": [{
                        "index": 0,
                        "message": { "role": "assistant", "content": "Recovered with rotated key!" },
                        "finish_reason": "stop"
                    }]
                });
                (StatusCode::OK, Json(resp)).into_response()
            }
        }
        MockResponseMode::HttpStatus(status, msg) => {
            let resp = json!({
                "error": {
                    "message": msg,
                    "type": "mock_error",
                    "code": status.as_u16()
                }
            });
            (status, Json(resp)).into_response()
        }
        MockResponseMode::SseStream { chunks } => {
            let mut sse_data = String::new();
            for c in chunks {
                let chunk_json = json!({
                    "id": "chatcmpl-mock-stream",
                    "object": "chat.completion.chunk",
                    "choices": [{
                        "index": 0,
                        "delta": { "content": c },
                        "finish_reason": Value::Null
                    }]
                });
                sse_data.push_str(&format!("data: {}\n\n", chunk_json));
            }
            sse_data.push_str("data: [DONE]\n\n");

            Response::builder()
                .status(StatusCode::OK)
                .header(header::CONTENT_TYPE, "text/event-stream")
                .header(header::CACHE_CONTROL, "no-cache")
                .body(axum::body::Body::from(sse_data))
                .unwrap()
        }
    }
}

struct MockUpstream {
    pub addr: SocketAddr,
    pub request_count: Arc<AtomicUsize>,
    pub received_keys: Arc<Mutex<Vec<String>>>,
    pub response_mode: Arc<Mutex<MockResponseMode>>,
}

impl MockUpstream {
    pub async fn spawn(initial_mode: MockResponseMode) -> Self {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let request_count = Arc::new(AtomicUsize::new(0));
        let received_keys = Arc::new(Mutex::new(Vec::new()));
        let response_mode = Arc::new(Mutex::new(initial_mode));

        let state = MockServerState {
            request_count: Arc::clone(&request_count),
            received_keys: Arc::clone(&received_keys),
            response_mode: Arc::clone(&response_mode),
        };

        let app = Router::new()
            .route("/chat/completions", post(mock_chat_handler))
            .with_state(state);

        tokio::spawn(async move {
            axum::serve(listener, app).await.unwrap();
        });

        Self {
            addr,
            request_count,
            received_keys,
            response_mode,
        }
    }

    pub fn base_url(&self) -> String {
        format!("http://{}", self.addr)
    }

    pub async fn set_mode(&self, mode: MockResponseMode) {
        let mut m = self.response_mode.lock().await;
        *m = mode;
    }

    pub fn requests(&self) -> usize {
        self.request_count.load(Ordering::SeqCst)
    }

    pub async fn get_received_keys(&self) -> Vec<String> {
        self.received_keys.lock().await.clone()
    }
}

struct TestGatewayFixture {
    pub gateway_addr: SocketAddr,
    pub client: reqwest::Client,
    pub state: Arc<AppState>,
}

impl TestGatewayFixture {
    pub async fn new(
        providers: Vec<ProviderConfig>,
        chains: Vec<ChainConfig>,
        cb_config: CircuitBreakerConfig,
    ) -> Self {
        Self::with_options(providers, chains, cb_config, RateLimitConfig::default(), ResponseCacheConfig::default()).await
    }

    pub async fn with_options(
        providers: Vec<ProviderConfig>,
        chains: Vec<ChainConfig>,
        cb_config: CircuitBreakerConfig,
        rate_limit_config: RateLimitConfig,
        cache_config: ResponseCacheConfig,
    ) -> Self {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let gateway_addr = listener.local_addr().unwrap();

        let cfg = GatewayConfig {
            port: Some(gateway_addr.port()),
            frontend_port: None,
            providers: providers.clone(),
            chains,
            hidden_models: vec![],
            auth: AuthConfig {
                gateway_api_key: "".to_string(),
                ..Default::default()
            },
            security: SecurityConfig::default(),
            circuit_breaker: cb_config.clone(),
            rate_limit: rate_limit_config.clone(),
            cache: cache_config.clone(),
            latency: LatencyConfig::default(),
        };

        let circuit_registry = Arc::new(CircuitBreakerRegistry::new(cb_config));
        let key_manager = Arc::new(KeyRotationManager::new(60));
        for p in &providers {
            key_manager.register_or_update(&p.id, p.all_keys());
        }

        let rate_limiter = Arc::new(RateLimiter::new(rate_limit_config));
        let response_cache = Arc::new(ResponseCache::new(cache_config));
        let latency_tracker = Arc::new(LatencyTracker::new(LatencyConfig::default()));

        let http_client = reqwest::Client::builder()
            .timeout(Duration::from_secs(10))
            .build()
            .unwrap();

        let state = Arc::new(AppState {
            config_path: std::path::PathBuf::from(format!("target/test_cfg_{}.json", gateway_addr.port())),
            config: RwLock::new(cfg),
            config_write_lock: Mutex::new(()),
            health: RwLock::new(HashMap::new()),
            circuit_registry,
            key_manager,
            rate_limiter,
            response_cache,
            telemetry: Arc::new(edge_gateway::TelemetryRegistry::new(100)),
            latency_tracker,
            client: http_client.clone(),
            port: gateway_addr.port(),
        });

        let app = build_app(Arc::clone(&state));

        tokio::spawn(async move {
            axum::serve(listener, app).await.unwrap();
        });

        Self {
            gateway_addr,
            client: http_client,
            state,
        }
    }

    pub fn url(&self, path: &str) -> String {
        format!("http://{}{}", self.gateway_addr, path)
    }
}

#[tokio::test]
async fn test_scenario_1_fallback_on_429_and_503() {
    let mock1 = MockUpstream::spawn(MockResponseMode::HttpStatus(
        StatusCode::TOO_MANY_REQUESTS,
        "Rate limit exceeded".into(),
    ))
    .await;

    let mock2 = MockUpstream::spawn(MockResponseMode::HttpStatus(
        StatusCode::SERVICE_UNAVAILABLE,
        "Service temporarily overloaded".into(),
    ))
    .await;

    let mock3 = MockUpstream::spawn(MockResponseMode::Success {
        content: "Hello from healthy provider!".into(),
    })
    .await;

    let p1 = ProviderConfig {
        id: "p1".into(),
        name: "Mock 1".into(),
        base_url: mock1.base_url(),
        api_key: "k1".into(),
        api_keys: vec![],
        api_type: "openai".into(),
        auth_style: "bearer".into(),
    };
    let p2 = ProviderConfig {
        id: "p2".into(),
        name: "Mock 2".into(),
        base_url: mock2.base_url(),
        api_key: "k2".into(),
        api_keys: vec![],
        api_type: "openai".into(),
        auth_style: "bearer".into(),
    };
    let p3 = ProviderConfig {
        id: "p3".into(),
        name: "Mock 3".into(),
        base_url: mock3.base_url(),
        api_key: "k3".into(),
        api_keys: vec![],
        api_type: "openai".into(),
        auth_style: "bearer".into(),
    };

    let chain = ChainConfig {
        alias: "fast".into(),
        members: vec!["p1/m1".into(), "p2/m2".into(), "p3/m3".into()],
        strategy: "round_robin".into(),
        weights: HashMap::new(),
        alpha: None,
    };

    let fixture = TestGatewayFixture::new(
        vec![p1, p2, p3],
        vec![chain],
        CircuitBreakerConfig::default(),
    )
    .await;

    let resp = fixture
        .client
        .post(&fixture.url("/v1/chat/completions"))
        .json(&json!({
            "model": "fast",
            "messages": [{"role": "user", "content": "hi"}]
        }))
        .send()
        .await
        .unwrap();

    assert_eq!(resp.status(), StatusCode::OK);
    assert_eq!(resp.headers().get("x-gateway-provider").unwrap(), "p3");
    assert_eq!(resp.headers().get("x-gateway-model").unwrap(), "m3");
    assert_eq!(resp.headers().get("x-gateway-fallback-attempts").unwrap(), "3");

    let body: Value = resp.json().await.unwrap();
    assert_eq!(body["choices"][0]["message"]["content"], "Hello from healthy provider!");
    assert_eq!(mock1.requests(), 1);
    assert_eq!(mock2.requests(), 1);
    assert_eq!(mock3.requests(), 1);
}

#[tokio::test]
async fn test_scenario_2_no_fallback_on_client_error_400() {
    let mock1 = MockUpstream::spawn(MockResponseMode::HttpStatus(
        StatusCode::BAD_REQUEST,
        "Invalid payload parameters".into(),
    ))
    .await;

    let mock2 = MockUpstream::spawn(MockResponseMode::Success {
        content: "Should not be called".into(),
    })
    .await;

    let p1 = ProviderConfig {
        id: "p1".into(),
        name: "Mock 1".into(),
        base_url: mock1.base_url(),
        api_key: "k1".into(),
        api_keys: vec![],
        api_type: "openai".into(),
        auth_style: "bearer".into(),
    };
    let p2 = ProviderConfig {
        id: "p2".into(),
        name: "Mock 2".into(),
        base_url: mock2.base_url(),
        api_key: "k2".into(),
        api_keys: vec![],
        api_type: "openai".into(),
        auth_style: "bearer".into(),
    };

    let chain = ChainConfig {
        alias: "strict-chain".into(),
        members: vec!["p1/m1".into(), "p2/m2".into()],
        strategy: "round_robin".into(),
        weights: HashMap::new(),
        alpha: None,
    };

    let fixture = TestGatewayFixture::new(
        vec![p1, p2],
        vec![chain],
        CircuitBreakerConfig::default(),
    )
    .await;

    let resp = fixture
        .client
        .post(&fixture.url("/v1/chat/completions"))
        .json(&json!({
            "model": "strict-chain",
            "messages": [{"role": "user", "content": "bad request test"}]
        }))
        .send()
        .await
        .unwrap();

    assert_eq!(resp.status(), StatusCode::BAD_REQUEST);
    assert_eq!(mock1.requests(), 1);
    assert_eq!(mock2.requests(), 0);
}

#[tokio::test]
async fn test_scenario_3_circuit_breaker_opens_and_skips_provider() {
    let mock1 = MockUpstream::spawn(MockResponseMode::HttpStatus(
        StatusCode::INTERNAL_SERVER_ERROR,
        "Crashing server".into(),
    ))
    .await;

    let mock2 = MockUpstream::spawn(MockResponseMode::Success {
        content: "Backup response".into(),
    })
    .await;

    let p1 = ProviderConfig {
        id: "flaky".into(),
        name: "Flaky".into(),
        base_url: mock1.base_url(),
        api_key: "k1".into(),
        api_keys: vec![],
        api_type: "openai".into(),
        auth_style: "bearer".into(),
    };
    let p2 = ProviderConfig {
        id: "backup".into(),
        name: "Backup".into(),
        base_url: mock2.base_url(),
        api_key: "k2".into(),
        api_keys: vec![],
        api_type: "openai".into(),
        auth_style: "bearer".into(),
    };

    let chain = ChainConfig {
        alias: "chain-cb".into(),
        members: vec!["flaky/m1".into(), "backup/m2".into()],
        strategy: "round_robin".into(),
        weights: HashMap::new(),
        alpha: None,
    };

    let cb_config = CircuitBreakerConfig {
        failure_threshold: 2,
        recovery_timeout_secs: 60,
        half_open_probes: 1,
    };

    let fixture = TestGatewayFixture::new(vec![p1, p2], vec![chain], cb_config).await;

    let r1 = fixture
        .client
        .post(&fixture.url("/v1/chat/completions"))
        .json(&json!({ "model": "chain-cb", "messages": [{"role": "user", "content": "1"}] }))
        .send()
        .await
        .unwrap();
    assert_eq!(r1.status(), StatusCode::OK);

    let r2 = fixture
        .client
        .post(&fixture.url("/v1/chat/completions"))
        .json(&json!({ "model": "chain-cb", "messages": [{"role": "user", "content": "2"}] }))
        .send()
        .await
        .unwrap();
    assert_eq!(r2.status(), StatusCode::OK);
    assert_eq!(fixture.state.circuit_registry.get_status("flaky"), CircuitStatus::Open);

    let r3 = fixture
        .client
        .post(&fixture.url("/v1/chat/completions"))
        .json(&json!({ "model": "chain-cb", "messages": [{"role": "user", "content": "3"}] }))
        .send()
        .await
        .unwrap();
    assert_eq!(r3.status(), StatusCode::OK);

    assert_eq!(mock1.requests(), 2);
    assert_eq!(mock2.requests(), 3);
    assert_eq!(r3.headers().get("x-gateway-provider").unwrap(), "backup");
}

#[tokio::test]
async fn test_scenario_4_manual_circuit_reset_via_api() {
    let mock1 = MockUpstream::spawn(MockResponseMode::HttpStatus(
        StatusCode::BAD_GATEWAY,
        "Glitch".into(),
    ))
    .await;

    let p1 = ProviderConfig {
        id: "p_glitch".into(),
        name: "Glitch".into(),
        base_url: mock1.base_url(),
        api_key: "k1".into(),
        api_keys: vec![],
        api_type: "openai".into(),
        auth_style: "bearer".into(),
    };

    let cb_config = CircuitBreakerConfig {
        failure_threshold: 1,
        recovery_timeout_secs: 100,
        half_open_probes: 1,
    };

    let fixture = TestGatewayFixture::new(vec![p1], vec![], cb_config).await;

    let _ = fixture
        .client
        .post(&fixture.url("/v1/chat/completions"))
        .json(&json!({ "model": "p_glitch/m1", "messages": [{"role": "user", "content": "ping"}] }))
        .send()
        .await
        .unwrap();

    assert_eq!(fixture.state.circuit_registry.get_status("p_glitch"), CircuitStatus::Open);

    let reset_res = fixture
        .client
        .delete(&fixture.url("/api/circuit/p_glitch"))
        .send()
        .await
        .unwrap();
    assert_eq!(reset_res.status(), StatusCode::OK);
    assert_eq!(fixture.state.circuit_registry.get_status("p_glitch"), CircuitStatus::Closed);
}

#[tokio::test]
async fn test_scenario_5_key_rotation_round_robin_and_failover() {
    let mock = MockUpstream::spawn(MockResponseMode::Success {
        content: "OK".into(),
    })
    .await;

    let p1 = ProviderConfig {
        id: "p_multi".into(),
        name: "Multi-Key".into(),
        base_url: mock.base_url(),
        api_key: "key_primary_11111".into(),
        api_keys: vec!["key_backup_22222".into(), "key_backup_33333".into()],
        api_type: "openai".into(),
        auth_style: "bearer".into(),
    };

    let fixture = TestGatewayFixture::new(vec![p1], vec![], CircuitBreakerConfig::default()).await;

    for i in 0..3 {
        let resp = fixture
            .client
            .post(&fixture.url("/v1/chat/completions"))
            .json(&json!({ "model": "p_multi/m", "messages": [{"role": "user", "content": format!("req {}", i)}] }))
            .send()
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::OK);
    }

    let received = mock.get_received_keys().await;
    assert_eq!(received.len(), 3);
    assert_eq!(received[0], "key_primary_11111");
    assert_eq!(received[1], "key_backup_22222");
    assert_eq!(received[2], "key_backup_33333");

    mock.set_mode(MockResponseMode::FailOnKey {
        fail_key: "key_backup_22222".into(),
        fail_status: StatusCode::TOO_MANY_REQUESTS,
    })
    .await;

    let r4 = fixture
        .client
        .post(&fixture.url("/v1/chat/completions"))
        .json(&json!({ "model": "p_multi/m", "messages": [{"role": "user", "content": "4"}] }))
        .send()
        .await
        .unwrap();
    assert_eq!(r4.status(), StatusCode::OK);

    let r5 = fixture
        .client
        .post(&fixture.url("/v1/chat/completions"))
        .json(&json!({ "model": "p_multi/m", "messages": [{"role": "user", "content": "5"}] }))
        .send()
        .await
        .unwrap();
    assert_eq!(r5.status(), StatusCode::OK);
}

#[tokio::test]
async fn test_scenario_6_rate_limiting_enforcement() {
    let mock = MockUpstream::spawn(MockResponseMode::Success {
        content: "OK".into(),
    })
    .await;

    let p = ProviderConfig {
        id: "p_ratelimited".into(),
        name: "Rate Limited".into(),
        base_url: mock.base_url(),
        api_key: "k".into(),
        api_keys: vec![],
        api_type: "openai".into(),
        auth_style: "bearer".into(),
    };

    // Strict rate limit: 120 RPM, burst capacity of 2
    let rl_cfg = RateLimitConfig {
        enabled: true,
        requests_per_minute: 120,
        burst_capacity: 2,
    };

    let fixture = TestGatewayFixture::with_options(
        vec![p],
        vec![],
        CircuitBreakerConfig::default(),
        rl_cfg,
        ResponseCacheConfig::default(),
    )
    .await;

    // First 2 requests within burst succeed
    let r1 = fixture
        .client
        .post(&fixture.url("/v1/chat/completions"))
        .header("Authorization", "Bearer client_token_123")
        .json(&json!({ "model": "p_ratelimited/m", "messages": [{"role": "user", "content": "1"}] }))
        .send()
        .await
        .unwrap();
    assert_eq!(r1.status(), StatusCode::OK);

    let r2 = fixture
        .client
        .post(&fixture.url("/v1/chat/completions"))
        .header("Authorization", "Bearer client_token_123")
        .json(&json!({ "model": "p_ratelimited/m", "messages": [{"role": "user", "content": "2"}] }))
        .send()
        .await
        .unwrap();
    assert_eq!(r2.status(), StatusCode::OK);

    // 3rd immediate request is rate limited locally (returns 429 and Retry-After)
    let r3 = fixture
        .client
        .post(&fixture.url("/v1/chat/completions"))
        .header("Authorization", "Bearer client_token_123")
        .json(&json!({ "model": "p_ratelimited/m", "messages": [{"role": "user", "content": "3"}] }))
        .send()
        .await
        .unwrap();
    assert_eq!(r3.status(), StatusCode::TOO_MANY_REQUESTS);
    assert!(r3.headers().contains_key("retry-after"));

    // Upstream received exactly 2 requests; 3rd was blocked at edge
    assert_eq!(mock.requests(), 2);
}

#[tokio::test]
async fn test_scenario_7_response_caching_hit_and_miss() {
    let mock = MockUpstream::spawn(MockResponseMode::Success {
        content: "Cached Deterministic Answer".into(),
    })
    .await;

    let p = ProviderConfig {
        id: "p_cached".into(),
        name: "Cached Prov".into(),
        base_url: mock.base_url(),
        api_key: "k".into(),
        api_keys: vec![],
        api_type: "openai".into(),
        auth_style: "bearer".into(),
    };

    let cache_cfg = ResponseCacheConfig {
        enabled: true,
        ttl_secs: 10,
        max_entries: 100,
        max_temperature: 0.7,
    };

    let fixture = TestGatewayFixture::with_options(
        vec![p],
        vec![],
        CircuitBreakerConfig::default(),
        RateLimitConfig::default(),
        cache_cfg,
    )
    .await;

    let payload = json!({
        "model": "p_cached/gpt-4o",
        "messages": [{"role": "user", "content": "What is 2+2?"}],
        "temperature": 0.0,
        "stream": false
    });

    // 1st request -> Cache MISS (hits mock)
    let r1 = fixture
        .client
        .post(&fixture.url("/v1/chat/completions"))
        .json(&payload)
        .send()
        .await
        .unwrap();
    assert_eq!(r1.status(), StatusCode::OK);
    assert_eq!(r1.headers().get("x-gateway-cache").unwrap(), "MISS");
    assert_eq!(mock.requests(), 1);

    // 2nd identical request -> Cache HIT (does NOT hit mock!)
    let r2 = fixture
        .client
        .post(&fixture.url("/v1/chat/completions"))
        .json(&payload)
        .send()
        .await
        .unwrap();
    assert_eq!(r2.status(), StatusCode::OK);
    assert_eq!(r2.headers().get("x-gateway-cache").unwrap(), "HIT");
    assert_eq!(mock.requests(), 1); // Mock requests remained 1!

    // Clear cache via API
    let clear_res = fixture
        .client
        .post(&fixture.url("/api/cache/clear"))
        .send()
        .await
        .unwrap();
    assert_eq!(clear_res.status(), StatusCode::OK);

    // 3rd request after clear -> Cache MISS (hits mock again)
    let r3 = fixture
        .client
        .post(&fixture.url("/v1/chat/completions"))
        .json(&payload)
        .send()
        .await
        .unwrap();
    assert_eq!(r3.status(), StatusCode::OK);
    assert_eq!(r3.headers().get("x-gateway-cache").unwrap(), "MISS");
    assert_eq!(mock.requests(), 2);
}

#[tokio::test]
async fn test_scenario_8_hot_config_reload_validate_before_swap() {
    let mock1 = MockUpstream::spawn(MockResponseMode::Success {
        content: "Original provider".into(),
    })
    .await;

    let mock2 = MockUpstream::spawn(MockResponseMode::Success {
        content: "Reloaded provider!".into(),
    })
    .await;

    let p1 = ProviderConfig {
        id: "orig".into(),
        name: "Original".into(),
        base_url: mock1.base_url(),
        api_key: "k1".into(),
        api_keys: vec![],
        api_type: "openai".into(),
        auth_style: "bearer".into(),
    };

    let cb_config = CircuitBreakerConfig {
        failure_threshold: 5,
        recovery_timeout_secs: 30,
        half_open_probes: 1,
    };

    let fixture = TestGatewayFixture::new(vec![p1], vec![], cb_config.clone()).await;

    // Write a VALID new config file: swaps provider "orig" -> "reloaded" (mock2)
    let new_cfg = GatewayConfig {
        port: Some(fixture.gateway_addr.port()),
        frontend_port: None,
        providers: vec![ProviderConfig {
            id: "reloaded".into(),
            name: "Reloaded".into(),
            base_url: mock2.base_url(),
            api_key: "k2".into(),
            api_keys: vec![],
            api_type: "openai".into(),
            auth_style: "bearer".into(),
        }],
        chains: vec![],
        hidden_models: vec![],
        auth: edge_gateway::AuthConfig { gateway_api_key: "".into(), ..Default::default() },
        security: edge_gateway::SecurityConfig::default(),
        circuit_breaker: cb_config,
        rate_limit: edge_gateway::RateLimitConfig::default(),
        cache: edge_gateway::ResponseCacheConfig::default(),
        latency: edge_gateway::LatencyConfig::default(),
    };
    tokio::fs::write(
        &fixture.state.config_path,
        serde_json::to_string_pretty(&new_cfg).unwrap(),
    )
    .await
    .unwrap();

    // Call POST /api/config/reload -> must succeed
    let reload_res = fixture
        .client
        .post(&fixture.url("/api/config/reload"))
        .send()
        .await
        .unwrap();
    assert_eq!(reload_res.status(), StatusCode::OK);
    let body: Value = reload_res.json().await.unwrap();
    assert_eq!(body["ok"], true);
    assert_eq!(body["providersCount"], 1);

    // New config is live immediately: model "reloaded/m" routes to mock2
    let chat = fixture
        .client
        .post(&fixture.url("/v1/chat/completions"))
        .json(&json!({ "model": "reloaded/m", "messages": [{"role": "user", "content": "hi"}] }))
        .send()
        .await
        .unwrap();
    assert_eq!(chat.status(), StatusCode::OK);
    let chat_body: Value = chat.json().await.unwrap();
    assert_eq!(chat_body["choices"][0]["message"]["content"], "Reloaded provider!");
    assert_eq!(mock2.requests(), 1);
    assert_eq!(mock1.requests(), 0);

    // Now write an INVALID (broken JSON) config file
    tokio::fs::write(&fixture.state.config_path, "{ this is not valid json !!!")
        .await
        .unwrap();

    // Reload must be rejected with 422 and clear error
    let bad_res = fixture
        .client
        .post(&fixture.url("/api/config/reload"))
        .send()
        .await
        .unwrap();
    assert_eq!(bad_res.status(), StatusCode::UNPROCESSABLE_ENTITY);
    let bad_body: Value = bad_res.json().await.unwrap();
    assert_eq!(bad_body["error"]["code"], "config_invalid_json");

    // Old (reloaded) config must remain intact and still serving
    let chat2 = fixture
        .client
        .post(&fixture.url("/v1/chat/completions"))
        .json(&json!({ "model": "reloaded/m", "messages": [{"role": "user", "content": "hi"}] }))
        .send()
        .await
        .unwrap();
    assert_eq!(chat2.status(), StatusCode::OK);
    let chat2_body: Value = chat2.json().await.unwrap();
    assert_eq!(chat2_body["choices"][0]["message"]["content"], "Reloaded provider!");
    assert_eq!(mock2.requests(), 2);

    // Also verify a semantically invalid config (duplicate provider id) is rejected
    let dup_cfg = json!({
        "port": fixture.gateway_addr.port(),
        "providers": [
            {"id": "dup", "name": "A", "baseUrl": mock1.base_url(), "apiKey": "a", "apiType": "openai", "authStyle": "bearer"},
            {"id": "dup", "name": "B", "baseUrl": mock2.base_url(), "apiKey": "b", "apiType": "openai", "authStyle": "bearer"}
        ]
    });
    tokio::fs::write(
        &fixture.state.config_path,
        serde_json::to_string_pretty(&dup_cfg).unwrap(),
    )
    .await
    .unwrap();

    let dup_res = fixture
        .client
        .post(&fixture.url("/api/config/reload"))
        .send()
        .await
        .unwrap();
    assert_eq!(dup_res.status(), StatusCode::UNPROCESSABLE_ENTITY);
    let dup_body: Value = dup_res.json().await.unwrap();
    assert_eq!(dup_body["error"]["code"], "config_duplicate_provider");
}

#[tokio::test]
async fn test_scenario_9_fastest_chain_prefers_lowest_ema_latency() {
    // mock_slow: 150ms delay; mock_fast: ~1ms delay
    let mock_slow = MockUpstream::spawn(MockResponseMode::DelayedSuccess {
        content: "slow answer".into(),
        delay_ms: 150,
    })
    .await;
    let mock_fast = MockUpstream::spawn(MockResponseMode::DelayedSuccess {
        content: "fast answer".into(),
        delay_ms: 1,
    })
    .await;

    let p_slow = ProviderConfig {
        id: "slow".into(),
        name: "Slow".into(),
        base_url: mock_slow.base_url(),
        api_key: "k1".into(),
        api_keys: vec![],
        api_type: "openai".into(),
        auth_style: "bearer".into(),
    };
    let p_fast = ProviderConfig {
        id: "fast".into(),
        name: "Fast".into(),
        base_url: mock_fast.base_url(),
        api_key: "k2".into(),
        api_keys: vec![],
        api_type: "openai".into(),
        auth_style: "bearer".into(),
    };

    let chain = ChainConfig {
        alias: "fastest-chain".into(),
        members: vec!["slow/m1".into(), "fast/m2".into()],
        strategy: "fastest".into(),
        weights: HashMap::new(),
        alpha: None,
    };

    let fixture = TestGatewayFixture::new(vec![p_slow, p_fast], vec![chain], CircuitBreakerConfig::default()).await;

    // Exploration threshold = 1 sample for deterministic ordering in this test
    fixture.state.latency_tracker.update_config(LatencyConfig {
        alpha: 0.3,
        exploration_min_samples: 1,
    });

    let make_req = || {
        json!({
            "model": "fastest-chain",
            "messages": [{"role": "user", "content": "hi"}]
        })
    };

    // Request 1: both unmeasured -> chain order (slow first)
    let r1 = fixture
        .client
        .post(&fixture.url("/v1/chat/completions"))
        .json(&make_req())
        .send()
        .await
        .unwrap();
    assert_eq!(r1.status(), StatusCode::OK);
    assert_eq!(r1.headers().get("x-gateway-provider").unwrap(), "slow");
    assert_eq!(mock_slow.requests(), 1);
    assert_eq!(mock_fast.requests(), 0);

    // Request 2: slow is measured now, fast still unmeasured -> fast explored
    let r2 = fixture
        .client
        .post(&fixture.url("/v1/chat/completions"))
        .json(&make_req())
        .send()
        .await
        .unwrap();
    assert_eq!(r2.status(), StatusCode::OK);
    assert_eq!(r2.headers().get("x-gateway-provider").unwrap(), "fast");
    assert_eq!(mock_fast.requests(), 1);

    // Request 3: both measured; fast (~1ms) beats slow (~150ms) -> fast preferred
    let r3 = fixture
        .client
        .post(&fixture.url("/v1/chat/completions"))
        .json(&make_req())
        .send()
        .await
        .unwrap();
    assert_eq!(r3.status(), StatusCode::OK);
    assert_eq!(r3.headers().get("x-gateway-provider").unwrap(), "fast");
    assert_eq!(mock_fast.requests(), 2);
    // slow received only its exploratory request
    assert_eq!(mock_slow.requests(), 1);

    // EMA snapshots exposed via /api/telemetry
    let tel = fixture
        .client
        .get(&fixture.url("/api/telemetry"))
        .send()
        .await
        .unwrap();
    assert_eq!(tel.status(), StatusCode::OK);
    let tel_body: Value = tel.json().await.unwrap();
    let providers = tel_body["latencyTracking"]["providers"].as_array().unwrap();
    let fast_ema = providers
        .iter()
        .find(|p| p["providerId"] == "fast")
        .expect("fast provider should have an EMA snapshot");
    assert!(fast_ema["samples"].as_u64().unwrap() >= 2);
    let slow_ema = providers
        .iter()
        .find(|p| p["providerId"] == "slow")
        .expect("slow provider should have an EMA snapshot");
    assert!(
        slow_ema["emaLatencyMs"].as_f64().unwrap() > fast_ema["emaLatencyMs"].as_f64().unwrap(),
        "slow provider EMA should exceed fast provider EMA"
    );
}

#[tokio::test]
async fn test_scenario_10_gateway_auth_bearer_and_x_gateway_key() {
    let mock = MockUpstream::spawn(MockResponseMode::Success {
        content: "Authorized response".into(),
    })
    .await;

    let p = ProviderConfig {
        id: "p_auth".into(),
        name: "Auth Test Prov".into(),
        base_url: mock.base_url(),
        api_key: "k".into(),
        api_keys: vec![],
        api_type: "openai".into(),
        auth_style: "bearer".into(),
    };

    // Configure Gateway Auth with multi-key support and explicit enabled: true
    let auth_cfg = AuthConfig {
        gateway_api_key: "primary-gw-key-111".to_string(),
        enabled: Some(true),
        keys: vec!["secondary-gw-key-222".to_string()],
        scope: "all".to_string(),
    };

    let fixture = TestGatewayFixture::with_options(
        vec![p],
        vec![],
        CircuitBreakerConfig::default(),
        RateLimitConfig::default(),
        ResponseCacheConfig::default(),
    )
    .await;

    // Apply the auth config to fixture state
    {
        let mut cfg = fixture.state.config.write().await;
        cfg.auth = auth_cfg;
    }

    let req_body = json!({
        "model": "p_auth/m",
        "messages": [{"role": "user", "content": "ping"}]
    });

    // 1. Request WITHOUT key -> must be rejected with 401
    let r_no_key = fixture
        .client
        .post(&fixture.url("/v1/chat/completions"))
        .json(&req_body)
        .send()
        .await
        .unwrap();
    assert_eq!(r_no_key.status(), StatusCode::UNAUTHORIZED);
    let err_body: Value = r_no_key.json().await.unwrap();
    assert_eq!(err_body["error"]["code"], "invalid_api_key");

    // 2. Request WITH WRONG key -> must be rejected with 401
    let r_wrong_key = fixture
        .client
        .post(&fixture.url("/v1/chat/completions"))
        .header("Authorization", "Bearer invalid-key-xyz")
        .json(&req_body)
        .send()
        .await
        .unwrap();
    assert_eq!(r_wrong_key.status(), StatusCode::UNAUTHORIZED);

    // 3. Request WITH PRIMARY key via Authorization: Bearer -> must succeed 200
    let r_primary = fixture
        .client
        .post(&fixture.url("/v1/chat/completions"))
        .header("Authorization", "Bearer primary-gw-key-111")
        .json(&req_body)
        .send()
        .await
        .unwrap();
    assert_eq!(r_primary.status(), StatusCode::OK);
    let body_ok: Value = r_primary.json().await.unwrap();
    assert_eq!(body_ok["choices"][0]["message"]["content"], "Authorized response");

    // 4. Request WITH SECONDARY key via X-Gateway-Key header -> must succeed 200
    let r_secondary = fixture
        .client
        .post(&fixture.url("/v1/chat/completions"))
        .header("X-Gateway-Key", "secondary-gw-key-222")
        .json(&req_body)
        .send()
        .await
        .unwrap();
    assert_eq!(r_secondary.status(), StatusCode::OK);

    // 5. Health endpoint is unconditionally exempt -> returns 200 without key
    let r_health = fixture
        .client
        .get(&fixture.url("/health"))
        .send()
        .await
        .unwrap();
    assert_eq!(r_health.status(), StatusCode::OK);
}

#[tokio::test]
async fn test_scenario_11_port_configuration_validation_and_persistence() {
    let mock = MockUpstream::spawn(MockResponseMode::Success {
        content: "OK".into(),
    })
    .await;

    let p = ProviderConfig {
        id: "p_ports".into(),
        name: "Ports Test".into(),
        base_url: mock.base_url(),
        api_key: "k".into(),
        api_keys: vec![],
        api_type: "openai".into(),
        auth_style: "bearer".into(),
    };

    let fixture = TestGatewayFixture::new(vec![p], vec![], CircuitBreakerConfig::default()).await;

    // 1. Reject out-of-range port (below 1024)
    let r_low = fixture
        .client
        .post(&fixture.url("/api/config/ports"))
        .json(&json!({ "gatewayPort": 80, "frontendPort": 3000 }))
        .send()
        .await
        .unwrap();
    assert_eq!(r_low.status(), StatusCode::UNPROCESSABLE_ENTITY);
    let err_low: Value = r_low.json().await.unwrap();
    assert_eq!(err_low["error"]["code"], "invalid_port_range");

    // 2. Reject out-of-range port (above 65535)
    let r_high = fixture
        .client
        .post(&fixture.url("/api/config/ports"))
        .json(&json!({ "gatewayPort": 70000, "frontendPort": 3000 }))
        .send()
        .await
        .unwrap();
    assert_eq!(r_high.status(), StatusCode::UNPROCESSABLE_ENTITY);
    let err_high: Value = r_high.json().await.unwrap();
    assert_eq!(err_high["error"]["code"], "invalid_port_range");

    // 3. Reject identical ports
    let r_same = fixture
        .client
        .post(&fixture.url("/api/config/ports"))
        .json(&json!({ "gatewayPort": 5000, "frontendPort": 5000 }))
        .send()
        .await
        .unwrap();
    assert_eq!(r_same.status(), StatusCode::UNPROCESSABLE_ENTITY);
    let err_same: Value = r_same.json().await.unwrap();
    assert_eq!(err_same["error"]["code"], "ports_identical");

    // 4. Reject missing frontendPort
    let r_missing = fixture
        .client
        .post(&fixture.url("/api/config/ports"))
        .json(&json!({ "gatewayPort": 9000 }))
        .send()
        .await
        .unwrap();
    assert_eq!(r_missing.status(), StatusCode::BAD_REQUEST);

    // 5. Valid ports: persist into config and confirm response
    let r_ok = fixture
        .client
        .post(&fixture.url("/api/config/ports"))
        .json(&json!({ "gatewayPort": 9000, "frontendPort": 3100 }))
        .send()
        .await
        .unwrap();
    assert_eq!(r_ok.status(), StatusCode::OK);
    let ok_body: Value = r_ok.json().await.unwrap();
    assert_eq!(ok_body["ok"], true);
    assert_eq!(ok_body["gatewayPort"], 9000);
    assert_eq!(ok_body["frontendPort"], 3100);
    assert_eq!(ok_body["restartRequired"], true);
    assert_eq!(ok_body["newGatewayUrl"], "http://127.0.0.1:9000");
    assert_eq!(ok_body["newFrontendUrl"], "http://localhost:3100");

    // 6. Verify the ports persisted into gateway-config.json (file contents)
    let saved: Value =
        serde_json::from_str(&tokio::fs::read_to_string(&fixture.state.config_path).await.unwrap()).unwrap();
    assert_eq!(saved["port"], 9000);
    assert_eq!(saved["frontendPort"], 3100);

    // 7. Verify other configuration fields were preserved (provider intact)
    assert_eq!(saved["providers"][0]["id"], "p_ports");
    assert_eq!(saved["providers"][0]["apiKey"], "k");

    // 8. GET /api/info reflects the persisted frontendPort
    let info = fixture
        .client
        .get(&fixture.url("/api/info"))
        .send()
        .await
        .unwrap();
    assert_eq!(info.status(), StatusCode::OK);
    let info_body: Value = info.json().await.unwrap();
    assert_eq!(info_body["frontendPort"], 3100);
    assert_eq!(info_body["gatewayPort"], fixture.gateway_addr.port());
}
