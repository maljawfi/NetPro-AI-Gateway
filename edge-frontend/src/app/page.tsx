"use client";

import React, { useEffect, useState, useRef } from "react";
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

interface Chain {
  alias: string;
  members: string[];
  strategy?: string;
  weights?: Record<string, number>;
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
  const [activeTab, setActiveTab] = useState<"overview" | "providers" | "circuits" | "telemetry" | "chains" | "playground">("overview");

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
  const [response, setResponse] = useState("");
  const [testing, setTesting] = useState(false);
  const [streamMode, setStreamMode] = useState(false);
  const [lastDiagHeaders, setLastDiagHeaders] = useState<{
    provider?: string;
    model?: string;
    attempts?: string;
    keyMasked?: string;
    cacheStatus?: string;
  } | null>(null);

  const [apiKey, setApiKey] = useState("");

  // Load persisted Gateway Auth Key from localStorage on client mount
  useEffect(() => {
    if (typeof window !== "undefined") {
      const savedKey = localStorage.getItem("netpro_gateway_key");
      if (savedKey !== null) {
        setApiKey(savedKey);
      } else {
        setApiKey("sk-gw-strong-random-key");
      }
    }
  }, []);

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

  const fetchGatewayData = async () => {
    setLoading(true);
    const headers: Record<string, string> = { Accept: "application/json" };
    if (apiKey) {
      headers["Authorization"] = `Bearer ${apiKey}`;
    }

    try {
      try {
        const infoRes = await fetch("/api/info", { headers });
        if (infoRes.ok) {
          const infoData = await infoRes.json();
          setInfo(infoData);
          // Sync ports form with current active values
          setPortsForm({
            gatewayPort: String(infoData.gatewayPort ?? infoData.port ?? 8787),
            frontendPort: String(infoData.frontendPort ?? 3000),
          });
        }
      } catch (err) {
        console.warn("Failed fetching /api/info:", err);
      }

      try {
        const provRes = await fetch("/api/providers", { headers });
        if (provRes.ok) {
          const provData = await provRes.json();
          setProviders(provData.providers || []);
          if (provData.providers?.length > 0 && !selectedModel) {
            const first = provData.providers[0];
            setSelectedModel(first.modelsSample?.[0] ? `${first.id}/${first.modelsSample[0]}` : `${first.id}/default`);
          }
        }
      } catch (err) {
        console.warn("Failed fetching /api/providers:", err);
      }

      try {
        const circuitRes = await fetch("/api/circuit", { headers });
        if (circuitRes.ok) {
          const circuitData = await circuitRes.json();
          setCircuits(circuitData.providers || []);
          if (circuitData.config) {
            setCircuitConfig({
              failureThreshold: circuitData.config.failureThreshold ?? 5,
              recoveryTimeoutSecs: circuitData.config.recoveryTimeoutSecs ?? 30,
              halfOpenProbes: circuitData.config.halfOpenProbes ?? 1,
            });
          }
        }
      } catch (err) {
        console.warn("Failed fetching /api/circuit:", err);
      }

      try {
        const chainsRes = await fetch("/api/chains", { headers });
        if (chainsRes.ok) {
          const chainsData = await chainsRes.json();
          setChains(chainsData.chains || []);
        }
      } catch (err) {
        console.warn("Failed fetching /api/chains:", err);
      }

      // 5. Fetch Cache Stats (graceful fallback for Python gateway)
      try {
        const cacheRes = await fetch("/api/cache", { headers });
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
        const telemetryRes = await fetch("/api/telemetry", { headers });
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
  };

  useEffect(() => {
    fetchGatewayData();
  }, []);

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
  }, [autoRefresh, autoRefreshInterval, apiKey]);

