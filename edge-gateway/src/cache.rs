// SPDX-License-Identifier: MIT
// Copyright (c) 2026 NetPro AI Gateway contributors
//! In-memory response cache with TTL + LRU eviction.
//! ذاكرة مؤقتة للردود غير المتدفقة مع صلاحية زمنية (TTL) وسياسة إخلاء LRU.
//! مفاتيح التخزين حتمية وتستثني طلبات البث والطلبات عالية العشوائية (temperature).

use std::collections::{HashMap, VecDeque};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::RwLock;
use std::time::{Duration, Instant};

#[cfg(feature = "serde_support")]
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone)]
#[cfg_attr(feature = "serde_support", derive(Serialize, Deserialize), serde(rename_all = "camelCase"))]
pub struct ResponseCacheConfig {
    #[cfg_attr(feature = "serde_support", serde(default))]
    pub enabled: bool,
    #[cfg_attr(feature = "serde_support", serde(default = "default_ttl_secs"))]
    pub ttl_secs: u64,
    #[cfg_attr(feature = "serde_support", serde(default = "default_max_entries"))]
    pub max_entries: usize,
    #[cfg_attr(feature = "serde_support", serde(default = "default_max_temperature"))]
    pub max_temperature: f64,
}

fn default_ttl_secs() -> u64 {
    300 // 5 minutes
}

fn default_max_entries() -> usize {
    1000
}

fn default_max_temperature() -> f64 {
    0.7
}

impl Default for ResponseCacheConfig {
    fn default() -> Self {
        Self {
            enabled: false, // Disabled by default for zero interference
            ttl_secs: 300,
            max_entries: 1000,
            max_temperature: 0.7,
        }
    }
}

#[derive(Debug, Clone)]
#[cfg_attr(feature = "serde_support", derive(Serialize, Deserialize), serde(rename_all = "camelCase"))]
pub struct CacheStats {
    pub enabled: bool,
    pub hits: u64,
    pub misses: u64,
    pub entries_count: usize,
    pub max_entries: usize,
    pub ttl_secs: u64,
}

struct CacheEntry {
    payload: Vec<u8>,
    content_type: String,
    _created_at: Instant,
    expires_at: Instant,
}

pub struct ResponseCache {
    config: RwLock<ResponseCacheConfig>,
    entries: RwLock<HashMap<String, CacheEntry>>,
    access_order: RwLock<VecDeque<String>>,
    hits: AtomicU64,
    misses: AtomicU64,
}

impl ResponseCache {
    pub fn new(config: ResponseCacheConfig) -> Self {
        Self {
            config: RwLock::new(config),
            entries: RwLock::new(HashMap::new()),
            access_order: RwLock::new(VecDeque::new()),
            hits: AtomicU64::new(0),
            misses: AtomicU64::new(0),
        }
    }

    pub fn is_enabled(&self) -> bool {
        self.config.read().unwrap().enabled
    }

    pub fn update_config(&self, new_config: ResponseCacheConfig) {
        let mut cfg = self.config.write().unwrap();
        *cfg = new_config;
    }

    pub fn is_cacheable_request(&self, body: &serde_json::Value) -> bool {
        let cfg = self.config.read().unwrap();
        if !cfg.enabled {
            return false;
        }

        // Never cache streaming requests by default
        if body.get("stream").and_then(|v| v.as_bool()).unwrap_or(false) {
            return false;
        }

        // High temperature requests are explicitly stochastic
        let temp = body.get("temperature").and_then(|v| v.as_f64()).unwrap_or(1.0);
        if temp > cfg.max_temperature {
            return false;
        }

        true
    }

    /// Computes deterministic hash key based on model and relevant prompt/sampling parameters
    pub fn compute_key(&self, model: &str, body: &serde_json::Value) -> String {
        use std::collections::hash_map::DefaultHasher;
        use std::hash::{Hash, Hasher};

        let mut hasher = DefaultHasher::new();
        model.hash(&mut hasher);

        if let Some(messages) = body.get("messages") {
            messages.to_string().hash(&mut hasher);
        }
        if let Some(temp) = body.get("temperature") {
            temp.to_string().hash(&mut hasher);
        }
        if let Some(max_tok) = body.get("max_tokens") {
            max_tok.to_string().hash(&mut hasher);
        }
        if let Some(top_p) = body.get("top_p") {
            top_p.to_string().hash(&mut hasher);
        }

        format!("cache_{:016x}", hasher.finish())
    }

