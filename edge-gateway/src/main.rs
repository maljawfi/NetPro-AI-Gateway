// SPDX-License-Identifier: MIT
// Copyright (c) 2026 NetPro AI Gateway contributors
//! Binary entry point for the Rust edge gateway.
//! نقطة تشغيل المحرك: تحميل التكوين، تهيئة الحالة المشتركة، وتشغيل خادم Axum
//! مع أخذ المنفذ من GATEWAY_PORT ثم gateway-config.json ثم القيمة الافتراضية 8787.

use std::{
    collections::HashMap,
    net::SocketAddr,
    path::PathBuf,
    sync::Arc,
    time::Duration,
};

use edge_gateway::{
    build_app, AppState, CircuitBreakerRegistry, GatewayConfig, KeyRotationManager, LatencyTracker,
    RateLimiter, ResponseCache, DEFAULT_CONFIG_FILE, DEFAULT_FRONTEND_PORT, DEFAULT_GATEWAY_PORT,
    DEFAULT_KEY_COOLDOWN_SECS,
};
use tokio::sync::{Mutex, RwLock};
use tracing::info;

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| "info,edge_gateway=debug".into()),
        )
        .init();

    let config_path = std::env::var("GATEWAY_CONFIG")
        .map(PathBuf::from)
        .unwrap_or_else(|_| {
            let direct = PathBuf::from("gateway-config.json");
            if direct.exists() {
                direct
            } else {
                PathBuf::from(DEFAULT_CONFIG_FILE)
            }
        });

    info!("Loading config from: {:?}", config_path);

    let config: GatewayConfig = if config_path.exists() {
        let content = tokio::fs::read_to_string(&config_path).await?;
        serde_json::from_str(&content).unwrap_or_default()
    } else {
        tracing::warn!("Config file not found, starting with empty defaults");
        GatewayConfig::default()
    };

    // Unified port priority: env GATEWAY_PORT/PORT -> config.port -> default 8787
    let port: u16 = std::env::var("GATEWAY_PORT")
        .or_else(|_| std::env::var("PORT"))
        .ok()
        .and_then(|p| p.parse().ok())
        .or(config.port)
        .unwrap_or(DEFAULT_GATEWAY_PORT);

    let frontend_port: u16 = config.frontend_port.unwrap_or(DEFAULT_FRONTEND_PORT);

    let circuit_registry = Arc::new(CircuitBreakerRegistry::new(config.circuit_breaker.clone()));

    // Key Rotation Manager setup
    let key_manager = Arc::new(KeyRotationManager::new(DEFAULT_KEY_COOLDOWN_SECS));
    for p in &config.providers {
        key_manager.register_or_update(&p.id, p.all_keys());
    }

    // Rate Limiter & Response Cache & Telemetry & EMA Latency Tracker setup
    let rate_limiter = Arc::new(RateLimiter::new(config.rate_limit.clone()));
    let response_cache = Arc::new(ResponseCache::new(config.cache.clone()));
    let telemetry = Arc::new(edge_gateway::TelemetryRegistry::new(100));
    let latency_tracker = Arc::new(LatencyTracker::new(config.latency.clone()));

    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(120))
        .build()?;

    let state = Arc::new(AppState {
        config_path,
        config: RwLock::new(config),
        config_write_lock: Mutex::new(()),
        health: RwLock::new(HashMap::new()),
        circuit_registry,
        key_manager,
        rate_limiter,
        response_cache,
        telemetry,
        latency_tracker,
        client,
        port,
    });

    let app = build_app(state);

    let host = std::env::var("GATEWAY_HOST").unwrap_or_else(|_| "127.0.0.1".to_string());
    let addr: SocketAddr = format!("{}:{}", host, port).parse()?;

    info!("🦀 Edge Gateway (Rust) initialized on http://{}", addr);
    info!("   OpenAI API:   http://{}/v1", addr);
    info!("   Health check: http://{}/health", addr);
    info!("   Circuit Breakers: http://{}/api/circuit", addr);
    info!("   Cache Stats:      http://{}/api/cache", addr);
    info!("   Frontend (expected): http://localhost:{}", frontend_port);

    let listener = tokio::net::TcpListener::bind(addr).await?;
    axum::serve(listener, app).await?;

    Ok(())
}
