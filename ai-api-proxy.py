#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 NetPro AI Gateway contributors
"""
بروكسي محلي بسيط لتجاوز قيود CORS عند اختبار مزودي واجهات الذكاء الاصطناعي.

التشغيل على ويندوز:
    python ai-api-proxy.py

ثم في صفحة الويب، فعّل خيار "استخدام البروكسي المحلي" وأعد تشغيل الاختبارات.

الميزات:
  - يمرر طلبات GET و POST إلى أي عنوان URL يُمرّر في المعامل ?url=
  - يضيف ترويسات CORS المناسبة للسماح للمتصفح بالقراءة
  - يُمرر ترويستي Authorization و Content-Type إلى المزود
  - يعمل على المنفذ 127.0.0.1:8787 (محلي فقط — لا يُعرض للشبكة)

ملاحظة: هذا البروكسي مخصص للاختبار المحلي فقط. لا تستخدمه في بيئة إنتاجية.
"""

import http.server
import socketserver
import urllib.request
import urllib.parse
import urllib.error
import json
import sys

PORT = 8787
HOST = "127.0.0.1"

# الترويسات التي نمررها إلى المزود
FORWARD_HEADERS = [
    "authorization",
    "content-type",
    "accept",
    "user-agent",
    "x-api-key",          # بعض المزودين (Anthropic, Gemini) يستخدم X-API-Key
    "anthropic-version",  # لـ Anthropic
]


class ProxyHandler(http.server.BaseHTTPRequestHandler):
    def _cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS, PUT, DELETE")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, Accept, X-API-Key, anthropic-version")
        self.send_header("Access-Control-Max-Age", "86400")

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors_headers()
        self.end_headers()

    def do_GET(self):
        self._handle_request("GET")

    def do_POST(self):
        self._handle_request("POST")

    def _handle_request(self, method):
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)

        target_url = qs.get("url", [None])[0]
        if not target_url:
            self._send_json(400, {"error": "Missing 'url' query parameter."})
            return

        # قراءة جسم الطلب (للـ POST)
        body = None
        content_length = int(self.headers.get("Content-Length", 0))
        if content_length > 0:
            body = self.rfile.read(content_length)

        # بناء الطلب نحو المزود
        req = urllib.request.Request(target_url, data=body, method=method)

        # تمرير الترويسات المسموحة فقط
        for h in FORWARD_HEADERS:
            val = self.headers.get(h)
            if val:
                req.add_header(h, val)

        # تنفيذ الطلب
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                resp_status = resp.status
                resp_body = resp.read()
                resp_headers = dict(resp.headers)
        except urllib.error.HTTPError as e:
            resp_status = e.code
            resp_body = e.read()
            resp_headers = dict(e.headers) if e.headers else {}
        except urllib.error.URLError as e:
            self._send_json(502, {"error": "Upstream connection failed: " + str(e.reason)})
            return
        except Exception as e:
            self._send_json(500, {"error": "Proxy error: " + str(e)})
            return

        # إعادة الرد للمتصفح مع ترويسات CORS
        self.send_response(resp_status)
        self._cors_headers()
        # تمرير نوع المحتوى
        ctype = resp_headers.get("Content-Type") or resp_headers.get("content-type")
        if ctype:
            self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(resp_body)))
        self.end_headers()
        self.wfile.write(resp_body)

    def _send_json(self, code, obj):
        payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self._cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, fmt, *args):
        # طباعة سطر مختصر بالعربية
        sys.stderr.write("[%s] %s %s\n" % (self.log_date_time_string(), self.command, self.path[:120]))


class ReusableTCPServer(socketserver.TCPServer):
    """TCPServer with SO_REUSEADDR so restart after a crash won't fail with 'Address already in use'."""
    allow_reuse_address = True


def main():
    with ReusableTCPServer((HOST, PORT), ProxyHandler) as httpd:
        print("=" * 60)
        print("  بروكسي اختبار واجهات الذكاء الاصطناعي")
        print("  يعمل على: http://%s:%d" % (HOST, PORT))
        print("  اضغط Ctrl+C لإيقافه.")
        print("=" * 60)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nتم إيقاف البروكسي.")
            sys.exit(0)


if __name__ == "__main__":
    main()
