// SPDX-License-Identifier: MIT
// Copyright (c) 2026 NetPro AI Gateway contributors
//! Per-provider circuit breaker: Closed -> Open -> HalfOpen -> Closed.
//! قاطع دائرة لكل مزود: يفتح بعد عدد متتالي من الأخطاء وتُتخطّى المزودات المفتوحة
//! تلقائياً في التوجيه حتى انتهاء مهلة التبريد، ثم يجري فحص نصف-مفتوح.

use std::collections::HashMap;
use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::{Arc, RwLock};
use std::time::{Duration, Instant};

#[cfg(feature = "serde_support")]
use serde::{Deserialize, Serialize};

pub const DEFAULT_FAILURE_THRESHOLD: u32 = 5;
pub const DEFAULT_RECOVERY_TIMEOUT_SECS: u64 = 30;
pub const DEFAULT_HALF_OPEN_PROBES: u32 = 1;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[cfg_attr(feature = "serde_support", derive(Serialize, Deserialize), serde(rename_all = "snake_case"))]
pub enum CircuitStatus {
    Closed,
    Open,
    HalfOpen,
}

#[derive(Debug, Clone)]
#[cfg_attr(feature = "serde_support", derive(Serialize, Deserialize), serde(rename_all = "camelCase"))]
pub struct CircuitBreakerConfig {
    #[cfg_attr(feature = "serde_support", serde(default = "default_failure_threshold"))]
    pub failure_threshold: u32,
    #[cfg_attr(feature = "serde_support", serde(default = "default_recovery_timeout_secs"))]
    pub recovery_timeout_secs: u64,
    #[cfg_attr(feature = "serde_support", serde(default = "default_half_open_probes"))]
    pub half_open_probes: u32,
}

pub fn default_failure_threshold() -> u32 {
    DEFAULT_FAILURE_THRESHOLD
}

pub fn default_recovery_timeout_secs() -> u64 {
    DEFAULT_RECOVERY_TIMEOUT_SECS
}

pub fn default_half_open_probes() -> u32 {
    DEFAULT_HALF_OPEN_PROBES
}

impl Default for CircuitBreakerConfig {
    fn default() -> Self {
        Self {
            failure_threshold: DEFAULT_FAILURE_THRESHOLD,
            recovery_timeout_secs: DEFAULT_RECOVERY_TIMEOUT_SECS,
            half_open_probes: DEFAULT_HALF_OPEN_PROBES,
        }
    }
}

#[derive(Debug)]
#[cfg_attr(feature = "serde_support", derive(Serialize), serde(rename_all = "camelCase"))]
pub struct CircuitSnapshot {
    pub provider_id: String,
    pub state: CircuitStatus,
    pub consecutive_failures: u32,
    pub opened_at_secs_ago: Option<u64>,
    pub half_open_probes_tried: u32,
}

struct SingleCircuit {
    state: RwLock<CircuitStatus>,
    consecutive_failures: AtomicU32,
    opened_at: RwLock<Option<Instant>>,
    half_open_probes_tried: AtomicU32,
}

impl SingleCircuit {
    fn new() -> Self {
        Self {
            state: RwLock::new(CircuitStatus::Closed),
            consecutive_failures: AtomicU32::new(0),
            opened_at: RwLock::new(None),
            half_open_probes_tried: AtomicU32::new(0),
        }
    }

    fn check_status(&self, config: &CircuitBreakerConfig) -> CircuitStatus {
        let current_state = *self.state.read().unwrap();
        if current_state == CircuitStatus::Open {
            if let Some(opened_instant) = *self.opened_at.read().unwrap() {
                if opened_instant.elapsed() >= Duration::from_secs(config.recovery_timeout_secs) {
                    let mut write_state = self.state.write().unwrap();
                    if *write_state == CircuitStatus::Open {
                        *write_state = CircuitStatus::HalfOpen;
                        self.half_open_probes_tried.store(0, Ordering::SeqCst);
                        return CircuitStatus::HalfOpen;
                    }
                }
            }
        }
        current_state
    }