  const handleResetAllCircuits = async () => {
    if (!confirm("هل أنت متأكد من إعادة ضبط جميع قواطع الدائرة لجميع المزودين؟")) return;
    setResettingAll(true);
    try {
      const res = await fetch("/api/circuit/reset", {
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
      const res = await fetch(`/api/circuit/${encodeURIComponent(providerId)}`, {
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
      const res = await fetch(`/api/providers/${encodeURIComponent(providerId)}/keys/reset`, {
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

  const handleClearCache = async () => {
    setClearingCache(true);
    try {
      const res = await fetch("/api/cache/clear", {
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
      const res = await fetch("/api/config/reload", {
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
      const res = await fetch("/api/config/ports", {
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

  const handleResetTelemetry = async () => {
    if (!confirm("هل أنت متأكد من مسح سجل الطلبات وتصفير جميع إحصاءات الاستهلاك؟")) return;
    setResettingTelemetry(true);
    try {
      const res = await fetch("/api/telemetry/reset", {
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
        showNotice("info", "إحصاءات الطلبات غير مفعّلة في محرك البوابة الحالي (Python).");
        setTelemetrySupported(false);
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
      const res = await fetch("/api/providers", {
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
        showNotice("success", `تمت إضافة المزود [${newProv.name}] مع ${parsedKeys.length || 1} مفتاح.`);
        setNewProv({
          name: "",
          baseUrl: "https://api.manus.ai",
          apiKeysRaw: "",
          apiType: "manus",
          authStyle: "api_key",
        });
        fetchGatewayData();
      } else {
        showNotice("error", `فشلت الإضافة: ${data.error?.message || res.statusText}`);
      }
    } catch (err: any) {
      showNotice("error", `خطأ اتصال: ${err.message}`);
    }
  };

  const handleDeleteProvider = async (id: string) => {
    if (!confirm(`هل أنت متأكد من حذف المزود: ${id}؟`)) return;
    try {
      const res = await fetch(`/api/providers/${encodeURIComponent(id)}`, {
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

  const handlePlaygroundSend = async () => {
    if (!prompt.trim()) return;
    setTesting(true);
    setResponse("");
    setLastDiagHeaders(null);

    try {
      const res = await fetch("/v1/chat/completions", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${apiKey}`,
        },
        body: JSON.stringify({
          model: selectedModel,
          messages: [{ role: "user", content: prompt }],
          stream: streamMode,
        }),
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

        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          const chunk = decoder.decode(value, { stream: true });
          const lines = chunk.split("\n");

          for (const line of lines) {
            const trimmed = line.trim();
            if (!trimmed || !trimmed.startsWith("data:")) continue;
            const dataStr = trimmed.slice(5).trim();
            if (dataStr === "[DONE]") continue;

            try {
              const parsed = JSON.parse(dataStr);
              const delta = parsed.choices?.[0]?.delta?.content || "";
              accumulated += delta;
              setResponse(accumulated);
            } catch {}
          }
        }
      } else {
        const data = await res.json();
        if (res.ok) {
          setResponse(data.choices?.[0]?.message?.content || JSON.stringify(data, null, 2));
        } else {
          setResponse(`❌ خطأ (${res.status}): ${data.error?.message || JSON.stringify(data)}`);
        }
      }
    } catch (err: any) {
      setResponse(`❌ خطأ اتصال: ${err.message}`);
    } finally {
      setTesting(false);
      fetchGatewayData();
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
      {/* Top Header */}
      <header className="border-b border-slate-800 bg-slate-900/60 backdrop-blur-md px-6 py-4 flex flex-wrap items-center justify-between gap-4 sticky top-0 z-20">
        <div className="flex items-center gap-3">
          <div className="p-2 bg-indigo-600/20 text-indigo-400 rounded-lg border border-indigo-500/30 shadow-sm shadow-indigo-950">
            <Zap className="h-6 w-6" />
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
          <div className="flex items-center gap-2 bg-slate-900 border border-slate-800 rounded-lg px-3 py-1.5 text-xs text-slate-400 focus-within:border-indigo-500 transition">
            <Key className="h-3.5 w-3.5 text-amber-400 shrink-0" />
            <input
              type="password"
              value={apiKey}
              onChange={(e) => handleApiKeyChange(e.target.value)}
              placeholder="مفتاح البوابة (Bearer Key)"
              className="bg-transparent border-none text-slate-200 outline-none text-xs w-44 font-mono placeholder:text-slate-600"
            />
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
            <KeyRound className="h-3.5 w-3.5 text-amber-400/80" title="تدوير المفاتيح مفعّل" />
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

                      <div className="flex items-center justify-between pt-1">
                        <span className="text-[11px] text-slate-400">
                          صلاحية التخزين: <strong>{cacheStats?.ttlSecs ?? 300} ثانية</strong> (طرد تلقائي بالـ LRU)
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
                <h3 className="text-base font-semibold text-slate-200">المزودون ومجموعات المفاتيح</h3>
                <div className="grid grid-cols-1 gap-4">
                  {providers.map((p) => {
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
                              onClick={() => handleResetProviderKeys(p.id)}
                              disabled={isResettingKeys}
                              className="flex items-center gap-1 px-2.5 py-1 text-xs text-amber-300 bg-amber-950/30 hover:bg-amber-900/40 border border-amber-800/40 rounded-lg transition"
                              title="إعادة تصفير دورة المفاتيح وإلغاء فترات التهدئة"
                            >
                              <RotateCcw className={`h-3 w-3 ${isResettingKeys ? "animate-spin" : ""}`} />
                              تصفير دورة المفاتيح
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
                      </div>
                    );
                  })}
                </div>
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

              {chains.length === 0 ? (
                <div className="bg-slate-900/30 border border-slate-800/60 p-8 rounded-xl text-center text-slate-500 text-sm">
                  لا توجد سلاسل احتياط معرّفة في <code className="text-slate-400">gateway-config.json</code> بعد.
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
                              chain.strategy === "fastest" || chain.strategy === "latency"
                                ? "bg-cyan-950 text-cyan-300 border-cyan-700/50"
                                : chain.strategy === "priority"
                                ? "bg-amber-950 text-amber-300 border-amber-700/50"
                                : "bg-indigo-950 text-indigo-300 border-indigo-700/40"
                            }`}
                          >
                            استراتيجية: {chain.strategy || "ordered"}
                          </span>
                          {(chain.strategy === "fastest" || chain.strategy === "latency") && (
                            <span className="text-[10px] text-slate-500 font-mono" title="تُرتّب العناصر ديناميكياً حسب أقل EMA Latency">
                              (ترتيب حي حسب الأسرع)
                            </span>
                          )}
                        </div>
                        <span className="text-xs text-slate-400">عدد العناصر: {chain.members.length}</span>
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
                <div className="bg-slate-900/30 border border-slate-800/60 p-8 rounded-xl text-center text-slate-500 text-sm">
                  إحصاءات الاستهلاك وسجل الطلبات غير مفعّلة في بوابة Python الحالية.
                </div>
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

          {/* ===================== PLAYGROUND TAB ===================== */}
          {activeTab === "playground" && (
            <div className="space-y-4">
              <div className="bg-slate-900/50 border border-slate-800 rounded-xl p-5 space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-4">
                  <div>
                    <h3 className="text-base font-semibold text-slate-200">Playground تجربة التوجيه والتدوير</h3>
                    <p className="text-xs text-slate-400 mt-0.5">
                      جرّب موديل مباشر أو اسم سلسلة لملاحظة تدوير المفاتيح وترويسات الرد التشخيصية.
                    </p>
                  </div>

                  <div className="flex items-center gap-3">
                    <label className="flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={streamMode}
                        onChange={(e) => setStreamMode(e.target.checked)}
                        className="rounded bg-slate-950 border-slate-700 text-indigo-600 focus:ring-0"
                      />
                      <span>تدفق البث الحي (Streaming SSE)</span>
                    </label>

                    <div className="w-56">
                      <input
                        type="text"
                        placeholder="manus1/manus-1.6 أو fast"
                        value={selectedModel}
                        onChange={(e) => setSelectedModel(e.target.value)}
                        className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-1.5 text-xs text-slate-200 outline-none focus:border-indigo-500 font-mono"
                      />
                    </div>
                  </div>
                </div>

                <div>
                  <textarea
                    rows={4}
                    placeholder="اكتب رسالتك للاختبار هنا..."
                    value={prompt}
                    onChange={(e) => setPrompt(e.target.value)}
                    className="w-full bg-slate-950 border border-slate-800 rounded-lg p-3 text-sm text-slate-200 outline-none focus:border-indigo-500"
                  />
                </div>

                <div className="flex items-center justify-between">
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

                  <div className="mr-auto">
                    <button
                      onClick={handlePlaygroundSend}
                      disabled={testing}
                      className="flex items-center gap-2 px-5 py-2 bg-indigo-600 hover:bg-indigo-500 text-white font-medium rounded-lg text-sm transition disabled:opacity-50"
                    >
                      <Send className="h-4 w-4" />
                      {testing ? "جارٍ الإرسال..." : "إرسال"}
                    </button>
                  </div>
                </div>

                {response && (
                  <div className="bg-slate-950 border border-slate-800 rounded-lg p-4 font-mono text-xs text-slate-300 whitespace-pre-wrap leading-relaxed">
                    {response}
                  </div>
                )}
              </div>
            </div>
          )}
        </main>
      </div>
    </div>
  );
}
