// SPDX-License-Identifier: MIT
// Copyright (c) 2026 NetPro AI Gateway contributors
/**
 * طبقة النقل بين الواجهة والبوابة.
 * في المتصفح العادي تستخدم `fetch(path)` مع rewrites الخاصة بـ Next.js.
 * في تطبيق سطح المكتب (Tauri) تتحكم بدورة حياة البوابة المصاحبة (sidecar)
 * عبر أوامر `gateway_start/stop/status/configure_port` ثم توجّه الطلبات إلى
 * `base_url` الفعلي. أي مسار خارج /api/ أو /v1/ يُرفض لتفادي الطلبات العشوائية.
 */
import { invoke } from "@tauri-apps/api/core";

export interface DesktopStatus {
  state: string;
  message: string;
  base_url: string;
  port: number;
  pid?: number;
  data_dir: string;
  log_path: string;
  desired_running: boolean;
  restart_attempts: number;
  uptime_seconds?: number;
}

export const isDesktop = () => typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
let startup: Promise<DesktopStatus> | undefined;
let manuallyStopped = false;
let currentBaseUrl = "http://127.0.0.1:8787";

function remember(status: DesktopStatus) {
  currentBaseUrl = status.base_url;
  return status;
}

export function startDesktopGateway() {
  manuallyStopped = false;
  if (!startup) {
    startup = invoke<DesktopStatus>("gateway_start")
      .then(remember)
      .catch((error) => {
        startup = undefined;
        throw error;
      });
  }
  return startup;
}

export async function stopDesktopGateway() {
  const status = remember(await invoke<DesktopStatus>("gateway_stop"));
  startup = undefined;
  manuallyStopped = true;
  return status;
}

export async function getDesktopGatewayStatus() {
  return remember(await invoke<DesktopStatus>("gateway_status"));
}

export async function configureDesktopPort(port: number) {
  const status = remember(await invoke<DesktopStatus>("gateway_configure_port", { port }));
  startup = undefined;
  return status;
}

export async function gatewayFetch(path: string, options?: RequestInit): Promise<Response> {
  if (!path.startsWith("/api/") && !path.startsWith("/v1/")) throw new Error("Unsupported gateway route");
  if (!isDesktop()) return fetch(path, options);
  if (manuallyStopped) throw new Error("The desktop gateway is stopped. Start it from the desktop status panel.");
  const status = await startDesktopGateway();
  return fetch(`${status.base_url || currentBaseUrl}${path}`, options);
}