    fn allow_request(&self, config: &CircuitBreakerConfig) -> bool {
        match self.check_status(config) {
            CircuitStatus::Closed => true,
            CircuitStatus::Open => false,
            CircuitStatus::HalfOpen => {
                let tried = self.half_open_probes_tried.fetch_add(1, Ordering::SeqCst);
                tried < config.half_open_probes
            }
        }
    }

    fn record_success(&self) {
        let mut write_state = self.state.write().unwrap();
        *write_state = CircuitStatus::Closed;
        self.consecutive_failures.store(0, Ordering::SeqCst);
        self.half_open_probes_tried.store(0, Ordering::SeqCst);
        let mut opened_at = self.opened_at.write().unwrap();
        *opened_at = None;
    }

    fn record_failure(&self, config: &CircuitBreakerConfig) {
        let current_state = self.check_status(config);
        match current_state {
            CircuitStatus::Closed => {
                let fails = self.consecutive_failures.fetch_add(1, Ordering::SeqCst) + 1;
                if fails >= config.failure_threshold {
                    let mut write_state = self.state.write().unwrap();
                    *write_state = CircuitStatus::Open;
                    let mut opened_at = self.opened_at.write().unwrap();
                    *opened_at = Some(Instant::now());
                }
            }
            CircuitStatus::HalfOpen => {
                let mut write_state = self.state.write().unwrap();
                *write_state = CircuitStatus::Open;
                self.consecutive_failures.store(config.failure_threshold, Ordering::SeqCst);
                let mut opened_at = self.opened_at.write().unwrap();
                *opened_at = Some(Instant::now());
            }
            CircuitStatus::Open => {
                let mut opened_at = self.opened_at.write().unwrap();
                *opened_at = Some(Instant::now());
            }
        }
    }

    fn reset(&self) {
        let mut write_state = self.state.write().unwrap();
        *write_state = CircuitStatus::Closed;
        self.consecutive_failures.store(0, Ordering::SeqCst);
        self.half_open_probes_tried.store(0, Ordering::SeqCst);
        let mut opened_at = self.opened_at.write().unwrap();
        *opened_at = None;
    }

    fn snapshot(&self, provider_id: &str, config: &CircuitBreakerConfig) -> CircuitSnapshot {
        let current_state = self.check_status(config);
        let opened_secs = self.opened_at.read().unwrap().map(|inst| inst.elapsed().as_secs());
        CircuitSnapshot {
            provider_id: provider_id.to_string(),
            state: current_state,
            consecutive_failures: self.consecutive_failures.load(Ordering::SeqCst),
            opened_at_secs_ago: opened_secs,
            half_open_probes_tried: self.half_open_probes_tried.load(Ordering::SeqCst),
        }
    }
}

pub struct CircuitBreakerRegistry {
    config: RwLock<CircuitBreakerConfig>,
    circuits: RwLock<HashMap<String, Arc<SingleCircuit>>>,
}

impl CircuitBreakerRegistry {
    pub fn new(config: CircuitBreakerConfig) -> Self {
        Self {
            config: RwLock::new(config),
            circuits: RwLock::new(HashMap::new()),
        }
    }

    pub fn update_config(&self, new_config: CircuitBreakerConfig) {
        let mut cfg = self.config.write().unwrap();
        *cfg = new_config;
    }

    pub fn get_config(&self) -> CircuitBreakerConfig {
        self.config.read().unwrap().clone()
    }

    fn get_or_create(&self, provider_id: &str) -> Arc<SingleCircuit> {
        {
            let map = self.circuits.read().unwrap();
            if let Some(c) = map.get(provider_id) {
                return Arc::clone(c);
            }
        }
        let mut map = self.circuits.write().unwrap();
        map.entry(provider_id.to_string())
            .or_insert_with(|| Arc::new(SingleCircuit::new()))
            .clone()
    }

    pub fn is_allowed(&self, provider_id: &str) -> bool {
        let circuit = self.get_or_create(provider_id);
        let cfg = self.config.read().unwrap().clone();
        circuit.allow_request(&cfg)
    }

