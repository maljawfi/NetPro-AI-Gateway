// SPDX-License-Identifier: MIT
// Copyright (c) 2026 NetPro AI Gateway contributors
//! Model resolution: chains/aliases -> ordered candidate list.
//! حل الأسماء: يفك سلاسل الاحتياط وصيغة provider/model ويحسب ترتيب المرشحين
//! حسب الاستراتيجية (ordered/fastest/priority/weighted) مع تخطي القواطع المفتوحة.

use std::collections::HashMap;

use crate::circuit_breaker::{CircuitBreakerRegistry, CircuitStatus};
use crate::key_rotation::normalize_keys;
use crate::latency::LatencyTracker;

#[cfg(feature = "serde_support")]
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, PartialEq, Eq)]
#[cfg_attr(feature = "serde_support", derive(Serialize, Deserialize), serde(rename_all = "camelCase"))]
pub struct ProviderConfig {
    pub id: String,
    pub name: String,
    pub base_url: String,
    #[cfg_attr(feature = "serde_support", serde(default, alias = "api_key"))]
    pub api_key: String,
    #[cfg_attr(feature = "serde_support", serde(default, alias = "api_keys"))]
    pub api_keys: Vec<String>,
    #[cfg_attr(feature = "serde_support", serde(default = "default_api_type"))]
    pub api_type: String,
    #[cfg_attr(feature = "serde_support", serde(default = "default_auth_style"))]
    pub auth_style: String,
}

impl ProviderConfig {
    /// Returns the complete list of unique API keys for this provider.
    /// Combines `apiKey` and `apiKeys` seamlessly for 100% backward compatibility.
    pub fn all_keys(&self) -> Vec<String> {
        let mut raw = Vec::new();
        if !self.api_key.trim().is_empty() {
            raw.push(self.api_key.trim().to_string());
        }
        for k in &self.api_keys {
            if !k.trim().is_empty() {
                raw.push(k.trim().to_string());
            }
        }
        normalize_keys(raw)
    }

    /// Primary key (first available)
    pub fn primary_key(&self) -> String {
        self.all_keys().into_iter().next().unwrap_or_default()
    }
}

pub fn default_api_type() -> String {
    "openai".to_string()
}

pub fn default_auth_style() -> String {
    "bearer".to_string()
}

#[derive(Debug, Clone, Default)]
#[cfg_attr(feature = "serde_support", derive(Serialize, Deserialize), serde(rename_all = "camelCase"))]
pub struct ChainConfig {
    pub alias: String,
    pub members: Vec<String>,
    /// Routing strategy inside the chain:
    /// - `ordered` / `sequential` / `round_robin` (default): keep config order
    /// - `fastest` / `latency`: sort available candidates by lowest EMA latency
    /// - `priority`: order by explicit `weights` map (lower value = higher priority),
    ///   ties broken by EMA latency then chain order
    #[cfg_attr(feature = "serde_support", serde(default = "default_chain_strategy"))]
    pub strategy: String,
    /// In `priority` mode: member -> priority value (lower = tried first). Default 100.
    #[cfg_attr(feature = "serde_support", serde(default))]
    pub weights: HashMap<String, u32>,
    /// Optional per-chain EMA alpha override (falls back to global latency config).
    #[cfg_attr(feature = "serde_support", serde(default))]
    pub alpha: Option<f64>,
}

