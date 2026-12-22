# SPDX-License-Identifier: MIT
# Copyright (c) 2026 NetPro AI Gateway contributors
"""اختبارات تكامل وضع سطح المكتب: تشغيل بوابة Python بمعزل في مجلد بيانات مؤقت."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch


class DesktopGatewayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        env = patch.dict(os.environ, {"NETPRO_DATA_DIR": self.temp.name, "NETPRO_SUPERVISOR_TOKEN": "test-supervisor-token"})
        env.start()
        self.addCleanup(env.stop)
        spec = importlib.util.spec_from_file_location("desktop_gateway_test", Path(__file__).resolve().parents[1] / "ai-gateway.py")
        self.gateway = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.gateway)
        self.server = self.gateway.ReusableThreadingServer(("127.0.0.1", 0), self.gateway.GatewayHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)
        self.url = "http://127.0.0.1:%d" % self.server.server_port

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)

    def request(self, path, token=None, method="GET"):
        headers = {"X-Netpro-Supervisor": token} if token else {}
        request = urllib.request.Request(self.url + path, data=b"" if method == "POST" else None, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def test_data_paths_are_isolated(self):
        for name in ("CONFIG_FILE", "USAGE_FILE", "LOG_FILE", "USERS_FILE", "CHATS_FILE", "PROJECTS_DIR", "MEMORY_FILE"):
            self.assertEqual(Path(getattr(self.gateway, name)).parent, Path(self.temp.name))
        self.gateway.save_config({"providers": []})
        self.assertTrue(Path(self.gateway.CONFIG_FILE).exists())

    def test_memory_and_tools_lifecycle(self):
        # 1. Check tools list
        st, tools = self.request("/api/tools")
        self.assertEqual(st, 200)
        self.assertTrue(any(t["name"] == "calculator" for t in tools["tools"]))

        # 2. Execute calculator tool
        calc_req = urllib.request.Request(self.url + "/api/tools/execute", data=json.dumps({"tool": "calculator", "args": {"expression": "25 * 4"}}).encode(), headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(calc_req, timeout=3) as resp:
            data = json.loads(resp.read())
            self.assertTrue(data["ok"])
            self.assertEqual(data["result"]["result"], 100)

        # 3. Add memory
        mem_req = urllib.request.Request(self.url + "/api/memory", data=json.dumps({"text": "Test memory item"}).encode(), headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(mem_req, timeout=3) as resp:
            data = json.loads(resp.read())
            self.assertTrue(data["ok"])
            mem_id = data["memory"]["id"]

        st, mems = self.request("/api/memory")
        self.assertEqual(st, 200)
        self.assertEqual(len(mems["memories"]), 1)
        self.assertEqual(mems["memories"][0]["id"], mem_id)

        # 4. Toggle memory
        tog_req = urllib.request.Request(self.url + "/api/memory/toggle", data=json.dumps({"id": mem_id}).encode(), headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(tog_req, timeout=3) as resp:
            data = json.loads(resp.read())
            self.assertFalse(data["memories"][0]["enabled"])

        # 5. Delete memory
        del_req = urllib.request.Request(self.url + "/api/memory/delete", data=json.dumps({"id": mem_id}).encode(), headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(del_req, timeout=3) as resp:
            data = json.loads(resp.read())
            self.assertTrue(data["ok"])
        st, mems = self.request("/api/memory")
        self.assertEqual(len(mems["memories"]), 0)

    def test_loopback_info_provides_local_api_key(self):
        self.gateway.save_config({"auth": {"gatewayApiKey": "test-secret-key"}})
        st, info = self.request("/api/info")
        self.assertEqual(st, 200)
        self.assertEqual(info.get("localApiKey"), "test-secret-key")

    def test_control_requires_private_token(self):
        for token in (None, "incorrect"):
            self.assertEqual(self.request("/api/desktop/status", token)[0], 403)
            self.assertEqual(self.request("/api/desktop/shutdown", token, "POST")[0], 403)
        status, body = self.request("/api/desktop/status", "test-supervisor-token")
        self.assertEqual(status, 200)
        self.assertEqual(body["service"], "netpro-desktop-gateway")

    def test_shutdown_terminates_owned_server(self):
        self.assertEqual(self.request("/api/desktop/shutdown", "test-supervisor-token", "POST")[0], 200)
        self.thread.join(3)
        self.assertFalse(self.thread.is_alive())

    def test_disabled_without_environment_token(self):
        with patch.object(self.gateway, "_DESKTOP_TOKEN", ""):
            self.assertEqual(self.request("/api/desktop/status", "test-supervisor-token")[0], 404)

    def test_smart_aliases_and_models_list(self):
        # 1. Config with a provider
        self.gateway.save_config({
            "providers": [{"id": "p1", "name": "P1", "baseUrl": "http://127.0.0.1", "modelsSample": ["qwen-coder", "glm-flash"]}]
        })
        # Models list must include smart aliases
        st, data = self.request("/v1/models")
        self.assertEqual(st, 200)
        ids = [m["id"] for m in data["data"]]
        self.assertIn("netpro/fast", ids)
        self.assertIn("netpro/coding", ids)
        self.assertIn("netpro/smart", ids)

        # 2. Test alias resolution
        p, m = self.gateway.resolve_model("netpro/coding")
        self.assertEqual(p["id"], "p1")
        self.assertIn("code", m.lower())

    def test_tool_calling_parser_and_execution(self):
        text = 'Thinking... [TOOL_CALL: calculator(expression="125 * 48")]'
        t_name, t_args, t_res = self.gateway.parse_and_run_tool_call(text)
        self.assertEqual(t_name, "calculator")
        self.assertEqual(t_res.get("result"), 6000)

        # Datetime tool
        t2_name, _, t2_res = self.gateway.parse_and_run_tool_call('[TOOL_CALL: datetime()]')
        self.assertEqual(t2_name, "datetime")
        self.assertIn("iso", t2_res)


if __name__ == "__main__":
    unittest.main()
