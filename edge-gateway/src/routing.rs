use std::collections::HashMap;

use crate::circuit_breaker::{CircuitBreakerRegistry, CircuitStatus};
use crate::key_rotation::normalize_keys;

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
    #[cfg_attr(feature = "serde_support", serde(default = "default_chain_strategy"))]
    pub strategy: String,
    #[cfg_attr(feature = "serde_support", serde(default))]
    pub weights: HashMap<String, u32>,
}

pub fn default_chain_strategy() -> String {
    "round_robin".to_string()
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
    /// 1. Fallback Chains (alias matches a chain definition)
    /// 2. Explicit provider notation (`provider/model`)
    /// 3. Direct model match or fallback to primary provider
    pub fn resolve_candidates(
        requested_model: &str,
        providers: &[ProviderConfig],
        chains: &[ChainConfig],
        circuit_registry: &CircuitBreakerRegistry,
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

            // Filter/order candidates according to Circuit Breakers:
            // Closed and HalfOpen candidates come first, Open candidates are moved to the tail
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
            strategy: "round_robin".to_string(),
            weights: HashMap::new(),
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
    fn test_resolve_direct_provider() {
        let providers = sample_providers();
        let chains = sample_chains();
        let registry = CircuitBreakerRegistry::new(CircuitBreakerConfig::default());

        let candidates = ModelResolver::resolve_candidates("deepseek/deepseek-chat", &providers, &chains, &registry);
        assert_eq!(candidates.len(), 1);
        assert_eq!(candidates[0].provider.id, "deepseek");
        assert_eq!(candidates[0].target_model, "deepseek-chat");
    }

    #[test]
    fn test_resolve_chain_fallback_order() {
        let providers = sample_providers();
        let chains = sample_chains();
        let registry = CircuitBreakerRegistry::new(CircuitBreakerConfig::default());

        let candidates = ModelResolver::resolve_candidates("smart", &providers, &chains, &registry);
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

        // Fail openai so its circuit opens
        registry.record_failure("openai");
        assert_eq!(registry.get_status("openai"), CircuitStatus::Open);

        let candidates = ModelResolver::resolve_candidates("smart", &providers, &chains, &registry);
        assert_eq!(candidates.len(), 3);
        assert_eq!(candidates[0].provider.id, "deepseek");
        assert_eq!(candidates[1].provider.id, "manus1");
        assert_eq!(candidates[2].provider.id, "openai");
    }
}
