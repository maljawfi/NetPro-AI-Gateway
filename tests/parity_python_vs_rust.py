#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 NetPro AI Gateway contributors
"""
NetPro AI Gateway - Parity Test Suite (Python vs. Rust)
-------------------------------------------------------
يقوم هذا السكربت بمقارنة استجابات وسلوك بوابة Python الحالية (ai-gateway.py)
ومحرك Rust الجديد (edge-gateway) عند استلام نفس الطلبات:

المسارات المختبرة:
1. GET /v1/models
2. POST /v1/chat/completions (Non-streaming: stream=false)
3. POST /v1/chat/completions (Streaming: stream=true)
4. GET /api/info
5. GET /api/providers
6. GET /api/chains
7. GET /api/circuit
8. Error handling (Model Not Found)

الاستخدام:
  python tests/parity_python_vs_rust.py
  python tests/parity_python_vs_rust.py --py-url http://127.0.0.1:8787 --rust-url http://127.0.0.1:8788 --report parity-report.json
  python tests/parity_python_vs_rust.py --mock-only
"""

import argparse
import http.server
import json
import os
import socketserver
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

# ضبط الترميز للطرفيات لتجنب مشاكل Unicode في ويندوز
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if sys.stderr and hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

DEFAULT_PY_URL = os.environ.get("PYTHON_GATEWAY_URL", "http://127.0.0.1:8787")
DEFAULT_RUST_URL = os.environ.get("RUST_GATEWAY_URL", "http://127.0.0.1:8788")
DEFAULT_AUTH_KEY = os.environ.get("GATEWAY_API_KEY", "sk-gw-strong-random-key")


# =====================================================================
# 1. Mock Upstream Provider Server (مضمن للاختبار الذاتي المستقل)
# =====================================================================
class MockUpstreamHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        pass  # منع طباعة سجلات الطلبات العادية للحفاظ على نظافة التقرير

    def do_POST(self) -> None:
        content_len = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_len) if content_len > 0 else b""

        try:
            req_data = json.loads(body.decode("utf-8", errors="replace"))
        except Exception:
            req_data = {}

        if self.path == "/chat/completions" or self.path.endswith("/chat/completions"):
            is_stream = bool(req_data.get("stream", False))
            model = req_data.get("model", "mock-model")

            if is_stream:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()

                chunks = ["مرحباً ", "هذا ", "اختبار ", "تدفق!"]
                for c in chunks:
                    chunk_obj = {
                        "id": "chatcmpl-mock-chunk",
                        "object": "chat.completion.chunk",
                        "model": model,
                        "choices": [{"index": 0, "delta": {"content": c}, "finish_reason": None}],
                    }
                    data_line = f"data: {json.dumps(chunk_obj, ensure_ascii=False)}\n\n"
                    self.wfile.write(data_line.encode("utf-8"))
                    self.wfile.flush()

                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
            else:
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.end_headers()
                res_obj = {
                    "id": "chatcmpl-mock-123",
                    "object": "chat.completion",
                    "created": int(time.time()),
                    "model": model,
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "استجابة تجريبية متطابقة"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 8, "completion_tokens": 12, "total_tokens": 20},
                }
                self.wfile.write(json.dumps(res_obj, ensure_ascii=False).encode("utf-8"))
        else:
            self.send_response(404)
            self.end_headers()

    def do_GET(self) -> None:
        if self.path == "/models" or self.path.endswith("/models"):
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            res_obj = {
                "object": "list",
                "data": [
                    {"id": "mock-gpt", "object": "model", "created": 1700000000, "owned_by": "mock"}
                ],
            }
            self.wfile.write(json.dumps(res_obj, ensure_ascii=False).encode("utf-8"))
        else:
            self.send_response(404)
            self.end_headers()


class MockUpstreamServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 0):
        self.server = socketserver.TCPServer((host, port), MockUpstreamHandler)
        self.host, self.port = self.server.server_address
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"


