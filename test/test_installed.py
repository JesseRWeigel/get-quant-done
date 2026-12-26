"""Smoke checks to run using a clean, wheel-installed Python environment."""
import asyncio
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
