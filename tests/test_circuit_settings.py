# SPDX-License-Identifier: MIT
# Copyright (c) 2026 NetPro AI Gateway contributors
"""اختبارات إعدادات قاطع الدائرة في بوابة Python (قيم افتراضية، تحقق، حفظ)."""
import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    "circuit_gateway", Path(__file__).resolve().parents[1] / "ai-gateway.py"
)
gateway = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gateway)


class CircuitSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.config_patch = patch.object(
            gateway, "CONFIG_FILE", str(Path(self.temp.name) / "config.json")
        )
        self.config_patch.start()
        self.addCleanup(self.config_patch.stop)
        self.state_patch = patch.object(gateway, "_circuit_state", {})
        self.state_patch.start()
        self.addCleanup(self.state_patch.stop)

    def submit(self, data):
        responses = []
        handler = SimpleNamespace(_send_json=lambda status, body: responses.append((status, body)))
        gateway.GatewayHandler._handle_circuit_config(handler, json.dumps(data).encode())
        return responses[0]

    def test_defaults(self):
        self.assertEqual(gateway.circuit_settings(), {
            "failureThreshold": 5, "recoveryTimeoutSecs": 30, "halfOpenProbes": 1,
        })

    def test_save_preserves_other_config_and_current_states(self):
        gateway.save_config({"providers": [{"id": "keep"}]})
        gateway.circuit_record_failure("keep")
        status, _ = self.submit({"failureThreshold": 2})
        self.assertEqual(status, 200)
        self.assertEqual(gateway.circuit_settings()["failureThreshold"], 2)
        self.assertEqual(gateway.load_config()["providers"], [{"id": "keep"}])
        self.assertEqual(gateway.circuit_state("keep")["fails"], 1)
        gateway.circuit_record_failure("keep")
        self.assertEqual(gateway.circuit_state("keep")["state"], "open")

    def test_reject_invalid_values_without_saving(self):
        for data in ({}, [], {"unknown": 1}, {"failureThreshold": True},
                     {"failureThreshold": 0}, {"halfOpenProbes": 101},
                     {"recoveryTimeoutSecs": 86401}, {"failureThreshold": "2"},
                     {"failureThreshold": 2.5}):
            with self.subTest(data=data):
                self.assertEqual(self.submit(data)[0], 400)
                self.assertFalse(Path(gateway.CONFIG_FILE).exists())

    def test_recovery_and_probe_limit_use_saved_settings(self):
        self.submit({"failureThreshold": 1, "recoveryTimeoutSecs": 10, "halfOpenProbes": 2})
        with patch.object(gateway.time, "time", return_value=100):
            gateway.circuit_record_failure("demo")
        with patch.object(gateway.time, "time", return_value=109):
            self.assertEqual(gateway.circuit_state("demo")["state"], "open")
        with patch.object(gateway.time, "time", return_value=110):
            self.assertEqual(gateway.circuit_state("demo")["state"], "half_open")
            self.assertTrue(gateway.circuit_record_half_open_probe("demo"))
            self.assertTrue(gateway.circuit_record_half_open_probe("demo"))
            self.assertFalse(gateway.circuit_record_half_open_probe("demo"))

    def test_corrupt_setting_falls_back_to_default(self):
        gateway.save_config({"circuit": {"failureThreshold": "bad", "halfOpenProbes": 0}})
        self.assertEqual(gateway.circuit_settings()["failureThreshold"], 5)
        self.assertEqual(gateway.circuit_settings()["halfOpenProbes"], 1)


if __name__ == "__main__":
    unittest.main()