    pub fn get(&self, key: &str) -> Option<(Vec<u8>, String)> {
        let now = Instant::now();
        let mut entries = self.entries.write().unwrap();

        if let Some(entry) = entries.get(key) {
            if now < entry.expires_at {
                self.hits.fetch_add(1, Ordering::SeqCst);
                return Some((entry.payload.clone(), entry.content_type.clone()));
            } else {
                entries.remove(key);
            }
        }

        self.misses.fetch_add(1, Ordering::SeqCst);
        None
    }

    pub fn put(&self, key: &str, payload: Vec<u8>, content_type: &str) {
        let cfg = self.config.read().unwrap().clone();
        if !cfg.enabled || cfg.max_entries == 0 {
            return;
        }

        let now = Instant::now();
        let expires_at = now + Duration::from_secs(cfg.ttl_secs);

        let mut entries = self.entries.write().unwrap();
        let mut order = self.access_order.write().unwrap();

        // Evict LRU entries if full
        while entries.len() >= cfg.max_entries && !order.is_empty() {
            if let Some(oldest_key) = order.pop_front() {
                entries.remove(&oldest_key);
            }
        }

        entries.insert(
            key.to_string(),
            CacheEntry {
                payload,
                content_type: content_type.to_string(),
                _created_at: now,
                expires_at,
            },
        );
        order.push_back(key.to_string());
    }

    pub fn clear(&self) {
        let mut entries = self.entries.write().unwrap();
        let mut order = self.access_order.write().unwrap();
        entries.clear();
        order.clear();
    }

    pub fn stats(&self) -> CacheStats {
        let cfg = self.config.read().unwrap();
        let entries = self.entries.read().unwrap();
        CacheStats {
            enabled: cfg.enabled,
            hits: self.hits.load(Ordering::SeqCst),
            misses: self.misses.load(Ordering::SeqCst),
            entries_count: entries.len(),
            max_entries: cfg.max_entries,
            ttl_secs: cfg.ttl_secs,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn test_cache_disabled_by_default() {
        let cache = ResponseCache::new(ResponseCacheConfig::default());
        assert!(!cache.is_enabled());

        let req = json!({ "model": "gpt-4", "messages": [{"role": "user", "content": "hi"}] });
        assert!(!cache.is_cacheable_request(&req));
    }

    #[test]
    fn test_cache_put_get_and_expiration() {
        let cfg = ResponseCacheConfig {
            enabled: true,
            ttl_secs: 1, // 1 second TTL
            max_entries: 5,
            max_temperature: 0.7,
        };
        let cache = ResponseCache::new(cfg);

        let key = "test_key_1";
        let data = b"{\"choices\":[{\"message\":{\"content\":\"cached response\"}}]}".to_vec();

        // Initial miss
        assert!(cache.get(key).is_none());

        // Put and Hit
        cache.put(key, data.clone(), "application/json");
        let (cached_data, ctype) = cache.get(key).unwrap();
        assert_eq!(cached_data, data);
        assert_eq!(ctype, "application/json");

        // Expire after 1.1s
        std::thread::sleep(Duration::from_millis(1100));
        assert!(cache.get(key).is_none());
    }

    #[test]
    fn test_streaming_never_cached() {
        let cfg = ResponseCacheConfig {
            enabled: true,
            ttl_secs: 60,
            max_entries: 100,
            max_temperature: 0.7,
        };
        let cache = ResponseCache::new(cfg);

        let stream_req = json!({
            "model": "gpt-4o",
            "messages": [{"role": "user", "content": "hello"}],
            "stream": true,
            "temperature": 0.2
        });
        assert!(!cache.is_cacheable_request(&stream_req));
    }
}
