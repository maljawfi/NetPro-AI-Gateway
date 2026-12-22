// SPDX-License-Identifier: MIT
// Copyright (c) 2026 NetPro AI Gateway contributors
//! API key rotation per provider with round-robin and cooldown failover.
//! تدوير مفاتيح API لكل مزود: توزيع دوري، تهدئة مؤقتة عند 401/403/429،
//! واستبدال المفتاح فوراً دون إظهار القيمة الخام في أي استجابة إدارية.

use std::collections::HashMap;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::RwLock;
use std::time::{Duration, Instant};

#[cfg(feature = "serde_support")]
use serde::{Deserialize, Serialize};

pub const DEFAULT_KEY_COOLDOWN_SECS: u64 = 60;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[cfg_attr(feature = "serde_support", derive(Serialize, Deserialize), serde(rename_all = "snake_case"))]
pub enum KeyState {
    Active,
    Cooldown,
}

#[derive(Debug, Clone)]
#[cfg_attr(feature = "serde_support", derive(Serialize, Deserialize), serde(rename_all = "camelCase"))]
pub struct KeyStatusSnapshot {
    pub index: usize,
    pub masked_key: String,
    pub state: KeyState,
    pub usage_count: usize,
    pub cooldown_secs_remaining: u64,
}

pub struct KeyEntry {
    pub key: String,
    pub masked: String,
    pub usage_count: AtomicUsize,
    pub state: RwLock<KeyState>,
    pub cooldown_until: RwLock<Option<Instant>>,
}

impl KeyEntry {
    pub fn new(key: String) -> Self {
        let masked = mask_api_key(&key);
        Self {
            key,
            masked,
            usage_count: AtomicUsize::new(0),
            state: RwLock::new(KeyState::Active),
            cooldown_until: RwLock::new(None),
        }
    }

    pub fn is_available(&self) -> bool {
        let current_state = *self.state.read().unwrap();
        if current_state == KeyState::Cooldown {
            let expired = {
                let until_guard = self.cooldown_until.read().unwrap();
                if let Some(until) = *until_guard {
                    Instant::now() >= until
                } else {
                    true
                }
            };

            if expired {
                let mut s = self.state.write().unwrap();
                *s = KeyState::Active;
                let mut c = self.cooldown_until.write().unwrap();
                *c = None;
                return true;
            }
            return false;
        }
        true
    }

    pub fn mark_used(&self) {
        self.usage_count.fetch_add(1, Ordering::SeqCst);
    }

    pub fn mark_cooldown(&self, cooldown_duration: Duration) {
        let mut s = self.state.write().unwrap();
        *s = KeyState::Cooldown;
        let mut c = self.cooldown_until.write().unwrap();
        *c = Some(Instant::now() + cooldown_duration);
    }

    pub fn reset(&self) {
        let mut s = self.state.write().unwrap();
        *s = KeyState::Active;
        let mut c = self.cooldown_until.write().unwrap();
        *c = None;
    }

    pub fn snapshot(&self, index: usize) -> KeyStatusSnapshot {
        let current_state = if self.is_available() {
            KeyState::Active
        } else {
            KeyState::Cooldown
        };

        let remaining = self
            .cooldown_until
            .read()
            .unwrap()
            .and_then(|until| {
                let now = Instant::now();
                if until > now {
                    Some((until - now).as_secs())
                } else {
                    None
                }
            })
            .unwrap_or(0);

        KeyStatusSnapshot {
            index,
            masked_key: self.masked.clone(),
            state: current_state,
            usage_count: self.usage_count.load(Ordering::SeqCst),
            cooldown_secs_remaining: remaining,
        }
    }
}

pub struct ProviderKeyPool {
    pub provider_id: String,
    pub keys: Vec<KeyEntry>,
    next_idx: AtomicUsize,
    cooldown_secs: u64,
}

