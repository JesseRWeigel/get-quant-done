"""Exercise verification evidence through the actual MCP tool entry point."""
import asyncio
import json
import os
import sys
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class ParityEvidence(unittest.TestCase):
    def test_parity_summary_cannot_hide_out_of_tolerance_or_invalid_error(self):
        async def probe():
            params = StdioServerParameters(
                command=sys.executable, args=["-m", "gqd.mcp.verification_server"],
                env={"PYTHONPATH": os.environ["PYTHONPATH"]} if "PYTHONPATH" in os.environ else None)
            async with stdio_client(params) as (reader, writer):
                async with ClientSession(reader, writer) as client:
                    await client.initialize()
                    cases = (
                        ({"put_call_parity_max_error": 0.02}, "FAIL"),
                        ({"put_call_parity_max_error": -0.02}, "FAIL"),
                        ({"put_call_parity_max_error": "0.02"}, "FAIL"),
                        ({"put_call_parity_max_error": True}, "FAIL"),
                        ({"put_call_parity_tolerance": -0.01}, "FAIL"),
                        ({"put_call_parity_tolerance": False}, "FAIL"),
                        ({"put_call_parity_errors": {}}, "FAIL"),
                        ({"put_call_parity_max_error": 0.01}, "PASS"),
                        ({"put_call_parity_max_error": 0.002}, "PASS"),
                        ({"put_call_parity_max_error": 0.02, "put_call_parity_tolerance": 0.025}, "PASS"),
                        ({"put_call_parity_max_error": 0, "put_call_parity_tolerance": 0}, "PASS"),
                        ({"put_call_parity_errors": ["violation"]}, "FAIL"),
                        ({"put_call_parity_errors": ["violation"], "put_call_parity_max_error": 0}, "FAIL"),
                        ({}, "PASS"),
                    )
                    for fields, expected in cases:
                        with self.subTest(fields=fields):
                            evidence = {"put_call_parity_checked": True, **fields}
                            single = await client.call_tool("gqd_verify_single", {
                                "check_id": "put_call_parity", "evidence": evidence})
                            single = json.loads(single.content[0].text)
                            self.assertEqual(expected, single["status"])
                            full = await client.call_tool("gqd_verify_full", {"evidence": evidence})
                            full = json.loads(full.content[0].text)
                            self.assertEqual(expected, full["results"]["put_call_parity"]["status"])
                            if expected == "FAIL":
                                self.assertEqual("FAIL", full["overall"])
        asyncio.run(asyncio.wait_for(probe(), timeout=30))


class BacktestEvidence(unittest.TestCase):
    def test_backtest_integrity_requires_boolean_check_flags_and_list_violations(self):
        async def probe():
            params = StdioServerParameters(
                command=sys.executable, args=["-m", "gqd.mcp.verification_server"],
                env={"PYTHONPATH": os.environ["PYTHONPATH"]} if "PYTHONPATH" in os.environ else None)
            async with stdio_client(params) as (reader, writer):
                async with ClientSession(reader, writer) as client:
                    await client.initialize()
                    checked = {
                        "backtest_conducted": True,
                        "look_ahead_bias_checked": True,
                        "survivorship_bias_checked": True,
                        "data_snooping_checked": True,
                    }
                    cases = [
                        ({"backtest_conducted": "false"}, "FAIL"),
                        ({"backtest_conducted": 0}, "FAIL"),
                        ({"look_ahead_bias_checked": "false"}, "FAIL"),
                        ({"survivorship_bias_checked": 1}, "FAIL"),
                        ({"data_snooping_checked": {"checked": False}}, "FAIL"),
                        ({"backtest_integrity_violations": {}}, "FAIL"),
                        ({"backtest_integrity_violations": None}, "FAIL"),
                        ({"backtest_integrity_violations": ""}, "FAIL"),
                        ({"look_ahead_bias_checked": False}, "FAIL"),
                        ({"backtest_integrity_violations": ["look-ahead"]}, "FAIL"),
                        ({"backtest_integrity_violations": []}, "PASS"),
                        ({}, "PASS"),
                        ({"backtest_conducted": False}, "SKIP"),
                    ]
                    for fields, expected in cases:
                        with self.subTest(fields=fields):
                            evidence = {**checked, **fields}
                            single = await client.call_tool("gqd_verify_single", {
                                "check_id": "backtest_integrity", "evidence": evidence})
                            single = json.loads(single.content[0].text)
                            self.assertEqual(expected, single["status"])
                            full = await client.call_tool("gqd_verify_full", {"evidence": evidence})
                            full = json.loads(full.content[0].text)
                            self.assertEqual(expected, full["results"]["backtest_integrity"]["status"])
                            if expected == "FAIL":
                                self.assertEqual("FAIL", full["overall"])
        asyncio.run(asyncio.wait_for(probe(), timeout=30))