# =====================================================================
# 2. HTTP Helper Client
# =====================================================================
def make_request(
    base_url: str,
    path: str,
    method: str = "GET",
    headers: Optional[Dict[str, str]] = None,
    json_data: Optional[Dict[str, Any]] = None,
    timeout: float = 10.0,
) -> Tuple[int, Dict[str, str], bytes, float]:
    url = f"{base_url.rstrip('/')}{path}"
    req_headers = {
        "Accept": "application/json",
        "User-Agent": "NetPro-ParityTest/1.0",
    }
    if headers:
        req_headers.update(headers)

    body_bytes = None
    if json_data is not None:
        req_headers["Content-Type"] = "application/json"
        body_bytes = json.dumps(json_data).encode("utf-8")

    req = urllib.request.Request(url, data=body_bytes, headers=req_headers, method=method)
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            latency = (time.time() - t0) * 1000.0
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            return resp.status, resp_headers, resp.read(), latency
    except urllib.error.HTTPError as e:
        latency = (time.time() - t0) * 1000.0
        resp_headers = {k.lower(): v for k, v in e.headers.items()} if e.headers else {}
        return e.code, resp_headers, e.read(), latency
    except Exception as e:
        latency = (time.time() - t0) * 1000.0
        return 0, {}, str(e).encode("utf-8"), latency


def check_gateway_alive(base_url: str, timeout: float = 3.0) -> bool:
    try:
        code, _, _, _ = make_request(base_url, "/health", timeout=timeout)
        return code in (200, 503)  # 503 قد يرجع إذا كانت بعض المزودات غير متاحة ولكن البوابة تعمل
    except Exception:
        return False


# =====================================================================
# 3. Structural Comparison Logic
# =====================================================================
def compare_json_structures(py_val: Any, rust_val: Any, path: str = "") -> List[str]:
    """يقارن بنية ونوع الـ JSON مع تجاهل الحقول المتغيرة بطبيعتها مثل timestamps أو UUIDs"""
    differences = []

    # الحقول المتغيرة الديناميكية التي نتجاهل قيمها الحرفية ونكتفي بمطابقة نوعها
    DYNAMIC_FIELDS = {"id", "created", "created_at", "ts", "latency_ms", "latencyms", "openedatsecsago", "opened_at"}

    last_key = path.split(".")[-1].lower() if path else ""

    if type(py_val) is not type(rust_val):
        # السماح باختلاف طفيف إذا كان أحدهما int والآخر float
        if isinstance(py_val, (int, float)) and isinstance(rust_val, (int, float)):
            pass
        else:
            differences.append(f"Type mismatch at '{path}': Python={type(py_val).__name__}, Rust={type(rust_val).__name__}")
            return differences

    if isinstance(py_val, dict):
        py_keys = set(py_val.keys())
        rust_keys = set(rust_val.keys())

        # رصد المفاتيح المفقودة من أي طرف
        missing_in_rust = py_keys - rust_keys
        missing_in_py = rust_keys - py_keys

        for k in missing_in_rust:
            # تجاهل الفروق في الحقول غير الإلزامية مثل تفاصيل السجلات القديمة
            if k not in {"chainsCount", "version", "hiddenCount"}:
                differences.append(f"Key '{path}.{k}' exists in Python but missing in Rust")

        for k in missing_in_py:
            # الحقول المضافة للـ Edge Engine مثل الترويسات التشخيصية أو منفذ الرست
            if k not in {"circuitBreakers", "circuitState", "port", "chains"}:
                differences.append(f"Key '{path}.{k}' exists in Rust but missing in Python")

        common_keys = py_keys & rust_keys
        for k in common_keys:
            sub_path = f"{path}.{k}" if path else k
            differences.extend(compare_json_structures(py_val[k], rust_val[k], sub_path))

    elif isinstance(py_val, list):
        if len(py_val) != len(rust_val):
            differences.append(f"Array length mismatch at '{path}': Python len={len(py_val)}, Rust len={len(rust_val)}")
        else:
            for idx, (p_item, r_item) in enumerate(zip(py_val, rust_val)):
                differences.extend(compare_json_structures(p_item, r_item, f"{path}[{idx}]"))

    else:
        # مقارنة القيم المباشرة فقط إذا لم يكن الحقل متغيراً ديناميكياً
        if last_key not in DYNAMIC_FIELDS:
            if py_val != rust_val:
                # إذا كانت القيم مختلفة وهي مفاتيح ثابتة
                if last_key in {"object", "type", "finish_reason", "role", "api", "status"}:
                    differences.append(f"Value mismatch at '{path}': Python='{py_val}', Rust='{rust_val}'")

    return differences