impl ProviderKeyPool {
    pub fn new(provider_id: String, raw_keys: Vec<String>, cooldown_secs: u64) -> Self {
        let unique_keys = normalize_keys(raw_keys);
        let entries = unique_keys.into_iter().map(KeyEntry::new).collect();
        Self {
            provider_id,
            keys: entries,
            next_idx: AtomicUsize::new(0),
            cooldown_secs,
        }
    }

    /// Selects the next available key in round-robin fashion.
    /// Returns (key_string, key_index).
    pub fn acquire_key(&self) -> Option<(String, usize)> {
        if self.keys.is_empty() {
            return None;
        }

        let total = self.keys.len();
        let start = self.next_idx.fetch_add(1, Ordering::SeqCst) % total;

        for offset in 0..total {
            let idx = (start + offset) % total;
            let entry = &self.keys[idx];
            if entry.is_available() {
                entry.mark_used();
                return Some((entry.key.clone(), idx));
            }
        }

        None
    }

    pub fn mark_key_failed(&self, idx: usize) {
        if let Some(entry) = self.keys.get(idx) {
            entry.mark_cooldown(Duration::from_secs(self.cooldown_secs));
        }
    }

    pub fn reset_all(&self) {
        for entry in &self.keys {
            entry.reset();
        }
        self.next_idx.store(0, Ordering::SeqCst);
    }

    pub fn snapshots(&self) -> Vec<KeyStatusSnapshot> {
        self.keys
            .iter()
            .enumerate()
            .map(|(idx, entry)| entry.snapshot(idx))
            .collect()
    }
}

pub struct KeyRotationManager {
    pools: RwLock<HashMap<String, ProviderKeyPool>>,
    default_cooldown_secs: u64,
}

impl KeyRotationManager {
    pub fn new(default_cooldown_secs: u64) -> Self {
        Self {
            pools: RwLock::new(HashMap::new()),
            default_cooldown_secs,
        }
    }

    pub fn register_or_update(&self, provider_id: &str, raw_keys: Vec<String>) {
        let mut map = self.pools.write().unwrap();
        let pool = ProviderKeyPool::new(
            provider_id.to_string(),
            raw_keys,
            self.default_cooldown_secs,
        );
        map.insert(provider_id.to_string(), pool);
    }

    /// Re-syncs the key pools with a full provider list (used by hot config reload).
    /// Adds/updates pools for listed providers and removes pools for providers that
    /// are no longer present in the config.
    pub fn register_or_update_all(&self, provider_ids_and_keys: &[(String, Vec<String>)]) {
        let mut map = self.pools.write().unwrap();

        let current_ids: std::collections::HashSet<String> =
            provider_ids_and_keys.iter().map(|(id, _)| id.clone()).collect();

        // Remove pools for providers no longer in config
        map.retain(|pid, _| current_ids.contains(pid));

        // Add or update pools for all listed providers
        for (pid, keys) in provider_ids_and_keys {
            let pool = ProviderKeyPool::new(
                pid.clone(),
                keys.clone(),
                self.default_cooldown_secs,
            );
            map.insert(pid.clone(), pool);
        }
    }

    pub fn remove_provider(&self, provider_id: &str) {
        let mut map = self.pools.write().unwrap();
        map.remove(provider_id);
    }

    pub fn acquire_key(&self, provider_id: &str) -> Option<(String, usize)> {
        let map = self.pools.read().unwrap();
        map.get(provider_id).and_then(|pool| pool.acquire_key())
    }

    pub fn mark_key_failed(&self, provider_id: &str, key_idx: usize) {
        let map = self.pools.read().unwrap();
        if let Some(pool) = map.get(provider_id) {
            pool.mark_key_failed(key_idx);
        }
    }

    pub fn reset_provider_keys(&self, provider_id: &str) {
        let map = self.pools.read().unwrap();
        if let Some(pool) = map.get(provider_id) {
            pool.reset_all();
        }
    }

    pub fn get_snapshots(&self, provider_id: &str) -> Vec<KeyStatusSnapshot> {
        let map = self.pools.read().unwrap();
        map.get(provider_id)
            .map(|pool| pool.snapshots())
            .unwrap_or_default()
    }
}

