"""Smoke checks to run using a clean, wheel-installed Python environment."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class InstalledSmoke(unittest.TestCase):
    def test_cli_init_preserves_existing_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            cli = Path(sys.executable).parent / "gqd"
            project = Path(tmp) / "fixture"
            help_result = subprocess.run([cli, "--help"], capture_output=True, text=True)
            self.assertEqual(0, help_result.returncode, help_result.stderr)
            result = subprocess.run([cli, "init", project, "--name", "Synthetic Fixture"],
                                    capture_output=True, text=True)
            self.assertEqual(0, result.returncode, result.stderr)
            state = project / ".gqd/state.json"
            old = state.read_bytes()
            self.assertEqual("Synthetic Fixture", json.loads(old)["project_name"])
            self.assertTrue((project / ".gqd/STATE.md").is_file())
            self.assertTrue((project / ".gqd/config.json").is_file())
            second = subprocess.run([cli, "init", project, "--name", "Other"],
                                    capture_output=True, text=True)
            self.assertNotEqual(0, second.returncode)
            self.assertEqual(old, state.read_bytes())

    def test_convention_lock_cannot_silently_drift(self):
        async def probe():
            with tempfile.TemporaryDirectory() as tmp:
                project = Path(tmp)
                cli = Path(sys.executable).parent / "gqd"
                subprocess.run([cli, "init", project], check=True, capture_output=True)
                params = StdioServerParameters(command=sys.executable,
                    args=["-m", "gqd.mcp.conventions_server"], cwd=tmp)
                async with stdio_client(params) as (reader, writer):
                    async with ClientSession(reader, writer) as client:
                        await client.initialize()

                        async def lock(value, locked_by):
                            result = await client.call_tool("gqd_conventions_lock", {
                                "field": "day_count_convention", "value": value,
                                "locked_by": locked_by,
                            })
                            return json.loads(result.content[0].text)

                        self.assertEqual("ok", (await lock("ACT/360", "initial"))["status"])
                        json_path = project / ".gqd/state.json"
                        md_path = project / ".gqd/STATE.md"
                        original = json_path.read_bytes(), md_path.read_bytes()
                        conflict = await lock("ACT/365", "later")
                        self.assertIn("error", conflict)
                        self.assertEqual(original, (json_path.read_bytes(), md_path.read_bytes()))
                        self.assertEqual("ok", (await lock("ACT/360", "later"))["status"])
                        self.assertEqual(original, (json_path.read_bytes(), md_path.read_bytes()))
                        result = await client.call_tool("gqd_conventions_get",
                            {"field": "day_count_convention"})
                        self.assertEqual("ACT/360", json.loads(result.content[0].text)["value"])
        asyncio.run(asyncio.wait_for(probe(), timeout=30))

    def test_advance_phase_requires_current_unfinished_phase(self):
        async def probe():
            with tempfile.TemporaryDirectory() as tmp:
                project = Path(tmp)
                cli = Path(sys.executable).parent / "gqd"
                subprocess.run([cli, "init", project], check=True, capture_output=True)
                json_path = project / ".gqd/state.json"
                md_path = project / ".gqd/STATE.md"
                state = json.loads(json_path.read_text())
                state["current_phase"] = "1"
                state["phases"] = {
                    pid: {"id": pid, "title": f"Phase {pid}",
                          "status": "active" if pid == "1" else "pending"}
                    for pid in ("1", "2", "3")
                }
                json_path.write_text(json.dumps(state))
                params = StdioServerParameters(command=sys.executable,
                    args=["-m", "gqd.mcp.state_server"], cwd=tmp)
                async with stdio_client(params) as (reader, writer):
                    async with ClientSession(reader, writer) as client:
                        await client.initialize()

                        async def advance(pid):
                            result = await client.call_tool("gqd_state_advance_phase",
                                {"phase_id": pid})
                            return json.loads(result.content[0].text)

                        async def reject(pid):
                            before = json_path.read_bytes(), md_path.read_bytes()
                            self.assertIn("error", await advance(pid))
                            self.assertEqual(before, (json_path.read_bytes(), md_path.read_bytes()))

                        await reject("missing")
                        await reject("2")
                        for current, next_phase in (("1", "2"), ("2", "3"), ("3", "")):
                            response = await advance(current)
                            self.assertEqual({"status": "ok", "current_phase": next_phase}, response)
                            updated = json.loads(json_path.read_text())
                            self.assertEqual(next_phase, updated["current_phase"])
                            self.assertEqual("completed", updated["phases"][current]["status"])
                            self.assertTrue(updated["phases"][current]["completed_at"])
                            if next_phase:
                                self.assertEqual("active", updated["phases"][next_phase]["status"])
                                self.assertTrue(updated["phases"][next_phase]["started_at"])
                            await reject(current)
        asyncio.run(asyncio.wait_for(probe(), timeout=30))

    def test_state_mutations_read_under_lock(self):
        from gqd.core.constants import ProjectLayout
        from gqd.core.state import StateEngine, ProjectState

        class LockRequiredEngine(StateEngine):
            def load(self):
                # A second descriptor cannot obtain LOCK_EX until the
                # mutation has finished; this detects a stale unlocked read.
                with (self.layout.gqd_dir / ".state.lock").open("r") as other:
                    try:
                        fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        pass
                    else:
                        fcntl.flock(other, fcntl.LOCK_UN)
                        raise AssertionError("mutation loaded state before acquiring lock")
                return super().load()

        with tempfile.TemporaryDirectory() as tmp:
            layout = ProjectLayout(root=Path(tmp))
            StateEngine(layout).save(ProjectState(project_name="Fixture"))
            engine = LockRequiredEngine(layout)
            engine.set_result("a", 1)
            engine.add_decision("1", "Synthetic choice", "Synthetic rationale")
            engine.set_phase("2")
            engine.sync()
            state = StateEngine(layout).load()
            self.assertEqual({"a": 1}, state.results)
            self.assertEqual("Synthetic choice", state.decisions[0].decision)
            self.assertEqual("2", state.current_phase)

    def test_parallel_result_and_decision_writes_are_preserved(self):
        from gqd.core.constants import ProjectLayout
        from gqd.core.state import StateEngine, ProjectState

        with tempfile.TemporaryDirectory() as tmp:
            layout = ProjectLayout(root=Path(tmp))
            StateEngine(layout).save(ProjectState(project_name="Fixture"))

            def write(index):
                engine = StateEngine(layout)
                engine.set_result(str(index), index)
                engine.add_decision("1", str(index), "Synthetic rationale")

            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(write, range(12)))
            final = StateEngine(layout).load()
            self.assertEqual({str(i): i for i in range(12)}, final.results)
            self.assertEqual(sorted(str(i) for i in range(12)),
                             sorted(d.decision for d in final.decisions))

    def test_mcp_mutations_preserve_existing_state(self):
        async def probe():
            with tempfile.TemporaryDirectory() as tmp:
                cli = Path(sys.executable).parent / "gqd"
                subprocess.run([cli, "init", tmp], check=True, capture_output=True)
                params = StdioServerParameters(command=sys.executable,
                    args=["-m", "gqd.mcp.state_server"], cwd=tmp)
                async with stdio_client(params) as (reader, writer):
                    async with ClientSession(reader, writer) as client:
                        await client.initialize()
                        for name, arguments in (
                            ("gqd_state_set_result", {"key": "fixture", "value": "42"}),
                            ("gqd_state_add_decision", {"phase": "1", "decision": "A", "rationale": "B"}),
                            ("gqd_state_set_phase", {"phase_id": "2"}),
                        ):
                            result = await client.call_tool(name, arguments)
                            self.assertEqual("ok", json.loads(result.content[0].text)["status"])
                        result = await client.call_tool("gqd_state_load", {})
                        state = json.loads(result.content[0].text)
                        self.assertEqual({"fixture": 42}, state["results"])
                        self.assertEqual("A", state["decisions"][0]["decision"])
                        self.assertEqual("2", state["current_phase"])
        asyncio.run(asyncio.wait_for(probe(), timeout=30))

    def test_mcp_rejects_nonfinite_results_without_mutating_state(self):
        async def probe():
            with tempfile.TemporaryDirectory() as tmp:
                cli = Path(sys.executable).parent / "gqd"
                subprocess.run([cli, "init", tmp], check=True, capture_output=True)
                state_path = Path(tmp) / ".gqd/state.json"
                md_path = Path(tmp) / ".gqd/STATE.md"
                intent_path = Path(tmp) / ".gqd/.state-write-intent"
                params = StdioServerParameters(command=sys.executable,
                    args=["-m", "gqd.mcp.state_server"], cwd=tmp)
                async with stdio_client(params) as (reader, writer):
                    async with ClientSession(reader, writer) as client:
                        await client.initialize()

                        async def set_result(value):
                            result = await client.call_tool("gqd_state_set_result",
                                {"key": "estimate", "value": value})
                            return json.loads(result.content[0].text)

                        original_value = {"values": [1.25, -2e200, None, "NaN"]}
                        self.assertEqual("ok", (await set_result(json.dumps(original_value)))["status"])
                        before = state_path.read_bytes(), md_path.read_bytes()
                        for value in ("NaN", "Infinity", "-Infinity", "1e999",
                                      '{"values": [1, {"tail": -1e999}]}'):
                            with self.subTest(value=value):
                                self.assertIn("error", await set_result(value))
                                self.assertEqual(before, (state_path.read_bytes(), md_path.read_bytes()))
                                self.assertFalse(intent_path.exists())
                        result = await client.call_tool("gqd_state_get_result", {"key": "estimate"})
                        self.assertEqual(original_value, json.loads(result.content[0].text)["value"])
                        self.assertEqual("ok", (await set_result("not JSON"))["status"])
                        result = await client.call_tool("gqd_state_get_result", {"key": "estimate"})
                        self.assertEqual("not JSON", json.loads(result.content[0].text)["value"])
        asyncio.run(asyncio.wait_for(probe(), timeout=30))

    def test_mcp_interrupted_json_write_preserves_previous_state(self):
        # RLIMIT_FSIZE makes the OS reject a real partial write, rather than
        # mocking away the persistence code we intend to exercise.
        async def probe():
            with tempfile.TemporaryDirectory() as tmp:
                cli = Path(sys.executable).parent / "gqd"
                subprocess.run([cli, "init", tmp], check=True, capture_output=True)
                json_path = Path(tmp) / ".gqd/state.json"
                md_path = Path(tmp) / ".gqd/STATE.md"
                original = json_path.read_bytes(), md_path.read_bytes()
                self.assertLess(len(original[0]), 4096)
                params = StdioServerParameters(command=sys.executable,
                    args=["-c", "import resource, signal, asyncio; "
                        "from gqd.mcp.state_server import main; "
                        "signal.signal(signal.SIGXFSZ, signal.SIG_IGN); "
                        "resource.setrlimit(resource.RLIMIT_FSIZE, (4096, 4096)); "
                        "asyncio.run(main())"], cwd=tmp)
                async with stdio_client(params) as (reader, writer):
                    async with ClientSession(reader, writer) as client:
                        await client.initialize()
                        rejected = await client.call_tool("gqd_state_set_result",
                            {"key": "large", "value": json.dumps("x" * 16384)})
                        self.assertIn("error", json.loads(rejected.content[0].text))
                        self.assertEqual(original, (json_path.read_bytes(), md_path.read_bytes()))
                        result = await client.call_tool("gqd_state_load", {})
                        self.assertEqual({}, json.loads(result.content[0].text)["results"])
                        self.assertEqual(original, (json_path.read_bytes(), md_path.read_bytes()))
                        succeeded = await client.call_tool("gqd_state_set_result",
                            {"key": "small", "value": "42"})
                        self.assertEqual("ok", json.loads(succeeded.content[0].text)["status"])
                        self.assertEqual({"small": 42}, json.loads(json_path.read_text())["results"])
        asyncio.run(asyncio.wait_for(probe(), timeout=30))

    def test_recovery_finishes_interrupted_markdown_publish(self):
        import os
        from unittest.mock import patch
        from gqd.core.constants import ProjectLayout
        from gqd.core.state import StateEngine, ProjectState

        with tempfile.TemporaryDirectory() as tmp:
            layout = ProjectLayout(root=Path(tmp))
            engine = StateEngine(layout)
            engine.save(ProjectState(project_name="Fixture"))
            original_md = layout.state_md.read_bytes()
            real_replace = os.replace

            def interrupt_md(source, destination):
                if destination == layout.state_md:
                    raise OSError("synthetic interruption before Markdown publish")
                real_replace(source, destination)

            with patch("gqd.core.state.os.replace", side_effect=interrupt_md):
                with self.assertRaises(OSError):
                    engine.set_phase("2")
            self.assertEqual("2", engine.load().current_phase)
            self.assertEqual(original_md, layout.state_md.read_bytes())
            self.assertTrue(layout.state_write_intent.exists())
            self.assertTrue(engine.recover_if_needed())
            self.assertIn("**Phase**: 2", layout.state_md.read_text())
            self.assertFalse(layout.state_write_intent.exists())
            self.assertFalse(engine.recover_if_needed())

    def test_recovery_reads_under_state_lock(self):
        from gqd.core.constants import ProjectLayout
        from gqd.core.state import StateEngine, ProjectState

        class LockRequiredRecovery(StateEngine):
            def load(self):
                with (self.layout.gqd_dir / ".state.lock").open("r") as other:
                    try:
                        fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        pass
                    else:
                        fcntl.flock(other, fcntl.LOCK_UN)
                        raise AssertionError("recovery read state without writer lock")
                return super().load()

        with tempfile.TemporaryDirectory() as tmp:
            layout = ProjectLayout(root=Path(tmp))
            StateEngine(layout).save(ProjectState(project_name="Fixture"))
            layout.state_write_intent.write_text("{}")
            layout.state_md.write_text("stale")
            self.assertTrue(LockRequiredRecovery(layout).recover_if_needed())
            self.assertIn("Fixture", layout.state_md.read_text())
            self.assertFalse(layout.state_write_intent.exists())

    def test_wave_planner_rejects_incomplete_dependency_graphs(self):
        async def probe():
            with tempfile.TemporaryDirectory() as tmp:
                project = Path(tmp)
                cli = Path(sys.executable).parent / "gqd"
                subprocess.run([cli, "init", project], check=True, capture_output=True)
                roadmap = project / ".gqd/ROADMAP.md"
                params = StdioServerParameters(command=sys.executable,
                    args=["-m", "gqd.mcp.protocols_server"], cwd=tmp)
                async with stdio_client(params) as (reader, writer):
                    async with ClientSession(reader, writer) as client:
                        await client.initialize()

                        async def waves(plans):
                            roadmap.write_text("## Phase 1: Earlier\n- Plan 01-01: Prior\n"
                                "## Phase 2: Current\n" + plans +
                                "\n## Phase 3: Later\n- Plan 03-01: Future\n")
                            result = await client.call_tool("gqd_waves_compute", {"phase_id": "2"})
                            return json.loads(result.content[0].text)

                        for plans, expected in (
                            ("- Plan A: Free\n- Plan B: Wait\n  - depends: C\n- Plan C: Wait\n  - depends: B", "cycle"),
                            ("- Plan A: Wait\n  - depends: Missing", "Missing"),
                            ("- Plan A: First\n- Plan A: Second", "duplicate"),
                            ("- Plan A: Wait\n  - depends: 03-01", "03-01"),
                        ):
                            with self.subTest(plans=plans):
                                response = await waves(plans)
                                self.assertIsInstance(response, dict)
                                self.assertIn(expected.lower(), response["error"].lower())
                        response = await waves("- Plan B: Wait\n  - depends: A\n- Plan A: Start\n"
                            "  - depends: 01-01\n- Plan C: Also start")
                        self.assertEqual([["A", "C"], ["B"]],
                            [[p["id"] for p in wave["plans"]] for wave in response])
        asyncio.run(asyncio.wait_for(probe(), timeout=30))

    def test_all_six_mcp_servers(self):
        async def probe():
            with tempfile.TemporaryDirectory() as tmp:
                for name in ("state", "conventions", "protocols", "verification",
                             "errors", "patterns"):
                    with self.subTest(server=name):
                        params = StdioServerParameters(command=sys.executable,
                            args=["-m", f"gqd.mcp.{name}_server"], cwd=tmp)
                        async with stdio_client(params) as (reader, writer):
                            async with ClientSession(reader, writer) as client:
                                init = await client.initialize()
                                self.assertEqual(f"gqd-{name}", init.serverInfo.name)
                                self.assertTrue((await client.list_tools()).tools)
        asyncio.run(asyncio.wait_for(probe(), timeout=30))


if __name__ == "__main__":
    unittest.main()