# =====================================================================
# 4. Test Scenarios Definition
# =====================================================================
class ParityTestSuite:
    def __init__(self, py_url: str, rust_url: str, auth_key: str):
        self.py_url = py_url
        self.rust_url = rust_url
        self.auth_key = auth_key
        self.headers = {"Authorization": f"Bearer {auth_key}"} if auth_key else {}
        self.results: List[Dict[str, Any]] = []

    def run_all(self, test_live_chat: bool = True) -> bool:
        print("\n" + "=" * 76)
        print("   NetPro AI Gateway: تشغيل فحص التوافق والمقارنة (Python vs. Rust)")
        print("=" * 76)
        print(f"  • بوابة Python: {self.py_url}")
        print(f"  • محرك Rust:    {self.rust_url}")
        print("-" * 76)

        # 1. GET /api/info
        self.test_endpoint_parity(
            name="1. Endpoint: GET /api/info",
            path="/api/info",
            method="GET",
            expected_status=200,
            check_json_keys=["baseUrl", "api", "providersCount", "modelsCount"],
        )

        # 2. GET /v1/models
        self.test_endpoint_parity(
            name="2. Endpoint: GET /v1/models",
            path="/v1/models",
            method="GET",
            headers=self.headers,
            expected_status=200,
            check_json_keys=["object", "data"],
        )

        # 3. GET /api/providers
        self.test_endpoint_parity(
            name="3. Endpoint: GET /api/providers",
            path="/api/providers",
            method="GET",
            headers=self.headers,
            expected_status=200,
            check_json_keys=["providers"],
        )

        # 4. GET /api/circuit
        self.test_endpoint_parity(
            name="4. Endpoint: GET /api/circuit",
            path="/api/circuit",
            method="GET",
            headers=self.headers,
            expected_status=200,
            check_json_keys=["providers"],
        )

        # 5. GET /api/chains
        self.test_endpoint_parity(
            name="5. Endpoint: GET /api/chains",
            path="/api/chains",
            method="GET",
            headers=self.headers,
            expected_status=200,
            check_json_keys=["chains"],
        )

        # 6. Error Case: Model Not Found (Non-existent model)
        self.test_endpoint_parity(
            name="6. Error Case: POST /v1/chat/completions (Model Not Found)",
            path="/v1/chat/completions",
            method="POST",
            headers=self.headers,
            json_data={"model": "non_existent_provider/unknown_model", "messages": [{"role": "user", "content": "hi"}]},
            expected_status=404,
            check_json_keys=["error"],
        )

        # 7. Live / Mock Chat Completions (Non-streaming)
        if test_live_chat:
            self.test_chat_completions_non_streaming()
            self.test_chat_completions_streaming()

        return self.print_summary()

    def test_endpoint_parity(
        self,
        name: str,
        path: str,
        method: str = "GET",
        headers: Optional[Dict[str, str]] = None,
        json_data: Optional[Dict[str, Any]] = None,
        expected_status: int = 200,
        check_json_keys: Optional[List[str]] = None,
    ) -> None:
        py_status, py_headers, py_body, py_lat = make_request(
            self.py_url, path, method=method, headers=headers, json_data=json_data
        )
        rust_status, rust_headers, rust_body, rust_lat = make_request(
            self.rust_url, path, method=method, headers=headers, json_data=json_data
        )

        diffs: List[str] = []
        is_pass = True

        # مقارنة رموز الحالة
        if py_status != rust_status:
            diffs.append(f"HTTP Status mismatch: Python={py_status}, Rust={rust_status}")
            is_pass = False
        elif expected_status and py_status != expected_status:
            diffs.append(f"Expected status {expected_status}, but both returned {py_status}")

        # مقارنة الـ JSON إن وجد
        py_json = None
        rust_json = None
        try:
            py_json = json.loads(py_body.decode("utf-8", errors="replace"))
        except Exception:
            pass
        try:
            rust_json = json.loads(rust_body.decode("utf-8", errors="replace"))
        except Exception:
            pass

        if py_json is not None and rust_json is not None:
            structural_diffs = compare_json_structures(py_json, rust_json)
            diffs.extend(structural_diffs)
            if check_json_keys:
                for k in check_json_keys:
                    if k not in py_json:
                        diffs.append(f"Required key '{k}' missing in Python response")
                        is_pass = False
                    if k not in rust_json:
                        diffs.append(f"Required key '{k}' missing in Rust response")
                        is_pass = False
        elif (py_json is None) != (rust_json is None):
            diffs.append("One response is valid JSON while the other is not")
            is_pass = False

        record = {
            "name": name,
            "path": path,
            "method": method,
            "passed": is_pass and len(diffs) == 0,
            "python": {"status": py_status, "latency_ms": round(py_lat, 1)},
            "rust": {"status": rust_status, "latency_ms": round(rust_lat, 1)},
            "differences": diffs,
        }
        self.results.append(record)
        self._print_scenario_result(record)

    def test_chat_completions_non_streaming(self) -> None:
        name = "7. Chat: POST /v1/chat/completions (stream=false)"
        path = "/v1/chat/completions"

        # سنحاول جلب أول موديل متاح من البوابة لاختباره
        model_name = "manus1/manus-1.6"
        _, _, py_models_raw, _ = make_request(self.py_url, "/v1/models", headers=self.headers)
        try:
            data = json.loads(py_models_raw)["data"]
            if data and "id" in data[0]:
                model_name = data[0]["id"]
        except Exception:
            pass

        payload = {
            "model": model_name,
            "messages": [{"role": "user", "content": "ping"}],
            "stream": False,
        }

        py_status, py_headers, py_body, py_lat = make_request(
            self.py_url, path, method="POST", headers=self.headers, json_data=payload, timeout=30.0
        )
        rust_status, rust_headers, rust_body, rust_lat = make_request(
            self.rust_url, path, method="POST", headers=self.headers, json_data=payload, timeout=30.0
        )

        diffs = []
        is_pass = True

        if py_status != rust_status:
            diffs.append(f"HTTP Status mismatch: Python={py_status}, Rust={rust_status}")
            is_pass = False

        # التحقق من وجود الترويسات التشخيصية الخاصة بـ Rust
        rust_diag_headers = {
            k: rust_headers.get(k)
            for k in ["x-gateway-provider", "x-gateway-model", "x-gateway-fallback-attempts"]
            if rust_headers.get(k) is not None
        }

        try:
            py_data = json.loads(py_body)
            rust_data = json.loads(rust_body)
            # مقارنة بنية استجابة OpenAI القياسية
            if py_status == 200 and rust_status == 200:
                if "choices" not in rust_data:
                    diffs.append("Key 'choices' missing in Rust completion response")
                    is_pass = False
                if "choices" in py_data and "choices" in rust_data:
                    py_msg = py_data["choices"][0].get("message", {})
                    rust_msg = rust_data["choices"][0].get("message", {})
                    if py_msg.get("role") != rust_msg.get("role"):
                        diffs.append(f"Role mismatch: Py={py_msg.get('role')}, Rust={rust_msg.get('role')}")
        except Exception as e:
            diffs.append(f"Failed parsing response as JSON: {e}")
            is_pass = False

        record = {
            "name": name,
            "path": path,
            "method": "POST",
            "passed": is_pass and len(diffs) == 0,
            "python": {"status": py_status, "latency_ms": round(py_lat, 1)},
            "rust": {
                "status": rust_status,
                "latency_ms": round(rust_lat, 1),
                "diagnostic_headers": rust_diag_headers,
            },
            "differences": diffs,
        }
        self.results.append(record)
        self._print_scenario_result(record)

    def test_chat_completions_streaming(self) -> None:
        name = "8. Chat SSE: POST /v1/chat/completions (stream=true)"
        path = "/v1/chat/completions"

        model_name = "manus1/manus-1.6"
        payload = {
            "model": model_name,
            "messages": [{"role": "user", "content": "hello"}],
            "stream": True,
        }

        py_status, py_headers, py_body, py_lat = make_request(
            self.py_url, path, method="POST", headers=self.headers, json_data=payload, timeout=30.0
        )
        rust_status, rust_headers, rust_body, rust_lat = make_request(
            self.rust_url, path, method="POST", headers=self.headers, json_data=payload, timeout=30.0
        )

        diffs = []
        is_pass = True

        if py_status != rust_status:
            diffs.append(f"Status mismatch: Python={py_status}, Rust={rust_status}")
            is_pass = False

        if py_status == 200 and rust_status == 200:
            py_text = py_body.decode("utf-8", errors="replace")
            rust_text = rust_body.decode("utf-8", errors="replace")

            if "text/event-stream" not in rust_headers.get("content-type", ""):
                diffs.append("Rust response missing Content-Type: text/event-stream")
                is_pass = False

            if "data: [DONE]" not in rust_text:
                diffs.append("Rust stream did not properly terminate with 'data: [DONE]'")
                is_pass = False

            if "data:" not in rust_text:
                diffs.append("Rust stream emitted no SSE data lines")
                is_pass = False

        record = {
            "name": name,
            "path": path,
            "method": "POST",
            "passed": is_pass and len(diffs) == 0,
            "python": {"status": py_status, "latency_ms": round(py_lat, 1)},
            "rust": {"status": rust_status, "latency_ms": round(rust_lat, 1)},
            "differences": diffs,
        }
        self.results.append(record)
        self._print_scenario_result(record)

    def _print_scenario_result(self, r: Dict[str, Any]) -> None:
        passed = r["passed"]
        icon = "✅ ناجح" if passed else "❌ اختلاف"
        py_info = f"Py: HTTP {r['python']['status']} ({r['python']['latency_ms']}ms)"
        rust_info = f"Rust: HTTP {r['rust']['status']} ({r['rust']['latency_ms']}ms)"

        print(f"{icon} | {r['name']}")
        print(f"       ↳ {py_info}  |  {rust_info}")

        diag = r.get("rust", {}).get("diagnostic_headers")
        if diag:
            print(f"       ↳ ترويسات Rust التشخيصية: {diag}")

        if r["differences"]:
            for d in r["differences"]:
                print(f"       ⚠️ فرق: {d}")
        print()

    def print_summary(self) -> bool:
        total = len(self.results)
        passed = sum(1 for r in self.results if r["passed"])
        failed = total - passed

        print("=" * 76)
        print("                         ملخص نتائج الفحص")
        print("=" * 76)
        print(f"  • إجمالي السيناريوهات: {total}")
        print(f"  • الاختبارات المتطابقة: {passed} ✅")
        print(f"  • الفروق المرصودة:       {failed} {'❌' if failed > 0 else '✨'}")

        if failed == 0:
            print("\n🎉 تطابق تام (100% Parity) بين بوابة Python ومحرك Rust!")
        else:
            print(f"\n⚠️ يوجد {failed} اختبار رصدت فروقاً بين البوابتين. راجع التفاصيل أعلاه.")
        print("=" * 76 + "\n")

        return failed == 0

    def export_report_json(self, filepath: str) -> None:
        report = {
            "timestamp": time.time(),
            "python_gateway_url": self.py_url,
            "rust_gateway_url": self.rust_url,
            "total_tests": len(self.results),
            "passed_tests": sum(1 for r in self.results if r["passed"]),
            "failed_tests": sum(1 for r in self.results if not r["passed"]),
            "results": self.results,
        }
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        print(f"📁 تم حفظ تقرير المقارنة كملف JSON في: {filepath}")