pub fn default_chain_strategy() -> String {
    "ordered".to_string()
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RoutingStrategy {
    Ordered,
    Fastest,
    Priority,
}

impl ChainConfig {
    /// Normalizes strategy strings (backward compatible: `round_robin` maps to Ordered).
    pub fn resolve_strategy(&self) -> RoutingStrategy {
        match self.strategy.trim().to_lowercase().as_str() {
            "fastest" | "latency" => RoutingStrategy::Fastest,
            "priority" => RoutingStrategy::Priority,
            // "", "ordered", "sequential", "round_robin", anything unknown -> safe default
            _ => RoutingStrategy::Ordered,
        }
    }

    /// Priority of a member in `priority` mode (lower = first). Defaults to 100.
    pub fn member_priority(&self, member_id: &str) -> u32 {
        self.weights.get(member_id).copied().unwrap_or(100)
    }

    /// Effective EMA alpha: per-chain override, else global config.
    pub fn effective_alpha(&self, global_alpha: f64) -> f64 {
        self.alpha.unwrap_or(global_alpha).clamp(0.01, 1.0)
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ResolvedCandidate {
    pub provider: ProviderConfig,
    pub target_model: String,
    pub member_id: String,
}

pub struct ModelResolver;

impl ModelResolver {
    /// Resolves a requested model name into an ordered sequence of candidates.
    /// Handles:
    /// 1. Fallback Chains (alias matches a chain definition) with strategy-aware ordering
    /// 2. Explicit provider notation (`provider/model`)
    /// 3. Direct model match or fallback to primary provider
    ///
    /// Open circuits are always demoted to the tail regardless of strategy.
    pub fn resolve_candidates(
        requested_model: &str,
        providers: &[ProviderConfig],
        chains: &[ChainConfig],
        circuit_registry: &CircuitBreakerRegistry,
        latency: &LatencyTracker,
    ) -> Vec<ResolvedCandidate> {
        let trimmed = requested_model.trim();
        if trimmed.is_empty() {
            return Vec::new();
        }

        // 1. Check if the requested model is a Chain alias
        if let Some(chain) = chains.iter().find(|c| c.alias == trimmed) {
            let mut candidates = Vec::new();
            for member in &chain.members {
                if let Some((pid, mname)) = member.split_once('/') {
                    if let Some(p) = providers.iter().find(|prov| prov.id == pid) {
                        candidates.push(ResolvedCandidate {
                            provider: p.clone(),
                            target_model: mname.to_string(),
                            member_id: member.clone(),
                        });
                    }
                }
            }

            // Partition by Circuit Breaker status:
            // Closed/HalfOpen candidates first, Open candidates demoted to the tail.
            let mut active = Vec::new();
            let mut circuit_open = Vec::new();

            for cand in candidates {
                let status = circuit_registry.get_status(&cand.provider.id);
                if status == CircuitStatus::Open {
                    circuit_open.push(cand);
                } else {
                    active.push(cand);
                }
            }

            // Strategy-aware ordering within the active candidates.
            match chain.resolve_strategy() {
                RoutingStrategy::Ordered => {
                    // Keep config order as-is.
                }
                RoutingStrategy::Fastest => {
                    // Stable sort: unmeasured candidates (samples < exploration_min)
                    // get a fair exploratory slot first (in chain order) so they can
                    // acquire real measurements; then measured candidates sorted by
                    // ascending EMA latency. Stability preserves chain order on ties.
                    active.sort_by_key(|cand| {
                        let measured = latency.is_measured(&cand.provider.id);
                        let ema = latency
                            .get(&cand.provider.id)
                            .map(|(ema, _)| ema)
                            .unwrap_or(f64::INFINITY);
                        // Unmeasured (false < true) get fair exploratory slots first,
                        // then measured candidates by ascending EMA latency.
                        (measured, (ema * 1000.0) as u64)
                    });
                }
                RoutingStrategy::Priority => {
                    // Sort by explicit priority (lower = first); ties broken by
                    // EMA latency, then by original chain order (stable sort).
                    active.sort_by_key(|cand| {
                        let priority = chain.member_priority(&cand.member_id);
                        let ema = latency
                            .get(&cand.provider.id)
                            .map(|(ema, _)| ema)
                            .unwrap_or(f64::INFINITY);
                        (priority, (ema * 1000.0) as u64)
                    });
                }
            }

            active.extend(circuit_open);
            return active;
        }

        // 2. Explicit provider notation: "provider_id/model_name"
        if let Some((pid, mname)) = trimmed.split_once('/') {
            if let Some(p) = providers.iter().find(|prov| prov.id == pid) {
                return vec![ResolvedCandidate {
                    provider: p.clone(),
                    target_model: mname.to_string(),
                    member_id: trimmed.to_string(),
                }];
            }
        }

        // 3. Fallback: match first provider or single provider
        if let Some(p) = providers.first() {
            return vec![ResolvedCandidate {
                provider: p.clone(),
                target_model: trimmed.to_string(),
                member_id: format!("{}/{}", p.id, trimmed),
            }];
        }

        Vec::new()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::circuit_breaker::CircuitBreakerConfig;
    use crate::latency::LatencyConfig;

    fn sample_providers() -> Vec<ProviderConfig> {
        vec![
            ProviderConfig {
                id: "openai".to_string(),
                name: "OpenAI".to_string(),
                base_url: "https://api.openai.com/v1".to_string(),
                api_key: "sk-openai".to_string(),
                api_keys: vec!["sk-openai-backup1".to_string(), "sk-openai-backup2".to_string()],
                api_type: "openai".to_string(),
                auth_style: "bearer".to_string(),
            },
            ProviderConfig {
                id: "deepseek".to_string(),
                name: "DeepSeek".to_string(),
                base_url: "https://api.deepseek.com/v1".to_string(),
                api_key: "sk-deepseek".to_string(),
                api_keys: vec![],
                api_type: "openai".to_string(),
                auth_style: "bearer".to_string(),
            },
            ProviderConfig {
                id: "manus1".to_string(),
                name: "Manus AI".to_string(),
                base_url: "https://api.manus.ai".to_string(),
                api_key: "sk-manus".to_string(),
                api_keys: vec![],
                api_type: "manus".to_string(),
                auth_style: "api_key".to_string(),
            },
        ]
    }

    fn sample_chains() -> Vec<ChainConfig> {
        vec![ChainConfig {
            alias: "smart".to_string(),
            members: vec![
                "openai/gpt-4o".to_string(),
                "deepseek/deepseek-chat".to_string(),
                "manus1/manus-1.6".to_string(),
            ],
            strategy: "ordered".to_string(),
            weights: HashMap::new(),
            alpha: None,
        }]
    }

    #[test]
    fn test_provider_key_merging() {
        let p = ProviderConfig {
            id: "test".to_string(),
            name: "Test".to_string(),
            base_url: "https://api.test.com".to_string(),
            api_key: "k1".to_string(),
            api_keys: vec!["k2".to_string(), "k1".to_string(), "".to_string(), "k3".to_string()],
            api_type: "openai".to_string(),
            auth_style: "bearer".to_string(),
        };

        let keys = p.all_keys();
        assert_eq!(keys.len(), 3);
        assert_eq!(keys[0], "k1");
        assert_eq!(keys[1], "k2");
        assert_eq!(keys[2], "k3");
        assert_eq!(p.primary_key(), "k1");
    }

    #[test]
    fn test_strategy_normalization_backward_compatible() {
        let mut chain = sample_chains().remove(0);

        chain.strategy = "round_robin".to_string();
        assert_eq!(chain.resolve_strategy(), RoutingStrategy::Ordered);

        chain.strategy = "sequential".to_string();
        assert_eq!(chain.resolve_strategy(), RoutingStrategy::Ordered);

        chain.strategy = "".to_string();
        assert_eq!(chain.resolve_strategy(), RoutingStrategy::Ordered);

        chain.strategy = "fastest".to_string();
        assert_eq!(chain.resolve_strategy(), RoutingStrategy::Fastest);

        chain.strategy = "latency".to_string();
        assert_eq!(chain.resolve_strategy(), RoutingStrategy::Fastest);

        chain.strategy = "priority".to_string();
        assert_eq!(chain.resolve_strategy(), RoutingStrategy::Priority);

        chain.strategy = "something-unknown".to_string();
        assert_eq!(chain.resolve_strategy(), RoutingStrategy::Ordered);
    }

    #[test]
    fn test_resolve_direct_provider() {
        let providers = sample_providers();
        let chains = sample_chains();
        let registry = CircuitBreakerRegistry::new(CircuitBreakerConfig::default());
        let latency = LatencyTracker::new(LatencyConfig::default());

        let candidates = ModelResolver::resolve_candidates("deepseek/deepseek-chat", &providers, &chains, &registry, &latency);
        assert_eq!(candidates.len(), 1);
        assert_eq!(candidates[0].provider.id, "deepseek");
        assert_eq!(candidates[0].target_model, "deepseek-chat");
    }

    #[test]
    fn test_resolve_chain_fallback_order() {
        let providers = sample_providers();
        let chains = sample_chains();
        let registry = CircuitBreakerRegistry::new(CircuitBreakerConfig::default());
        let latency = LatencyTracker::new(LatencyConfig::default());

        let candidates = ModelResolver::resolve_candidates("smart", &providers, &chains, &registry, &latency);
        assert_eq!(candidates.len(), 3);
        assert_eq!(candidates[0].provider.id, "openai");
        assert_eq!(candidates[1].provider.id, "deepseek");
        assert_eq!(candidates[2].provider.id, "manus1");
    }

    #[test]
    fn test_resolve_chain_skips_open_circuits_to_tail() {
        let providers = sample_providers();
        let chains = sample_chains();
        let registry = CircuitBreakerRegistry::new(CircuitBreakerConfig {
            failure_threshold: 1,
            recovery_timeout_secs: 60,
            half_open_probes: 1,
        });
        let latency = LatencyTracker::new(LatencyConfig::default());

        registry.record_failure("openai");
        assert_eq!(registry.get_status("openai"), CircuitStatus::Open);

        let candidates = ModelResolver::resolve_candidates("smart", &providers, &chains, &registry, &latency);
        assert_eq!(candidates.len(), 3);
        assert_eq!(candidates[0].provider.id, "deepseek");
        assert_eq!(candidates[1].provider.id, "manus1");
        assert_eq!(candidates[2].provider.id, "openai");
    }

    #[test]
    fn test_fastest_strategy_prefers_lowest_ema_after_exploration() {
        let providers = sample_providers();
        let registry = CircuitBreakerRegistry::new(CircuitBreakerConfig::default());

        // All three providers fully measured
        let tracker = LatencyTracker::new(LatencyConfig {
            alpha: 0.3,
            exploration_min_samples: 1,
        });
        tracker.record_success("openai", 500);
        tracker.record_success("deepseek", 80);
        tracker.record_success("manus1", 300);

        let chains = vec![ChainConfig {
            alias: "fast".to_string(),
            members: vec![
                "openai/gpt-4o".to_string(),
                "deepseek/deepseek-chat".to_string(),
                "manus1/manus-1.6".to_string(),
            ],
            strategy: "fastest".to_string(),
            weights: HashMap::new(),
            alpha: None,
        }];

        let candidates = ModelResolver::resolve_candidates("fast", &providers, &chains, &registry, &tracker);
        assert_eq!(candidates.len(), 3);
        // deepseek (80ms) first, then manus1 (300ms), then openai (500ms)
        assert_eq!(candidates[0].provider.id, "deepseek");
        assert_eq!(candidates[1].provider.id, "manus1");
        assert_eq!(candidates[2].provider.id, "openai");
    }

    #[test]
    fn test_fastest_strategy_gives_unmeasured_fair_exploration_first() {
        let providers = sample_providers();
        let registry = CircuitBreakerRegistry::new(CircuitBreakerConfig::default());

        // openai is measured and fast; deepseek/manus1 have NO samples
        let tracker = LatencyTracker::new(LatencyConfig {
            alpha: 0.3,
            exploration_min_samples: 3,
        });
        tracker.record_success("openai", 50);
        tracker.record_success("openai", 50);
        tracker.record_success("openai", 50);

        let chains = vec![ChainConfig {
            alias: "fast".to_string(),
            members: vec![
                "openai/gpt-4o".to_string(),
                "deepseek/deepseek-chat".to_string(),
                "manus1/manus-1.6".to_string(),
            ],
            strategy: "fastest".to_string(),
            weights: HashMap::new(),
            alpha: None,
        }];

        let candidates = ModelResolver::resolve_candidates("fast", &providers, &chains, &registry, &tracker);
        assert_eq!(candidates.len(), 3);
        // Unmeasured candidates take fair exploratory slots first (chain order preserved)
        assert_eq!(candidates[0].provider.id, "deepseek");
        assert_eq!(candidates[1].provider.id, "manus1");
        assert_eq!(candidates[2].provider.id, "openai");
    }

    #[test]
    fn test_fastest_strategy_still_falls_back_when_fastest_fails_order() {
        // The resolver only reorders; the chat loop still tries candidates in
        // order on failure. This test asserts ordering remains deterministic
        // when the measured fastest provider's circuit opens.
        let providers = sample_providers();
        let registry = CircuitBreakerRegistry::new(CircuitBreakerConfig {
            failure_threshold: 1,
            recovery_timeout_secs: 60,
            half_open_probes: 1,
        });

        let tracker = LatencyTracker::new(LatencyConfig {
            alpha: 0.3,
            exploration_min_samples: 1,
        });
        tracker.record_success("deepseek", 80);
        tracker.record_success("openai", 500);
        tracker.record_success("manus1", 300);

        // deepseek is fastest, but its circuit is OPEN -> demoted to tail
        registry.record_failure("deepseek");
        assert_eq!(registry.get_status("deepseek"), CircuitStatus::Open);

        let chains = vec![ChainConfig {
            alias: "fast".to_string(),
            members: vec![
                "openai/gpt-4o".to_string(),
                "deepseek/deepseek-chat".to_string(),
                "manus1/manus-1.6".to_string(),
            ],
            strategy: "fastest".to_string(),
            weights: HashMap::new(),
            alpha: None,
        }];

        let candidates = ModelResolver::resolve_candidates("fast", &providers, &chains, &registry, &tracker);
        assert_eq!(candidates.len(), 3);
        // openai (500ms) first among active, manus1 (300ms) second, deepseek demoted
        assert_eq!(candidates[0].provider.id, "manus1");
        assert_eq!(candidates[1].provider.id, "openai");
        assert_eq!(candidates[2].provider.id, "deepseek");
    }

    #[test]
    fn test_priority_strategy_orders_by_weights_then_ema() {
        let providers = sample_providers();
        let registry = CircuitBreakerRegistry::new(CircuitBreakerConfig::default());

        let tracker = LatencyTracker::new(LatencyConfig {
            alpha: 0.3,
            exploration_min_samples: 1,
        });
        tracker.record_success("openai", 100);
        tracker.record_success("deepseek", 50);
        tracker.record_success("manus1", 20);

        let mut weights = HashMap::new();
        weights.insert("openai/gpt-4o".to_string(), 1u32);
        weights.insert("deepseek/deepseek-chat".to_string(), 2u32);
        // manus1 unlisted -> default 100

        let chains = vec![ChainConfig {
            alias: "prio".to_string(),
            members: vec![
                "manus1/manus-1.6".to_string(),
                "deepseek/deepseek-chat".to_string(),
                "openai/gpt-4o".to_string(),
            ],
            strategy: "priority".to_string(),
            weights,
            alpha: None,
        }];

        let candidates = ModelResolver::resolve_candidates("prio", &providers, &chains, &registry, &tracker);
        assert_eq!(candidates.len(), 3);
        // Priority 1 (openai) first, priority 2 (deepseek) second, default 100 (manus1) last
        assert_eq!(candidates[0].provider.id, "openai");
        assert_eq!(candidates[1].provider.id, "deepseek");
        assert_eq!(candidates[2].provider.id, "manus1");
    }

    #[test]
    fn test_per_chain_alpha_override() {
        let chain = ChainConfig {
            alias: "t".to_string(),
            members: vec![],
            strategy: "ordered".to_string(),
            weights: HashMap::new(),
            alpha: Some(0.8),
        };
        assert!((chain.effective_alpha(0.3) - 0.8).abs() < 1e-9);

        let chain_no_override = ChainConfig {
            alias: "t".to_string(),
            members: vec![],
            strategy: "ordered".to_string(),
            weights: HashMap::new(),
            alpha: None,
        };
        assert!((chain_no_override.effective_alpha(0.3) - 0.3).abs() < 1e-9);
    }
}
