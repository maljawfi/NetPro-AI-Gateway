// SPDX-License-Identifier: MIT
// Copyright (c) 2026 NetPro AI Gateway contributors
//! EMA (exponential moving average) latency tracker used by routing strategies.
//! متتبع زمن استجابة تناقصي لكل مزود يُستخدم لترتيب المرشحين في استراتيجيات
//! السلاسل (fastest / priority) مع حد أدنى للعينات قبل الاعتماد على القياس.

use std::collections::HashMap;
use std::sync::RwLock;

#[cfg(feature = "serde_support")]
use serde::{Deserialize, Serialize};

pub const DEFAULT_EMA_ALPHA: f64 = 0.3;
pub const DEFAULT_EXPLORATION_MIN_SAMPLES: u64 = 3;

/// Optional config section for latency tracking (backward compatible: absent = defaults).
#[derive(Debug, Clone)]
#[cfg_attr(feature = "serde_support", derive(Serialize, Deserialize), serde(rename_all = "camelCase", default))]
pub struct LatencyConfig {
    /// EMA smoothing factor: 0.0..=1.0. Higher = more weight on recent samples.
    pub alpha: f64,
    /// Providers with fewer samples than this are treated as "unmeasured"
    /// and get a fair exploratory position in `fastest` chains.
    pub exploration_min_samples: u64,
}

impl Default for LatencyConfig {
    fn default() -> Self {
        Self {
            alpha: DEFAULT_EMA_ALPHA,
            exploration_min_samples: DEFAULT_EXPLORATION_MIN_SAMPLES,
        }
    }
}

#[derive(Debug, Clone)]
#[cfg_attr(feature = "serde_support", derive(Serialize, Deserialize), serde(rename_all = "camelCase"))]
pub struct EmaSnapshot {
    pub ema_latency_ms: f64,
    pub samples: u64,
    pub last_latency_ms: u64,
}

#[derive(Debug, Clone)]
struct EmaEntry {
    ema_latency_ms: f64,
    samples: u64,
    last_latency_ms: u64,
}

/// Thread-safe per-provider EMA latency tracker.
///
/// Only **successful** requests update the EMA so that a provider which fails
/// quickly is never preferred merely because its failure latency is low;
/// repeated failures are handled by the Circuit Breaker instead.
pub struct LatencyTracker {
    entries: RwLock<HashMap<String, EmaEntry>>,
    config: RwLock<LatencyConfig>,
}

impl LatencyTracker {
    pub fn new(config: LatencyConfig) -> Self {
        Self {
            entries: RwLock::new(HashMap::new()),
            config: RwLock::new(config),
        }
    }

    pub fn get_config(&self) -> LatencyConfig {
        self.config.read().unwrap().clone()
    }

    pub fn update_config(&self, new_config: LatencyConfig) {
        let mut cfg = self.config.write().unwrap();
        *cfg = new_config;
    }

    /// Records a successful request latency (ms) for a provider and updates its EMA:
    /// `ema = alpha * sample + (1 - alpha) * prev_ema`; first sample seeds the EMA.
    pub fn record_success(&self, provider_id: &str, latency_ms: u64) {
        self.record_success_with_alpha(provider_id, latency_ms, None);
    }

    /// Records a successful request latency with an optional per-chain alpha override.
    pub fn record_success_with_alpha(&self, provider_id: &str, latency_ms: u64, alpha_override: Option<f64>) {
        let alpha = alpha_override
            .unwrap_or_else(|| self.config.read().unwrap().alpha)
            .clamp(0.01, 1.0);
        let mut entries = self.entries.write().unwrap();
        let entry = entries.entry(provider_id.to_string()).or_insert(EmaEntry {
            ema_latency_ms: 0.0,
            samples: 0,
            last_latency_ms: 0,
        });

        let sample = latency_ms as f64;
        entry.ema_latency_ms = if entry.samples == 0 {
            sample
        } else {
            alpha * sample + (1.0 - alpha) * entry.ema_latency_ms
        };
        entry.last_latency_ms = latency_ms;
        entry.samples += 1;
    }

    /// Returns `Some((ema_latency_ms, samples))` if the provider has at least one sample.
    pub fn get(&self, provider_id: &str) -> Option<(f64, u64)> {
        let entries = self.entries.read().unwrap();
        entries
            .get(provider_id)
            .filter(|e| e.samples > 0)
            .map(|e| (e.ema_latency_ms, e.samples))
    }

    /// Returns true when the provider has enough samples to be considered "measured".
    pub fn is_measured(&self, provider_id: &str) -> bool {
        let min = self.config.read().unwrap().exploration_min_samples;
        let entries = self.entries.read().unwrap();
        entries
            .get(provider_id)
            .map(|e| e.samples >= min)
            .unwrap_or(false)
    }

    pub fn snapshots(&self) -> Vec<(String, EmaSnapshot)> {
        let entries = self.entries.read().unwrap();
        let mut out: Vec<(String, EmaSnapshot)> = entries
            .iter()
            .map(|(pid, e)| {
                (
                    pid.clone(),
                    EmaSnapshot {
                        ema_latency_ms: e.ema_latency_ms,
                        samples: e.samples,
                        last_latency_ms: e.last_latency_ms,
                    },
                )
            })
            .collect();
        out.sort_by(|a, b| a.0.cmp(&b.0));
        out
    }

    pub fn reset(&self) {
        let mut entries = self.entries.write().unwrap();
        entries.clear();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_ema_first_sample_seeds_value() {
        let tracker = LatencyTracker::new(LatencyConfig::default());
        tracker.record_success("p1", 100);
        let (ema, samples) = tracker.get("p1").unwrap();
        assert_eq!(samples, 1);
        assert!((ema - 100.0).abs() < 1e-9);
    }

    #[test]
    fn test_ema_standard_formula() {
        let tracker = LatencyTracker::new(LatencyConfig { alpha: 0.3, exploration_min_samples: 3 });
        tracker.record_success("p1", 100);
        tracker.record_success("p1", 200);

        let (ema, samples) = tracker.get("p1").unwrap();
        assert_eq!(samples, 2);
        // ema = 0.3 * 200 + 0.7 * 100 = 130
        assert!((ema - 130.0).abs() < 1e-9);

        tracker.record_success("p1", 300);
        let (ema, _) = tracker.get("p1").unwrap();
        // ema = 0.3 * 300 + 0.7 * 130 = 181
        assert!((ema - 181.0).abs() < 1e-9);
    }

    #[test]
    fn test_unmeasured_vs_measured_exploration() {
        let tracker = LatencyTracker::new(LatencyConfig {
            alpha: 0.3,
            exploration_min_samples: 3,
        });
        tracker.record_success("fast", 10);
        tracker.record_success("fast", 10);
        tracker.record_success("fast", 10);

        assert!(tracker.is_measured("fast"));
        assert!(!tracker.is_measured("unknown"));
        assert!(tracker.get("unknown").is_none());
    }

    #[test]
    fn test_snapshots_and_reset() {
        let tracker = LatencyTracker::new(LatencyConfig::default());
        tracker.record_success("b", 50);
        tracker.record_success("a", 20);
        let snaps = tracker.snapshots();
        assert_eq!(snaps.len(), 2);
        assert_eq!(snaps[0].0, "a");
        assert_eq!(snaps[1].0, "b");

        tracker.reset();
        assert_eq!(tracker.snapshots().len(), 0);
    }
}
