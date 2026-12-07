"""host.pressure, host.wait_calm and devloop.max_load_per_cpu"""

import json
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase  # noqa: E402
from core import host  # noqa: E402

GIB = 2 ** 30
BOARD_CONFIG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "board", "config.json")


def cfg(**values):
    return types.SimpleNamespace(values=values)


class TestPressure(unittest.TestCase):
    def test_load_over_limit(self):
        why = host.pressure(cfg(max_load_per_cpu=1.5), {"load1": 30.0, "cpus": 10, "mem_available": None})
        self.assertIn("load1 30.0 / 10 cpus", why)
        self.assertIn("1.5", why)

    def test_load_at_limit_is_calm(self):
        sample = {"load1": 15.0, "cpus": 10, "mem_available": None}
        self.assertIsNone(host.pressure(cfg(max_load_per_cpu=1.5), sample))

    def test_null_limit_never_checks_load(self):
        sample = {"load1": 500.0, "cpus": 1, "mem_available": None}
        self.assertIsNone(host.pressure(cfg(max_load_per_cpu=None), sample))
        self.assertIsNone(host.pressure(cfg(), sample))

    def test_unknown_values_are_not_pressure(self):
        for sample in ({"load1": None, "cpus": 4}, {"load1": 9.0, "cpus": None}, {}):
            self.assertIsNone(host.pressure(cfg(max_load_per_cpu=1, min_free_memory_gib=1), sample))

    def test_memory_half(self):
        self.assertIn("0.5 GiB", host.pressure(cfg(min_free_memory_gib=1), {"mem_available": GIB // 2}))
        self.assertIsNone(host.pressure(cfg(min_free_memory_gib=1), {"mem_available": GIB}))
        self.assertIsNone(host.pressure(cfg(min_free_memory_gib=None), {"mem_available": 0}))

    def test_both_reasons(self):
        why = host.pressure(cfg(max_load_per_cpu=1, min_free_memory_gib=1),
                            {"load1": 8.0, "cpus": 2, "mem_available": 0})
        self.assertIn("load1", why)
        self.assertIn("memory", why)

    def test_default_sample_reads_the_machine(self):
        with mock.patch.object(host, "memory_available", return_value=0), \
                mock.patch.object(host.os, "getloadavg", return_value=(0.0, 0.0, 0.0)):
            self.assertIn("memory", host.pressure(cfg(min_free_memory_gib=1)))

    def test_short_memory_returns_bytes(self):
        self.assertEqual(host.short_memory(cfg(min_free_memory_gib=1), GIB - 1), GIB - 1)
        self.assertIsNone(host.short_memory(cfg(min_free_memory_gib=1), GIB))


class TestWaitCalm(unittest.TestCase):
    def test_calm_at_once_does_not_sleep(self):
        with mock.patch.object(host, "pressure", return_value=None), \
                mock.patch.object(host.time, "sleep") as sleep:
            self.assertIsNone(host.wait_calm(cfg(), host.time.time() + 100))
        sleep.assert_not_called()

    def test_waits_until_calm(self):
        replies = iter(["busy", "busy", None])
        with mock.patch.object(host, "pressure", side_effect=lambda c: next(replies)), \
                mock.patch.object(host.time, "sleep") as sleep:
            self.assertIsNone(host.wait_calm(cfg(), host.time.time() + 1000, poll=15))
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [15, 15])

    def test_deadline_returns_the_sentence(self):
        with mock.patch.object(host, "pressure", return_value="load1 9 / 1 cpus"), \
                mock.patch.object(host.time, "sleep") as sleep:
            self.assertEqual(host.wait_calm(cfg(), host.time.time() - 1), "load1 9 / 1 cpus")
        sleep.assert_not_called()


class TestConfigKey(LoopCase):
    def test_default_null_and_validation(self):
        from core.config import Config
        self.assertIsNone(Config(self.proj).values["max_load_per_cpu"])
        for bad in (0, -1, "1.5", True):
            self.config(max_load_per_cpu=bad)
            with self.assertRaises(Exception) as ctx:
                Config(self.proj)
            self.assertIn("devloop.max_load_per_cpu", str(ctx.exception))
        for good in (1, 1.5):
            self.config(max_load_per_cpu=good)
            self.assertEqual(Config(self.proj).values["max_load_per_cpu"], good)

    def test_keepdag_own_config_sets_1_5(self):
        with open(BOARD_CONFIG, encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["devloop"]["max_load_per_cpu"], 1.5)


if __name__ == "__main__":
    unittest.main()
