#!/usr/bin/env python3
"""Unit tests for run_junos_show_command's show-only guard."""

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import jmcp


class CheckShowOnlyCommandTests(unittest.TestCase):
    def test_accepts_show_commands(self):
        for command in (
            "show version",
            "show",
            "  show   interfaces terse ",
            "SHOW route summary",
            "show interfaces terse | match ge-",
            "show configuration | display set | match host-name",
            "show log messages | last 50 | no-more",
            "show configuration | compare rollback 1",
            "show security flow session | count",
        ):
            with self.subTest(command=command):
                self.assertIsNone(jmcp.check_show_only_command(command))

    def test_rejects_non_show_commands(self):
        for command in (
            "",
            "   ",
            "request system reboot",
            "clear security flow session all",
            "configure",
            "start shell",
            "restart routing",
            "showx version",
            "file delete /var/tmp/x",
        ):
            with self.subTest(command=command):
                self.assertIsNotNone(jmcp.check_show_only_command(command))

    def test_rejects_unsafe_pipe_stages(self):
        for command in (
            "show configuration | save /var/tmp/x",
            "show version | append /var/tmp/x",
            "show version | tee /var/tmp/x",
            "show version | request system reboot",
            "show interfaces | refresh 1",
            "show interfaces | hold",
            "show version |",
        ):
            with self.subTest(command=command):
                self.assertIsNotNone(jmcp.check_show_only_command(command))

    def test_rejects_multiple_commands(self):
        for command in (
            "show version\nrequest system reboot",
            "show version\rclear arp",
            "show version; request system reboot",
        ):
            with self.subTest(command=repr(command)):
                self.assertIsNotNone(jmcp.check_show_only_command(command))


class RunJunosShowCommandHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def test_refused_command_never_reaches_device(self):
        with mock.patch.object(
            jmcp, "handle_execute_junos_command", new=mock.AsyncMock()
        ) as execute:
            result = await jmcp.handle_run_junos_show_command(
                {"router_name": "r1", "command": "clear arp"}, context=None
            )
        execute.assert_not_awaited()
        self.assertIn("not a show command", result[0].text)

    async def test_show_command_is_delegated(self):
        sentinel = [mock.sentinel.block]
        with mock.patch.object(
            jmcp,
            "handle_execute_junos_command",
            new=mock.AsyncMock(return_value=sentinel),
        ) as execute:
            arguments = {"router_name": "r1", "command": "show version"}
            result = await jmcp.handle_run_junos_show_command(arguments, context=None)
        execute.assert_awaited_once_with(arguments, context=None)
        self.assertIs(result, sentinel)


if __name__ == "__main__":
    unittest.main()