/// Deduplicates and trims keys while preserving order
pub fn normalize_keys(keys: Vec<String>) -> Vec<String> {
    let mut seen = std::collections::HashSet::new();
    let mut normalized = Vec::new();
    for k in keys {
        let trimmed = k.trim().to_string();
        if !trimmed.is_empty() && seen.insert(trimmed.clone()) {
            normalized.push(trimmed);
        }
    }
    normalized
}

pub fn mask_api_key(k: &str) -> String {
    let trimmed = k.trim();
    if trimmed.is_empty() {
        return "".to_string();
    }
    if trimmed.len() <= 8 {
        return "********".to_string();
    }
    format!("{}…{}", &trimmed[..4], &trimmed[trimmed.len().saturating_sub(4)..])
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_normalize_and_mask_keys() {
        let raw = vec![
            " sk-1234567890abcdef ".to_string(),
            "".to_string(),
            "sk-1234567890abcdef".to_string(),
            "short".to_string(),
            "sk-secondary-999999".to_string(),
        ];
        let normalized = normalize_keys(raw);
        assert_eq!(normalized.len(), 3);
        assert_eq!(normalized[0], "sk-1234567890abcdef");
        assert_eq!(normalized[1], "short");
        assert_eq!(normalized[2], "sk-secondary-999999");

        assert_eq!(mask_api_key(&normalized[0]), "sk-1…cdef");
        assert_eq!(mask_api_key(&normalized[1]), "********");
    }

    #[test]
    fn test_round_robin_rotation() {
        let pool = ProviderKeyPool::new(
            "test_prov".to_string(),
            vec!["key_A".to_string(), "key_B".to_string(), "key_C".to_string()],
            60,
        );

        let (k1, idx1) = pool.acquire_key().unwrap();
        let (k2, idx2) = pool.acquire_key().unwrap();
        let (k3, idx3) = pool.acquire_key().unwrap();
        let (k4, idx4) = pool.acquire_key().unwrap();

        assert_eq!(k1, "key_A");
        assert_eq!(idx1, 0);
        assert_eq!(k2, "key_B");
        assert_eq!(idx2, 1);
        assert_eq!(k3, "key_C");
        assert_eq!(idx3, 2);
        assert_eq!(k4, "key_A");
        assert_eq!(idx4, 0);
    }

    #[test]
    fn test_failover_cooldown_skips_failed_key() {
        let pool = ProviderKeyPool::new(
            "test_failover".to_string(),
            vec!["key_1".to_string(), "key_2".to_string()],
            1, // 1 second cooldown
        );

        // First key is key_1
        let (k1, idx1) = pool.acquire_key().unwrap();
        assert_eq!(k1, "key_1");
        assert_eq!(idx1, 0);

        // Mark key_1 as failed (e.g. 429 quota or 401)
        pool.mark_key_failed(0);

        // Next acquires should skip key_1 and give key_2
        let (k2, idx2) = pool.acquire_key().unwrap();
        assert_eq!(k2, "key_2");
        assert_eq!(idx2, 1);

        let (k3, idx3) = pool.acquire_key().unwrap();
        assert_eq!(k3, "key_2");
        assert_eq!(idx3, 1);

        // After cooldown expires, key_1 is restored and both keys are available in round-robin
        std::thread::sleep(Duration::from_millis(1100));
        let (k4, _) = pool.acquire_key().unwrap();
        let (k5, _) = pool.acquire_key().unwrap();
        let set = vec![k4, k5];
        assert!(set.contains(&"key_1".to_string()));
        assert!(set.contains(&"key_2".to_string()));
    }

    #[test]
    fn test_masking_never_exposes_raw_key() {
        let pool = ProviderKeyPool::new(
            "p_sec".to_string(),
            vec!["sk-super-secret-key-1234567890".to_string()],
            60,
        );
        let snaps = pool.snapshots();
        assert_eq!(snaps.len(), 1);
        assert!(!snaps[0].masked_key.contains("secret"));
        assert_eq!(snaps[0].masked_key, "sk-s…7890");
    }
}
