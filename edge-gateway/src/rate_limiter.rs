// SPDX-License-Identifier: MIT
// Copyright (c) 2026 NetPro AI Gateway contributors
//! Token-bucket rate limiter keyed by client identity.
//! محدد معدل قائم على دلو الرموز (Token Bucket) لكل عميل، مع دعم الدفعات
//! المفاجئة وإرجاع 429 + Retry-After عند التجاوز. معطل افتراضياً.
use std::collections::HashMap;
use std::sync::RwLock;
use std::time::{Duration, Instant};

#[cfg(feature = "serde_support")]
use serde::{Deserialize, Serialize};

pub const DEFAULT_RATE_LIMIT_PER_MIN: u32 = 0; // 0 = disabled by default for zero interference
pub const DEFAULT_BURST_CAPACITY: u32 = 0;

#[derive(Debug, Clone)]
#[cfg_attr(feature = "serde_support", derive(Serialize, Deserialize), serde(rename_all = "camelCase"))]
pub struct RateLimitConfig {
    #[cfg_attr(feature = "serde_support", serde(default))]
    pub enabled: bool,
    #[cfg_attr(feature = "serde_support", serde(default = "default_requests_per_minute"))]
    pub requests_per_minute: u32,
    #[cfg_attr(feature = "serde_support", serde(default))]
    pub burst_capacity: u32,
}

fn default_requests_per_minute() -> u32 {
    60
}

impl Default for RateLimitConfig {
    fn default() -> Self {
        Self {
            enabled: false,
            requests_per_minute: 60,
            burst_capacity: 10,
        }
    }
}

struct TokenBucket {
    capacity: f64,
    tokens: f64,
    refill_rate_per_sec: f64,
    last_refill: Instant,
}

impl TokenBucket {
    fn new(requests_per_minute: u32, burst: u32) -> Self {
        let cap = (if burst > 0 { burst } else { requests_per_minute.max(1) }) as f64;
        let rate = requests_per_minute.max(1) as f64 / 60.0;
        Self {
            capacity: cap,
            tokens: cap,
            refill_rate_per_sec: rate,
            last_refill: Instant::now(),
        }
    }

    fn try_consume(&mut self, tokens: f64) -> Result<(), Duration> {
        let now = Instant::now();
        let elapsed = now.duration_since(self.last_refill).as_secs_f64();
        self.last_refill = now;

        self.tokens = (self.tokens + elapsed * self.refill_rate_per_sec).min(self.capacity);

        if self.tokens >= tokens {
            self.tokens -= tokens;
            Ok(())
        } else {
            let needed = tokens - self.tokens;
            let wait_secs = needed / self.refill_rate_per_sec;
            Err(Duration::from_secs_f64(wait_secs.max(1.0)))
        }
    }
}

pub struct RateLimiter {
    config: RwLock<RateLimitConfig>,
    buckets: RwLock<HashMap<String, TokenBucket>>,
}

impl RateLimiter {
    pub fn new(config: RateLimitConfig) -> Self {
        Self {
            config: RwLock::new(config),
            buckets: RwLock::new(HashMap::new()),
        }
    }

    pub fn is_enabled(&self) -> bool {
        self.config.read().unwrap().enabled
    }

    pub fn update_config(&self, new_config: RateLimitConfig) {
        let mut cfg = self.config.write().unwrap();
        *cfg = new_config;
        let mut b = self.buckets.write().unwrap();
        b.clear();
    }

    /// Checks if a request for the given key (e.g. client IP or auth token) is allowed.
    /// Returns Ok(()) if allowed, or Err(retry_after_seconds) if rate limited.
    pub fn check_allowed(&self, key: &str) -> Result<(), u64> {
        let cfg = {
            let read_guard = self.config.read().unwrap();
            if !read_guard.enabled || read_guard.requests_per_minute == 0 {
                return Ok(());
            }
            read_guard.clone()
        };

        let mut buckets = self.buckets.write().unwrap();
        let bucket = buckets.entry(key.to_string()).or_insert_with(|| {
            TokenBucket::new(cfg.requests_per_minute, cfg.burst_capacity)
        });

        match bucket.try_consume(1.0) {
            Ok(()) => Ok(()),
            Err(wait_dur) => Err(wait_dur.as_secs().max(1)),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_rate_limiter_disabled_by_default() {
        let limiter = RateLimiter::new(RateLimitConfig::default());
        assert!(!limiter.is_enabled());
        // Always allowed when disabled
        for _ in 0..100 {
            assert!(limiter.check_allowed("client_1").is_ok());
        }
    }

    #[test]
    fn test_token_bucket_enforcement() {
        let cfg = RateLimitConfig {
            enabled: true,
            requests_per_minute: 120, // 2 per sec
            burst_capacity: 2,
        };
        let limiter = RateLimiter::new(cfg);

        // First 2 requests (burst) succeed
        assert!(limiter.check_allowed("user_a").is_ok());
        assert!(limiter.check_allowed("user_a").is_ok());

        // 3rd immediate request exceeds burst
        let res = limiter.check_allowed("user_a");
        assert!(res.is_err());
        let retry_after = res.unwrap_err();
        assert!(retry_after >= 1);

        // Different user key is not affected
        assert!(limiter.check_allowed("user_b").is_ok());
    }
}
