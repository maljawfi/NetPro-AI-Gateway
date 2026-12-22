// SPDX-License-Identifier: MIT
// Copyright (c) 2026 NetPro AI Gateway contributors
/**
 * NetPro AI Gateway — لوحة التحكم الرئيسية (Next.js App Router / Client Component).
 * تحتوي على جميع تبويبات الإدارة: النظرة العامة، المزودون، الموديلات، السلاسل،
 * Playground، الموثوقية/القواطع، الكاش، الاستهلاك، السجلات، الأمان، الإعدادات،
 * الدردشة، المشاريع، والمستخدمون. جميع الطلبات تمر عبر `gatewayFetch` الذي
 * يدعم كلاً من وضع الويب (rewrites) ووضع سطح المكتب (Tauri sidecar).
 */
"use client";

import React, { useCallback, useEffect, useState, useRef } from "react";
import PromptPresets from "./prompt-presets";
import { gatewayFetch } from "./gateway-transport";
import DesktopStatusPanel from "./desktop-status";
import {
  Activity,
  Cpu,
  Layers,
  Key,
  Plus,
  RefreshCw,
  Trash2,
  CheckCircle2,
  XCircle,
  AlertTriangle,
  ShieldCheck,
  Send,
  Zap,
  RotateCcw,
  GitBranch,
  Timer,
  ServerOff,
  Flame,
  HelpCircle,
  KeyRound,
  Database,
  Gauge,
  Server,
  Eye,
  EyeOff,
  FlaskConical,
  Pencil,
  X,
  ScrollText,
  FileDown,
  FileUp,
  Copy,
  MessageSquare,
  User,
  Bot,
  ArrowUp,
  ArrowDown,
  Sparkles,
  Wrench,
  Swords,
} from "lucide-react";

interface KeySnapshot {
  index: number;
  maskedKey: string;
  state: "active" | "cooldown";
  usageCount: number;
  cooldownSecsRemaining: number;
}

interface Provider {
  id: string;
  name: string;
  baseUrl: string;
  apiType: string;
  authStyle: string;
  apiKeyMasked: string;
  apiKeys?: string[];
  keysCount?: number;
  keysStatus?: KeySnapshot[];
  modelsCount: number;
  modelsSample: string[];
  health?: {
    status: string;
    succ: number;
    fail: number;
  };
  circuitState?: "closed" | "open" | "half_open";
}

interface CircuitSnapshot {
  providerId: string;
  state: "closed" | "open" | "half_open";
  consecutiveFailures: number;
  openedAtSecsAgo?: number | null;
  halfOpenProbesTried: number;
}

interface CircuitConfig {
  failureThreshold: number;
  recoveryTimeoutSecs: number;
  halfOpenProbes: number;
}

interface HiddenModel {
  id: string;
  owned_by?: string;
  hidden: boolean;
  providerHealth?: string;
}

interface PlaygroundModel {
  id: string;
  label: string;
  provider: string;
  health: string;
}

interface ProviderTestResult {
  ok: boolean;
  step?: string;
  error?: string;
  modelsCount?: number;
  reply?: string;
  httpStatus?: number;
}

interface LogEntry {
  ts: number;
  type?: string;
  provider?: string;
  model?: string;
  status?: number;
  latencyMs?: number;
  ok?: boolean;
  stream?: boolean;
  chain?: string | null;
  error?: string;
  tokensIn?: number;
  tokensOut?: number;
}

interface UsageBucket {
  calls: number;
  tokensIn: number;
  tokensOut: number;
  cost: number;
  errors: number;
  stream?: number;
}

interface UsageSummary {
  total: { calls: number; tokensIn: number; tokensOut: number; cost: number; errors: number };
  perModel: Record<string, UsageBucket>;
  perProvider: Record<string, UsageBucket>;
  events: Array<{
    ts: number;
    provider: string;
    model: string;
    tokensIn: number;
    tokensOut: number;
    cost: number;
    latencyMs: number;
    ok: boolean;
    stream: boolean;
  }>;
}

interface ChatMessage {
  role: "user" | "assistant";
  content: string;
  ts: number;
  tokensIn?: number;
  tokensOut?: number;
  error?: boolean;
}

interface Conversation {
  id: string;
  title: string;
  model: string;
  messages: ChatMessage[];
  createdAt: number;
}

interface SecurityConfig {
  adminEnabled: boolean;
  adminUsername: string;
  adminPasswordSet: boolean;
  allowlist: string[];
  rateLimitPerMin: number;
  blockCrawlers: boolean;
  trustProxyHeaders: boolean;
  activeSessions: number;
}

interface Chain {
  alias: string;
  members: string[];
  strategy?: string;
  weights?: Record<string, number>;
  membersInfo?: Array<{ id: string; health?: { status: string } }>;
}

interface GatewayInfo {
  baseUrl: string;
  apiKeyMasked: string;
  authEnabled: boolean;
  providersCount: number;
  modelsCount: number;
  chainsCount?: number;
  rateLimitEnabled?: boolean;
  cacheEnabled?: boolean;
  version: string;
  port?: number;
  gatewayPort?: number;
  frontendPort?: number;
}

interface MemoryItem {
  id: string;
  text: string;
  category: string;
  enabled: boolean;
  createdAt: number;
}

interface CacheStats {
  enabled: boolean;
  hits: number;
  misses: number;
  entriesCount: number;
  maxEntries: number;
  ttlSecs: number;
}

