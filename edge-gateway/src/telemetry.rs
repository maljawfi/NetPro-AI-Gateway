// SPDX-License-Identifier: MIT
// Copyright (c) 2026 NetPro AI Gateway contributors
//! Runtime telemetry: recent-requests ring buffer and usage counters.
//! قياس التشغيل: حلقة دائرية لآخر الطلبات وعدّادات الاستهلاك والكمون والكاش
//! لكل مزود دون تسجيل محتوى الرسائل أو المفاتيح الخام.

use std::collections::{HashMap, VecDeque};
use std::sync::RwLock;

#[cfg(feature = "serde_support")]
use serde::{Deserialize, Serialize};

#[cfg_attr(feature = "serde_support", derive(Serialize, Deserialize), serde(rename_all = "camelCase"))]
#[derive(Debug, Clone)]
pub struct RequestLogEntry {
    pub timestamp: f64,
    pub path: String,
    pub requested_model: String,
    pub resolved_provider: String,
    pub resolved_model: String,
    pub masked_key: String,
    pub cache_status: String,
    pub status_code: u16,
    pub latency_ms: u64,
    pub input_tokens: u64,
    pub output_tokens: u64,
    pub total_tokens: u64,
}

#[cfg_attr(feature = "serde_support", derive(Serialize, Deserialize), serde(rename_all = "camelCase"))]
#[derive(Debug, Clone, Default)]
pub struct UsageSummary {
    pub total_requests: u64,
    pub success_requests: u64,
    pub failed_requests: u64,
    pub total_latency_ms: u64,
    pub total_tokens: u64,
    pub per_provider: HashMap<String, ProviderUsageSummary>,
    pub cache_hits: u64,
    pub cache_misses: u64,
}

#[cfg_attr(feature = "serde_support", derive(Serialize, Deserialize), serde(rename_all = "camelCase"))]
#[derive(Debug, Clone, Default)]
pub struct ProviderUsageSummary {
    pub requests: u64,
    pub successful: u64,
    pub failed: u64,
    pub total_latency_ms: u64,
    pub total_tokens: u64,
}

pub struct TelemetryRegistry {
    recent_requests: RwLock<VecDeque<RequestLogEntry>>,
    summary: RwLock<UsageSummary>,
    capacity: usize,
}

impl TelemetryRegistry {
    pub fn new(capacity: usize) -> Self {
        Self {
            recent_requests: RwLock::new(VecDeque::with_capacity(capacity)),
            summary: RwLock::new(UsageSummary::default()),
            capacity,
        }
    }

    pub fn log_request(
        &self,
        path: &str,
        requested_model: &str,
        resolved_provider: &str,
        resolved_model: &str,
        masked_key: &str,
        cache_status: &str,
        status_code: u16,
        latency_ms: u64,
        input_tokens: u64,
        output_tokens: u64,
    ) {
        let entry = RequestLogEntry {
            timestamp: std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|d| d.as_secs_f64())
                .unwrap_or(0.0),
            path: path.to_string(),
            requested_model: requested_model.to_string(),
            resolved_provider: resolved_provider.to_string(),
            resolved_model: resolved_model.to_string(),
            masked_key: masked_key.to_string(),
            cache_status: cache_status.to_string(),
            status_code,
            latency_ms,
            input_tokens,
            output_tokens,
            total_tokens: input_tokens + output_tokens,
        };

        {
            let mut recent = self.recent_requests.write().unwrap();
            if recent.len() >= self.capacity {
                recent.pop_front();
            }
            recent.push_back(entry.clone());
        }

        {
            let mut summary = self.summary.write().unwrap();
            summary.total_requests += 1;
            if status_code >= 200 && status_code < 300 {
                summary.success_requests += 1;
            } else {
                summary.failed_requests += 1;
            }
            summary.total_latency_ms += latency_ms;
            summary.total_tokens += entry.total_tokens;

            if cache_status == "HIT" {
                summary.cache_hits += 1;
            } else if cache_status == "MISS" {
                summary.cache_misses += 1;
            }

            let provider_summary = summary
                .per_provider
                .entry(resolved_provider.to_string())
                .or_insert_with(ProviderUsageSummary::default);
            provider_summary.requests += 1;
            if status_code >= 200 && status_code < 300 {
                provider_summary.successful += 1;
            } else {
                provider_summary.failed += 1;
            }
            provider_summary.total_latency_ms += latency_ms;
            provider_summary.total_tokens += entry.total_tokens;
        }
    }

    pub fn get_summary(&self) -> UsageSummary {
        self.summary.read().unwrap().clone()
    }

    pub fn get_recent_requests(&self, limit: Option<usize>) -> Vec<RequestLogEntry> {
        let recent = self.recent_requests.read().unwrap();
        let l = limit.unwrap_or(50).min(recent.len());
        recent
            .iter()
            .rev()
            .take(l)
            .cloned()
            .collect::<Vec<_>>()
    }

    pub fn reset(&self) {
        let mut recent = self.recent_requests.write().unwrap();
        recent.clear();
        let mut summary = self.summary.write().unwrap();
        *summary = UsageSummary::default();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_telemetry_ring_buffer_and_summary() {
        let registry = TelemetryRegistry::new(3);

        registry.log_request("/v1/chat", "model-a", "prov1", "m1", "sk-1…4567", "MISS", 200, 100, 10, 20);
        registry.log_request("/v1/chat", "model-b", "prov1", "m2", "sk-1…4567", "HIT", 200, 10, 5, 5);
        registry.log_request("/v1/chat", "model-c", "prov2", "m3", "sk-2…9876", "MISS", 503, 2000, 0, 0);
        registry.log_request("/v1/chat", "model-d", "prov2", "m4", "sk-2…9876", "MISS", 200, 150, 8, 12);

        let summary = registry.get_summary();
        assert_eq!(summary.total_requests, 4);
        assert_eq!(summary.success_requests, 3);
        assert_eq!(summary.failed_requests, 1);
        assert_eq!(summary.cache_hits, 1);
        assert_eq!(summary.cache_misses, 3);
        assert_eq!(summary.total_latency_ms, 2260);
        assert_eq!(summary.total_tokens, 60);

        let prov1 = summary.per_provider.get("prov1").unwrap();
        assert_eq!(prov1.requests, 2);
        assert_eq!(prov1.successful, 2);
        assert_eq!(prov1.failed, 0);

        let prov2 = summary.per_provider.get("prov2").unwrap();
        assert_eq!(prov2.requests, 2);
        assert_eq!(prov2.successful, 1);
        assert_eq!(prov2.failed, 1);

        let recent = registry.get_recent_requests(Some(10));
        assert_eq!(recent.len(), 3);
        assert_eq!(recent[0].path, "/v1/chat");
        assert_eq!(recent[0].requested_model, "model-d");

        registry.reset();
        let summary2 = registry.get_summary();
        assert_eq!(summary2.total_requests, 0);
        assert_eq!(registry.get_recent_requests(None).len(), 0);
    }
}