    pub fn record_success(&self, provider_id: &str) {
        let circuit = self.get_or_create(provider_id);
        circuit.record_success();
    }

    pub fn record_failure(&self, provider_id: &str) {
        let circuit = self.get_or_create(provider_id);
        let cfg = self.config.read().unwrap().clone();
        circuit.record_failure(&cfg);
    }

    pub fn reset(&self, provider_id: Option<&str>) {
        if let Some(pid) = provider_id {
            if let Some(c) = self.circuits.read().unwrap().get(pid) {
                c.reset();
            }
        } else {
            let map = self.circuits.read().unwrap();
            for c in map.values() {
                c.reset();
            }
        }
    }

    pub fn get_status(&self, provider_id: &str) -> CircuitStatus {
        let circuit = self.get_or_create(provider_id);
        let cfg = self.config.read().unwrap().clone();
        circuit.check_status(&cfg)
    }

    pub fn list_snapshots(&self, known_providers: &[String]) -> Vec<CircuitSnapshot> {
        let cfg = self.config.read().unwrap().clone();
        let mut res = Vec::new();
        for pid in known_providers {
            let circuit = self.get_or_create(pid);
            res.push(circuit.snapshot(pid, &cfg));
        }
        res
    }
}

pub fn is_retryable_status(status_code: u16) -> bool {
    status_code == 429
        || status_code == 408
        || status_code >= 500
        || status_code == 0
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_circuit_breaker_transitions() {
        let config = CircuitBreakerConfig {
            failure_threshold: 3,
            recovery_timeout_secs: 1,
            half_open_probes: 1,
        };
        let registry = CircuitBreakerRegistry::new(config);
        let p = "test_provider";

        assert_eq!(registry.get_status(p), CircuitStatus::Closed);
        assert!(registry.is_allowed(p));

        registry.record_failure(p);
        registry.record_failure(p);
        assert_eq!(registry.get_status(p), CircuitStatus::Closed);
        assert!(registry.is_allowed(p));

        registry.record_failure(p);
        assert_eq!(registry.get_status(p), CircuitStatus::Open);
        assert!(!registry.is_allowed(p));

        // Wait for cooldown to transition to HalfOpen
        std::thread::sleep(Duration::from_millis(1100));
        assert_eq!(registry.get_status(p), CircuitStatus::HalfOpen);
        assert!(registry.is_allowed(p));
        // Only 1 probe allowed in HalfOpen
        assert!(!registry.is_allowed(p));

        // Success in HalfOpen closes the circuit
        registry.record_success(p);
        assert_eq!(registry.get_status(p), CircuitStatus::Closed);
        assert!(registry.is_allowed(p));
    }

    #[test]
    fn test_circuit_half_open_failure_reopens() {
        let config = CircuitBreakerConfig {
            failure_threshold: 2,
            recovery_timeout_secs: 1,
            half_open_probes: 1,
        };
        let registry = CircuitBreakerRegistry::new(config);
        let p = "failing_provider";

        registry.record_failure(p);
        registry.record_failure(p);
        assert_eq!(registry.get_status(p), CircuitStatus::Open);

        std::thread::sleep(Duration::from_millis(1100));
        assert_eq!(registry.get_status(p), CircuitStatus::HalfOpen);

        // Failure in HalfOpen should immediately reopen
        registry.record_failure(p);
        assert_eq!(registry.get_status(p), CircuitStatus::Open);
        assert!(!registry.is_allowed(p));
    }

    #[test]
    fn test_retryable_status_codes() {
        assert!(is_retryable_status(429));
        assert!(is_retryable_status(500));
        assert!(is_retryable_status(502));
        assert!(is_retryable_status(503));
        assert!(is_retryable_status(504));
        assert!(!is_retryable_status(400));
        assert!(!is_retryable_status(401));
        assert!(!is_retryable_status(403));
        assert!(!is_retryable_status(404));
    }
}