export default function Dashboard() {
  const [info, setInfo] = useState<GatewayInfo | null>(null);
  const [providers, setProviders] = useState<Provider[]>([]);
  const [chains, setChains] = useState<Chain[]>([]);
  const [circuits, setCircuits] = useState<CircuitSnapshot[]>([]);
  const [cacheStats, setCacheStats] = useState<CacheStats | null>(null);
  const [cacheSupported, setCacheSupported] = useState<boolean | null>(null);
  const [clearingCache, setClearingCache] = useState(false);
  const [telemetry, setTelemetry] = useState<{
    summary: {
      totalRequests: number;
      successRequests: number;
      failedRequests: number;
      totalLatencyMs: number;
      totalTokens: number;
      cacheHits: number;
      cacheMisses: number;
    };
    recentRequests: Array<{
      timestamp: number;
      path: string;
      requestedModel: string;
      resolvedProvider: string;
      resolvedModel: string;
      maskedKey: string;
      cacheStatus: string;
      statusCode: number;
      latencyMs: number;
      totalTokens: number;
    }>;
    latencyTracking?: {
      alpha: number;
      explorationMinSamples: number;
      providers: Array<{
        providerId: string;
        emaLatencyMs: number;
        samples: number;
        lastLatencyMs: number;
      }>;
    };
  } | null>(null);
  const [telemetrySupported, setTelemetrySupported] = useState<boolean | null>(null);
  const [resettingTelemetry, setResettingTelemetry] = useState(false);
  const [reloadingConfig, setReloadingConfig] = useState(false);
  const [portsForm, setPortsForm] = useState({ gatewayPort: "8787", frontendPort: "3000" });
  const [savingPorts, setSavingPorts] = useState(false);
  const [circuitConfig, setCircuitConfig] = useState<CircuitConfig>({
    failureThreshold: 5,
    recoveryTimeoutSecs: 30,
    halfOpenProbes: 1,
  });

  const [loading, setLoading] = useState(true);
  const [activeTab, setActiveTab] = useState<"overview" | "providers" | "circuits" | "telemetry" | "chains" | "playground" | "logs" | "security" | "memory">("overview");

  // Long-Term Memory (OpenClaw Persistent Memory)
  const [memories, setMemories] = useState<MemoryItem[]>([]);
  const [newMemoryText, setNewMemoryText] = useState("");
  const [newMemoryCategory, setNewMemoryCategory] = useState("user_pref");
  const [savingMemory, setSavingMemory] = useState(false);

  // Model Arena (مقارنة الموديلات جنباً إلى جنب - Side-by-Side Arena)
  const [arenaMode, setArenaMode] = useState(false);
  const [arenaModelB, setArenaModelB] = useState("");
  const [arenaResponseA, setArenaResponseA] = useState<{ text: string; latency?: number; tokens?: string; error?: boolean } | null>(null);
  const [arenaResponseB, setArenaResponseB] = useState<{ text: string; latency?: number; tokens?: string; error?: boolean } | null>(null);
  const [arenaTesting, setArenaTesting] = useState(false);

  // Security & access
  const [security, setSecurity] = useState<SecurityConfig | null>(null);
  const [savingSecurity, setSavingSecurity] = useState(false);
  const [newGatewayKey, setNewGatewayKey] = useState("");
  const [changingKey, setChangingKey] = useState(false);
  const [allowlistDraft, setAllowlistDraft] = useState<string | null>(null);

  // Usage (Python engine) + request logs
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [logFilter, setLogFilter] = useState("");

  // Auto-refresh state
  const [autoRefresh, setAutoRefresh] = useState(false);
  const [autoRefreshInterval, setAutoRefreshInterval] = useState(5);
  const autoRefreshTimerRef = useRef<NodeJS.Timeout | null>(null);

  // Status feedback banners
  const [actionNotice, setActionNotice] = useState<{
    type: "success" | "error" | "info";
    text: string;
  } | null>(null);

  // Resetting state indicators
  const [resettingAll, setResettingAll] = useState(false);
  const [resettingId, setResettingId] = useState<string | null>(null);
  const [resettingKeyProvId, setResettingKeyProvId] = useState<string | null>(null);

  // Per-provider testing + models visibility
  const [testingProvId, setTestingProvId] = useState<string | null>(null);
  const [provTestResults, setProvTestResults] = useState<Record<string, ProviderTestResult>>({});
  const [allModels, setAllModels] = useState<HiddenModel[]>([]);
  const [modelSearch, setModelSearch] = useState<Record<string, string>>({});
  const [circuitDraft, setCircuitDraft] = useState<CircuitConfig | null>(null);
  const [savingCircuitConfig, setSavingCircuitConfig] = useState(false);
  const [togglingModelId, setTogglingModelId] = useState<string | null>(null);
  const [playgroundModels, setPlaygroundModels] = useState<PlaygroundModel[]>([]);

  // Provider editing
  const [editingProv, setEditingProv] = useState<Provider | null>(null);
  const [savingEdit, setSavingEdit] = useState(false);
  const [editForm, setEditForm] = useState({
    name: "",
    baseUrl: "",
    apiKeyRaw: "",
    apiKeysRaw: "",
    apiType: "openai",
    authStyle: "bearer",
  });

  // Chain builder
  const [newChain, setNewChain] = useState<{ alias: string; strategy: string; members: string[] }>({
    alias: "",
    strategy: "round_robin",
    members: [],
  });
  const [chainModelPick, setChainModelPick] = useState("");
  const [savingChain, setSavingChain] = useState(false);
  const [deletingChainAlias, setDeletingChainAlias] = useState<string | null>(null);

  // New provider form (supports multiple keys - one per line)
  const [newProv, setNewProv] = useState({
    name: "",
    baseUrl: "https://api.manus.ai",
    apiKeysRaw: "", // Raw text input: one key per line
    apiType: "manus",
    authStyle: "api_key",
  });

  // Playground state
  const [selectedModel, setSelectedModel] = useState("");
  const [prompt, setPrompt] = useState("");
  const [testing, setTesting] = useState(false);
  const [streamMode, setStreamMode] = useState(true);
  const [lastDiagHeaders, setLastDiagHeaders] = useState<{
    provider?: string;
    model?: string;
    attempts?: string;
    keyMasked?: string;
    cacheStatus?: string;
  } | null>(null);

  // Multi-turn chat state (Playground conversations)
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [chatStorageReady, setChatStorageReady] = useState(false);
  const [chatSettingsReady, setChatSettingsReady] = useState(false);
  const [chatStorageError, setChatStorageError] = useState("");
  const [conversationSearch, setConversationSearch] = useState("");
  const [activeConvId, setActiveConvId] = useState<string | null>(null);
  const [systemPrompt, setSystemPrompt] = useState("");
  const [temperature, setTemperature] = useState(1.0);
  const [maxTokens, setMaxTokens] = useState(1024);
  const [showChatSettings, setShowChatSettings] = useState(false);
  const chatScrollRef = useRef<HTMLDivElement | null>(null);
  const chatAbortRef = useRef<AbortController | null>(null);

  const activeConversation = conversations.find((c) => c.id === activeConvId) || null;

  // Persist conversations + chat settings in localStorage
  useEffect(() => {
    if (typeof window === "undefined") return;
    try {
      const raw = localStorage.getItem("netpro_chat_conversations");
      if (raw) {
        const saved: unknown = JSON.parse(raw);
        if (!Array.isArray(saved) || !saved.every((c) =>
          c && typeof c.id === "string" && typeof c.title === "string" &&
          typeof c.model === "string" && Number.isFinite(c.createdAt) &&
          Array.isArray(c.messages) && c.messages.every((m: ChatMessage) =>
            m && (m.role === "user" || m.role === "assistant") &&
            typeof m.content === "string" && Number.isFinite(m.ts)))) {
          throw new Error("Invalid saved conversations");
        }
        setConversations(saved.slice(-50));
      }
      setChatStorageReady(true);
    } catch {
      setChatStorageError("تعذر تحميل سجل الدردشة. لن تتم الكتابة فوق النسخة المحفوظة في المتصفح.");
    }
    try {
      const settings = localStorage.getItem("netpro_chat_settings");
      if (settings) {
        const s = JSON.parse(settings);
        if (typeof s.systemPrompt === "string") setSystemPrompt(s.systemPrompt);
        if (Number.isFinite(s.temperature) && s.temperature >= 0 && s.temperature <= 2) setTemperature(s.temperature);
        if (Number.isInteger(s.maxTokens) && s.maxTokens >= 16 && s.maxTokens <= 32000) setMaxTokens(s.maxTokens);
        if (typeof s.streamMode === "boolean") setStreamMode(s.streamMode);
      }
      setChatSettingsReady(true);
    } catch {
      setChatStorageError("تعذر تحميل إعدادات الدردشة المحفوظة؛ لن تُستبدل تلقائيًا.");
    }
  }, []);

  useEffect(() => {
    if (!chatStorageReady) return;
    try {
      localStorage.setItem("netpro_chat_conversations", JSON.stringify(conversations.slice(-50)));
    } catch {
      setChatStorageError("تعذر حفظ المحادثات. قد تكون مساحة المتصفح ممتلئة؛ صدّر المحادثة للاحتفاظ بها.");
    }
  }, [conversations, chatStorageReady]);

  useEffect(() => {
    if (!chatSettingsReady) return;
    try {
      localStorage.setItem(
        "netpro_chat_settings",
        JSON.stringify({ systemPrompt, temperature, maxTokens, streamMode })
      );
    } catch {}
  }, [systemPrompt, temperature, maxTokens, streamMode, chatSettingsReady]);

  // Auto-scroll chat to the latest message
  useEffect(() => {
    if (chatScrollRef.current) {
      chatScrollRef.current.scrollTop = chatScrollRef.current.scrollHeight;
    }
  }, [activeConversation?.messages, activeConvId, testing]);

  const [apiKey, setApiKey] = useState(() => {
    if (typeof window !== "undefined") {
      try {
        const savedKey = localStorage.getItem("netpro_gateway_key");
        if (savedKey !== null) return savedKey;
      } catch {}
    }
    return "sk-gw-strong-random-key";
  });
  const [showApiKey, setShowApiKey] = useState(false);
  const [probingAll, setProbingAll] = useState(false);
  const [providerSearch, setProviderSearch] = useState("");

  // Sync Gateway Auth Key to localStorage on change
  const handleApiKeyChange = (newKey: string) => {
    setApiKey(newKey);
    if (typeof window !== "undefined") {
      localStorage.setItem("netpro_gateway_key", newKey);
    }
  };

  const showNotice = (type: "success" | "error" | "info", text: string) => {
    setActionNotice({ type, text });
    setTimeout(() => {
      setActionNotice((prev) => (prev?.text === text ? null : prev));
    }, 4500);
  };

  // تحميل كل بيانات البوابة (المزودون، السلاسل، القواطع، الكاش، القياس، المنافذ)
  // وتحديث الحالة، مع دعم التحديث الدوري وفق الفاصل المختار.
  const fetchGatewayData = useCallback(async () => {
    setLoading(true);
    let activeKey = apiKey;
    const headers: Record<string, string> = { Accept: "application/json" };
    if (activeKey) {
      headers["Authorization"] = `Bearer ${activeKey}`;
    }

    try {
      try {
        const infoRes = await gatewayFetch("/api/info", { headers });
        if (infoRes.ok) {
          const infoData = await infoRes.json();
          setInfo(infoData);
          // تبني المفتاح المحلي تلقائيًا إذا وُفر من المضيف المحلي
          if (infoData.localApiKey && (!activeKey || activeKey === "sk-gw-strong-random-key")) {
            activeKey = infoData.localApiKey;
            setApiKey(activeKey);
            if (typeof window !== "undefined") {
              localStorage.setItem("netpro_gateway_key", activeKey);
            }
          }
          // Sync ports form with current active values
          setPortsForm({
            gatewayPort: String(infoData.gatewayPort ?? infoData.port ?? 8787),
            frontendPort: String(infoData.frontendPort ?? 3000),
          });
        }
      } catch (err) {
        console.warn("Failed fetching /api/info:", err);
      }

      if (activeKey) {
        headers["Authorization"] = `Bearer ${activeKey}`;
      }

      try {
        const provRes = await gatewayFetch("/api/providers", { headers });
        if (provRes.ok) {
          const provData = await provRes.json();
          setProviders(provData.providers || []);
          if (provData.providers?.length > 0) {
            const first = provData.providers[0];
            setSelectedModel((current) => current || (first.modelsSample?.[0] ? `${first.id}/${first.modelsSample[0]}` : `${first.id}/default`));
          }
        }
      } catch (err) {
        console.warn("Failed fetching /api/providers:", err);
      }

      try {
        const circuitRes = await gatewayFetch("/api/circuit", { headers });
        if (circuitRes.ok) {
          const circuitData = await circuitRes.json();
          setCircuits(circuitData.providers || []);
          if (circuitData.config) {
            setCircuitConfig({
              failureThreshold: circuitData.config.failureThreshold ?? circuitData.config.failThreshold ?? 5,
              recoveryTimeoutSecs: circuitData.config.recoveryTimeoutSecs ?? circuitData.config.openSeconds ?? 30,
              halfOpenProbes: circuitData.config.halfOpenProbes ?? 1,
            });
          }
        }
      } catch (err) {
        console.warn("Failed fetching /api/circuit:", err);
      }

      try {
        const chainsRes = await gatewayFetch("/api/chains", { headers });
        if (chainsRes.ok) {
          const chainsData = await chainsRes.json();
          setChains(chainsData.chains || []);
        }
      } catch (err) {
        console.warn("Failed fetching /api/chains:", err);
      }

      // Fetch all models with hidden flags (for per-provider visibility management)
      try {
        const hiddenRes = await gatewayFetch("/api/hidden", { headers });
        if (hiddenRes.ok) {
          const hiddenData = await hiddenRes.json();
          setAllModels((hiddenData.models || []).map((m: HiddenModel) => ({
            id: m.id,
            owned_by: m.owned_by,
            hidden: !!m.hidden,
            providerHealth: m.providerHealth,
          })));
        }
      } catch (err) {
        console.warn("Failed fetching /api/hidden:", err);
      }

      // Fetch long-term memories (OpenClaw Memory)
      try {
        const memRes = await gatewayFetch("/api/memory", { headers });
        if (memRes.ok) {
          const memData = await memRes.json();
          setMemories(memData.memories || []);
        }
      } catch (err) {
        console.warn("Failed fetching /api/memory:", err);
      }

      // Fetch playground models (providers + chains) so the dropdown stays fresh
      try {
        const pgRes = await gatewayFetch("/api/playground/models", { headers });
        if (pgRes.ok) {
          const pgData = await pgRes.json();
          const models = pgData.models || [];
          setPlaygroundModels(models);
          if (models.length > 0) {
            setSelectedModel((current) => current || models[0].id);
          }
        }
      } catch (err) {
        console.warn("Failed fetching /api/playground/models:", err);
      }

      // Fetch usage summary (Python engine) — powers the telemetry tab fallback
      try {
        const usageRes = await gatewayFetch("/api/usage", { headers });
        if (usageRes.ok) {
          setUsage(await usageRes.json());
        }
      } catch (err) {
        console.warn("Failed fetching /api/usage:", err);
      }

      // Fetch recent request logs (in-memory ring on the gateway)
      try {
        const logsRes = await gatewayFetch("/api/logs?limit=200", { headers });
        if (logsRes.ok) {
          const logsData = await logsRes.json();
          setLogs(logsData.logs || []);
        }
      } catch (err) {
        console.warn("Failed fetching /api/logs:", err);
      }

      // Fetch security settings (graceful fallback)
      try {
        const secRes = await gatewayFetch("/api/security", { headers });
        if (secRes.ok) {
          setSecurity(await secRes.json());
        }
      } catch (err) {
        console.warn("Failed fetching /api/security:", err);
      }

      // 5. Fetch Cache Stats (graceful fallback for Python gateway)
      try {
        const cacheRes = await gatewayFetch("/api/cache", { headers });
        if (cacheRes.ok) {
          const cacheData = await cacheRes.json();
          setCacheStats(cacheData);
          setCacheSupported(true);
        } else if (cacheRes.status === 404) {
          setCacheStats(null);
          setCacheSupported(false);
        }
      } catch (err) {
        console.warn("Failed fetching /api/cache:", err);
        setCacheSupported(false);
      }

      // 6. Fetch Telemetry & Recent Requests (graceful fallback)
      try {
        const telemetryRes = await gatewayFetch("/api/telemetry", { headers });
        if (telemetryRes.ok) {
          const telemetryData = await telemetryRes.json();
          setTelemetry(telemetryData);
          setTelemetrySupported(true);
        } else if (telemetryRes.status === 404) {
          setTelemetry(null);
          setTelemetrySupported(false);
        }
      } catch (err) {
        console.warn("Failed fetching /api/telemetry:", err);
        setTelemetrySupported(false);
      }
    } finally {
      setLoading(false);
    }
  }, [apiKey]);

  useEffect(() => {
    fetchGatewayData();
  }, [fetchGatewayData]);

  useEffect(() => {
    if (autoRefreshTimerRef.current) {
      clearInterval(autoRefreshTimerRef.current);
      autoRefreshTimerRef.current = null;
    }

    if (autoRefresh) {
      autoRefreshTimerRef.current = setInterval(() => {
        fetchGatewayData();
      }, autoRefreshInterval * 1000);
    }

    return () => {
      if (autoRefreshTimerRef.current) {
        clearInterval(autoRefreshTimerRef.current);
      }
    };
  }, [autoRefresh, autoRefreshInterval, fetchGatewayData]);

  const handleResetAllCircuits = async () => {
    if (!confirm("هل أنت متأكد من إعادة ضبط جميع قواطع الدائرة لجميع المزودين؟")) return;
    setResettingAll(true);
    try {
      const res = await gatewayFetch("/api/circuit/reset", {
        method: "POST",
        headers: {
          Accept: "application/json",
          Authorization: apiKey ? `Bearer ${apiKey}` : "",
        },
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        showNotice("success", data.message || "تمت إعادة ضبط جميع قواطع الدائرة بنجاح.");
        await fetchGatewayData();
      } else {
        showNotice("error", `فشلت إعادة الضبط: ${data.error?.message || res.statusText}`);
      }
    } catch (err: any) {
      showNotice("error", `خطأ اتصال أثناء إعادة الضبط: ${err.message}`);
    } finally {
      setResettingAll(false);
    }
  };

  const handleResetOneCircuit = async (providerId: string) => {
    setResettingId(providerId);
    try {
      const res = await gatewayFetch(`/api/circuit/${encodeURIComponent(providerId)}`, {
        method: "DELETE",
        headers: {
          Accept: "application/json",
          Authorization: apiKey ? `Bearer ${apiKey}` : "",
        },
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        showNotice("success", `تمت إعادة ضبط قاطع المزود [${providerId}] بنجاح.`);
        await fetchGatewayData();
      } else {
        showNotice("error", `فشلت إعادة ضبط [${providerId}]: ${data.error?.message || res.statusText}`);
      }
    } catch (err: any) {
      showNotice("error", `خطأ أثناء إعادة ضبط [${providerId}]: ${err.message}`);
    } finally {
      setResettingId(null);
    }
  };

  const handleResetProviderKeys = async (providerId: string) => {
    setResettingKeyProvId(providerId);
    try {
      const res = await gatewayFetch(`/api/providers/${encodeURIComponent(providerId)}/keys/reset`, {
        method: "POST",
        headers: {
          Accept: "application/json",
          Authorization: apiKey ? `Bearer ${apiKey}` : "",
        },
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        showNotice("success", `تمت إعادة ضبط دورة وتبريد مفاتيح [${providerId}] بنجاح.`);
        await fetchGatewayData();
      } else {
        showNotice("error", `فشلت إعادة ضبط المفاتيح: ${data.error?.message || res.statusText}`);
      }
    } catch (err: any) {
      showNotice("error", `خطأ اتصال: ${err.message}`);
    } finally {
      setResettingKeyProvId(null);
    }
  };

  const handleSaveCacheTtl = async (ttl: number) => {
    try {
      const res = await gatewayFetch("/api/cache/config", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
          Authorization: apiKey ? `Bearer ${apiKey}` : "",
        },
        body: JSON.stringify({ ttlSeconds: ttl }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        showNotice(
          "success",
          ttl > 0 ? `تم ضبط صلاحية الكاش على ${ttl} ثانية.` : "تم تعطيل الكاش وتفريغه."
        );
        await fetchGatewayData();
      } else {
        showNotice("error", `فشل ضبط الكاش: ${data.error?.message || res.statusText}`);
      }
    } catch (err: any) {
      showNotice("error", `خطأ أثناء ضبط الكاش: ${err.message}`);
    }
  };

  const handleSaveCircuitConfig = async () => {
    const settings = circuitDraft ?? circuitConfig;
    if (!Number.isInteger(settings.failureThreshold) || settings.failureThreshold < 1 || settings.failureThreshold > 100 ||
        !Number.isInteger(settings.recoveryTimeoutSecs) || settings.recoveryTimeoutSecs < 1 || settings.recoveryTimeoutSecs > 86400 ||
        !Number.isInteger(settings.halfOpenProbes) || settings.halfOpenProbes < 1 || settings.halfOpenProbes > 100) {
      showNotice("error", "أدخل أعدادًا صحيحة: العتبة والفحوصات بين 1 و100، والتبريد بين 1 و86400 ثانية.");
      return;
    }
    setSavingCircuitConfig(true);
    try {
      const res = await gatewayFetch("/api/circuit/config", {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${apiKey}` },
        body: JSON.stringify(settings),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error?.message || (res.status === 404 ? "المحرك الحالي لا يدعم حفظ إعدادات القواطع." : res.statusText));
      setCircuitConfig(settings);
      setCircuitDraft(null);
      showNotice("success", "تم حفظ إعدادات القواطع وتطبيقها دون تصفير حالاتها الحالية.");
    } catch (err: unknown) {
      showNotice("error", err instanceof Error ? err.message : "تعذر حفظ إعدادات القواطع.");
    } finally {
      setSavingCircuitConfig(false);
    }
  };

  const handleClearCache = async () => {
    setClearingCache(true);
    try {
      const res = await gatewayFetch("/api/cache/clear", {
        method: "POST",
        headers: {
          Accept: "application/json",
          Authorization: apiKey ? `Bearer ${apiKey}` : "",
        },
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        showNotice("success", data.message || "تم تفريغ ذاكرة التخزين المؤقت للاستجابات بنجاح.");
        await fetchGatewayData();
      } else if (res.status === 404) {
        showNotice("info", "إدارة الكاش غير مفعّلة في محرك البوابة الحالي (Python).");
        setCacheSupported(false);
      } else {
        showNotice("error", `فشل تفريغ الكاش: ${data.error?.message || res.statusText}`);
      }
    } catch (err: any) {
      showNotice("error", `خطأ أثناء تفريغ الكاش: ${err.message}`);
    } finally {
      setClearingCache(false);
    }
  };

  const handleReloadConfig = async () => {
    setReloadingConfig(true);
    try {
      const res = await gatewayFetch("/api/config/reload", {
        method: "POST",
        headers: {
          Accept: "application/json",
          Authorization: apiKey ? `Bearer ${apiKey}` : "",
        },
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        const warns = Array.isArray(data.warnings) && data.warnings.length > 0
          ? ` (تحذيرات: ${data.warnings.join("، ")})`
          : "";
        showNotice(
          "success",
          `${data.message || "تمت إعادة تحميل الإعدادات بنجاح."} — مزودون: ${data.providersCount ?? "?"}، سلاسل: ${data.chainsCount ?? "?"}${warns}`
        );
        await fetchGatewayData();
      } else if (res.status === 404) {
        showNotice("info", "إعادة تحميل الإعدادات الحية غير مدعومة في محرك Python (يتطلب محرك Rust).");
      } else {
        showNotice(
          "error",
          `فشل التحقق من الإعدادات: ${data.error?.message || res.statusText} — الإعدادات النشطة لم تتغير.`
        );
      }
    } catch (err: any) {
      showNotice("error", `خطأ أثناء إعادة تحميل الإعدادات: ${err.message}`);
    } finally {
      setReloadingConfig(false);
    }
  };

  const handleSavePorts = async () => {
    const gwPort = Number(portsForm.gatewayPort);
    const fePort = Number(portsForm.frontendPort);

    if (!Number.isInteger(gwPort) || !Number.isInteger(fePort)) {
      showNotice("error", "يرجى إدخال أرقام منافذ صحيحة.");
      return;
    }
    if (gwPort < 1024 || gwPort > 65535 || fePort < 1024 || fePort > 65535) {
      showNotice("error", "المنافذ يجب أن تكون ضمن النطاق 1024..=65535.");
      return;
    }
    if (gwPort === fePort) {
      showNotice("error", "لا يمكن تطابق منفذ المحرك ومنفذ الواجهة على نفس القيمة.");
      return;
    }

    setSavingPorts(true);
    try {
      const res = await gatewayFetch("/api/config/ports", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
          Authorization: apiKey ? `Bearer ${apiKey}` : "",
        },
        body: JSON.stringify({ gatewayPort: gwPort, frontendPort: fePort }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        showNotice(
          "success",
          `${data.message} — المحرك: ${data.gatewayPort}، الواجهة: ${data.frontendPort}`
        );
        await fetchGatewayData();
      } else {
        showNotice("error", `فشل حفظ المنافذ: ${data.error?.message || res.statusText}`);
      }
    } catch (err: any) {
      showNotice("error", `خطأ أثناء حفظ المنافذ: ${err.message}`);
    } finally {
      setSavingPorts(false);
    }
  };

  const handleExportConfig = async () => {
    try {
      const res = await gatewayFetch("/api/export?keys=0", {
        headers: { Authorization: `Bearer ${apiKey}` },
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        showNotice("error", `فشل التصدير: ${data.error?.message || res.statusText}`);
        return;
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "gateway-config-export.json";
      a.click();
      URL.revokeObjectURL(url);
      showNotice("success", "تم تصدير الإعدادات (بدون مفاتيح API لأمان النقل).");
    } catch (err: any) {
      showNotice("error", `خطأ أثناء التصدير: ${err.message}`);
    }
  };

  const handleImportConfig = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    if (!confirm(`سيتم استيراد "${file.name}" ودمجه مع الإعدادات الحالية (المفاتيح الحالية تُحافَظ عند غيابها). متابعة؟`)) {
      e.target.value = "";
      return;
    }
    try {
      const text = await file.text();
      const res = await gatewayFetch("/api/import", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${apiKey}`,
        },
        body: text,
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        showNotice("success", "تم استيراد الإعدادات ودمجها بنجاح.");
        await fetchGatewayData();
      } else {
        showNotice("error", `فشل الاستيراد: ${data.error?.message || res.statusText}`);
      }
    } catch (err: any) {
      showNotice("error", `خطأ أثناء الاستيراد: ${err.message}`);
    } finally {
      e.target.value = "";
    }
  };

  const handleResetTelemetry = async () => {
    if (!confirm("هل أنت متأكد من مسح سجل الطلبات وتصفير جميع إحصاءات الاستهلاك؟")) return;
    setResettingTelemetry(true);
    try {
      const res = await gatewayFetch("/api/telemetry/reset", {
        method: "POST",
        headers: {
          Accept: "application/json",
          Authorization: apiKey ? `Bearer ${apiKey}` : "",
        },
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        showNotice("success", data.message || "تم مسح سجل الطلبات وإحصاءات الاستهلاك بنجاح.");
        await fetchGatewayData();
      } else if (res.status === 404) {
        // محرك Python: صرف الإحصاءات عبر نقطة /api/usage/reset
        try {
          const res2 = await gatewayFetch("/api/usage/reset", {
            method: "POST",
            headers: { Accept: "application/json", Authorization: apiKey ? `Bearer ${apiKey}` : "" },
          });
          if (res2.ok) {
            showNotice("success", "تم مسح إحصاءات الاستهلاك والتكلفة بنجاح.");
            await fetchGatewayData();
          } else {
            showNotice("info", "إحصاءات الطلبات غير مفعّلة في محرك البوابة الحالي (Python).");
            setTelemetrySupported(false);
          }
        } catch {
          showNotice("info", "إحصاءات الطلبات غير مفعّلة في محرك البوابة الحالي (Python).");
        }
      } else {
        showNotice("error", `فشل تصفير الإحصاءات: ${data.error?.message || res.statusText}`);
      }
    } catch (err: any) {
      showNotice("error", `خطأ أثناء التصفير: ${err.message}`);
    } finally {
      setResettingTelemetry(false);
    }
  };

  const handleAddProvider = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newProv.name || !newProv.baseUrl) {
      showNotice("error", "يرجى تعبئة اسم المزود وعنوان Base URL.");
      return;
    }

    // Split multiple keys by newlines or commas
    const parsedKeys = newProv.apiKeysRaw
      .split(/[\r\n,]+/)
      .map((k) => k.trim())
      .filter(Boolean);

    const primaryKey = parsedKeys[0] || "";
    const backupKeys = parsedKeys.slice(1);

    try {
      const res = await gatewayFetch("/api/providers", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${apiKey}`,
        },
        body: JSON.stringify({
          name: newProv.name,
          baseUrl: newProv.baseUrl,
          apiKey: primaryKey,
          apiKeys: backupKeys,
          apiType: newProv.apiType,
          authStyle: newProv.authStyle,
        }),
      });

      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        const newId = data.id;
        showNotice("success", `تمت إضافة المزود [${data.name || newProv.name}] مع ${parsedKeys.length || 1} مفتاح. جارٍ اختباره وجلب موديلاته...`);
        setNewProv({
          name: "",
          baseUrl: "https://api.manus.ai",
          apiKeysRaw: "",
          apiType: "manus",
          authStyle: "api_key",
        });
        await fetchGatewayData();
        // Auto-test the new provider: fetches its models (so they appear in the
        // visibility list and playground) and updates its health status.
        if (newId) {
          await handleTestProvider(newId);
        }
      } else {
        showNotice("error", `فشلت الإضافة: ${data.error?.message || res.statusText}`);
      }
    } catch (err: any) {
      showNotice("error", `خطأ اتصال: ${err.message}`);
    }
  };

  const openEditProvider = (p: Provider) => {
    setEditingProv(p);
    setEditForm({
      name: p.name,
      baseUrl: p.baseUrl,
      apiKeyRaw: "",
      apiKeysRaw: (p.apiKeys || []).join("\n"),
      apiType: p.apiType,
      authStyle: p.authStyle,
    });
  };

  const handleSaveEditProvider = async () => {
    if (!editingProv) return;
    setSavingEdit(true);
    try {
      const backupKeys = editForm.apiKeysRaw
        .split(/[\r\n,]+/)
        .map((k) => k.trim())
        .filter(Boolean);
      const payload: Record<string, unknown> = {
        name: editForm.name,
        baseUrl: editForm.baseUrl,
        apiKeys: backupKeys,
        apiType: editForm.apiType,
        authStyle: editForm.authStyle,
      };
      // المفتاح الأساسي: لا يُرسَل إن تُرك فارغًا (نُبقي الحالي)
      if (editForm.apiKeyRaw.trim()) {
        payload.apiKey = editForm.apiKeyRaw.trim();
      }
      const res = await gatewayFetch(`/api/providers/${encodeURIComponent(editingProv.id)}`, {
        method: "PUT",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${apiKey}`,
        },
        body: JSON.stringify(payload),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        showNotice("success", `تم تحديث المزود [${editingProv.name}] مع ${backupKeys.length} مفتاح احتياطي.`);
        setEditingProv(null);
        fetchGatewayData();
      } else {
        showNotice("error", `فشل تحديث المزود: ${data.error?.message || res.statusText}`);
      }
    } catch (err: any) {
      showNotice("error", `خطأ اتصال أثناء التحديث: ${err.message}`);
    } finally {
      setSavingEdit(false);
    }
  };

  const handleDeleteProvider = async (id: string) => {
    if (!confirm(`هل أنت متأكد من حذف المزود: ${id}؟`)) return;
    try {
      const res = await gatewayFetch(`/api/providers/${encodeURIComponent(id)}`, {
        method: "DELETE",
        headers: {
          Authorization: `Bearer ${apiKey}`,
        },
      });
      if (res.ok) {
        showNotice("success", `تم حذف المزود [${id}] بنجاح.`);
        fetchGatewayData();
      } else {
        const data = await res.json().catch(() => ({}));
        showNotice("error", `فشل الحذف: ${data.error?.message || res.statusText}`);
      }
    } catch (err: any) {
      showNotice("error", `خطأ اتصال: ${err.message}`);
    }
  };

  const handleProbeAllProviders = async () => {
    setProbingAll(true);
    try {
      const headers: Record<string, string> = { Accept: "application/json" };
      if (apiKey) headers["Authorization"] = `Bearer ${apiKey}`;
      const res = await gatewayFetch("/api/probe/all", { headers });
      if (res.ok) {
        showNotice("success", "تم فحص جميع المزودين بنجاح وتحديث حالاتهم.");
        await fetchGatewayData();
      } else {
        showNotice("error", "تعذر فحص المزودين.");
      }
    } catch (err: any) {
      showNotice("error", `خطأ أثناء فحص المزودين: ${err.message}`);
    } finally {
      setProbingAll(false);
    }
  };

  const handleTestProvider = async (id: string) => {
    setTestingProvId(id);
    try {
      const res = await gatewayFetch(`/api/test/${encodeURIComponent(id)}`, {
        headers: {
          Accept: "application/json",
          Authorization: `Bearer ${apiKey}`,
        },
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        const result: ProviderTestResult = {
          ok: !!data.ok,
          step: data.step,
          error: data.error,
          modelsCount: Array.isArray(data.models) ? data.models.length : 0,
          reply: data.reply,
          httpStatus: data.httpStatus,
        };
        setProvTestResults((prev) => ({ ...prev, [id]: result }));
        showNotice(
          data.ok ? "success" : "error",
          data.ok
            ? `نجح اختبار [${id}]: ${result.modelsCount} موديل — الرد: "${(data.reply || "").slice(0, 80)}"`
            : `فشل اختبار [${id}]${data.step ? ` (مرحلة: ${data.step})` : ""}: ${data.error || res.statusText}`
        );
        fetchGatewayData();
      } else {
        showNotice("error", `فشل اختبار [${id}]: ${data.error?.message || res.statusText}`);
      }
    } catch (err: any) {
      showNotice("error", `خطأ اتصال أثناء اختبار [${id}]: ${err.message}`);
    } finally {
      setTestingProvId(null);
    }
  };

  const applyHiddenModels = async (hiddenIds: string[]) => {
    const res = await gatewayFetch("/api/hidden", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
        Authorization: `Bearer ${apiKey}`,
      },
      body: JSON.stringify({ hidden: hiddenIds }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error?.message || res.statusText);
    }
    return data;
  };

  const handleToggleModelHidden = async (modelId: string) => {
    setTogglingModelId(modelId);
    try {
      const current = new Set(allModels.filter((m) => m.hidden).map((m) => m.id));
      if (current.has(modelId)) {
        current.delete(modelId);
      } else {
        current.add(modelId);
      }
      await applyHiddenModels(Array.from(current));
      // Refresh hidden list (lightweight endpoint)
      const headers = { Accept: "application/json", Authorization: `Bearer ${apiKey}` };
      const hiddenRes = await gatewayFetch("/api/hidden", { headers });
      if (hiddenRes.ok) {
        const hiddenData = await hiddenRes.json();
        setAllModels((hiddenData.models || []).map((m: HiddenModel) => ({
          id: m.id,
          owned_by: m.owned_by,
          hidden: !!m.hidden,
          providerHealth: m.providerHealth,
        })));
      }
    } catch (err: any) {
      showNotice("error", `فشل تغيير حالة ظهور الموديل: ${err.message}`);
    } finally {
      setTogglingModelId(null);
    }
  };

  const handleSetProviderModelsHidden = async (providerId: string, hide: boolean) => {
    const providerModelIds = allModels
      .filter((m) => m.id.startsWith(providerId + "/"))
      .map((m) => m.id);
    if (providerModelIds.length === 0) return;
    setTogglingModelId(`${providerId}/*`);
    try {
      const current = new Set(allModels.filter((m) => m.hidden).map((m) => m.id));
      for (const mid of providerModelIds) {
        if (hide) current.add(mid);
        else current.delete(mid);
      }
      await applyHiddenModels(Array.from(current));
      const headers = { Accept: "application/json", Authorization: `Bearer ${apiKey}` };
      const hiddenRes = await gatewayFetch("/api/hidden", { headers });
      if (hiddenRes.ok) {
        const hiddenData = await hiddenRes.json();
        setAllModels((hiddenData.models || []).map((m: HiddenModel) => ({
          id: m.id,
          owned_by: m.owned_by,
          hidden: !!m.hidden,
          providerHealth: m.providerHealth,
        })));
      }
      showNotice(
        "success",
        hide
          ? `تم إخفاء ${providerModelIds.length} موديل تابع لـ [${providerId}] من /v1/models (لن تظهر في Kilo Code).`
          : `تم إظهار ${providerModelIds.length} موديل تابع لـ [${providerId}] في /v1/models.`
      );
    } catch (err: any) {
      showNotice("error", `فشل تغيير حالة الموديلات: ${err.message}`);
    } finally {
      setTogglingModelId(null);
    }
  };

  // Refresh gateway data whenever the user switches tabs (so newly added
  // providers/models from any source appear without a manual refresh)
  const firstTabRenderRef = useRef(true);
  useEffect(() => {
    if (firstTabRenderRef.current) {
      firstTabRenderRef.current = false;
      return;
    }
    fetchGatewayData();
  }, [activeTab, fetchGatewayData]);

  // إرسال رسالة دردشة مع دعم البث الحي (SSE) وإيقاف التوليد وإرفاق مفتاح البوابة.
  const sendChatMessage = async (
    userText: string,
    history: ChatMessage[],
    opts: { newTurn: boolean }
  ) => {
    if (testing) return;
    if (!selectedModel) {
      showNotice("error", "اختر موديلًا أولًا من القائمة المنسدلة.");
      return;
    }

    // تجهيز المحادثة الحالية (تُنشأ جديدة إن لم توجد)
    const existing = conversations.find((c) => c.id === activeConvId);
    const convId = existing && existing.id ? existing.id : `chat-${Date.now()}`;
    const isNewConv = !existing;
    const title = existing?.title || (userText ? userText.slice(0, 40) : "محادثة");

    const userMsg: ChatMessage | null = opts.newTurn
      ? { role: "user", content: userText, ts: Date.now() }
      : null;
    const assistantMsg: ChatMessage = { role: "assistant", content: "", ts: Date.now() };

    const upsertConversation = (messages: ChatMessage[]) => {
      setConversations((prev) => {
        const conv: Conversation = {
          id: convId,
          title,
          model: selectedModel,
          messages,
          createdAt: existing?.createdAt ?? Date.now(),
        };
        const idx = prev.findIndex((c) => c.id === convId);
        if (idx >= 0) {
          const next = [...prev];
          next[idx] = conv;
          return next;
        }
        return [...prev, conv];
      });
    };

    upsertConversation([...history, ...(userMsg ? [userMsg] : []), assistantMsg]);
    setActiveConvId(convId);
    if (opts.newTurn) setPrompt("");
    setTesting(true);
    setLastDiagHeaders(null);

    const outboundMessages: Array<{ role: string; content: string }> = [
      ...(systemPrompt.trim() ? [{ role: "system", content: systemPrompt.trim() }] : []),
      ...history.map((m) => ({ role: m.role, content: m.content })),
      ...(opts.newTurn ? [{ role: "user", content: userText }] : []),
    ];

    const updateLastAssistant = (patch: Partial<ChatMessage> | ((prev: string) => string)) => {
      setConversations((prev) => {
        const idx = prev.findIndex((c) => c.id === convId);
        if (idx < 0) return prev;
        const conv = prev[idx];
        const msgs = [...conv.messages];
        const last = msgs[msgs.length - 1];
        if (typeof patch === "function") {
          msgs[msgs.length - 1] = { ...last, content: patch(last.content) };
        } else {
          msgs[msgs.length - 1] = { ...last, ...patch };
        }
        const next = [...prev];
        next[idx] = { ...conv, messages: msgs };
        return next;
      });
    };

    const controller = new AbortController();
    chatAbortRef.current = controller;

    try {
      const res = await gatewayFetch("/v1/chat/completions", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${apiKey}`,
        },
        body: JSON.stringify({
          model: selectedModel,
          messages: outboundMessages,
          stream: streamMode,
          temperature,
          max_tokens: maxTokens,
        }),
        signal: controller.signal,
      });

      setLastDiagHeaders({
        provider: res.headers.get("x-gateway-provider") || undefined,
        model: res.headers.get("x-gateway-model") || undefined,
        attempts: res.headers.get("x-gateway-fallback-attempts") || undefined,
        keyMasked: res.headers.get("x-gateway-key-masked") || undefined,
        cacheStatus: res.headers.get("x-gateway-cache") || undefined,
      });

      if (streamMode && res.ok && res.body) {
        const reader = res.body.getReader();
        const decoder = new TextDecoder("utf-8");
        let accumulated = "";
        let buffer = "";

        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const lines = buffer.split("\n");
          buffer = lines.pop() || "";

          for (const line of lines) {
            const trimmed = line.trim();
            if (!trimmed || !trimmed.startsWith("data:")) continue;
            const dataStr = trimmed.slice(5).trim();
            if (dataStr === "[DONE]") continue;
            try {
              const parsed = JSON.parse(dataStr);
              const delta = parsed.choices?.[0]?.delta?.content || "";
              if (delta) {
                accumulated += delta;
                updateLastAssistant(() => accumulated);
              }
            } catch {}
          }
        }
        if (!accumulated) {
          updateLastAssistant({ content: "(رد فارغ من الموديل)", error: true });
        }
      } else {
        const data = await res.json().catch(() => ({}));
        if (res.ok) {
          updateLastAssistant({
            content: data.choices?.[0]?.message?.content || JSON.stringify(data, null, 2),
            tokensIn: data.usage?.prompt_tokens,
            tokensOut: data.usage?.completion_tokens,
          });
        } else {
          updateLastAssistant({
            content: `❌ خطأ (${res.status}): ${data.error?.message || JSON.stringify(data)}`,
            error: true,
          });
        }
      }
    } catch (err: any) {
      if (err.name === "AbortError") {
        updateLastAssistant({ content: "⏹ أُوقف التوليد بواسطة المستخدم.", error: true });
      } else {
        updateLastAssistant({ content: `❌ خطأ اتصال: ${err.message}`, error: true });
      }
    } finally {
      chatAbortRef.current = null;
      setTesting(false);
      fetchGatewayData();
    }
  };

  const handleChatSend = () => {
    const text = prompt.trim();
    if (!text) return;
    sendChatMessage(text, activeConversation?.messages ?? [], { newTurn: true });
  };

  const handleRegenerate = () => {
    if (!activeConversation || testing) return;
    const msgs = activeConversation.messages;
    if (msgs.length < 2) return;
    if (msgs[msgs.length - 1].role !== "assistant" || msgs[msgs.length - 2].role !== "user") return;
    const history = msgs.slice(0, -1); // نُبقي رسالة المستخدم الأخيرة ونحذف رد المساعد
    sendChatMessage("", history, { newTurn: false });
  };

  const handleStopGeneration = () => {
    chatAbortRef.current?.abort();
  };

  const handleClearConversation = () => {
    if (!activeConversation || testing) return;
    if (!confirm("مسح كل رسائل هذه المحادثة؟")) return;
    setConversations((prev) =>
      prev.map((c) => (c.id === activeConversation.id ? { ...c, messages: [] } : c))
    );
  };

  const handleNewConversation = () => {
    if (testing) return;
    setActiveConvId(null);
    setPrompt("");
    setLastDiagHeaders(null);
  };

  const handleDeleteConversation = (id: string) => {
    if (testing) return;
    if (!confirm("حذف هذه المحادثة نهائيًا من هذا المتصفح؟")) return;
    setConversations((prev) => prev.filter((c) => c.id !== id));
    if (activeConvId === id) {
      setActiveConvId(null);
    }
  };

  const handleCopyMessage = async (content: string) => {
    try {
      await navigator.clipboard.writeText(content);
      showNotice("success", "تم نسخ الرسالة.");
    } catch {
      showNotice("error", "تعذّر النسخ من المتصفح.");
    }
  };

  const handleRenameConversation = (title: string) => {
    if (!activeConversation || testing || !title.trim()) return;
    setConversations((prev) => prev.map((c) => c.id === activeConversation.id
      ? { ...c, title: title.trim().slice(0, 120) } : c));
  };

  const handleExportConversation = () => {
    if (!activeConversation || testing) return;
    const content = [activeConversation.title, `Model: ${activeConversation.model}`, "",
      ...activeConversation.messages.flatMap((m) => [
        `${m.role === "user" ? "User" : "Assistant"} (${new Date(m.ts).toISOString()})`,
        m.content, "",
      ])].join("\n");
    const url = URL.createObjectURL(new Blob([content], { type: "text/plain;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = `conversation-${activeConversation.createdAt}.txt`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  const handleAddMemory = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newMemoryText.trim()) return;
    setSavingMemory(true);
    try {
      const headers: Record<string, string> = { "Content-Type": "application/json", Accept: "application/json" };
      if (apiKey) headers["Authorization"] = `Bearer ${apiKey}`;
      const res = await gatewayFetch("/api/memory", {
        method: "POST",
        headers,
        body: JSON.stringify({ text: newMemoryText.trim(), category: newMemoryCategory }),
      });
      if (res.ok) {
        setNewMemoryText("");
        showNotice("success", "تم حفظ الذاكرة الدائمة بنجاح — ستُحقن تلقائيًا في المحادثات.");
        await fetchGatewayData();
      } else {
        showNotice("error", "تعذر حفظ الذاكرة.");
      }
    } catch (err: any) {
      showNotice("error", `خطأ: ${err.message}`);
    } finally {
      setSavingMemory(false);
    }
  };

  const handleToggleMemory = async (id: string) => {
    try {
      const headers: Record<string, string> = { "Content-Type": "application/json", Accept: "application/json" };
      if (apiKey) headers["Authorization"] = `Bearer ${apiKey}`;
      const res = await gatewayFetch("/api/memory/toggle", {
        method: "POST",
        headers,
        body: JSON.stringify({ id }),
      });
      if (res.ok) {
        await fetchGatewayData();
      }
    } catch (err: any) {
      showNotice("error", `خطأ: ${err.message}`);
    }
  };

  const handleDeleteMemory = async (id: string) => {
    try {
      const headers: Record<string, string> = { "Content-Type": "application/json", Accept: "application/json" };
      if (apiKey) headers["Authorization"] = `Bearer ${apiKey}`;
      const res = await gatewayFetch("/api/memory/delete", {
        method: "POST",
        headers,
        body: JSON.stringify({ id }),
      });
      if (res.ok) {
        showNotice("success", "تم حذف بند الذاكرة.");
        await fetchGatewayData();
      }
    } catch (err: any) {
      showNotice("error", `خطأ: ${err.message}`);
    }
  };

  const handleArenaSend = async () => {
    const text = prompt.trim();
    if (!text || arenaTesting) return;
    if (!selectedModel || !arenaModelB) {
      showNotice("error", "اختر الموديل الأول والموديل الثاني للمقارنة.");
      return;
    }
    setArenaTesting(true);
    setArenaResponseA(null);
    setArenaResponseB(null);

    const runModel = async (modelName: string) => {
      const t0 = performance.now();
      try {
        const headers: Record<string, string> = { "Content-Type": "application/json" };
        if (apiKey) headers["Authorization"] = `Bearer ${apiKey}`;
        const res = await gatewayFetch("/v1/chat/completions", {
          method: "POST",
          headers,
          body: JSON.stringify({
            model: modelName,
            messages: [
              ...(systemPrompt.trim() ? [{ role: "system", content: systemPrompt.trim() }] : []),
              { role: "user", content: text },
            ],
            stream: false,
            temperature,
            max_tokens: maxTokens,
          }),
        });
        const elapsed = Math.round(performance.now() - t0);
        const data = await res.json().catch(() => ({}));
        if (res.ok) {
          return {
            text: data.choices?.[0]?.message?.content || "(رد فارغ)",
            latency: elapsed,
            tokens: data.usage ? `${data.usage.prompt_tokens} in / ${data.usage.completion_tokens} out` : undefined,
          };
        } else {
          return {
            text: `❌ خطأ (${res.status}): ${data.error?.message || "فشل الاستجابة"}`,
            latency: elapsed,
            error: true,
          };
        }
      } catch (err: any) {
        return { text: `❌ خطأ اتصال: ${err.message}`, latency: Math.round(performance.now() - t0), error: true };
      }
    };

    const [resA, resB] = await Promise.all([runModel(selectedModel), runModel(arenaModelB)]);
    setArenaResponseA(resA);
    setArenaResponseB(resB);
    setArenaTesting(false);
  };

  const handleAddChain = async () => {
    if (!newChain.alias.trim()) {
      showNotice("error", "أدخل اسمًا مستعارًا (Alias) للسلسلة.");
      return;
    }
    if (newChain.members.length === 0) {
      showNotice("error", "أضف عضوًا واحدًا على الأقل للسلسلة.");
      return;
    }
    setSavingChain(true);
    try {
      const res = await gatewayFetch("/api/chains", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${apiKey}`,
        },
        body: JSON.stringify({
          alias: newChain.alias.trim(),
          members: newChain.members,
          strategy: newChain.strategy,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        showNotice(
          "success",
          `تم إنشاء السلسلة [${newChain.alias.trim()}] بـ ${newChain.members.length} عضو — استدعِها من Kilo Code باسم السلسلة مباشرة.`
        );
        setNewChain({ alias: "", strategy: "round_robin", members: [] });
        setChainModelPick("");
        fetchGatewayData();
      } else {
        showNotice("error", `فشل إنشاء السلسلة: ${data.error?.message || res.statusText}`);
      }
    } catch (err: any) {
      showNotice("error", `خطأ اتصال: ${err.message}`);
    } finally {
      setSavingChain(false);
    }
  };

  const handleDeleteChain = async (alias: string) => {
    if (!confirm(`حذف السلسلة [${alias}]؟ لن تتأثر المزودون والموديلات نفسها.`)) return;
    setDeletingChainAlias(alias);
    try {
      const res = await gatewayFetch(`/api/chains/${encodeURIComponent(alias)}`, {
        method: "DELETE",
        headers: { Authorization: `Bearer ${apiKey}` },
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        showNotice("success", `تم حذف السلسلة [${alias}].`);
        fetchGatewayData();
      } else {
        showNotice("error", `فشل حذف السلسلة: ${data.error?.message || res.statusText}`);
      }
    } catch (err: any) {
      showNotice("error", `خطأ اتصال: ${err.message}`);
    } finally {
      setDeletingChainAlias(null);
    }
  };

  const moveChainMember = (index: number, dir: -1 | 1) => {
    setNewChain((prev) => {
      const members = [...prev.members];
      const target = index + dir;
      if (target < 0 || target >= members.length) return prev;
      [members[index], members[target]] = [members[target], members[index]];
      return { ...prev, members };
    });
  };

  const removeChainMember = (index: number) => {
    setNewChain((prev) => ({ ...prev, members: prev.members.filter((_, i) => i !== index) }));
  };

  const addChainMember = () => {
    const mid = chainModelPick.trim();
    if (!mid) return;
    if (newChain.members.includes(mid)) {
      showNotice("info", "هذا الموديل مضاف للسلسلة بالفعل.");
      return;
    }
    setNewChain((prev) => ({ ...prev, members: [...prev.members, mid] }));
    setChainModelPick("");
  };

  const handleSaveSecurity = async (updates: Record<string, unknown>, successMsg: string) => {
    setSavingSecurity(true);
    try {
      const res = await gatewayFetch("/api/security", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
          Authorization: `Bearer ${apiKey}`,
        },
        body: JSON.stringify(updates),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        showNotice("success", successMsg);
        // إعادة جلب الإعدادات
        const secRes = await gatewayFetch("/api/security", {
          headers: { Accept: "application/json", Authorization: `Bearer ${apiKey}` },
        });
        if (secRes.ok) setSecurity(await secRes.json());
      } else {
        showNotice("error", `فشل الحفظ: ${data.error?.message || res.statusText}`);
      }
    } catch (err: any) {
      showNotice("error", `خطأ اتصال: ${err.message}`);
    } finally {
      setSavingSecurity(false);
    }
  };

  const handleChangeGatewayKey = async () => {
    const newKey = newGatewayKey.trim();
    if (!newKey) {
      showNotice("error", "أدخل المفتاح الجديد أولًا.");
      return;
    }
    if (!confirm("تغيير مفتاح البوابة؟ يجب تحديثه في كل العملاء المتصلين (Kilo Code وأي أداة أخرى) بعد الحفظ.")) {
      return;
    }
    setChangingKey(true);
    try {
      const res = await gatewayFetch("/api/auth", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
          Authorization: `Bearer ${apiKey}`,
        },
        body: JSON.stringify({ gatewayApiKey: newKey, currentKey: apiKey }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        handleApiKeyChange(newKey);
        setNewGatewayKey("");
        showNotice(
          "success",
          "تم تغيير مفتاح البوابة — الواجهة تستخدمه الآن. حدّثه في Kilo Code وبقية العملاء."
        );
      } else {
        showNotice("error", `فشل تغيير المفتاح: ${data.error?.message || res.statusText}`);
      }
    } catch (err: any) {
      showNotice("error", `خطأ اتصال: ${err.message}`);
    } finally {
      setChangingKey(false);
    }
  };

  const getCircuitBadge = (state?: "closed" | "open" | "half_open") => {
    switch (state) {
      case "closed":
        return {
          label: "مغلق (سليم)",
          bg: "bg-emerald-950/60 text-emerald-400 border-emerald-500/30",
          icon: <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />,
        };
      case "open":
        return {
          label: "مفتوح (مفصول)",
          bg: "bg-rose-950/70 text-rose-300 border-rose-500/40 animate-pulse",
          icon: <ServerOff className="h-3.5 w-3.5 text-rose-400" />,
        };
      case "half_open":
        return {
          label: "نصف مفتوح (اختباري)",
          bg: "bg-amber-950/60 text-amber-300 border-amber-500/30",
          icon: <AlertTriangle className="h-3.5 w-3.5 text-amber-400" />,
        };
      default:
        return {
          label: "غير محدد",
          bg: "bg-slate-800 text-slate-400 border-slate-700",
          icon: <HelpCircle className="h-3.5 w-3.5 text-slate-400" />,
        };
    }
  };

  return (
    <div className="flex min-h-screen flex-col bg-slate-950 text-slate-100 font-sans">
      <DesktopStatusPanel />
      {/* Top Header */}
      <header className="border-b border-slate-800 bg-slate-900/60 backdrop-blur-md px-6 py-4 flex flex-wrap items-center justify-between gap-4 sticky top-0 z-20">
        <div className="flex items-center gap-3">
          <div className="h-10 w-10 relative flex items-center justify-center rounded-lg border border-indigo-500/30 bg-slate-900 overflow-hidden shadow-sm shadow-indigo-950">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src="/apple-touch-icon.png" alt="NetPro AI Gateway" className="h-8 w-8 object-contain" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-lg font-bold text-slate-100 tracking-tight">NetPro AI Gateway</h1>
              <span className="text-[10px] font-mono px-2 py-0.5 rounded-full bg-indigo-950/80 text-indigo-300 border border-indigo-700/50">
                {info?.version || "Rust Edge"}
              </span>
            </div>
            <p className="text-xs text-slate-400">لوحة المراقبة وإدارة تدوير المفاتيح وقواطع الدائرة</p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-2 bg-slate-900 border border-slate-800 rounded-lg px-2.5 py-1.5 text-xs text-slate-400 focus-within:border-indigo-500 transition">
            <Key className="h-3.5 w-3.5 text-amber-400 shrink-0" />
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-pulse" title="مفتاح البوابة مُعرّف ونشط تلقائيًا" />
            <input
              type={showApiKey ? "text" : "password"}
              value={apiKey}
              onChange={(e) => handleApiKeyChange(e.target.value)}
              placeholder="مفتاح البوابة (Bearer Key)"
              className="bg-transparent border-none text-slate-200 outline-none text-xs w-36 font-mono placeholder:text-slate-600"
              title="مفتاح الوصول للبوابة (Bearer token)"
            />
            <button
              type="button"
              onClick={() => setShowApiKey((prev) => !prev)}
              className="text-slate-500 hover:text-slate-300 transition"
              title={showApiKey ? "إخفاء المفتاح" : "إظهار المفتاح"}
            >
              {showApiKey ? <EyeOff className="h-3 w-3" /> : <Eye className="h-3 w-3" />}
            </button>
            <button
              type="button"
              onClick={() => {
                if (apiKey) {
                  handleCopyMessage(apiKey);
                  showNotice("success", "تم نسخ مفتاح البوابة لاستخدامه في Kilo Code.");
                }
              }}
              className="text-slate-500 hover:text-indigo-400 transition"
              title="نسخ مفتاح البوابة لاستخدامه في Kilo Code"
            >
              <Copy className="h-3 w-3" />
            </button>
          </div>

          <div className="flex items-center gap-1.5 bg-slate-900 border border-slate-800 rounded-lg px-3 py-1.5 text-xs">
            <Timer className={`h-3.5 w-3.5 ${autoRefresh ? "text-emerald-400 animate-spin" : "text-slate-500"}`} />
            <label className="flex items-center gap-1 text-slate-300 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={autoRefresh}
                onChange={(e) => setAutoRefresh(e.target.checked)}
                className="rounded bg-slate-950 border-slate-700 text-indigo-600 focus:ring-0 cursor-pointer"
              />
              <span>تحديث تلقائي</span>
            </label>
            {autoRefresh && (
              <select
                value={autoRefreshInterval}
                onChange={(e) => setAutoRefreshInterval(Number(e.target.value))}
                className="bg-slate-950 border border-slate-800 text-[11px] text-slate-300 rounded px-1.5 py-0.5 ml-1 outline-none"
              >
                <option value={3}>3 ثوانٍ</option>
                <option value={5}>5 ثوانٍ</option>
                <option value={10}>10 ثوانٍ</option>
              </select>
            )}
          </div>

          <button
            onClick={handleReloadConfig}
            disabled={reloadingConfig}
            className="flex items-center gap-1.5 px-3 py-1.5 bg-indigo-950/60 hover:bg-indigo-900/70 active:scale-95 text-indigo-300 border border-indigo-700/50 rounded-lg text-xs font-medium transition disabled:opacity-50"
            title="قراءة gateway-config.json والتحقق منه ثم تطبيقه فوراً دون إعادة تشغيل"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${reloadingConfig ? "animate-spin text-indigo-400" : ""}`} />
            {reloadingConfig ? "جارٍ التحقق..." : "إعادة تحميل الإعدادات"}
          </button>

          <button
            onClick={handleExportConfig}
            className="flex items-center gap-1.5 px-3 py-1.5 bg-slate-950/60 hover:bg-slate-900 active:scale-95 text-slate-300 border border-slate-700/50 rounded-lg text-xs font-medium transition"
            title="تنزيل نسخة من gateway-config.json (بدون مفاتيح API)"
          >
            <FileDown className="h-3.5 w-3.5" />
            تصدير
          </button>

          <label
            className="flex items-center gap-1.5 px-3 py-1.5 bg-slate-950/60 hover:bg-slate-900 active:scale-95 text-slate-300 border border-slate-700/50 rounded-lg text-xs font-medium transition cursor-pointer"
            title="استيراد ملف إعدادات ودمجه (المفاتيح الحالية تُحافَظ عند غيابها)"
          >
            <FileUp className="h-3.5 w-3.5" />
            استيراد
            <input
              type="file"
              accept=".json,application/json"
              onChange={handleImportConfig}
              className="hidden"
            />
          </label>

          <button
            onClick={fetchGatewayData}
            disabled={loading}
            className="flex items-center gap-1.5 px-3 py-1.5 bg-slate-800 hover:bg-slate-700 active:scale-95 text-slate-200 rounded-lg text-xs font-medium transition disabled:opacity-50"
            title="تحديث البيانات يدويًا"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin text-indigo-400" : ""}`} />
            تحديث
          </button>
        </div>
      </header>

      {/* Floating Action Banner */}
      {actionNotice && (
        <div
          className={`mx-6 mt-4 p-3 rounded-lg border text-sm flex items-center justify-between transition-all ${
            actionNotice.type === "success"
              ? "bg-emerald-950/70 border-emerald-500/40 text-emerald-200"
              : actionNotice.type === "error"
              ? "bg-rose-950/70 border-rose-500/40 text-rose-200"
              : "bg-indigo-950/70 border-indigo-500/40 text-indigo-200"
          }`}
        >
          <div className="flex items-center gap-2">
            {actionNotice.type === "success" && <CheckCircle2 className="h-4 w-4 text-emerald-400" />}
            {actionNotice.type === "error" && <XCircle className="h-4 w-4 text-rose-400" />}
            {actionNotice.type === "info" && <HelpCircle className="h-4 w-4 text-indigo-400" />}
            <span>{actionNotice.text}</span>
          </div>
          <button
            onClick={() => setActionNotice(null)}
            className="text-xs opacity-70 hover:opacity-100 px-2 py-0.5"
          >
            إغلاق
          </button>
        </div>
      )}

      {/* Main Container */}
      <div className="flex flex-1">
        {/* Sidebar Navigation */}
        <aside className="w-64 border-l border-slate-800 bg-slate-900/30 p-4 flex flex-col gap-1.5 shrink-0">
          <button
            onClick={() => setActiveTab("overview")}
            className={`flex items-center gap-3 px-4 py-2.5 rounded-lg text-sm font-medium transition ${
              activeTab === "overview"
                ? "bg-indigo-600/20 text-indigo-400 border border-indigo-500/30"
                : "text-slate-400 hover:bg-slate-800/50 hover:text-slate-200"
            }`}
          >
            <Activity className="h-4 w-4" />
            نظرة عامة
          </button>

          <button
            onClick={() => setActiveTab("providers")}
            className={`flex items-center justify-between px-4 py-2.5 rounded-lg text-sm font-medium transition ${
              activeTab === "providers"
                ? "bg-indigo-600/20 text-indigo-400 border border-indigo-500/30"
                : "text-slate-400 hover:bg-slate-800/50 hover:text-slate-200"
            }`}
          >
            <div className="flex items-center gap-3">
              <Layers className="h-4 w-4" />
              <span>المزودون ({providers.length})</span>
            </div>
            <span title="تدوير المفاتيح مفعّل">
              <KeyRound className="h-3.5 w-3.5 text-amber-400/80" />
            </span>
          </button>

          <button
            onClick={() => setActiveTab("circuits")}
            className={`flex items-center justify-between px-4 py-2.5 rounded-lg text-sm font-medium transition ${
              activeTab === "circuits"
                ? "bg-indigo-600/20 text-indigo-400 border border-indigo-500/30"
                : "text-slate-400 hover:bg-slate-800/50 hover:text-slate-200"
            }`}
          >
            <div className="flex items-center gap-3">
              <Flame className="h-4 w-4 text-amber-400" />
              <span>قواطع الدائرة</span>
            </div>
            {circuits.some((c) => c.state === "open") && (
              <span className="h-2 w-2 rounded-full bg-rose-500 animate-ping" title="يوجد قاطع مفتوح" />
            )}
          </button>

          <button
            onClick={() => setActiveTab("telemetry")}
            className={`flex items-center justify-between px-4 py-2.5 rounded-lg text-sm font-medium transition ${
              activeTab === "telemetry"
                ? "bg-indigo-600/20 text-indigo-400 border border-indigo-500/30"
                : "text-slate-400 hover:bg-slate-800/50 hover:text-slate-200"
            }`}
          >
            <div className="flex items-center gap-3">
              <Activity className="h-4 w-4 text-cyan-400" />
              <span>إحصاءات الاستهلاك</span>
            </div>
            {telemetrySupported === false && (
              <span className="h-1.5 w-1.5 rounded-full bg-slate-600" title="غير مفعّل في Python" />
            )}
          </button>

          <button
            onClick={() => setActiveTab("logs")}
            className={`flex items-center justify-between px-4 py-2.5 rounded-lg text-sm font-medium transition ${
              activeTab === "logs"
                ? "bg-indigo-600/20 text-indigo-400 border border-indigo-500/30"
                : "text-slate-400 hover:bg-slate-800/50 hover:text-slate-200"
            }`}
          >
            <div className="flex items-center gap-3">
              <ScrollText className="h-4 w-4 text-amber-400" />
              <span>سجل الطلبات ({logs.length})</span>
            </div>
            {logs.some((l) => l.ok === false) && (
              <span className="h-2 w-2 rounded-full bg-rose-500" title="توجد طلبات فاشلة حديثة" />
            )}
          </button>

          <button
            onClick={() => setActiveTab("security")}
            className={`flex items-center gap-3 px-4 py-2.5 rounded-lg text-sm font-medium transition ${
              activeTab === "security"
                ? "bg-indigo-600/20 text-indigo-400 border border-indigo-500/30"
                : "text-slate-400 hover:bg-slate-800/50 hover:text-slate-200"
            }`}
          >
            <ShieldCheck className="h-4 w-4 text-emerald-400" />
            الأمان والوصول
          </button>

          <button
            onClick={() => setActiveTab("chains")}
            className={`flex items-center gap-3 px-4 py-2.5 rounded-lg text-sm font-medium transition ${
              activeTab === "chains"
                ? "bg-indigo-600/20 text-indigo-400 border border-indigo-500/30"
                : "text-slate-400 hover:bg-slate-800/50 hover:text-slate-200"
            }`}
          >
            <GitBranch className="h-4 w-4 text-emerald-400" />
            سلاسل الاحتياط ({chains.length})
          </button>

          <button
            onClick={() => setActiveTab("memory")}
            className={`flex items-center justify-between px-4 py-2.5 rounded-lg text-sm font-medium transition ${
              activeTab === "memory"
                ? "bg-indigo-600/20 text-indigo-400 border border-indigo-500/30"
                : "text-slate-400 hover:bg-slate-800/50 hover:text-slate-200"
            }`}
          >
            <div className="flex items-center gap-3">
              <Sparkles className="h-4 w-4 text-purple-400" />
              <span>الذاكرة الدائمة ({memories.length})</span>
            </div>
            {memories.filter((m) => m.enabled).length > 0 && (
              <span className="h-1.5 w-1.5 rounded-full bg-purple-400" title="توجد بنود ذاكرة نشطة" />
            )}
          </button>

          <button
            onClick={() => setActiveTab("playground")}
            className={`flex items-center gap-3 px-4 py-2.5 rounded-lg text-sm font-medium transition ${
              activeTab === "playground"
                ? "bg-indigo-600/20 text-indigo-400 border border-indigo-500/30"
                : "text-slate-400 hover:bg-slate-800/50 hover:text-slate-200"
            }`}
          >
            <Cpu className="h-4 w-4 text-cyan-400" />
            Playground التجربة
          </button>
        </aside>

        {/* Content View */}
        <main className="flex-1 p-6 overflow-y-auto">
          {/* ===================== OVERVIEW TAB ===================== */}
          {activeTab === "overview" && (
            <div className="space-y-6">
              {/* Kilo Code / OpenAI-compatible connection guide */}
              <div className="bg-slate-900/50 border border-slate-800 rounded-xl p-5 space-y-3">
                <div className="flex items-center justify-between">
                  <h3 className="text-base font-semibold text-slate-200 flex items-center gap-2">
                    <Zap className="h-4 w-4 text-amber-400" />
                    ربط Kilo Code (وأي أداة OpenAI-compatible)
                  </h3>
                  <button
                    onClick={() => {
                      const cfg = {
                        provider: "netpro-gateway",
                        baseUrl: `http://127.0.0.1:${info?.port ?? 8787}/v1`,
                        apiKey: apiKey,
                        models: playgroundModels.filter((m) => m.provider !== "chain").slice(0, 50).map((m) => m.id),
                      };
                      handleCopyMessage(JSON.stringify({ kilo_code: cfg }, null, 2));
                    }}
                    className="flex items-center gap-1.5 px-3 py-1.5 text-xs text-slate-200 bg-slate-950 hover:bg-slate-800 border border-slate-700/50 rounded-lg transition"
                    title="نسخ تهيئة جاهزة"
                  >
                    <Copy className="h-3.5 w-3.5" />
                    نسخ التهيئة
                  </button>
                </div>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-2 text-xs">
                  <div className="bg-slate-950 border border-slate-800 rounded-lg p-3">
                    <div className="text-[11px] text-slate-400 mb-1">Base URL (OpenAI-compatible)</div>
                    <div className="font-mono text-cyan-300 truncate" dir="ltr">
                      http://127.0.0.1:{info?.port ?? 8787}/v1
                    </div>
                  </div>
                  <div className="bg-slate-950 border border-slate-800 rounded-lg p-3">
                    <div className="text-[11px] text-slate-400 mb-1">قائمة الموديلات</div>
                    <div className="font-mono text-slate-300 truncate" dir="ltr">
                      /v1/models — {playgroundModels.filter((m) => m.provider !== "chain").length} موديل ظاهر
                    </div>
                  </div>
                  <div className="bg-slate-950 border border-slate-800 rounded-lg p-3">
                    <div className="text-[11px] text-slate-400 mb-1">مفتاح الوصول</div>
                    <div className="font-mono text-amber-300 truncate" dir="ltr">
                      {apiKey ? apiKey.slice(0, 4) + "…" + apiKey.slice(-4) : "—"}
                      <span className="text-slate-500 text-[10px]"> (نفس حقل المفتاح أعلى الصفحة)</span>
                    </div>
                  </div>
                </div>
                <p className="text-[11px] text-slate-500">
                  في Kilo Code: Settings → Providers → Add Provider → OpenAI Compatible، ثم الصق الـ Base URL والمفتاح. الموديلات المخفاة من تبويب المزودين لا تظهر هنا إطلاقًا.
                </p>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
                <div className="bg-slate-900/50 border border-slate-800 p-5 rounded-xl">
                  <div className="flex items-center justify-between mb-2">
                    <span className="text-slate-400 text-sm">المزودون المسجلون</span>
                    <Layers className="h-4 w-4 text-indigo-400" />
                  </div>
                  <div className="text-2xl font-bold text-slate-100">{providers.length}</div>
                </div>

                <div className="bg-slate-900/50 border border-slate-800 p-5 rounded-xl">
                  <div className="flex items-center justify-between mb-2">
                    <span className="text-slate-400 text-sm">مجموع المفاتيح المفعّلة</span>
                    <KeyRound className="h-4 w-4 text-amber-400" />
                  </div>
                  <div className="text-2xl font-bold text-slate-100">
                    {providers.reduce((acc, p) => acc + (p.keysCount || 1), 0)}
                  </div>
                </div>

                <div className="bg-slate-900/50 border border-slate-800 p-5 rounded-xl">
                  <div className="flex items-center justify-between mb-2">
                    <span className="text-slate-400 text-sm">قواطع مفصولة</span>
                    <Flame className="h-4 w-4 text-rose-400" />
                  </div>
                  <div className="text-2xl font-bold text-slate-100">
                    {circuits.filter((c) => c.state === "open").length}
                  </div>
                </div>

                <div className="bg-slate-900/50 border border-slate-800 p-5 rounded-xl">
                  <div className="flex items-center justify-between mb-2">
                    <span className="text-slate-400 text-sm">سلاسل الاحتياط</span>
                    <GitBranch className="h-4 w-4 text-emerald-400" />
                  </div>
                  <div className="text-2xl font-bold text-slate-100">{chains.length}</div>
                </div>
              </div>

              {/* Cache and Rate Limiting Diagnostics Card */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                {/* Cache Diagnostics Card */}
                <div className="bg-slate-900/50 border border-slate-800 rounded-xl p-5 space-y-4">
                  <div className="flex items-center justify-between border-b border-slate-800/80 pb-3">
                    <div className="flex items-center gap-2.5">
                      <div className="p-1.5 rounded-lg bg-indigo-500/10 text-indigo-400 border border-indigo-500/20">
                        <Database className="h-4 w-4" />
                      </div>
                      <div>
                        <h4 className="text-sm font-semibold text-slate-100">التخزين المؤقت للاستجابات (Response Cache)</h4>
                        <p className="text-[11px] text-slate-400">تحسين زمن الاستجابة وإعادة استخدام المخرجات الحتمية</p>
                      </div>
                    </div>

                    {cacheSupported === false ? (
                      <span className="text-[11px] font-sans px-2.5 py-0.5 rounded-full bg-slate-800 text-slate-400 border border-slate-700">
                        غير مفعّل في المحرك الحالي
                      </span>
                    ) : cacheStats?.enabled ? (
                      <span className="text-[11px] font-sans px-2.5 py-0.5 rounded-full bg-emerald-950/70 text-emerald-300 border border-emerald-500/30 font-medium">
                        مفعّل (In-Memory)
                      </span>
                    ) : (
                      <span className="text-[11px] font-sans px-2.5 py-0.5 rounded-full bg-slate-800 text-slate-400 border border-slate-700">
                        معطّل
                      </span>
                    )}
                  </div>

                  {cacheSupported === false ? (
                    <div className="text-xs text-slate-400 bg-slate-950/60 p-3 rounded-lg border border-slate-800/80 leading-relaxed">
                      بوابة Python الحالية لا تتضمن نقطة <code className="text-slate-300">/api/cache</code> المتقدمة. ميزة الكاش الفائق والـ LRU متاحة عند تشغيل محرك Rust (<code className="text-indigo-400">edge-gateway</code>).
                    </div>
                  ) : (
                    <>
                      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-center">
                        <div className="bg-slate-950 p-2.5 rounded-lg border border-slate-800">
                          <div className="text-[11px] text-slate-400">الإصابات (Hits)</div>
                          <div className="text-base font-bold text-emerald-400 mt-0.5 font-mono">
                            {cacheStats?.hits ?? 0}
                          </div>
                        </div>

                        <div className="bg-slate-950 p-2.5 rounded-lg border border-slate-800">
                          <div className="text-[11px] text-slate-400">الإخفاقات (Misses)</div>
                          <div className="text-base font-bold text-slate-300 mt-0.5 font-mono">
                            {cacheStats?.misses ?? 0}
                          </div>
                        </div>

                        <div className="bg-slate-950 p-2.5 rounded-lg border border-slate-800">
                          <div className="text-[11px] text-slate-400">نسبة الإصابة</div>
                          <div className="text-base font-bold text-indigo-400 mt-0.5 font-mono">
                            {(() => {
                              const hits = cacheStats?.hits ?? 0;
                              const misses = cacheStats?.misses ?? 0;
                              const total = hits + misses;
                              return total > 0 ? `${Math.round((hits / total) * 100)}%` : "0%";
                            })()}
                          </div>
                        </div>

                        <div className="bg-slate-950 p-2.5 rounded-lg border border-slate-800">
                          <div className="text-[11px] text-slate-400">العناصر المخزنة</div>
                          <div className="text-base font-bold text-amber-400 mt-0.5 font-mono">
                            {cacheStats?.entriesCount ?? 0}
                            <span className="text-[10px] text-slate-500 font-normal"> / {cacheStats?.maxEntries ?? 1000}</span>
                          </div>
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                        <span className="flex items-center gap-2 text-[11px] text-slate-400">
                          صلاحية التخزين:
                          <input
                            type="number"
                            min={0}
                            defaultValue={cacheStats?.ttlSecs ?? 300}
                            key={`ttl-${cacheStats?.ttlSecs}`}
                            onBlur={(e) => {
                              const v = Math.max(0, Number(e.target.value) || 0);
                              if (v !== cacheStats?.ttlSecs) handleSaveCacheTtl(v);
                            }}
                            className="w-20 bg-slate-950 border border-slate-800 rounded px-2 py-0.5 text-[11px] text-slate-200 outline-none focus:border-amber-500 font-mono"
                            title="0 = تعطيل الكاش؛ يُحفظ عند مغادرة الحقل"
                          />
                          ثانية (طرد تلقائي بالـ LRU)
                        </span>

                        <button
                          onClick={handleClearCache}
                          disabled={clearingCache || !cacheStats?.entriesCount}
                          className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium text-rose-300 bg-rose-950/30 hover:bg-rose-900/40 border border-rose-800/40 transition disabled:opacity-40 disabled:cursor-not-allowed"
                          title="مسح وتفريغ كل الاستجابات المخزنة مؤقتاً"
                        >
                          <RotateCcw className={`h-3 w-3 ${clearingCache ? "animate-spin text-rose-400" : ""}`} />
                          {clearingCache ? "جارٍ التفريغ..." : "تفريغ الكاش (Clear)"}
                        </button>
                      </div>
                    </>
                  )}
                </div>

                {/* Rate Limiting Diagnostics Card */}
                <div className="bg-slate-900/50 border border-slate-800 rounded-xl p-5 space-y-4">
                  <div className="flex items-center justify-between border-b border-slate-800/80 pb-3">
                    <div className="flex items-center gap-2.5">
                      <div className="p-1.5 rounded-lg bg-amber-500/10 text-amber-400 border border-amber-500/20">
                        <Gauge className="h-4 w-4" />
                      </div>
                      <div>
                        <h4 className="text-sm font-semibold text-slate-100">تحديد المعدل (Rate Limiting)</h4>
                        <p className="text-[11px] text-slate-400">حماية المزودات من الإغراق والطلبات المفرطة</p>
                      </div>
                    </div>

                    <span
                      className={`text-[11px] font-sans px-2.5 py-0.5 rounded-full border font-medium ${
                        info?.rateLimitEnabled
                          ? "bg-emerald-950/70 text-emerald-300 border-emerald-500/30"
                          : "bg-slate-800 text-slate-400 border-slate-700"
                      }`}
                    >
                      {info?.rateLimitEnabled ? "مفعّل (Token Bucket)" : "معطّل (غير محدود)"}
                    </span>
                  </div>

                  <div className="bg-slate-950/60 p-3 rounded-lg border border-slate-800/80 space-y-2 text-xs text-slate-300 font-mono">
                    <div className="flex justify-between items-center">
                      <span className="text-slate-400 font-sans">الخوارزمية المعتمدة:</span>
                      <strong className="text-indigo-300 font-sans">Token Bucket + Instant Refill</strong>
                    </div>
                    <div className="flex justify-between items-center">
                      <span className="text-slate-400 font-sans">معرّف التتبع:</span>
                      <strong className="text-slate-300 font-sans">رمز التوثيق (Authorization Bearer) أو IP</strong>
                    </div>
                    <div className="flex justify-between items-center">
                      <span className="text-slate-400 font-sans">الاستجابة عند التجاوز:</span>
                      <strong className="text-amber-400 font-sans">HTTP 429 مع ترويسة Retry-After</strong>
                    </div>
                  </div>

                  <p className="text-[11px] text-slate-400 leading-relaxed font-sans pt-0.5">
                    عند تجاوز الحد المحدد، يُحجب الطلب فورياً عند الحافة دون استهلاك رصيد المزودات الخلفية ودون التأثير على قواطع الدائرة.
                  </p>
                </div>
              </div>

              <div className="bg-slate-900/40 border border-slate-800 rounded-xl p-5">
                <h3 className="text-base font-semibold text-slate-200 mb-3">ربط Kilo Code أو أدوات الذكاء الاصطناعي</h3>
                <div className="bg-slate-950 p-4 rounded-lg font-mono text-xs text-slate-300 space-y-2 border border-slate-800/80">
                  <div>
                    <span className="text-indigo-400 font-bold">Base URL:</span> http://127.0.0.1:{info?.port || 8787}/v1
                  </div>
                  <div>
                    <span className="text-indigo-400 font-bold">API Key:</span> {info?.apiKeyMasked || "sk-gw-strong-random-key"}
                  </div>
                  <div>
                    <span className="text-indigo-400 font-bold">Key Rotation:</span> مفعّل تلقائياً عبر Round-Robin مع تحويل عند 429/401
                  </div>
                </div>
              </div>

              {/* Ports Configuration Card */}
              <div className="bg-slate-900/50 border border-slate-800 rounded-xl p-5">
                <div className="flex items-center justify-between border-b border-slate-800/80 pb-3 mb-4">
                  <h3 className="text-base font-semibold text-slate-200 flex items-center gap-2">
                    <Server className="h-4 w-4 text-cyan-400" />
                    إعدادات منافذ التشغيل (Gateway Port / Frontend Port)
                  </h3>
                  <span className="text-[11px] text-slate-400 font-mono">
                    الحالي: محرك {info?.gatewayPort ?? info?.port ?? 8787} • واجهة {info?.frontendPort ?? 3000}
                  </span>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-sm">
                  <div>
                    <label className="block text-xs text-slate-400 mb-1">منفذ محرك البوابة (Gateway Port)</label>
                    <input
                      type="number"
                      min={1024}
                      max={65535}
                      value={portsForm.gatewayPort}
                      onChange={(e) => setPortsForm({ ...portsForm, gatewayPort: e.target.value })}
                      className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-slate-200 outline-none focus:border-cyan-500 text-xs font-mono"
                    />
                  </div>

                  <div>
                    <label className="block text-xs text-slate-400 mb-1">منفذ لوحة التحكم (Frontend Port)</label>
                    <input
                      type="number"
                      min={1024}
                      max={65535}
                      value={portsForm.frontendPort}
                      onChange={(e) => setPortsForm({ ...portsForm, frontendPort: e.target.value })}
                      className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-slate-200 outline-none focus:border-cyan-500 text-xs font-mono"
                    />
                  </div>

                  <div className="md:col-span-2 pt-1">
                    <button
                      onClick={handleSavePorts}
                      disabled={savingPorts}
                      className="flex items-center gap-2 px-5 py-2 bg-cyan-600 hover:bg-cyan-500 text-white font-medium rounded-lg text-xs transition disabled:opacity-50"
                    >
                      <Server className={`h-3.5 w-3.5 ${savingPorts ? "animate-pulse" : ""}`} />
                      {savingPorts ? "جارٍ الحفظ..." : "حفظ المنافذ (يتطلب إعادة تشغيل)"}
                    </button>
                    <p className="text-[11px] text-slate-500 mt-2">
                      بعد الحفظ، طبّق المنافذ الجديدة عبر <code className="text-slate-400">restart-stack.bat</code>.
                      النطاق المسموح: 1024..=65535 ولا يمكن تطابق المنفذين.
                    </p>
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* ===================== PROVIDERS TAB ===================== */}
          {activeTab === "providers" && (
            <div className="space-y-6">
              {/* Add Provider Card */}
              <div className="bg-slate-900/50 border border-slate-800 rounded-xl p-5">
                <h3 className="text-base font-semibold text-slate-200 mb-4 flex items-center gap-2">
                  <Plus className="h-4 w-4 text-indigo-400" />
                  إضافة مزود جديد مع دعم تدوير المفاتيح
                </h3>

                <form onSubmit={handleAddProvider} className="grid grid-cols-1 md:grid-cols-2 gap-4 text-sm">
                  <div>
                    <label className="block text-xs text-slate-400 mb-1">اسم المزود</label>
                    <input
                      type="text"
                      placeholder="مثال: deepseek أو openai_team"
                      value={newProv.name}
                      onChange={(e) => setNewProv({ ...newProv, name: e.target.value })}
                      className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-slate-200 outline-none focus:border-indigo-500 text-xs"
                    />
                  </div>

                  <div>
                    <label className="block text-xs text-slate-400 mb-1">Base URL</label>
                    <input
                      type="text"
                      placeholder="https://api.manus.ai أو https://api.deepseek.com/v1"
                      value={newProv.baseUrl}
                      onChange={(e) => setNewProv({ ...newProv, baseUrl: e.target.value })}
                      className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-slate-200 outline-none focus:border-indigo-500 text-xs font-mono"
                    />
                  </div>

                  <div>
                    <label className="block text-xs text-slate-400 mb-1">نوع الواجهة</label>
                    <select
                      value={newProv.apiType}
                      onChange={(e) => setNewProv({ ...newProv, apiType: e.target.value })}
                      className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-slate-200 outline-none focus:border-indigo-500 text-xs"
                    >
                      <option value="openai">OpenAI Standard</option>
                      <option value="manus">Manus (Task-based + polling)</option>
                    </select>
                  </div>

                  <div>
                    <label className="block text-xs text-slate-400 mb-1">طريقة المصادقة</label>
                    <select
                      value={newProv.authStyle}
                      onChange={(e) => setNewProv({ ...newProv, authStyle: e.target.value })}
                      className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-slate-200 outline-none focus:border-indigo-500 text-xs"
                    >
                      <option value="bearer">Bearer Token (Authorization)</option>
                      <option value="api_key">API_KEY Header (Manus)</option>
                      <option value="x_api_key">X-API-Key</option>
                    </select>
                  </div>

                  {/* Multiple API Keys input */}
                  <div className="md:col-span-2">
                    <div className="flex items-center justify-between mb-1">
                      <label className="block text-xs text-slate-400">
                        مفاتيح API (مفتاح واحد أو مفاتيح متعددة — مفتاح لكل سطر)
                      </label>
                      <span className="text-[11px] text-amber-400/80 font-mono">
                        تدوير تلقائي Round-Robin عند توفر أكثر من مفتاح
                      </span>
                    </div>
                    <textarea
                      rows={3}
                      placeholder="sk-key-primary-1111&#10;sk-key-backup-2222&#10;sk-key-backup-3333"
                      value={newProv.apiKeysRaw}
                      onChange={(e) => setNewProv({ ...newProv, apiKeysRaw: e.target.value })}
                      className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-slate-200 outline-none focus:border-indigo-500 text-xs font-mono"
                    />
                  </div>

                  <div className="md:col-span-2 pt-2">
                    <button
                      type="submit"
                      className="px-5 py-2 bg-indigo-600 hover:bg-indigo-500 text-white font-medium rounded-lg text-xs transition"
                    >
                      إضافة المزود مع تدوير المفاتيح
                    </button>
                  </div>
                </form>
              </div>

              {/* Providers List with Key Pool details */}
              <div className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <h3 className="text-base font-semibold text-slate-200">
                    المزودون ومجموعات المفاتيح ({providers.length})
                  </h3>
                  <div className="flex flex-wrap items-center gap-2">
                    <input
                      type="search"
                      placeholder="بحث في المزودين بالاسم أو المعرف..."
                      value={providerSearch}
                      onChange={(e) => setProviderSearch(e.target.value)}
                      className="bg-slate-950 border border-slate-800 rounded-lg px-3 py-1.5 text-xs text-slate-200 outline-none focus:border-indigo-500 w-56"
                    />
                    <button
                      type="button"
                      onClick={handleProbeAllProviders}
                      disabled={probingAll || providers.length === 0}
                      className="flex items-center gap-1.5 px-3 py-1.5 bg-slate-800 hover:bg-slate-700 text-slate-200 rounded-lg text-xs font-medium transition disabled:opacity-40"
                      title="فحص الاتصال بجميع المزودين وتحديث جاهزيتهم دفعة واحدة"
                    >
                      <FlaskConical className={`h-3.5 w-3.5 text-cyan-400 ${probingAll ? "animate-pulse" : ""}`} />
                      {probingAll ? "جارٍ فحص الجميع..." : "فحص كل المزودين"}
                    </button>
                  </div>
                </div>

                {providers.length === 0 ? (
                  <div className="bg-slate-900/40 border border-slate-800 p-8 rounded-xl text-center text-slate-500 text-sm">
                    لم تتم إضافة أي مزود بعد. أضف أول مزود من النموذج أعلاه.
                  </div>
                ) : (
                  <div className="grid grid-cols-1 gap-4">
                    {providers
                      .filter((p) => {
                        if (!providerSearch.trim()) return true;
                        const q = providerSearch.trim().toLowerCase();
                        return (
                          p.name.toLowerCase().includes(q) ||
                          p.id.toLowerCase().includes(q) ||
                          p.apiType.toLowerCase().includes(q)
                        );
                      })
                      .map((p) => {
                    const c = circuits.find((circ) => circ.providerId === p.id);
                    const circuitBadge = getCircuitBadge(c?.state);
                    const isResettingKeys = resettingKeyProvId === p.id;
                    const keys = p.keysStatus || [];
                    const keysCount = p.keysCount || (p.apiKeyMasked ? 1 : 0);

                    return (
                      <div
                        key={p.id}
                        className="bg-slate-900/50 border border-slate-800 p-5 rounded-xl space-y-4 hover:border-slate-700 transition"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800/80 pb-3">
                          <div className="flex flex-wrap items-center gap-2.5">
                            <span className="font-bold text-slate-100 text-base">{p.name}</span>
                            <span className="text-xs px-2 py-0.5 rounded bg-slate-800 text-slate-400 font-mono">
                              {p.id}
                            </span>
                            <span className="text-xs px-2 py-0.5 rounded bg-indigo-950 text-indigo-400 border border-indigo-800/50">
                              {p.apiType}
                            </span>
                            <span className="flex items-center gap-1 text-xs px-2.5 py-0.5 rounded-full bg-amber-950/60 text-amber-300 border border-amber-600/40">
                              <KeyRound className="h-3 w-3 text-amber-400" />
                              {keysCount} {keysCount > 1 ? "مفاتيح مدورة" : "مفتاح واحد"}
                            </span>
                            <span className={`flex items-center gap-1 text-xs px-2 py-0.5 rounded-full border ${circuitBadge.bg}`}>
                              {circuitBadge.icon}
                              {circuitBadge.label}
                            </span>
                          </div>

                          <div className="flex items-center gap-2">
                            <button
                              onClick={() => handleTestProvider(p.id)}
                              disabled={testingProvId === p.id}
                              className="flex items-center gap-1 px-2.5 py-1 text-xs text-cyan-300 bg-cyan-950/30 hover:bg-cyan-900/40 border border-cyan-800/40 rounded-lg transition disabled:opacity-50"
                              title="اختبار شامل: فحص الصحة + جلب الموديلات + محادثة تجريبية بأول موديل"
                            >
                              <FlaskConical className={`h-3 w-3 ${testingProvId === p.id ? "animate-pulse" : ""}`} />
                              {testingProvId === p.id ? "جارٍ الاختبار..." : "اختبار المزود"}
                            </button>

                            <button
                              onClick={() => handleResetProviderKeys(p.id)}
                              disabled={isResettingKeys}
                              className="flex items-center gap-1 px-2.5 py-1 text-xs text-amber-300 bg-amber-950/30 hover:bg-amber-900/40 border border-amber-800/40 rounded-lg transition"
                              title="إعادة تصفير دورة المفاتيح وإلغاء فترات التهدئة"
                            >
                              <RotateCcw className={`h-3 w-3 ${isResettingKeys ? "animate-spin" : ""}`} />
                              تصفير دورة المفاتيح
                            </button>

                            <button
                              onClick={() => openEditProvider(p)}
                              className="p-1.5 text-slate-500 hover:text-indigo-400 hover:bg-indigo-950/20 rounded-lg transition"
                              title="تعديل المزود (الاسم، العنوان، المفاتيح)"
                            >
                              <Pencil className="h-3.5 w-3.5" />
                            </button>

                            <button
                              onClick={() => handleDeleteProvider(p.id)}
                              className="p-1.5 text-slate-500 hover:text-rose-400 hover:bg-rose-950/20 rounded-lg transition"
                              title="حذف المزود"
                            >
                              <Trash2 className="h-4 w-4" />
                            </button>
                          </div>
                        </div>

                        {/* Keys Pool List */}
                        <div className="space-y-2">
                          <div className="text-xs text-slate-400 font-medium">مفاتيح المزود وحالة الاستخدام (مقنّعة بالكامل):</div>
                          {keys.length === 0 ? (
                            <div className="text-xs font-mono text-slate-400 bg-slate-950 p-2.5 rounded-lg border border-slate-800/80 flex items-center justify-between">
                              <span>المفتاح الأساسي: <strong>{p.apiKeyMasked}</strong></span>
                              <span className="text-emerald-400">نشط</span>
                            </div>
                          ) : (
                            <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-2">
                              {keys.map((k) => (
                                <div
                                  key={k.index}
                                  className={`p-2.5 rounded-lg border text-xs font-mono flex items-center justify-between ${
                                    k.state === "cooldown"
                                      ? "bg-rose-950/20 border-rose-900/50 text-rose-300"
                                      : "bg-slate-950 border-slate-800 text-slate-300"
                                  }`}
                                >
                                  <div>
                                    <div className="font-bold flex items-center gap-1.5">
                                      <Key className="h-3 w-3 text-amber-400/80" />
                                      {k.maskedKey}
                                    </div>
                                    <div className="text-[10px] text-slate-500 mt-0.5">
                                      استخدام: {k.usageCount} طلب
                                    </div>
                                  </div>

                                  <div className="text-right">
                                    {k.state === "active" ? (
                                      <span className="text-emerald-400 font-sans text-[11px] font-medium">جاهز</span>
                                    ) : (
                                      <span className="text-rose-400 font-sans text-[10px] animate-pulse">
                                        تهدئة ({k.cooldownSecsRemaining}s)
                                      </span>
                                    )}
                                  </div>
                                </div>
                              ))}
                            </div>
                          )}
                        </div>

                        {/* Provider Test Result */}
                        {provTestResults[p.id] && (
                          <div
                            className={`rounded-lg border p-3 text-xs font-mono ${
                              provTestResults[p.id].ok
                                ? "bg-emerald-950/30 border-emerald-800/50 text-emerald-200"
                                : "bg-rose-950/30 border-rose-800/50 text-rose-200"
                            }`}
                          >
                            <div className="flex items-center gap-2 font-sans font-semibold mb-1">
                              {provTestResults[p.id].ok ? (
                                <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />
                              ) : (
                                <XCircle className="h-3.5 w-3.5 text-rose-400" />
                              )}
                              نتيجة الاختبار الأخير
                            </div>
                            {provTestResults[p.id].ok ? (
                              <div className="space-y-1">
                                <div>
                                  المرحلة 1 (الاتصال + /models): نجح — {provTestResults[p.id].modelsCount} موديل
                                </div>
                                <div>
                                  المرحلة 2 (محادثة تجريبية «ping»){provTestResults[p.id].httpStatus ? ` — HTTP ${provTestResults[p.id].httpStatus}` : ""}: نجح
                                </div>
                                <div className="text-slate-300 bg-slate-950/60 rounded p-2 font-mono" dir="ltr">
                                  {provTestResults[p.id].reply || "(رد فارغ)"}
                                </div>
                              </div>
                            ) : (
                              <div>
                                فشل{provTestResults[p.id].step ? ` في مرحلة "${provTestResults[p.id].step}"` : ""}:{" "}
                                {provTestResults[p.id].error || "خطأ غير معروف"}
                              </div>
                            )}
                          </div>
                        )}

                        {/* Provider Models with per-model visibility */}
                        <div className="space-y-2 border-t border-slate-800/80 pt-3">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="text-xs text-slate-400 font-medium">
                              موديلات المزود ({allModels.filter((m) => m.id.startsWith(p.id + "/")).length}) —
                              المخفي لا يظهر في /v1/models ولا في Kilo Code:
                            </div>
                            <div className="flex items-center gap-1.5">
                              <button
                                onClick={() => handleSetProviderModelsHidden(p.id, false)}
                                disabled={togglingModelId === `${p.id}/*`}
                                className="px-2 py-0.5 text-[11px] text-emerald-300 bg-emerald-950/40 hover:bg-emerald-900/40 border border-emerald-800/40 rounded-md transition disabled:opacity-50"
                              >
                                إظهار الكل
                              </button>
                              <button
                                onClick={() => handleSetProviderModelsHidden(p.id, true)}
                                disabled={togglingModelId === `${p.id}/*`}
                                className="px-2 py-0.5 text-[11px] text-slate-300 bg-slate-800 hover:bg-slate-700 border border-slate-700 rounded-md transition disabled:opacity-50"
                              >
                                إخفاء الكل
                              </button>
                            </div>
                          </div>

                          <input
                            aria-label={`البحث في موديلات ${p.name}`}
                            type="search"
                            value={modelSearch[p.id] ?? ""}
                            onChange={(e) => setModelSearch((prev) => ({ ...prev, [p.id]: e.target.value }))}
                            placeholder="ابحث باسم الموديل..."
                            className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-slate-200 outline-none focus:border-indigo-500"
                          />
                          <div className="flex flex-wrap gap-1.5">
                            {allModels.filter((m) => m.id.startsWith(p.id + "/")).length === 0 && (
                              <span className="text-[11px] text-slate-500 font-mono">
                                لا توجد موديلات معروفة — شغّل «اختبار المزود» لجلبها من المزود
                              </span>
                            )}
                            {allModels
                              .filter((m) => m.id.startsWith(p.id + "/") && m.id.toLowerCase().includes((modelSearch[p.id] ?? "").trim().toLowerCase()))
                              .map((m) => (
                                <span
                                  key={m.id}
                                  className={`inline-flex items-center gap-1 text-[11px] font-mono px-2 py-1 rounded-full border transition ${
                                    m.hidden
                                      ? "bg-slate-950 text-slate-500 border-slate-800 line-through opacity-60"
                                      : "bg-slate-900 text-slate-200 border-slate-700"
                                  }`}
                                  dir="ltr"
                                >
                                  {m.id}
                                  <button
                                    onClick={() => handleToggleModelHidden(m.id)}
                                    disabled={togglingModelId === m.id}
                                    title={m.hidden ? "إظهار الموديل في /v1/models و Kilo Code" : "إخفاء الموديل من /v1/models و Kilo Code"}
                                    className={`ml-0.5 p-0.5 rounded transition disabled:opacity-40 ${
                                      m.hidden ? "text-slate-400 hover:text-emerald-400" : "text-slate-400 hover:text-amber-400"
                                    }`}
                                  >
                                    {togglingModelId === m.id ? (
                                      <RefreshCw className="h-3 w-3 animate-spin" />
                                    ) : m.hidden ? (
                                      <EyeOff className="h-3 w-3" />
                                    ) : (
                                      <Eye className="h-3 w-3" />
                                    )}
                                  </button>
                                </span>
                              ))}
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
                )}
              </div>
            </div>
          )}

          {/* ===================== CIRCUITS TAB ===================== */}
          {activeTab === "circuits" && (
            <div className="space-y-6">
              <div className="flex flex-wrap items-center justify-between gap-4 bg-slate-900/40 border border-slate-800 p-4 rounded-xl">
                <div>
                  <h2 className="text-lg font-bold text-slate-100 flex items-center gap-2">
                    <Flame className="h-5 w-5 text-amber-400" />
                    مراقبة وإدارة قواطع الدائرة (Circuit Breakers)
                  </h2>
                  <p className="text-xs text-slate-400 mt-0.5">
                    عتبة الفشل: {circuitConfig.failureThreshold} محاولات متتالية • مدة التبريد: {circuitConfig.recoveryTimeoutSecs} ثانية • فحص نصف المفتوح: {circuitConfig.halfOpenProbes} طلب
                  </p>
                </div>

                <button
                  onClick={handleResetAllCircuits}
                  disabled={resettingAll || circuits.length === 0}
                  className="flex items-center gap-2 px-4 py-2 bg-rose-600/80 hover:bg-rose-600 text-white font-medium text-xs rounded-lg transition disabled:opacity-50 shadow-sm"
                >
                  <RotateCcw className={`h-3.5 w-3.5 ${resettingAll ? "animate-spin" : ""}`} />
                  {resettingAll ? "جارٍ إعادة الضبط..." : "إعادة ضبط جميع القواطع (Reset All)"}
                </button>
              </div>

              <form
                onSubmit={(e) => { e.preventDefault(); handleSaveCircuitConfig(); }}
                className="bg-slate-900/50 border border-slate-800 rounded-xl p-4 space-y-3"
              >
                <h3 className="text-sm font-semibold text-slate-200">إعدادات قواطع الدائرة</h3>
                <p className="text-xs text-slate-400">تطبق على جميع المزودين. التغيير لا يصفر العدادات أو حالات القواطع.</p>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                  {([
                    ["failureThreshold", "عتبة الفشل المتتالي", 100],
                    ["recoveryTimeoutSecs", "مدة التبريد بالثواني", 86400],
                    ["halfOpenProbes", "عدد فحوصات نصف المفتوح", 100],
                  ] as const).map(([key, label, max]) => (
                    <label key={key} className="text-xs text-slate-400 space-y-1 block">
                      <span>{label}</span>
                      <input
                        type="number" required min={1} max={max} step={1}
                        value={(circuitDraft ?? circuitConfig)[key]}
                        disabled={savingCircuitConfig}
                        onChange={(e) => setCircuitDraft((prev) => ({ ...(prev ?? circuitConfig), [key]: Number(e.target.value) }))}
                        className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-slate-200"
                      />
                    </label>
                  ))}
                </div>
                <div className="flex gap-2">
                  <button type="submit" disabled={savingCircuitConfig || !circuitDraft} className="px-4 py-2 bg-indigo-600 rounded-lg text-xs disabled:opacity-50">
                    {savingCircuitConfig ? "جارٍ الحفظ..." : "حفظ الإعدادات"}
                  </button>
                  <button type="button" disabled={savingCircuitConfig} onClick={() => setCircuitDraft(null)} className="px-4 py-2 bg-slate-800 rounded-lg text-xs">إلغاء التعديلات</button>
                </div>
              </form>

              {circuits.length === 0 ? (
                <div className="bg-slate-900/30 border border-slate-800/60 p-8 rounded-xl text-center text-slate-500 text-sm">
                  لا توجد مزودات مسجلة أو لم يتم تشغيل أي قاطع دائرة بعد.
                </div>
              ) : (
                <div className="grid grid-cols-1 gap-3">
                  {circuits.map((c) => {
                    const badge = getCircuitBadge(c.state);
                    const matchingProvider = providers.find((p) => p.id === c.providerId);
                    const isResettingThis = resettingId === c.providerId;

                    return (
                      <div
                        key={c.providerId}
                        className="bg-slate-900/50 border border-slate-800 p-4 rounded-xl flex flex-wrap items-center justify-between gap-4 hover:border-slate-700 transition"
                      >
                        <div className="space-y-1">
                          <div className="flex items-center gap-2.5">
                            <span className="font-semibold text-slate-100 text-sm">
                              {matchingProvider?.name || c.providerId}
                            </span>
                            <span className="text-xs font-mono px-2 py-0.5 rounded bg-slate-800 text-slate-400">
                              {c.providerId}
                            </span>
                            <span
                              className={`flex items-center gap-1 text-xs px-2.5 py-0.5 rounded-full border font-medium ${badge.bg}`}
                            >
                              {badge.icon}
                              {badge.label}
                            </span>
                          </div>

                          <div className="text-xs text-slate-400 flex flex-wrap items-center gap-4">
                            <span>
                              مرات الفشل المتتالي:{" "}
                              <strong className={c.consecutiveFailures > 0 ? "text-amber-400" : "text-slate-300"}>
                                {c.consecutiveFailures} / {circuitConfig.failureThreshold}
                              </strong>
                            </span>

                            {c.openedAtSecsAgo !== undefined && c.openedAtSecsAgo !== null && (
                              <span className="text-slate-400">
                                وقت الفتح: قبل {c.openedAtSecsAgo} ثانية (التبريد بعد {circuitConfig.recoveryTimeoutSecs} ثانية)
                              </span>
                            )}

                            {c.state === "half_open" && (
                              <span className="text-amber-300">
                                فحوصات مجربة: {c.halfOpenProbesTried} / {circuitConfig.halfOpenProbes}
                              </span>
                            )}
                          </div>
                        </div>

                        <button
                          onClick={() => handleResetOneCircuit(c.providerId)}
                          disabled={isResettingThis || c.state === "closed"}
                          className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border transition ${
                            c.state === "closed"
                              ? "opacity-40 border-slate-800 text-slate-500 cursor-not-allowed"
                              : "bg-slate-800 hover:bg-slate-700 text-amber-300 border-amber-600/40 hover:border-amber-500"
                          }`}
                          title="إعادة ضبط حالة هذا القاطع يدوياً"
                        >
                          <RotateCcw className={`h-3 w-3 ${isResettingThis ? "animate-spin text-amber-400" : ""}`} />
                          {isResettingThis ? "جارٍ الإعادة..." : "إعادة الضبط (Reset)"}
                        </button>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          {/* ===================== CHAINS TAB ===================== */}
          {activeTab === "chains" && (
            <div className="space-y-6">
              <div className="bg-slate-900/40 border border-slate-800 p-4 rounded-xl">
                <h2 className="text-lg font-bold text-slate-100 flex items-center gap-2">
                  <GitBranch className="h-5 w-5 text-emerald-400" />
                  سلاسل الاحتياط والتوجيه التلقائي (Fallback Chains)
                </h2>
                <p className="text-xs text-slate-400 mt-1">
                  عند طلب اسم السلسلة (Alias)، تحاول البوابة الاتصال بالمزود الأول مع تدوير مفاتيحه، وإذا فشل أو كان قاطعه مفتوحاً، تنتقل تلقائياً للمزود التالي في السلسلة.
                </p>
              </div>

              {/* Chain Builder */}
              <div className="bg-slate-900/50 border border-slate-800 rounded-xl p-5 space-y-4">
                <h3 className="text-base font-semibold text-slate-200 flex items-center gap-2">
                  <Plus className="h-4 w-4 text-emerald-400" />
                  إنشاء سلسلة جديدة
                </h3>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-sm">
                  <div>
                    <label className="block text-xs text-slate-400 mb-1">اسم السلسلة (Alias) — سيُستدعى بهذا الاسم من Kilo Code</label>
                    <input
                      type="text"
                      dir="ltr"
                      placeholder="مثال: fast أو production"
                      value={newChain.alias}
                      onChange={(e) => setNewChain({ ...newChain, alias: e.target.value })}
                      className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-slate-200 outline-none focus:border-emerald-500 text-xs font-mono"
                    />
                  </div>

                  <div>
                    <label className="block text-xs text-slate-400 mb-1">استراتيجية التوجيه</label>
                    <select
                      value={newChain.strategy}
                      onChange={(e) => setNewChain({ ...newChain, strategy: e.target.value })}
                      className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-slate-200 outline-none focus:border-emerald-500 text-xs"
                    >
                      <option value="round_robin">دوران متتابع (Round Robin) — بالترتيب مع الفشل التلقائي</option>
                      <option value="least_latency">الأسرع أولًا (Least Latency) — حسب EMA Latency</option>
                      <option value="weighted">موزون (Weighted) — حسب أوزان مخصصة</option>
                      <option value="cheapest_first">الأرخص أولًا (Cheapest First)</option>
                    </select>
                  </div>
                </div>

                {/* Member picker */}
                <div>
                  <label className="block text-xs text-slate-400 mb-1">
                    إضافة عضو (مزود/موديل) — الترتيب مهم: الأول هو الأساس والبقية احتياط
                  </label>
                  <div className="flex flex-wrap items-center gap-2">
                    <div className="flex-1 min-w-64">
                      <select
                        value={chainModelPick}
                        onChange={(e) => setChainModelPick(e.target.value)}
                        className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-slate-200 outline-none focus:border-emerald-500 text-xs font-mono"
                      >
                        <option value="">— اختر موديلًا لإضافته —</option>
                        {providers.map((p) => {
                          const pModels = playgroundModels.filter(
                            (m) => m.provider === p.id && m.id.startsWith(p.id + "/")
                          );
                          if (pModels.length === 0) return null;
                          return (
                            <optgroup key={p.id} label={`${p.name} (${p.id})`}>
                              {pModels.map((m) => (
                                <option key={m.id} value={m.id}>
                                  {m.id}
                                </option>
                              ))}
                            </optgroup>
                          );
                        })}
                      </select>
                    </div>
                    <button
                      onClick={addChainMember}
                      disabled={!chainModelPick}
                      className="px-4 py-2 text-xs text-white bg-emerald-600/80 hover:bg-emerald-600 rounded-lg font-medium transition disabled:opacity-50"
                    >
                      + إضافة للسلسلة
                    </button>
                  </div>
                </div>

                {/* Ordered members list */}
                {newChain.members.length > 0 && (
                  <div className="space-y-1.5">
                    <div className="text-xs text-slate-400 font-medium">
                      أعضاء السلسلة ({newChain.members.length}) بالترتيب:
                    </div>
                    {newChain.members.map((member, idx) => {
                      const [pid] = member.split("/");
                      const memberCircuit = circuits.find((c) => c.providerId === pid);
                      const badge = getCircuitBadge(memberCircuit?.state);
                      return (
                        <div
                          key={`${member}-${idx}`}
                          className="flex items-center justify-between p-2.5 rounded-lg border bg-slate-950/60 border-slate-800/80 text-xs"
                        >
                          <div className="flex items-center gap-3">
                            <span className="h-5 w-5 rounded-full bg-emerald-950 text-emerald-400 font-mono flex items-center justify-center text-[10px] border border-emerald-700/50">
                              {idx + 1}
                            </span>
                            <span className="font-mono font-medium text-slate-200" dir="ltr">{member}</span>
                            <span className={`flex items-center gap-1 text-[10px] px-2 py-0.5 rounded-full border ${badge.bg}`}>
                              {badge.icon}
                              {badge.label}
                            </span>
                          </div>
                          <div className="flex items-center gap-1">
                            <button
                              onClick={() => moveChainMember(idx, -1)}
                              disabled={idx === 0}
                              className="p-1 text-slate-500 hover:text-indigo-400 disabled:opacity-30 transition"
                              title="تقديم للأعلى"
                            >
                              <ArrowUp className="h-3.5 w-3.5" />
                            </button>
                            <button
                              onClick={() => moveChainMember(idx, 1)}
                              disabled={idx === newChain.members.length - 1}
                              className="p-1 text-slate-500 hover:text-indigo-400 disabled:opacity-30 transition"
                              title="تأخير للأسفل"
                            >
                              <ArrowDown className="h-3.5 w-3.5" />
                            </button>
                            <button
                              onClick={() => removeChainMember(idx)}
                              className="p-1 text-slate-500 hover:text-rose-400 transition"
                              title="إزالة من السلسلة"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}

                <div className="flex items-center justify-between pt-1">
                  <span className="text-[11px] text-slate-500">
                    تُحفَظ السلسلة في gateway-config.json فورًا وتظهر في Playground و /v1/models
                  </span>
                  <button
                    onClick={handleAddChain}
                    disabled={savingChain}
                    className="px-5 py-2 text-xs text-white bg-emerald-600 hover:bg-emerald-500 rounded-lg font-medium transition disabled:opacity-50"
                  >
                    {savingChain ? "جارٍ الإنشاء..." : "إنشاء السلسلة"}
                  </button>
                </div>
              </div>

              {chains.length === 0 ? (
                <div className="bg-slate-900/30 border border-slate-800/60 p-8 rounded-xl text-center text-slate-500 text-sm">
                  لا توجد سلاسل بعد — أنشئ أول سلسلة من النموذج أعلاه.
                </div>
              ) : (
                <div className="grid grid-cols-1 gap-4">
                  {chains.map((chain) => (
                    <div key={chain.alias} className="bg-slate-900/50 border border-slate-800 rounded-xl p-5 space-y-3">
                      <div className="flex items-center justify-between border-b border-slate-800/80 pb-3">
                        <div className="flex items-center gap-2.5">
                          <span className="font-bold text-slate-100 text-base">{chain.alias}</span>
                          <span
                            className={`text-xs px-2.5 py-0.5 rounded-full border font-mono ${
                              chain.strategy === "least_latency"
                                ? "bg-cyan-950 text-cyan-300 border-cyan-700/50"
                                : chain.strategy === "weighted"
                                ? "bg-amber-950 text-amber-300 border-amber-700/50"
                                : chain.strategy === "cheapest_first"
                                ? "bg-rose-950 text-rose-300 border-rose-700/50"
                                : "bg-indigo-950 text-indigo-300 border-indigo-700/40"
                            }`}
                          >
                            استراتيجية: {chain.strategy || "round_robin"}
                          </span>
                          {chain.strategy === "least_latency" && (
                            <span className="text-[10px] text-slate-500 font-mono" title="تُرتّب العناصر ديناميكياً حسب أقل EMA Latency">
                              (ترتيب حي حسب الأسرع)
                            </span>
                          )}
                        </div>
                        <div className="flex items-center gap-3">
                          <span className="text-xs text-slate-400">عدد العناصر: {chain.members.length}</span>
                          <button
                            onClick={() => handleDeleteChain(chain.alias)}
                            disabled={deletingChainAlias === chain.alias}
                            className="p-1.5 text-slate-500 hover:text-rose-400 hover:bg-rose-950/20 rounded-lg transition disabled:opacity-50"
                            title="حذف السلسلة"
                          >
                            <Trash2 className="h-4 w-4" />
                          </button>
                        </div>
                      </div>

                      <div className="space-y-2">
                        <div className="text-xs text-slate-400 font-medium">مسار التوجيه حسب الأولوية:</div>
                        <div className="flex flex-col gap-2">
                          {chain.members.map((member, idx) => {
                            const [pid] = member.split("/");
                            const memberCircuit = circuits.find((c) => c.providerId === pid);
                            const badge = getCircuitBadge(memberCircuit?.state);

                            return (
                              <div
                                key={idx}
                                className={`flex items-center justify-between p-3 rounded-lg border text-xs ${
                                  memberCircuit?.state === "open"
                                    ? "bg-rose-950/20 border-rose-900/40 text-slate-400"
                                    : "bg-slate-950/60 border-slate-800/80 text-slate-200"
                                }`}
                              >
                                <div className="flex items-center gap-3">
                                  <span className="h-5 w-5 rounded-full bg-slate-800 text-slate-400 font-mono flex items-center justify-center text-[10px]">
                                    {idx + 1}
                                  </span>
                                  <span className="font-mono font-medium text-slate-200">{member}</span>
                                </div>

                                <div className="flex items-center gap-2">
                                  {memberCircuit?.state === "open" && (
                                    <span className="text-[11px] text-rose-400 font-medium">
                                      (سيتم تخطيه تلقائياً والانتقال للتالي)
                                    </span>
                                  )}
                                  {(() => {
                                    const emaEntry = telemetry?.latencyTracking?.providers.find(
                                      (p) => p.providerId === pid
                                    );
                                    return emaEntry ? (
                                      <span
                                        className="text-[11px] font-mono px-2 py-0.5 rounded-full bg-cyan-950/60 text-cyan-300 border border-cyan-700/40"
                                        title={`EMA عبر ${emaEntry.samples} عينة`}
                                      >
                                        {emaEntry.emaLatencyMs.toFixed(0)}ms
                                      </span>
                                    ) : null;
                                  })()}
                                  <span className={`flex items-center gap-1 text-[11px] px-2 py-0.5 rounded-full border ${badge.bg}`}>
                                    {badge.icon}
                                    {badge.label}
                                  </span>
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* ===================== TELEMETRY TAB ===================== */}
          {activeTab === "telemetry" && (
            <div className="space-y-6">
              <div className="flex flex-wrap items-center justify-between gap-4 bg-slate-900/40 border border-slate-800 p-4 rounded-xl">
                <div>
                  <h2 className="text-lg font-bold text-slate-100 flex items-center gap-2">
                    <Activity className="h-5 w-5 text-cyan-400" />
                    إحصاءات الاستهلاك وسجل الطلبات الأخيرة
                  </h2>
                  <p className="text-xs text-slate-400 mt-0.5">
                    تتبع حي لآخر الطلبات، الكمون، الـ Tokens، والمعدل الناجح لكل مزود.
                  </p>
                </div>

                {telemetrySupported !== false && (
                  <button
                    onClick={handleResetTelemetry}
                    disabled={resettingTelemetry || !telemetry?.summary?.totalRequests}
                    className="flex items-center gap-2 px-4 py-2 bg-rose-600/80 hover:bg-rose-600 text-white font-medium text-xs rounded-lg transition disabled:opacity-50 shadow-sm"
                  >
                    <RotateCcw className={`h-3.5 w-3.5 ${resettingTelemetry ? "animate-spin" : ""}`} />
                    {resettingTelemetry ? "جارٍ المسح..." : "مسح الإحصاءات (Reset)"}
                  </button>
                )}
              </div>

              {telemetrySupported === false ? (
                usage ? (
                  <>
                    {/* Python engine: usage & cost summary from /api/usage */}
                    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
                      <div className="bg-slate-900/50 border border-slate-800 p-4 rounded-xl text-center">
                        <div className="text-[11px] text-slate-400 mb-1">إجمالي الطلبات</div>
                        <div className="text-xl font-bold text-slate-100 font-mono">
                          {usage.total.calls.toLocaleString()}
                        </div>
                      </div>
                      <div className="bg-slate-900/50 border border-slate-800 p-4 rounded-xl text-center">
                        <div className="text-[11px] text-slate-400 mb-1">Tokens دخول</div>
                        <div className="text-xl font-bold text-cyan-400 font-mono">
                          {usage.total.tokensIn.toLocaleString()}
                        </div>
                      </div>
                      <div className="bg-slate-900/50 border border-slate-800 p-4 rounded-xl text-center">
                        <div className="text-[11px] text-slate-400 mb-1">Tokens خروج</div>
                        <div className="text-xl font-bold text-indigo-400 font-mono">
                          {usage.total.tokensOut.toLocaleString()}
                        </div>
                      </div>
                      <div className="bg-slate-900/50 border border-slate-800 p-4 rounded-xl text-center">
                        <div className="text-[11px] text-slate-400 mb-1">التكلفة التقديرية</div>
                        <div className="text-xl font-bold text-amber-400 font-mono">
                          ${usage.total.cost.toFixed(4)}
                        </div>
                      </div>
                      <div className="bg-slate-900/50 border border-slate-800 p-4 rounded-xl text-center">
                        <div className="text-[11px] text-slate-400 mb-1">أخطاء</div>
                        <div className="text-xl font-bold text-rose-400 font-mono">
                          {usage.total.errors.toLocaleString()}
                        </div>
                      </div>
                    </div>

                    <button
                      onClick={handleResetTelemetry}
                      disabled={resettingTelemetry || !usage.total.calls}
                      className="flex items-center gap-2 px-4 py-2 bg-rose-600/80 hover:bg-rose-600 text-white font-medium text-xs rounded-lg transition disabled:opacity-50 shadow-sm"
                    >
                      <RotateCcw className={`h-3.5 w-3.5 ${resettingTelemetry ? "animate-spin" : ""}`} />
                      {resettingTelemetry ? "جارٍ المسح..." : "مسح الإحصاءات (Reset)"}
                    </button>

                    {/* Per-model usage table */}
                    {Object.keys(usage.perModel).length > 0 && (
                      <div className="bg-slate-900/50 border border-slate-800 rounded-xl overflow-hidden">
                        <div className="p-4 border-b border-slate-800">
                          <h3 className="text-sm font-semibold text-slate-200 flex items-center gap-2">
                            <Cpu className="h-4 w-4 text-cyan-400" />
                            الاستهلاك والتكلفة لكل موديل
                          </h3>
                        </div>
                        <div className="overflow-x-auto">
                          <table className="w-full text-xs font-mono text-slate-300">
                            <thead className="bg-slate-950 text-slate-400 text-left">
                              <tr>
                                <th className="px-4 py-2.5 font-medium">الموديل</th>
                                <th className="px-4 py-2.5 font-medium">الطلبات</th>
                                <th className="px-4 py-2.5 font-medium">Tokens دخول</th>
                                <th className="px-4 py-2.5 font-medium">Tokens خروج</th>
                                <th className="px-4 py-2.5 font-medium">التكلفة</th>
                                <th className="px-4 py-2.5 font-medium">أخطاء</th>
                              </tr>
                            </thead>
                            <tbody className="divide-y divide-slate-800/60">
                              {Object.entries(usage.perModel)
                                .sort((a, b) => b[1].cost - a[1].cost)
                                .map(([model, m]) => (
                                  <tr key={model} className="hover:bg-slate-800/20 transition">
                                    <td className="px-4 py-2.5 font-medium text-slate-200">{model}</td>
                                    <td className="px-4 py-2.5 text-slate-400">{m.calls}</td>
                                    <td className="px-4 py-2.5 text-cyan-400">{m.tokensIn.toLocaleString()}</td>
                                    <td className="px-4 py-2.5 text-indigo-400">{m.tokensOut.toLocaleString()}</td>
                                    <td className="px-4 py-2.5 text-amber-400">${m.cost.toFixed(4)}</td>
                                    <td className={`px-4 py-2.5 ${m.errors ? "text-rose-400" : "text-slate-500"}`}>{m.errors}</td>
                                  </tr>
                                ))}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    )}

                    {/* Per-provider usage table */}
                    {Object.keys(usage.perProvider).length > 0 && (
                      <div className="bg-slate-900/50 border border-slate-800 rounded-xl overflow-hidden">
                        <div className="p-4 border-b border-slate-800">
                          <h3 className="text-sm font-semibold text-slate-200 flex items-center gap-2">
                            <Layers className="h-4 w-4 text-indigo-400" />
                            الاستهلاك والتكلفة لكل مزود
                          </h3>
                        </div>
                        <div className="overflow-x-auto">
                          <table className="w-full text-xs font-mono text-slate-300">
                            <thead className="bg-slate-950 text-slate-400 text-left">
                              <tr>
                                <th className="px-4 py-2.5 font-medium">المزود</th>
                                <th className="px-4 py-2.5 font-medium">الطلبات</th>
                                <th className="px-4 py-2.5 font-medium">Tokens</th>
                                <th className="px-4 py-2.5 font-medium">التكلفة</th>
                                <th className="px-4 py-2.5 font-medium">أخطاء</th>
                              </tr>
                            </thead>
                            <tbody className="divide-y divide-slate-800/60">
                              {Object.entries(usage.perProvider)
                                .sort((a, b) => b[1].cost - a[1].cost)
                                .map(([pid, p]) => (
                                  <tr key={pid} className="hover:bg-slate-800/20 transition">
                                    <td className="px-4 py-2.5 font-medium text-slate-200">{pid}</td>
                                    <td className="px-4 py-2.5 text-slate-400">{p.calls}</td>
                                    <td className="px-4 py-2.5 text-cyan-400">
                                      {(p.tokensIn + p.tokensOut).toLocaleString()}
                                    </td>
                                    <td className="px-4 py-2.5 text-amber-400">${p.cost.toFixed(4)}</td>
                                    <td className={`px-4 py-2.5 ${p.errors ? "text-rose-400" : "text-slate-500"}`}>{p.errors}</td>
                                  </tr>
                                ))}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    )}
                  </>
                ) : (
                  <div className="bg-slate-900/30 border border-slate-800/60 p-8 rounded-xl text-center text-slate-500 text-sm">
                    لا توجد بيانات استهلاك بعد — أرسل طلبات عبر Playground أو Kilo Code لتظهر هنا.
                  </div>
                )
              ) : telemetry?.summary ? (
                <>
                  {/* Stats Cards */}
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
                    <div className="bg-slate-900/50 border border-slate-800 p-4 rounded-xl text-center">
                      <div className="text-[11px] text-slate-400 mb-1">إجمالي الطلبات</div>
                      <div className="text-xl font-bold text-slate-100 font-mono">
                        {telemetry.summary.totalRequests.toLocaleString()}
                      </div>
                    </div>

                    <div className="bg-slate-900/50 border border-slate-800 p-4 rounded-xl text-center">
                      <div className="text-[11px] text-slate-400 mb-1">الطلبات الناجحة</div>
                      <div className="text-xl font-bold text-emerald-400 font-mono">
                        {telemetry.summary.successRequests.toLocaleString()}
                      </div>
                    </div>

                    <div className="bg-slate-900/50 border border-slate-800 p-4 rounded-xl text-center">
                      <div className="text-[11px] text-slate-400 mb-1">نسبة النجاح</div>
                      <div className="text-xl font-bold text-indigo-400 font-mono">
                        {(() => {
                          const s = telemetry.summary;
                          return s.totalRequests > 0
                            ? `${Math.round((s.successRequests / s.totalRequests) * 100)}%`
                            : "0%";
                        })()}
                      </div>
                    </div>

                    <div className="bg-slate-900/50 border border-slate-800 p-4 rounded-xl text-center">
                      <div className="text-[11px] text-slate-400 mb-1">متوسط الكمون</div>
                      <div className="text-xl font-bold text-amber-400 font-mono">
                        {(() => {
                          const s = telemetry.summary;
                          return s.totalRequests > 0
                            ? `${Math.round(s.totalLatencyMs / s.totalRequests)}ms`
                            : "0ms";
                        })()}
                      </div>
                    </div>

                    <div className="bg-slate-900/50 border border-slate-800 p-4 rounded-xl text-center">
                      <div className="text-[11px] text-slate-400 mb-1">إجمالي الـ Tokens</div>
                      <div className="text-xl font-bold text-cyan-400 font-mono">
                        {telemetry.summary.totalTokens.toLocaleString()}
                      </div>
                    </div>
                  </div>

                  {/* EMA Latency Tracking Table (Rust engine only) */}
                  {telemetry.latencyTracking && telemetry.latencyTracking.providers.length > 0 && (
                    <div className="bg-slate-900/50 border border-slate-800 rounded-xl overflow-hidden">
                      <div className="p-4 border-b border-slate-800 flex items-center justify-between">
                        <div>
                          <h3 className="text-sm font-semibold text-slate-200 flex items-center gap-2">
                            <Gauge className="h-4 w-4 text-cyan-400" />
                            تتبع الكمون التناقصي (EMA Latency) لكل مزود
                          </h3>
                          <p className="text-[11px] text-slate-400 mt-0.5">
                            يُستخدم في سلاسل استراتيجية <code className="text-cyan-300">fastest</code> — معامل التنعيم:{" "}
                            <code className="text-amber-300">{telemetry.latencyTracking.alpha}</code>
                          </p>
                        </div>
                      </div>
                      <div className="overflow-x-auto">
                        <table className="w-full text-xs font-mono text-slate-300">
                          <thead className="bg-slate-950 text-slate-400 text-left">
                            <tr>
                              <th className="px-4 py-2.5 font-medium">المزود</th>
                              <th className="px-4 py-2.5 font-medium">EMA Latency</th>
                              <th className="px-4 py-2.5 font-medium">العينات</th>
                              <th className="px-4 py-2.5 font-medium">آخر زمن</th>
                              <th className="px-4 py-2.5 font-medium">الحالة</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-800/60">
                            {[...telemetry.latencyTracking.providers]
                              .sort((a, b) => a.emaLatencyMs - b.emaLatencyMs)
                              .map((p) => (
                                <tr key={p.providerId} className="hover:bg-slate-800/20 transition">
                                  <td className="px-4 py-2.5 font-medium text-slate-200">{p.providerId}</td>
                                  <td className="px-4 py-2.5 text-cyan-400 font-bold">
                                    {p.emaLatencyMs.toFixed(0)}ms
                                  </td>
                                  <td className="px-4 py-2.5 text-slate-400">{p.samples}</td>
                                  <td className="px-4 py-2.5 text-slate-400">{p.lastLatencyMs}ms</td>
                                  <td className="px-4 py-2.5">
                                    {p.samples >= (telemetry.latencyTracking?.explorationMinSamples ?? 3) ? (
                                      <span className="px-2 py-0.5 rounded bg-emerald-950/60 text-emerald-300 text-[10px] font-sans border border-emerald-600/40">
                                        مقيس
                                      </span>
                                    ) : (
                                      <span className="px-2 py-0.5 rounded bg-amber-950/60 text-amber-300 text-[10px] font-sans border border-amber-600/40">
                                        استكشافي
                                      </span>
                                    )}
                                  </td>
                                </tr>
                              ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  )}

                  {/* Recent Requests Table */}
                  <div className="bg-slate-900/50 border border-slate-800 rounded-xl overflow-hidden">
                    <div className="p-4 border-b border-slate-800 flex items-center justify-between">
                      <h3 className="text-sm font-semibold text-slate-200">آخر 100 طلب مسجل (الأحدث أولاً)</h3>
                      <span className="text-xs text-slate-400 font-mono">
                        {telemetry.recentRequests.length} سجل
                      </span>
                    </div>

                    <div className="overflow-x-auto">
                      <table className="w-full text-xs font-mono text-slate-300">
                        <thead className="bg-slate-950 text-slate-400 text-left">
                          <tr>
                            <th className="px-4 py-2.5 font-medium">الوقت</th>
                            <th className="px-4 py-2.5 font-medium">الموديل</th>
                            <th className="px-4 py-2.5 font-medium">المزود</th>
                            <th className="px-4 py-2.5 font-medium">الحالة</th>
                            <th className="px-4 py-2.5 font-medium">الكاش</th>
                            <th className="px-4 py-2.5 font-medium">المفتاح</th>
                            <th className="px-4 py-2.5 font-medium">الكمون</th>
                            <th className="px-4 py-2.5 font-medium">Tokens</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-800/60">
                          {telemetry.recentRequests.map((req, idx) => (
                            <tr key={idx} className="hover:bg-slate-800/20 transition">
                              <td className="px-4 py-2.5 text-slate-400 whitespace-nowrap">
                                {new Date(req.timestamp * 1000).toLocaleTimeString("en-US", {
                                  hour12: false,
                                  hour: "2-digit",
                                  minute: "2-digit",
                                  second: "2-digit",
                                })}
                              </td>
                              <td className="px-4 py-2.5 font-medium text-slate-200">{req.requestedModel}</td>
                              <td className="px-4 py-2.5">{req.resolvedProvider}</td>
                              <td className="px-4 py-2.5">
                                <span
                                  className={`px-2 py-0.5 rounded text-[10px] font-sans font-medium ${
                                    req.statusCode >= 200 && req.statusCode < 300
                                      ? "bg-emerald-950/60 text-emerald-300 border border-emerald-600/40"
                                      : "bg-rose-950/60 text-rose-300 border border-rose-600/40"
                                  }`}
                                >
                                  {req.statusCode}
                                </span>
                              </td>
                              <td className="px-4 py-2.5">
                                {req.cacheStatus === "HIT" ? (
                                  <span className="px-2 py-0.5 rounded bg-emerald-950/80 text-emerald-300 text-[10px] font-sans border border-emerald-600/50">
                                    HIT
                                  </span>
                                ) : req.cacheStatus === "MISS" ? (
                                  <span className="px-2 py-0.5 rounded bg-slate-800 text-slate-300 text-[10px] font-sans border border-slate-700">
                                    MISS
                                  </span>
                                ) : (
                                  <span className="px-2 py-0.5 rounded bg-slate-800/50 text-slate-500 text-[10px] font-sans">
                                    {req.cacheStatus}
                                  </span>
                                )}
                              </td>
                              <td className="px-4 py-2.5 text-amber-300/90">{req.maskedKey}</td>
                              <td className="px-4 py-2.5 text-slate-400">{req.latencyMs}ms</td>
                              <td className="px-4 py-2.5 text-cyan-400/90">{req.totalTokens.toLocaleString()}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                </>
              ) : (
                <div className="bg-slate-900/30 border border-slate-800/60 p-8 rounded-xl text-center text-slate-500 text-sm">
                  لا توجد طلبات مسجلة بعد. سيتم تحديث الإحصاءات تلقائياً بعد أول طلب للبوابة.
                </div>
              )}
            </div>
          )}

          {/* ===================== LOGS TAB ===================== */}
          {activeTab === "logs" && (
            <div className="space-y-4">
              <div className="bg-slate-900/40 border border-slate-800 p-4 rounded-xl flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-lg font-bold text-slate-100 flex items-center gap-2">
                    <ScrollText className="h-5 w-5 text-amber-400" />
                    سجل الطلبات الحية
                  </h2>
                  <p className="text-xs text-slate-400 mt-0.5">
                    آخر {logs.length} طلب عبر البوابة (محادثات، اختبارات، فحوصات) — يُحدَّث تلقائيًا مع كل تحديث.
                  </p>
                </div>
                <input
                  type="text"
                  placeholder="تصفية: اسم مزود، موديل، حالة، خطأ..."
                  value={logFilter}
                  onChange={(e) => setLogFilter(e.target.value)}
                  className="bg-slate-950 border border-slate-800 rounded-lg px-3 py-1.5 text-xs text-slate-200 outline-none focus:border-indigo-500 w-64"
                />
              </div>

              {logs.length === 0 ? (
                <div className="bg-slate-900/30 border border-slate-800/60 p-8 rounded-xl text-center text-slate-500 text-sm">
                  لا توجد طلبات مسجلة بعد — أرسل طلبًا من Playground أو Kilo Code.
                </div>
              ) : (
                <div className="bg-slate-900/50 border border-slate-800 rounded-xl overflow-hidden">
                  <div className="overflow-x-auto">
                    <table className="w-full text-xs font-mono text-slate-300">
                      <thead className="bg-slate-950 text-slate-400 text-left">
                        <tr>
                          <th className="px-3 py-2.5 font-medium">الوقت</th>
                          <th className="px-3 py-2.5 font-medium">النوع</th>
                          <th className="px-3 py-2.5 font-medium">المزود</th>
                          <th className="px-3 py-2.5 font-medium">الموديل</th>
                          <th className="px-3 py-2.5 font-medium">الحالة</th>
                          <th className="px-3 py-2.5 font-medium">الكمون</th>
                          <th className="px-3 py-2.5 font-medium">Tokens</th>
                          <th className="px-3 py-2.5 font-medium">ملاحظات</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/60">
                        {logs
                          .filter((l) => {
                            if (!logFilter.trim()) return true;
                            const q = logFilter.trim().toLowerCase();
                            return (
                              (l.provider || "").toLowerCase().includes(q) ||
                              (l.model || "").toLowerCase().includes(q) ||
                              (l.type || "").toLowerCase().includes(q) ||
                              String(l.status || "").includes(q) ||
                              (l.error || "").toLowerCase().includes(q) ||
                              (l.chain || "").toLowerCase().includes(q)
                            );
                          })
                          .slice(0, 200)
                          .map((l, i) => (
                            <tr key={`${l.ts}-${i}`} className="hover:bg-slate-800/20 transition">
                              <td className="px-3 py-2 text-slate-400 whitespace-nowrap">
                                {new Date(l.ts * 1000).toLocaleTimeString()}
                              </td>
                              <td className="px-3 py-2 text-slate-400">
                                {l.type || "-"}
                                {l.stream ? " (SSE)" : ""}
                              </td>
                              <td className="px-3 py-2 text-slate-200">
                                {l.provider || "-"}
                                {l.chain ? <span className="text-slate-500"> ← {l.chain}</span> : null}
                              </td>
                              <td className="px-3 py-2 text-slate-300" dir="ltr">
                                {l.model || "-"}
                              </td>
                              <td className="px-3 py-2">
                                <span
                                  className={`px-2 py-0.5 rounded font-sans text-[10px] font-semibold border ${
                                    l.ok
                                      ? "bg-emerald-950/60 text-emerald-300 border-emerald-600/40"
                                      : l.status && l.status >= 500
                                      ? "bg-rose-950/60 text-rose-300 border-rose-600/40"
                                      : "bg-amber-950/60 text-amber-300 border-amber-600/40"
                                  }`}
                                >
                                  {l.status ?? (l.ok ? "OK" : "ERR")}
                                </span>
                              </td>
                              <td className="px-3 py-2 text-amber-400/90 whitespace-nowrap">
                                {l.latencyMs != null ? `${Math.round(l.latencyMs)}ms` : "-"}
                              </td>
                              <td className="px-3 py-2 text-cyan-400/90 whitespace-nowrap">
                                {l.tokensIn || l.tokensOut
                                  ? `${l.tokensIn || 0}/${l.tokensOut || 0}`
                                  : "-"}
                              </td>
                              <td className="px-3 py-2 text-rose-300/90 max-w-xs truncate" title={l.error || ""}>
                                {l.error || ""}
                              </td>
                            </tr>
                          ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </div>
          )}

          {/* ===================== SECURITY TAB ===================== */}
          {activeTab === "security" && (
            <div className="space-y-6">
              <div className="bg-slate-900/40 border border-slate-800 p-4 rounded-xl">
                <h2 className="text-lg font-bold text-slate-100 flex items-center gap-2">
                  <ShieldCheck className="h-5 w-5 text-emerald-400" />
                  الأمان والوصول
                </h2>
                <p className="text-xs text-slate-400 mt-1">
                  مفتاح البوابة، حماية لوحة الإدارة بجلسات دخول، قائمة IP المسموحة، وتحديد المعدل.
                </p>
              </div>

              {/* Gateway API key */}
              <div className="bg-slate-900/50 border border-slate-800 rounded-xl p-5 space-y-3">
                <h3 className="text-sm font-semibold text-slate-200 flex items-center gap-2">
                  <Key className="h-4 w-4 text-amber-400" />
                  مفتاح البوابة (Gateway API Key)
                </h3>
                <p className="text-xs text-slate-400">
                  هذا المفتاح تستخدمه كل الأدوات المتصلة (Kilo Code وغيرها) عبر ترويسة
                  <code className="text-amber-300 mx-1">Authorization: Bearer</code>. تغييره يعدّل
                  <code className="text-amber-300 mx-1">gateway-config.json</code> فورًا.
                </p>
                <div className="flex flex-wrap items-center gap-2">
                  <input
                    type="text"
                    dir="ltr"
                    placeholder="المفتاح الجديد (مثال: sk-gw-my-new-strong-key)"
                    value={newGatewayKey}
                    onChange={(e) => setNewGatewayKey(e.target.value)}
                    className="flex-1 min-w-64 bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-slate-200 outline-none focus:border-emerald-500 font-mono"
                  />
                  <button
                    onClick={handleChangeGatewayKey}
                    disabled={changingKey || !newGatewayKey.trim()}
                    className="px-4 py-2 text-xs text-white bg-emerald-600 hover:bg-emerald-500 rounded-lg font-medium transition disabled:opacity-50"
                  >
                    {changingKey ? "جارٍ التغيير..." : "تغيير المفتاح"}
                  </button>
                </div>
                <p className="text-[11px] text-slate-500">
                  يتطلب التأكيد — الواجهة ستنتقل للمفتاح الجديد تلقائيًا، ويلزم تحديثه في كل العملاء.
                </p>
              </div>

              {security ? (
                <>
                  {/* Admin sessions */}
                  <div className="bg-slate-900/50 border border-slate-800 rounded-xl p-5 space-y-3">
                    <div className="flex items-center justify-between">
                      <h3 className="text-sm font-semibold text-slate-200 flex items-center gap-2">
                        <ShieldCheck className="h-4 w-4 text-indigo-400" />
                        حماية لوحة الإدارة (Admin Login)
                      </h3>
                      <span
                        className={`text-[11px] px-2.5 py-1 rounded-full border font-medium ${
                          security.adminEnabled
                            ? "bg-emerald-950/60 text-emerald-300 border-emerald-600/40"
                            : "bg-amber-950/60 text-amber-300 border-amber-600/40"
                        }`}
                      >
                        {security.adminEnabled ? "مُفعّلة" : "معطّلة (الدخول بالمفتاح فقط)"}
                      </span>
                    </div>

                    <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-sm">
                      <div>
                        <label className="block text-xs text-slate-400 mb-1">
                          اسم مستخدم الإدارة (الحالي: {security.adminUsername || "—"})
                        </label>
                        <input
                          type="text"
                          dir="ltr"
                          placeholder="أدخل اسمًا جديدًا أو اتركه فارغًا"
                          onBlur={(e) => {
                            if (e.target.value.trim() && e.target.value.trim() !== security.adminUsername) {
                              handleSaveSecurity({ adminUsername: e.target.value.trim() }, "تم تحديث اسم مستخدم الإدارة.");
                            }
                            e.target.value = "";
                          }}
                          className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-slate-200 outline-none focus:border-indigo-500 text-xs"
                        />
                      </div>
                      <div>
                        <label className="block text-xs text-slate-400 mb-1">
                          كلمة مرور الإدارة {security.adminPasswordSet ? "(مضبوطة ✓)" : "(غير مضبوطة)"}
                        </label>
                        <input
                          type="password"
                          dir="ltr"
                          placeholder="كلمة مرور جديدة"
                          onBlur={(e) => {
                            if (e.target.value.trim()) {
                              handleSaveSecurity({ adminPassword: e.target.value.trim() }, "تم ضبط كلمة مرور الإدارة — أُنهيت كل الجلسات الحالية.");
                            }
                            e.target.value = "";
                          }}
                          className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-slate-200 outline-none focus:border-indigo-500 text-xs"
                        />
                      </div>
                      <div>
                        <label className="block text-xs text-slate-400 mb-1">الجلسات النشطة</label>
                        <div className="px-3 py-2 bg-slate-950 border border-slate-800 rounded-lg text-xs text-slate-300 font-mono">
                          {security.activeSessions} جلسة
                        </div>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-2 pt-1">
                      <button
                        onClick={() =>
                          handleSaveSecurity(
                            { adminEnabled: !security.adminEnabled },
                            security.adminEnabled ? "تم تعطيل حماية لوحة الإدارة." : "تم تفعيل حماية لوحة الإدارة."
                          )
                        }
                        disabled={savingSecurity}
                        className={`px-4 py-2 text-xs font-medium rounded-lg transition disabled:opacity-50 ${
                          security.adminEnabled
                            ? "bg-rose-600/80 hover:bg-rose-600 text-white"
                            : "bg-emerald-600/80 hover:bg-emerald-600 text-white"
                        }`}
                      >
                        {security.adminEnabled ? "تعطيل الحماية" : "تفعيل الحماية"}
                      </button>
                      <span className="text-[11px] text-slate-500">
                        عند التفعيل: دخول اللوحة المدمجة يتطلب /api/login باسم المستخدم وكلمة المرور، وتغييرهما يُنهي كل الجلسات فورًا.
                      </span>
                    </div>
                  </div>

                  {/* IP allowlist + rate limit */}
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                    <div className="bg-slate-900/50 border border-slate-800 rounded-xl p-5 space-y-3">
                      <h3 className="text-sm font-semibold text-slate-200">
                        قائمة IP المسموح بها (Allowlist)
                      </h3>
                      <p className="text-xs text-slate-400">
                        عنوان IP أو نطاق CIDR لكل سطر — فارغة = السماح للجميع (عنوان محلي مقترح: 127.0.0.1).
                      </p>
                      <textarea
                        rows={4}
                        dir="ltr"
                        value={allowlistDraft ?? security.allowlist.join("\n")}
                        onChange={(e) => setAllowlistDraft(e.target.value)}
                        placeholder={"127.0.0.1\n192.168.1.0/24"}
                        className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-slate-200 outline-none focus:border-emerald-500 font-mono"
                      />
                      <button
                        onClick={() =>
                          handleSaveSecurity(
                            { allowlist: (allowlistDraft ?? security.allowlist.join("\n")).split(/[\r\n,]+/).map(s => s.trim()).filter(Boolean) },
                            "تم حفظ قائمة IP المسموح بها."
                          )
                        }
                        disabled={savingSecurity}
                        className="px-4 py-2 text-xs text-white bg-emerald-600/80 hover:bg-emerald-600 rounded-lg font-medium transition disabled:opacity-50"
                      >
                        حفظ القائمة
                      </button>
                    </div>

                    <div className="bg-slate-900/50 border border-slate-800 rounded-xl p-5 space-y-3">
                      <h3 className="text-sm font-semibold text-slate-200">تحديد المعدل والزواحف</h3>
                      <div>
                        <label className="block text-xs text-slate-400 mb-1">
                          الحد الأقصى للطلبات في الدقيقة (0 = بلا حد)
                        </label>
                        <input
                          type="number"
                          min={0}
                          defaultValue={security.rateLimitPerMin}
                          key={`rl-${security.rateLimitPerMin}`}
                          onBlur={(e) => {
                            const v = Number(e.target.value) || 0;
                            if (v !== security.rateLimitPerMin) {
                              handleSaveSecurity({ rateLimitPerMin: v }, `تم ضبط الحد على ${v} طلب/دقيقة.`);
                            }
                          }}
                          className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-slate-200 outline-none focus:border-emerald-500 text-xs font-mono"
                        />
                      </div>
                      <div className="space-y-2 pt-1">
                        <label className="flex items-center justify-between gap-2 text-xs text-slate-300 cursor-pointer bg-slate-950 border border-slate-800 rounded-lg px-3 py-2">
                          <span>حظر زواحف الويب (User-Agents المعروفة)</span>
                          <input
                            type="checkbox"
                            checked={security.blockCrawlers}
                            onChange={(e) => handleSaveSecurity({ blockCrawlers: e.target.checked }, "تم تحديث حظر الزواحف.")}
                            className="rounded bg-slate-950 border-slate-700 text-emerald-600 focus:ring-0"
                          />
                        </label>
                        <label className="flex items-center justify-between gap-2 text-xs text-slate-300 cursor-pointer bg-slate-950 border border-slate-800 rounded-lg px-3 py-2">
                          <span>الثقة بترويسات الوكيل (X-Forwarded-For)</span>
                          <input
                            type="checkbox"
                            checked={security.trustProxyHeaders}
                            onChange={(e) => handleSaveSecurity({ trustProxyHeaders: e.target.checked }, "تم تحديث ترويسات الوكيل.")}
                            className="rounded bg-slate-950 border-slate-700 text-emerald-600 focus:ring-0"
                          />
                        </label>
                      </div>
                      <p className="text-[11px] text-slate-500">
                        فعّل ترويسات الوكيل فقط إن كانت البوابة خلف Reverse Proxy موثوق.
                      </p>
                    </div>
                  </div>
                </>
              ) : (
                <div className="bg-slate-900/30 border border-slate-800/60 p-8 rounded-xl text-center text-slate-500 text-sm">
                  تعذّر جلب إعدادات الأمان — تأكد من صحة مفتاح البوابة في الأعلى.
                </div>
              )}
            </div>
          )}

          {/* ===================== MEMORY TAB (OpenClaw Long-Term Memory) ===================== */}
          {activeTab === "memory" && (
            <div className="space-y-6">
              <div className="bg-slate-900/40 border border-slate-800 p-4 rounded-xl flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-lg font-bold text-slate-100 flex items-center gap-2">
                    <Sparkles className="h-5 w-5 text-purple-400" />
                    الذاكرة الدائمة للمساعد (Long-Term Memory)
                  </h2>
                  <p className="text-xs text-slate-400 mt-1">
                    ميزة مماثلة لـ OpenClaw: حقائق وتعليمات ثابتة تُحقن تلقائيًا في كل محادثة (عبر Playground أو Kilo Code)، ليتذكر المساعد تفضيلاتك وسياق مشروعك دائمًا.
                  </p>
                </div>
                <div className="text-xs font-mono px-3 py-1 bg-purple-950/60 text-purple-300 border border-purple-800/40 rounded-lg">
                  {memories.filter((m) => m.enabled).length} بنود نشطة
                </div>
              </div>

              {/* Add Memory Form */}
              <div className="bg-slate-900/50 border border-slate-800 rounded-xl p-5 space-y-3">
                <h3 className="text-sm font-semibold text-slate-200 flex items-center gap-2">
                  <Plus className="h-4 w-4 text-purple-400" />
                  إضافة حقيقة أو تفضيل جديد للذاكرة
                </h3>
                <form onSubmit={handleAddMemory} className="space-y-3">
                  <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
                    <div className="md:col-span-3">
                      <input
                        type="text"
                        placeholder="مثال: يفضل المستخدم كود TypeScript مع شروح باللغة العربية، أو: قاعدة البيانات تعمل على SQLite..."
                        value={newMemoryText}
                        onChange={(e) => setNewMemoryText(e.target.value)}
                        className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-slate-200 outline-none focus:border-purple-500"
                      />
                    </div>
                    <div>
                      <select
                        value={newMemoryCategory}
                        onChange={(e) => setNewMemoryCategory(e.target.value)}
                        className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-slate-200 outline-none focus:border-purple-500"
                      >
                        <option value="user_pref">تفضيل مستخدم (User Preference)</option>
                        <option value="project">سياق المشروع (Project Context)</option>
                        <option value="system">تعليمات عامة (System Guideline)</option>
                      </select>
                    </div>
                  </div>
                  <div className="flex justify-end">
                    <button
                      type="submit"
                      disabled={savingMemory || !newMemoryText.trim()}
                      className="px-4 py-2 bg-purple-600 hover:bg-purple-500 text-white rounded-lg text-xs font-medium transition disabled:opacity-40"
                    >
                      {savingMemory ? "جارٍ الحفظ..." : "حفظ في الذاكرة الدائمة"}
                    </button>
                  </div>
                </form>
              </div>

              {/* Memories List */}
              <div className="space-y-3">
                <h3 className="text-sm font-semibold text-slate-200">
                  البنود المخزنة ({memories.length})
                </h3>
                {memories.length === 0 ? (
                  <div className="bg-slate-900/30 border border-slate-800/60 p-8 rounded-xl text-center text-slate-500 text-sm">
                    لا توجد بنود محفوظة في الذاكرة الدائمة بعد. أضف أول حقيقة من النموذج أعلاه.
                  </div>
                ) : (
                  <div className="grid grid-cols-1 gap-2.5">
                    {memories.map((m) => (
                      <div
                        key={m.id}
                        className={`flex flex-wrap items-center justify-between gap-3 p-3.5 rounded-xl border text-xs transition ${
                          m.enabled
                            ? "bg-slate-900/60 border-slate-800 text-slate-200"
                            : "bg-slate-950/40 border-slate-900 text-slate-500 opacity-60"
                        }`}
                      >
                        <div className="flex items-center gap-3 flex-1 min-w-0">
                          <button
                            type="button"
                            onClick={() => handleToggleMemory(m.id)}
                            className={`h-5 w-9 rounded-full transition-colors relative shrink-0 ${
                              m.enabled ? "bg-purple-600" : "bg-slate-800"
                            }`}
                            title={m.enabled ? "تعطيل هذا البند" : "تفعيل هذا البند"}
                          >
                            <span
                              className={`block h-3.5 w-3.5 rounded-full bg-white transition-transform ${
                                m.enabled ? "translate-x-4" : "translate-x-1"
                              }`}
                            />
                          </button>
                          <span className="font-mono text-slate-200 truncate flex-1" dir="auto">{m.text}</span>
                        </div>

                        <div className="flex items-center gap-2">
                          <span className="px-2 py-0.5 rounded text-[10px] font-mono bg-purple-950/60 text-purple-300 border border-purple-800/40">
                            {m.category === "user_pref" ? "تفضيل" : m.category === "project" ? "مشروع" : "إرشادات"}
                          </span>
                          <button
                            type="button"
                            onClick={() => handleDeleteMemory(m.id)}
                            className="p-1 text-slate-500 hover:text-rose-400 transition"
                            title="حذف هذا البند"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}

          {/* ===================== PLAYGROUND TAB (Multi-turn Chat) ===================== */}
          {activeTab === "playground" && (
            <div className="space-y-4">
              {/* Header: model picker + stream toggle + settings */}
              <div className="bg-slate-900/50 border border-slate-800 rounded-xl p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h3 className="text-base font-semibold text-slate-200 flex items-center gap-2">
                      <MessageSquare className="h-4 w-4 text-indigo-400" />
                      الدردشة مع أي موديل (Multi-turn Chat)
                    </h3>
                    <p className="text-xs text-slate-400 mt-0.5">
                      محادثة كاملة مع أي مزود/موديل — مع سياق متعدد الأدوار، System Prompt، وإعدادات دقيقة.
                    </p>
                  </div>

                  <div className="flex flex-wrap items-center gap-3">
                    <button
                      type="button"
                      onClick={() => setArenaMode((v) => !v)}
                      className={`flex items-center gap-1.5 px-3 py-1.5 text-xs rounded-lg border transition ${
                        arenaMode
                          ? "bg-amber-950/60 text-amber-300 border-amber-600/50 shadow-sm shadow-amber-950 font-semibold"
                          : "bg-slate-950 text-slate-300 border-slate-700/50 hover:bg-slate-800"
                      }`}
                      title="مقارنة موديلين جنبًا إلى جنب مع إحصائيات السرعة والكمون في نفس الوقت"
                    >
                      <Swords className="h-3.5 w-3.5 text-amber-400" />
                      {arenaMode ? "المقارنة (Arena ⚔️)" : "مقارنة موديلين"}
                    </button>

                    {!arenaMode && (
                      <label className="flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={streamMode}
                          onChange={(e) => setStreamMode(e.target.checked)}
                          className="rounded bg-slate-950 border-slate-700 text-indigo-600 focus:ring-0"
                        />
                        <span>بث حي (SSE)</span>
                      </label>
                    )}

                    <button
                      onClick={() => setShowChatSettings((v) => !v)}
                      className="px-3 py-1.5 text-xs text-slate-300 bg-slate-950 hover:bg-slate-800 border border-slate-700/50 rounded-lg transition"
                    >
                      {showChatSettings ? "إخفاء الإعدادات" : "إعدادات المحادثة ⚙"}
                    </button>

                    <div className="flex flex-wrap items-center gap-2">
                      <div className={arenaMode ? "w-52" : "w-72"}>
                        <select
                          value={selectedModel}
                          onChange={(e) => setSelectedModel(e.target.value)}
                          className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-1.5 text-xs text-slate-200 outline-none focus:border-indigo-500 font-mono"
                        >
                          <option value="">— {arenaMode ? "الموديل A" : "اختر مزودًا ثم موديلًا"} —</option>
                          {providers.map((p) => {
                            const pModels = playgroundModels.filter(
                              (m) => m.provider === p.id && m.id.startsWith(p.id + "/")
                            );
                            if (pModels.length === 0) return null;
                            return (
                              <optgroup key={p.id} label={`${p.name} (${p.id})`}>
                                {pModels.map((m) => (
                                  <option key={m.id} value={m.id}>
                                    {m.id}
                                    {m.health === "fail" ? " ⚠ غير سليم" : ""}
                                  </option>
                                ))}
                              </optgroup>
                            );
                          })}
                          {playgroundModels.some((m) => m.provider === "chain") && (
                            <optgroup label="السلاسل (Chains)">
                              {playgroundModels
                                .filter((m) => m.provider === "chain")
                                .map((m) => (
                                  <option key={m.id} value={m.id}>
                                    {m.label}
                                  </option>
                                ))}
                            </optgroup>
                          )}
                        </select>
                      </div>

                      {arenaMode && (
                        <div className="w-52">
                          <select
                            value={arenaModelB}
                            onChange={(e) => setArenaModelB(e.target.value)}
                            className="w-full bg-slate-950 border border-amber-800/60 rounded-lg px-3 py-1.5 text-xs text-amber-200 outline-none focus:border-amber-500 font-mono"
                          >
                            <option value="">— الموديل B —</option>
                            {providers.map((p) => {
                              const pModels = playgroundModels.filter(
                                (m) => m.provider === p.id && m.id.startsWith(p.id + "/")
                              );
                              if (pModels.length === 0) return null;
                              return (
                                <optgroup key={p.id} label={`${p.name} (${p.id})`}>
                                  {pModels.map((m) => (
                                    <option key={m.id} value={m.id}>
                                      {m.id}
                                      {m.health === "fail" ? " ⚠ غير سليم" : ""}
                                    </option>
                                  ))}
                                </optgroup>
                              );
                            })}
                          </select>
                        </div>
                      )}
                    </div>
                  </div>
                </div>

                {/* Chat settings (system prompt + temperature + max tokens) */}
                {showChatSettings && (
                  <div className="grid grid-cols-1 md:grid-cols-3 gap-3 pt-2 border-t border-slate-800/80">
                    <PromptPresets currentPrompt={systemPrompt} onApply={setSystemPrompt} disabled={testing} />
                    <div className="md:col-span-1">
                      <label className="block text-[11px] text-slate-400 mb-1">System Prompt</label>
                      <textarea
                        rows={3}
                        dir="auto"
                        placeholder="مثال: أنت مساعد خبير في DevOps يجيب بإيجاز..."
                        value={systemPrompt}
                        onChange={(e) => setSystemPrompt(e.target.value)}
                        className="w-full bg-slate-950 border border-slate-800 rounded-lg p-2.5 text-xs text-slate-200 outline-none focus:border-indigo-500"
                      />
                    </div>
                    <div>
                      <label className="block text-[11px] text-slate-400 mb-1">
                        Temperature: <span className="font-mono text-amber-400">{temperature.toFixed(2)}</span>
                      </label>
                      <input
                        type="range"
                        min={0}
                        max={2}
                        step={0.05}
                        value={temperature}
                        onChange={(e) => setTemperature(Number(e.target.value))}
                        className="w-full accent-indigo-500 mt-3"
                      />
                      <p className="text-[10px] text-slate-500 mt-1">أقل = أكثر التزامًا، أعلى = أكثر إبداعًا</p>
                    </div>
                    <div>
                      <label className="block text-[11px] text-slate-400 mb-1">Max Tokens</label>
                      <input
                        type="number"
                        min={16}
                        max={32000}
                        value={maxTokens}
                        onChange={(e) => setMaxTokens(Number(e.target.value) || 1024)}
                        className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-slate-200 outline-none focus:border-indigo-500 font-mono"
                      />
                      <p className="text-[10px] text-slate-500 mt-1">الحد الأقصى لطول رد الموديل</p>
                    </div>
                  </div>
                )}

                {/* Diagnostics strip */}
                {lastDiagHeaders && (
                  <div className="flex flex-wrap items-center gap-3 text-[11px] font-mono text-slate-400 bg-slate-950 px-3 py-1.5 rounded-lg border border-slate-800">
                    {lastDiagHeaders.provider && (
                      <span>المزود: <strong className="text-indigo-400">{lastDiagHeaders.provider}</strong></span>
                    )}
                    {lastDiagHeaders.model && (
                      <span>النموذج: <strong className="text-cyan-400">{lastDiagHeaders.model}</strong></span>
                    )}
                    {lastDiagHeaders.keyMasked && (
                      <span>المفتاح: <strong className="text-amber-400">{lastDiagHeaders.keyMasked}</strong></span>
                    )}
                    {lastDiagHeaders.attempts && (
                      <span>المحاولات: <strong className="text-emerald-400">{lastDiagHeaders.attempts}</strong></span>
                    )}
                    {lastDiagHeaders.cacheStatus && (
                      <span className="flex items-center gap-1">
                        الكاش:{" "}
                        <strong
                          className={`px-1.5 py-0.5 rounded text-[10px] font-sans ${
                            lastDiagHeaders.cacheStatus === "HIT"
                              ? "bg-emerald-950/80 text-emerald-300 border border-emerald-600/50"
                              : "bg-slate-800 text-slate-300 border border-slate-700"
                          }`}
                        >
                          {lastDiagHeaders.cacheStatus}
                        </strong>
                      </span>
                    )}
                  </div>
                )}
              </div>

              {/* Chat body: Arena view OR conversations sidebar + messages */}
              {chatStorageError && (
                <p role="alert" className="rounded-lg border border-amber-700/50 bg-amber-950/30 p-3 text-xs text-amber-200">
                  {chatStorageError}
                </p>
              )}

              {arenaMode ? (
                <div className="flex flex-col bg-slate-900/50 border border-slate-800 rounded-xl overflow-hidden min-h-[460px]">
                  <div className="p-3 border-b border-slate-800 bg-slate-950/60 flex flex-wrap items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-amber-300 flex items-center gap-1.5">
                      <Swords className="h-4 w-4" /> ساحة مقارنة الموديلات جنباً إلى جنب (Model Arena)
                    </span>
                    <span className="text-[11px] text-slate-400">
                      يتم إرسال الرسالة لكلا الموديلين في نفس الوقت للمقارنة الحية في السرعة وجودة الإجابة والكمون
                    </span>
                  </div>

                  <div className="flex-1 grid grid-cols-1 md:grid-cols-2 divide-y md:divide-y-0 md:divide-x md:divide-x-reverse divide-slate-800 p-4 gap-4 overflow-y-auto max-h-[55vh]">
                    {/* Model A */}
                    <div className="space-y-2 flex flex-col min-h-[220px]">
                      <div className="flex items-center justify-between border-b border-slate-800 pb-2">
                        <span className="font-mono text-xs font-semibold text-indigo-300 truncate">
                          الموديل A: {selectedModel || "(اختر الموديل الأول أعلاه)"}
                        </span>
                        {arenaResponseA?.latency && (
                          <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-indigo-950 text-indigo-300 border border-indigo-700/50">
                            {arenaResponseA.latency}ms {arenaResponseA.tokens ? `• ${arenaResponseA.tokens}` : ""}
                          </span>
                        )}
                      </div>
                      <div className="flex-1 bg-slate-950/70 rounded-xl p-3.5 border border-slate-800 text-xs text-slate-200 whitespace-pre-wrap leading-relaxed overflow-y-auto">
                        {arenaTesting && !arenaResponseA ? (
                          <div className="flex items-center gap-2 text-indigo-400 animate-pulse text-xs py-8 justify-center">
                            <Bot className="h-4 w-4" /> جاري التوليد من الموديل A...
                          </div>
                        ) : arenaResponseA ? (
                          <>
                            {arenaResponseA.text}
                            {!arenaResponseA.error && (
                              <div className="mt-3 pt-2 border-t border-slate-800 flex justify-end">
                                <button
                                  type="button"
                                  onClick={() => handleCopyMessage(arenaResponseA.text)}
                                  className="flex items-center gap-1 text-[11px] text-slate-400 hover:text-indigo-400 transition"
                                >
                                  <Copy className="h-3 w-3" /> نسخ
                                </button>
                              </div>
                            )}
                          </>
                        ) : (
                          <div className="text-center text-slate-600 py-12">
                            اختر الموديل A ثم اكتب رسالتك واضغط «مقارنة الموديلين»
                          </div>
                        )}
                      </div>
                    </div>

                    {/* Model B */}
                    <div className="space-y-2 flex flex-col min-h-[220px]">
                      <div className="flex items-center justify-between border-b border-slate-800 pb-2">
                        <span className="font-mono text-xs font-semibold text-amber-300 truncate">
                          الموديل B: {arenaModelB || "(اختر الموديل الثاني أعلاه)"}
                        </span>
                        {arenaResponseB?.latency && (
                          <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-amber-950 text-amber-300 border border-amber-700/50">
                            {arenaResponseB.latency}ms {arenaResponseB.tokens ? `• ${arenaResponseB.tokens}` : ""}
                          </span>
                        )}
                      </div>
                      <div className="flex-1 bg-slate-950/70 rounded-xl p-3.5 border border-slate-800 text-xs text-slate-200 whitespace-pre-wrap leading-relaxed overflow-y-auto">
                        {arenaTesting && !arenaResponseB ? (
                          <div className="flex items-center gap-2 text-amber-400 animate-pulse text-xs py-8 justify-center">
                            <Bot className="h-4 w-4" /> جاري التوليد من الموديل B...
                          </div>
                        ) : arenaResponseB ? (
                          <>
                            {arenaResponseB.text}
                            {!arenaResponseB.error && (
                              <div className="mt-3 pt-2 border-t border-slate-800 flex justify-end">
                                <button
                                  type="button"
                                  onClick={() => handleCopyMessage(arenaResponseB.text)}
                                  className="flex items-center gap-1 text-[11px] text-slate-400 hover:text-amber-400 transition"
                                >
                                  <Copy className="h-3 w-3" /> نسخ
                                </button>
                              </div>
                            )}
                          </>
                        ) : (
                          <div className="text-center text-slate-600 py-12">
                            اختر الموديل B ثم اكتب رسالتك واضغط «مقارنة الموديلين»
                          </div>
                        )}
                      </div>
                    </div>
                  </div>

                  {/* Arena Composer */}
                  <div className="border-t border-slate-800 p-3 flex items-end gap-2 bg-slate-950">
                    <textarea
                      rows={2}
                      dir="auto"
                      placeholder={
                        selectedModel && arenaModelB
                          ? `اكتب الاستفسار للمقارنة بين ${selectedModel} و ${arenaModelB}...`
                          : "اختر الموديلين A و B من القائمة أعلاه لبدء المقارنة..."
                      }
                      value={prompt}
                      onChange={(e) => setPrompt(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" && !e.shiftKey) {
                          e.preventDefault();
                          handleArenaSend();
                        }
                      }}
                      className="flex-1 bg-slate-900 border border-slate-800 rounded-lg p-3 text-sm text-slate-200 outline-none focus:border-amber-500 resize-none"
                    />
                    <button
                      type="button"
                      onClick={handleArenaSend}
                      disabled={arenaTesting || !selectedModel || !arenaModelB || !prompt.trim()}
                      className="flex items-center gap-2 px-5 py-3 bg-amber-600 hover:bg-amber-500 text-slate-950 font-semibold rounded-lg text-sm transition disabled:opacity-40"
                    >
                      <Swords className="h-4 w-4" />
                      {arenaTesting ? "جارٍ المقارنة..." : "مقارنة الموديلين"}
                    </button>
                  </div>
                </div>
              ) : (
              <div className="flex flex-col lg:flex-row gap-4 items-stretch">
                {/* Conversations sidebar */}
                <div className="w-full lg:w-56 shrink-0 bg-slate-900/40 border border-slate-800 rounded-xl p-3 flex flex-col gap-2">
                  <button
                    onClick={handleNewConversation}
                    disabled={testing}
                    className="flex items-center justify-center gap-2 w-full px-3 py-2 bg-indigo-600/80 hover:bg-indigo-600 text-white text-xs font-medium rounded-lg transition"
                  >
                    <Plus className="h-3.5 w-3.5" />
                    محادثة جديدة
                  </button>
                  <div className="text-[10px] text-slate-500 px-1">
                    {conversations.length} محادثة محفوظة (محليًا في المتصفح)
                  </div>
                  <input
                    type="search"
                    aria-label="البحث في المحادثات"
                    placeholder="ابحث في عناوين المحادثات..."
                    value={conversationSearch}
                    onChange={(e) => setConversationSearch(e.target.value)}
                    className="w-full rounded-lg border border-slate-800 bg-slate-950 p-2 text-xs text-slate-200"
                  />
                  <div className="flex flex-col gap-1.5 max-h-[60vh] overflow-y-auto">
                    {conversations
                      .filter((c) => c.title.toLowerCase().includes(conversationSearch.trim().toLowerCase()))
                      .slice()
                      .reverse()
                      .map((c) => (
                        <div
                          key={c.id}
                          className={`group flex items-center gap-1 px-2.5 py-2 rounded-lg border text-xs cursor-pointer transition ${
                            c.id === activeConvId
                              ? "bg-indigo-950/60 border-indigo-700/50 text-indigo-200"
                              : "bg-slate-950/50 border-slate-800 text-slate-300 hover:bg-slate-800/50"
                          }`}
                          onClick={() => {
                            if (testing) return;
                            setActiveConvId(c.id);
                            setSelectedModel(c.model);
                            setLastDiagHeaders(null);
                          }}
                        >
                          <MessageSquare className="h-3 w-3 shrink-0 opacity-60" />
                          <span className="truncate flex-1" title={c.title}>{c.title}</span>
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              handleDeleteConversation(c.id);
                            }}
                            disabled={testing}
                            className="text-slate-500 hover:text-rose-400 transition p-0.5 disabled:opacity-30"
                            title="حذف المحادثة"
                          >
                            <Trash2 className="h-3 w-3" />
                          </button>
                        </div>
                      ))}
                  </div>
                </div>

                {/* Messages area */}
                <div className="min-w-0 flex-1 flex flex-col bg-slate-900/50 border border-slate-800 rounded-xl overflow-hidden min-h-[400px]">
                  {activeConversation && (
                    <form
                      key={activeConversation.id + activeConversation.title}
                      onSubmit={(e) => {
                        e.preventDefault();
                        handleRenameConversation(String(new FormData(e.currentTarget).get("title") ?? ""));
                      }}
                      className="flex flex-wrap items-center gap-2 border-b border-slate-800 p-3"
                    >
                      <input
                        name="title" required maxLength={120}
                        aria-label="عنوان المحادثة"
                        defaultValue={activeConversation.title}
                        disabled={testing}
                        className="min-w-0 flex-1 rounded-lg border border-slate-800 bg-slate-950 p-2 text-xs text-slate-200"
                      />
                      <button type="submit" disabled={testing} className="rounded-lg bg-slate-800 px-3 py-2 text-xs disabled:opacity-40">حفظ الاسم</button>
                      <button type="button" onClick={handleExportConversation} disabled={testing} className="flex items-center gap-1 rounded-lg bg-indigo-950 px-3 py-2 text-xs disabled:opacity-40">
                        <FileDown className="h-3.5 w-3.5" /> تصدير نصي
                      </button>
                    </form>
                  )}
                  <div ref={chatScrollRef} className="flex-1 overflow-y-auto p-4 space-y-4 max-h-[55vh]">
                    {!activeConversation || activeConversation.messages.length === 0 ? (
                      <div className="h-full flex flex-col items-center justify-center text-center text-slate-500 text-sm py-12">
                        <Bot className="h-10 w-10 text-slate-600 mb-3" />
                        <p>ابدأ محادثة جديدة مع أي موديل من القائمة أعلاه.</p>
                        <p className="text-[11px] text-slate-600 mt-1">
                          السياق الكامل للمحادثة يُرسل مع كل رسالة — كما في ChatGPT/OpenWebUI.
                        </p>
                      </div>
                    ) : (
                      activeConversation.messages.map((m, i) => (
                        <div
                          key={i}
                          className={`flex gap-2.5 ${m.role === "user" ? "flex-row-reverse" : ""}`}
                        >
                          <div
                            className={`h-7 w-7 rounded-lg flex items-center justify-center shrink-0 border ${
                              m.role === "user"
                                ? "bg-indigo-950 text-indigo-300 border-indigo-700/50"
                                : "bg-slate-800 text-slate-300 border-slate-700"
                            }`}
                          >
                            {m.role === "user" ? <User className="h-3.5 w-3.5" /> : <Bot className="h-3.5 w-3.5" />}
                          </div>
                          <div className={`max-w-[85%] group ${m.role === "user" ? "items-end" : ""}`}>
                            <div
                              dir="auto"
                              className={`px-3.5 py-2.5 rounded-xl text-sm leading-relaxed whitespace-pre-wrap ${
                                m.role === "user"
                                  ? "bg-indigo-600/25 text-slate-100 border border-indigo-500/30"
                                  : m.error
                                  ? "bg-rose-950/30 text-rose-200 border border-rose-800/50"
                                  : "bg-slate-950/80 text-slate-200 border border-slate-800"
                              }`}
                            >
                              {m.content || (testing && i === (activeConversation.messages.length - 1) ? (
                                <span className="text-slate-500 animate-pulse">الموديل يكتب...</span>
                              ) : "")}
                            </div>
                            <div className="flex items-center gap-2 mt-1 px-1">
                              <span className="text-[10px] text-slate-600 font-mono">
                                {new Date(m.ts).toLocaleTimeString()}
                              </span>
                              {m.role === "assistant" && (m.tokensIn || m.tokensOut) && (
                                <span className="text-[10px] text-cyan-500/80 font-mono">
                                  {m.tokensIn}/{m.tokensOut} tokens
                                </span>
                              )}
                              {m.role === "assistant" && m.content && (
                                <button
                                  onClick={() => handleCopyMessage(m.content)}
                                  className="opacity-0 group-hover:opacity-100 text-slate-500 hover:text-indigo-400 transition"
                                  title="نسخ الرسالة"
                                >
                                  <Copy className="h-3 w-3" />
                                </button>
                              )}
                            </div>
                          </div>
                        </div>
                      ))
                    )}
                  </div>

                  {/* Composer */}
                  <div className="border-t border-slate-800 p-3 space-y-2">
                    {activeConversation && activeConversation.messages.length > 0 && (
                      <div className="flex items-center gap-2 px-1">
                        <button
                          onClick={handleRegenerate}
                          disabled={testing || activeConversation.messages.length < 2}
                          className="flex items-center gap-1.5 px-2.5 py-1 text-[11px] text-indigo-300 bg-indigo-950/40 hover:bg-indigo-900/40 border border-indigo-800/40 rounded-lg transition disabled:opacity-40"
                          title="إعادة توليد آخر رد (بنفس السياق)"
                        >
                          <RotateCcw className="h-3 w-3" />
                          إعادة التوليد
                        </button>
                        <button
                          onClick={handleClearConversation}
                          disabled={testing}
                          className="flex items-center gap-1.5 px-2.5 py-1 text-[11px] text-slate-400 bg-slate-950 hover:bg-slate-800 border border-slate-800 rounded-lg transition disabled:opacity-40"
                          title="مسح كل رسائل المحادثة (تبقى في القائمة فارغة)"
                        >
                          <Trash2 className="h-3 w-3" />
                          مسح الرسائل
                        </button>
                      </div>
                    )}
                    <div className="flex items-end gap-2">
                    <textarea
                      rows={2}
                      dir="auto"
                      placeholder={
                        selectedModel
                          ? `اكتب رسالتك إلى ${selectedModel}... (Enter للإرسال، Shift+Enter لسطر جديد)`
                          : "اختر موديلًا أولًا من القائمة أعلاه..."
                      }
                      value={prompt}
                      onChange={(e) => setPrompt(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" && !e.shiftKey) {
                          e.preventDefault();
                          handleChatSend();
                        }
                      }}
                      disabled={!selectedModel}
                      className="flex-1 bg-slate-950 border border-slate-800 rounded-lg p-3 text-sm text-slate-200 outline-none focus:border-indigo-500 disabled:opacity-50 resize-none"
                    />
                    {testing ? (
                      <button
                        onClick={handleStopGeneration}
                        className="flex items-center gap-2 px-5 py-3 bg-rose-600 hover:bg-rose-500 text-white font-medium rounded-lg text-sm transition"
                        title="إيقاف التوليد فورًا"
                      >
                        <X className="h-4 w-4" />
                        إيقاف
                      </button>
                    ) : (
                      <button
                        onClick={handleChatSend}
                        disabled={!selectedModel || !prompt.trim()}
                        className="flex items-center gap-2 px-5 py-3 bg-indigo-600 hover:bg-indigo-500 text-white font-medium rounded-lg text-sm transition disabled:opacity-50"
                      >
                        <Send className="h-4 w-4" />
                        إرسال
                      </button>
                    )}
                    </div>
                  </div>
                </div>
              </div>
              )}
            </div>
          )}
        </main>

        {/* Edit Provider Modal */}
        {editingProv && (
          <div
            className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/80 backdrop-blur-sm"
            onClick={() => setEditingProv(null)}
          >
            <div
              className="bg-slate-900 border border-slate-700 rounded-2xl max-w-lg w-full max-h-[90vh] overflow-y-auto p-6 space-y-4 shadow-2xl"
              onClick={(e) => e.stopPropagation()}
            >
              <div className="flex items-center justify-between">
                <h3 className="text-base font-semibold text-slate-100">
                  تعديل المزود: <span className="font-mono text-indigo-400">{editingProv.id}</span>
                </h3>
                <button
                  onClick={() => setEditingProv(null)}
                  className="p-1.5 text-slate-500 hover:text-slate-200 hover:bg-slate-800 rounded-lg transition"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-sm">
                <div>
                  <label className="block text-xs text-slate-400 mb-1">اسم المزود</label>
                  <input
                    type="text"
                    value={editForm.name}
                    onChange={(e) => setEditForm({ ...editForm, name: e.target.value })}
                    className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-slate-200 outline-none focus:border-indigo-500 text-xs"
                  />
                </div>
                <div>
                  <label className="block text-xs text-slate-400 mb-1">Base URL</label>
                  <input
                    type="text"
                    dir="ltr"
                    value={editForm.baseUrl}
                    onChange={(e) => setEditForm({ ...editForm, baseUrl: e.target.value })}
                    className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-slate-200 outline-none focus:border-indigo-500 text-xs font-mono"
                  />
                </div>
                <div>
                  <label className="block text-xs text-slate-400 mb-1">نوع الواجهة</label>
                  <select
                    value={editForm.apiType}
                    onChange={(e) => setEditForm({ ...editForm, apiType: e.target.value })}
                    className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-slate-200 outline-none focus:border-indigo-500 text-xs"
                  >
                    <option value="openai">OpenAI Standard</option>
                    <option value="manus">Manus (Task-based)</option>
                  </select>
                </div>
                <div>
                  <label className="block text-xs text-slate-400 mb-1">طريقة المصادقة</label>
                  <select
                    value={editForm.authStyle}
                    onChange={(e) => setEditForm({ ...editForm, authStyle: e.target.value })}
                    className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-slate-200 outline-none focus:border-indigo-500 text-xs"
                  >
                    <option value="bearer">Bearer Token</option>
                    <option value="api_key">API_KEY Header</option>
                    <option value="x_api_key">X-API-Key</option>
                  </select>
                </div>
              </div>

              <div>
                <label className="block text-xs text-slate-400 mb-1">
                  المفتاح الأساسي (الحالي: <span className="font-mono text-amber-400/80">{editingProv.apiKeyMasked}</span> — اتركه فارغًا للإبقاء عليه)
                </label>
                <input
                  type="password"
                  dir="ltr"
                  placeholder="أدخل مفتاحًا أساسيًا جديدًا فقط إن أردت تغييره"
                  value={editForm.apiKeyRaw}
                  onChange={(e) => setEditForm({ ...editForm, apiKeyRaw: e.target.value })}
                  className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-slate-200 outline-none focus:border-indigo-500 text-xs font-mono"
                />
              </div>

              <div>
                <label className="block text-xs text-slate-400 mb-1">
                  المفاتيح الاحتياطية للتدوير (مفتاح لكل سطر — هؤلاء فقط سيحلّون محل الحاليين)
                </label>
                <textarea
                  rows={3}
                  dir="ltr"
                  value={editForm.apiKeysRaw}
                  onChange={(e) => setEditForm({ ...editForm, apiKeysRaw: e.target.value })}
                  className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-slate-200 outline-none focus:border-indigo-500 text-xs font-mono"
                />
              </div>

              <div className="flex items-center justify-between pt-2">
                <span className="text-[11px] text-slate-500">
                  التغييرات تُحفظ في gateway-config.json فورًا وتُصفَّر دورة المفاتيح
                </span>
                <div className="flex items-center gap-2">
                  <button
                    onClick={() => setEditingProv(null)}
                    className="px-4 py-2 text-xs text-slate-300 bg-slate-800 hover:bg-slate-700 rounded-lg transition"
                  >
                    إلغاء
                  </button>
                  <button
                    onClick={handleSaveEditProvider}
                    disabled={savingEdit}
                    className="px-5 py-2 text-xs text-white bg-indigo-600 hover:bg-indigo-500 rounded-lg font-medium transition disabled:opacity-50"
                  >
                    {savingEdit ? "جارٍ الحفظ..." : "حفظ التعديلات"}
                  </button>
                </div>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