# =====================================================================
# 5. CLI Entrypoint
# =====================================================================
def main() -> None:
    parser = argparse.ArgumentParser(description="NetPro AI Gateway - Python vs Rust Parity Suite")
    parser.add_argument("--py-url", default=None, help=f"عنوان بوابة Python (افتراضي: {DEFAULT_PY_URL})")
    parser.add_argument("--rust-url", default=None, help=f"عنوان بوابة Rust (افتراضي: {DEFAULT_RUST_URL})")
    parser.add_argument("--python-port", type=int, default=None, help="رقم منفذ بوابة Python (يبني http://127.0.0.1:<port>)")
    parser.add_argument("--rust-port", type=int, default=None, help="رقم منفذ بوابة Rust (يبني http://127.0.0.1:<port>)")
    parser.add_argument("--auth-key", default=DEFAULT_AUTH_KEY, help="مفتاح البوابة للتوثيق (Bearer)")
    parser.add_argument("--report", default=None, help="مسار ملف حفظ تقرير JSON (مثال: parity-report.json)")
    parser.add_argument("--mock-only", action="store_true", help="تشغيل فحص التحقق الذاتي الداخلي فقط باستخدام Mock Upstream")
    parser.add_argument("--skip-chat", action="store_true", help="تخطي اختبارات المحادثة الحية والاكتفاء بالـ APIs الإدارية والموديلات")
    args = parser.parse_args()

    # دعم وسائط المنافذ الصريحة (--python-port و --rust-port) مع الحفاظ على --py-url و --rust-url
    py_url = args.py_url or (f"http://127.0.0.1:{args.python_port}" if args.python_port else DEFAULT_PY_URL)
    rust_url = args.rust_url or (f"http://127.0.0.1:{args.rust_port}" if args.rust_port else DEFAULT_RUST_URL)

    # فحص تواجد خادم وهمي أو تشغيله
    mock_server = None
    if args.mock_only:
        print("[i] جاري تشغيل Mock Upstream Server داخلي لاختبار المحاكي...")
        mock_server = MockUpstreamServer()
        mock_server.start()
        print(f"[OK] خادم الـ Mock يعمل على: {mock_server.base_url}")

    try:
        # فحص إمكانية الوصول للبوابتين
        py_alive = check_gateway_alive(py_url)
        rust_alive = check_gateway_alive(rust_url)

        if not py_alive and not rust_alive:
            print("\n❌ تعذر الاتصال بكلا البوابتين!")
            print(f"   - Python ({py_url}): غير متصل")
            print(f"   - Rust   ({rust_url}): غير متصل")
            print("\n💡 تأكد من تشغيل إحدى البوابتين أو كلتيهما:")
            print("   - لتشغيل Python: python ai-gateway.py --port 8788")
            print("   - لتشغيل Rust:   cd edge-gateway && cargo run (أو ضبط منفذ 8787)")
            sys.exit(1)

        if not py_alive:
            print(f"\n⚠️ تنبيه: بوابة Python على ({py_url}) لا تستجيب. سيتم رصد حالة عدم الاتصال.")
        if not rust_alive:
            print(f"\n⚠️ تنبيه: بوابة Rust على ({rust_url}) لا تستجيب. سيتم رصد حالة عدم الاتصال.")

        suite = ParityTestSuite(py_url, rust_url, args.auth_key)
        all_passed = suite.run_all(test_live_chat=not args.skip_chat)

        if args.report:
            suite.export_report_json(args.report)

        if not all_passed:
            sys.exit(2)

    finally:
        if mock_server:
            mock_server.stop()


if __name__ == "__main__":
    main()
