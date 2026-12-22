// SPDX-License-Identifier: MIT
// Copyright (c) 2026 NetPro AI Gateway contributors
/**
 * لوحة حالة تطبيق سطح المكتب (Tauri): تعرض حالة البوابة المصاحبة، تسمح
 * ببدء/إيقاف البوابة، تغيير المنفذ، وعرض التشخيصات (PID، السجلات، المدة).
 * لا تظهر شيئاً في وضع المتصفح العادي.
 */
"use client";

import { useEffect, useState } from "react";
import {
  DesktopStatus,
  configureDesktopPort,
  getDesktopGatewayStatus,
  isDesktop,
  startDesktopGateway,
  stopDesktopGateway,
} from "./gateway-transport";

export default function DesktopStatusPanel() {
  const [desktop, setDesktop] = useState(false);
  const [status, setStatus] = useState<DesktopStatus | null>(null);
  const [portInput, setPortInput] = useState("8787");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [showDiagnostics, setShowDiagnostics] = useState(false);

  useEffect(() => {
    if (!isDesktop()) return;
    setDesktop(true);
    startDesktopGateway()
      .then((s) => {
        setStatus(s);
        setPortInput(String(s.port));
      })
      .catch((e) => setError(String(e)));

    const timer = setInterval(() => {
      getDesktopGatewayStatus()
        .then((s) => {
          setStatus(s);
          if (!busy) setPortInput(String(s.port));
        })
        .catch((e) => setError(String(e)));
    }, 4000);
    return () => clearInterval(timer);
  }, [busy]);

  if (!desktop) return null;

  const handleStart = async () => {
    setBusy(true);
    setError("");
    try {
      setStatus(await startDesktopGateway());
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };

  const handleStop = async () => {
    setBusy(true);
    setError("");
    try {
      setStatus(await stopDesktopGateway());
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };

  const handlePortChange = async (e: React.FormEvent) => {
    e.preventDefault();
    const port = Number(portInput);
    if (!Number.isInteger(port) || port < 1024 || port > 65535) {
      setError("اختر منفذًا صالحًا بين 1024 و65535");
      return;
    }
    setBusy(true);
    setError("");
    try {
      setStatus(await configureDesktopPort(port));
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section aria-label="تحكم سطح المكتب" className="border-b border-slate-700 bg-slate-900 p-3 text-xs text-slate-200 space-y-2">
      <div className="flex flex-wrap gap-3 items-center justify-between">
        <div className="flex flex-wrap gap-2 items-center">
          <strong>NetPro Desktop</strong>
          <span className="rounded bg-slate-800 px-2 py-0.5">{status?.state ?? "starting"}</span>
          <span dir="ltr" className="font-mono text-cyan-300">{status?.base_url ?? "http://127.0.0.1:8787"}</span>
          {status?.pid && <span className="text-slate-400 font-mono">PID: {status.pid}</span>}
          {status?.uptime_seconds !== undefined && status.uptime_seconds !== null && (
            <span className="text-slate-400 font-mono">تشغيل: {status.uptime_seconds}s</span>
          )}
        </div>
        <div className="flex flex-wrap gap-2 items-center">
          <button
            type="button"
            disabled={busy || status?.state === "ready"}
            className="rounded bg-indigo-700 px-3 py-1 disabled:opacity-40"
            onClick={handleStart}
          >
            تشغيل البوابة
          </button>
          <button
            type="button"
            disabled={busy || status?.state === "stopped"}
            className="rounded bg-slate-700 px-3 py-1 disabled:opacity-40"
            onClick={handleStop}
          >
            إيقاف البوابة
          </button>
          <button
            type="button"
            className="rounded border border-slate-700 px-2 py-1 text-slate-300"
            onClick={() => setShowDiagnostics((prev) => !prev)}
          >
            {showDiagnostics ? "إخفاء التشخيص" : "التشخيص"}
          </button>
        </div>
      </div>

      <form onSubmit={handlePortChange} className="flex flex-wrap gap-2 items-center text-[11px]">
        <label htmlFor="desktop-port-input" className="text-slate-400">
          منفذ البوابة (يتطلب إيقافها أولًا):
        </label>
        <input
          id="desktop-port-input"
          type="number"
          min={1024}
          max={65535}
          value={portInput}
          disabled={busy || status?.state !== "stopped"}
          onChange={(e) => setPortInput(e.target.value)}
          className="w-24 rounded border border-slate-800 bg-slate-950 px-2 py-0.5 font-mono text-slate-200"
        />
        <button
          type="submit"
          disabled={busy || status?.state !== "stopped" || Number(portInput) === status.port}
          className="rounded bg-slate-800 px-2 py-0.5 disabled:opacity-40"
        >
          حفظ المنفذ
        </button>
      </form>

      <p dir="auto" className="text-amber-300">{error || status?.message}</p>

      {showDiagnostics && (
        <dl className="grid grid-cols-1 md:grid-cols-2 gap-2 rounded border border-slate-800 bg-slate-950/70 p-2 text-[11px] text-slate-300">
          <div><dt className="text-slate-500">مجلد البيانات المستقل:</dt><dd dir="ltr" className="font-mono break-all">{status?.data_dir || "—"}</dd></div>
          <div><dt className="text-slate-500">ملف السجل:</dt><dd dir="ltr" className="font-mono break-all">{status?.log_path || "—"}</dd></div>
          <div><dt className="text-slate-500">محاولات إعادة التشغيل الآلي:</dt><dd className="font-mono">{status?.restart_attempts ?? 0}/3</dd></div>
          <div><dt className="text-slate-500">إغلاق النافذة:</dt><dd>يخفي التطبيق في System Tray. الخروج الكامل عبر قائمة الأيقونة بجانب الساعة.</dd></div>
        </dl>
      )}
    </section>
  );
}