class NoArbitrageEvidence(unittest.TestCase):
    def test_arbitrage_evidence_must_not_hide_violations_or_fake_checked_status(self):
        async def probe():
            params = StdioServerParameters(
                command=sys.executable, args=["-m", "gqd.mcp.verification_server"],
                env={"PYTHONPATH": os.environ["PYTHONPATH"]} if "PYTHONPATH" in os.environ else None)
            async with stdio_client(params) as (reader, writer):
                async with ClientSession(reader, writer) as client:
                    await client.initialize()
                    cases = [
                        ({"no_arbitrage_checked": "false"}, "FAIL"),
                        ({"no_arbitrage_checked": 1}, "FAIL"),
                        ({"no_arbitrage_checked": None}, "FAIL"),
                        ({"no_arbitrage_checked": True, "arbitrage_violations": {}}, "FAIL"),
                        ({"no_arbitrage_checked": True, "arbitrage_violations": None}, "FAIL"),
                        ({"no_arbitrage_checked": True, "arbitrage_violations": 1}, "FAIL"),
                        ({"no_arbitrage_checked": False, "arbitrage_violations": ["bound violation"]}, "FAIL"),
                        ({"arbitrage_violations": ["bound violation"]}, "FAIL"),
                        ({"no_arbitrage_checked": True, "arbitrage_violations": ["bound violation"]}, "FAIL"),
                        ({"no_arbitrage_checked": True, "arbitrage_violations": []}, "PASS"),
                        ({"no_arbitrage_checked": True}, "PASS"),
                        ({"no_arbitrage_checked": False}, "SKIP"),
                        ({}, "SKIP"),
                    ]
                    for evidence, expected in cases:
                        with self.subTest(evidence=evidence):
                            single = await client.call_tool("gqd_verify_single", {
                                "check_id": "no_arbitrage", "evidence": evidence})
                            single = json.loads(single.content[0].text)
                            self.assertEqual(expected, single.get("status"))
                            full = await client.call_tool("gqd_verify_full", {"evidence": evidence})
                            full = json.loads(full.content[0].text)
                            self.assertEqual(expected, full["results"]["no_arbitrage"]["status"])
                            if expected == "FAIL":
                                self.assertEqual("FAIL", full["overall"])
        asyncio.run(asyncio.wait_for(probe(), timeout=30))


class OOSPerformanceEvidence(unittest.TestCase):
    def test_oos_summary_requires_measured_degradation_and_cannot_hide_loss(self):
        async def probe():
            params = StdioServerParameters(
                command=sys.executable, args=["-m", "gqd.mcp.verification_server"],
                env={"PYTHONPATH": os.environ["PYTHONPATH"]} if "PYTHONPATH" in os.environ else None)
            async with stdio_client(params) as (reader, writer):
                async with ClientSession(reader, writer) as client:
                    await client.initialize()
                    cases = (
                        ({"oos_tested": True}, "FAIL"),
                        ({"oos_tested": True, "oos_degradation_pct": None}, "FAIL"),
                        ({"oos_tested": True, "oos_degradation_pct": False}, "FAIL"),
                        ({"oos_tested": True, "oos_degradation_pct": "12"}, "FAIL"),
                        ({"oos_tested": "false", "oos_degradation_pct": 1}, "FAIL"),
                        ({"oos_tested": False, "oos_degradation_pct": 75}, "FAIL"),
                        ({"oos_degradation_pct": 75}, "FAIL"),
                        ({"oos_tested": True, "oos_degradation_pct": 75}, "FAIL"),
                        ({"oos_tested": True, "oos_degradation_pct": 50}, "PASS"),
                        ({"oos_tested": True, "oos_degradation_pct": -12.5}, "PASS"),
                        ({"oos_tested": True, "oos_degradation_pct": 0}, "PASS"),
                        ({"oos_tested": False, "oos_degradation_pct": 5}, "WARN"),
                        ({}, "WARN"),
                    )
                    for evidence, expected in cases:
                        with self.subTest(evidence=evidence):
                            single = await client.call_tool("gqd_verify_single", {
                                "check_id": "oos_performance", "evidence": evidence})
                            single = json.loads(single.content[0].text)
                            self.assertEqual(expected, single.get("status"))
                            full = await client.call_tool("gqd_verify_full", {"evidence": evidence})
                            full = json.loads(full.content[0].text)
                            self.assertEqual(expected, full["results"]["oos_performance"]["status"])
                            if expected == "FAIL":
                                self.assertEqual("PARTIAL", full["overall"])
        asyncio.run(asyncio.wait_for(probe(), timeout=30))
