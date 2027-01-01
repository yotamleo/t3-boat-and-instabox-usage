#!/usr/bin/env python3
"""Unit tests for lib/instabox.py. Run: python3 -I tests/test_instabox.py"""
import copy
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_card  # noqa: E402  (it sets the time zone and the path to lib)
from test_card import BLUE, NOW, lines  # noqa: E402
import instabox  # noqa: E402

# Field names are from real `instabox ... --json` output. The values are made up.
USAGE = {
    "machines": 3,
    "limits": {"maxMachines": 50},
    "cost": {
        "periodEnd": "2027-01-01T00:00:00Z",
        "costUSD": 7.5,
        "allowanceUSD": 5,
        "creditRemainingUSD": 0,
        "creditsUSD": 12.5,
        "creditsUsedUSD": 22.5,  # with the plan's fee
        "usageCreditsUSD": 2.5,
        "autoTopUp": False,
        "starts": {
            "windows": [
                {"window": "day", "included": 100, "used": 40},
                {"window": "hour", "included": 40, "used": 10},
                {"window": "minute", "included": 10, "used": 0},
            ],
            "nextStartUSD": 0,
            "extraDayUSD": 0,
            "extraDayCapUSD": 5,
            "extraMonth": 0,
            "extraMonthUSD": 0,
        },
    },
}
VM = {"id": "m_1", "name": "api-dev", "state": "running", "vcpus": 4, "metadata": {}, "deleteAt": "2026-12-25T02:29:28Z",
      "autoSuspendAfterSeconds": 0, "maxRunMinutes": -1}


def usage(cost=(), starts=()):
    answer = copy.deepcopy(USAGE)
    answer["cost"].update(cost)
    answer["cost"]["starts"].update(starts)
    return answer


class BuildTests(unittest.TestCase):
    assert_t3_accepts = test_card.BuildTests.assert_t3_accepts
    assert_css_can_find_the_cards = test_card.BuildTests.assert_css_can_find_the_cards

    def build(self, usage=USAGE, vms=(), errors=None):
        answer = instabox.build(usage, list(vms), errors or {}, NOW)
        self.assert_t3_accepts(answer)
        self.assert_css_can_find_the_cards(answer)
        return lines(answer)

    def test_the_whole_card(self):
        self.assertEqual(self.build(vms=[VM, dict(VM, id="m_2", state="suspended")]), [
            "$12.50 of $20.00 credit left",
            BLUE * 3 + "\u2503" + BLUE * 6 + "\u2500" * 9,
            "Under pace | 62% left",
            "1 VM running · 4 vCPUs · 1 paused",
            "\U0001f7e2 api-dev · until Fri 02:29",
            "VMs, with paused ones · 3 of 50 | 94% left",
            "40 starts today · 100 included",
            "This month: $7.50 used · auto top-up off",
            "Plan limits",
            "Included starts, today · 40 of 100 · resets in 20 min (Fri 00:00) | 60% left",
            "Included starts, last hour · 10 of 40 · each frees after 1 h | 75% left",
            "Starts, last minute · 0 of 10 · each frees after 1 min | 100% left",
            "Dollars for extra starts, today · 0 of 5 · resets in 20 min (Fri 00:00) | 100% left",
        ])

    def test_vms_with_the_same_metadata_share_a_line(self):
        job = [dict(VM, id=f"m_{n}", name=f"run-{n}", metadata={"job": "web-tests"}, deleteAt=f"2026-12-25T0{n}:00:00Z") for n in (3, 1, 2)]
        shown = self.build(vms=[dict(VM, id="m_8"), dict(VM, id="m_9"), *job])
        self.assertEqual(shown[4:7], ["\U0001f7e2 web-tests ×3 · until Fri 01:00 to Fri 03:00", *["\U0001f7e2 api-dev · until Fri 02:29"] * 2])

    def test_a_vm_that_never_stops_or_broke_warns(self):
        endless = dict(VM, id="m_2", name="forever", deleteAt=None)
        shown = self.build(vms=[endless, dict(VM, id="m_3", name="broken", state="error"), dict(endless, id="m_4", name="idles", autoSuspendAfterSeconds=600),
                                 dict(endless, id="m_5", name="one-hour", maxRunMinutes=60), dict(VM, id="m_6")])
        self.assertEqual(shown[:2], ["\u26a0\ufe0f VM broken is in state error.", "\u26a0\ufe0f Forever has auto-stop disabled."])
        self.assertIn("\u26a0\ufe0f forever · no auto-stop", shown)
        self.assertIn("\U0001f7e2 idles", shown)
        self.assertIn("\U0001f7e2 one-hour", shown)
        self.assertLess(shown.index("\U0001f7e2 api-dev · until Fri 02:29"), shown.index("\U0001f7e2 idles"))

    def test_starts_that_cost_money_warn(self):
        windows = [{"window": "day", "included": 100, "used": 130}]
        shown = self.build(usage({"autoTopUp": True}, {"windows": windows, "nextStartUSD": 0.05, "extraMonth": 30, "extraMonthUSD": 1.5}))
        self.assertEqual(shown[0], "\u26a0\ufe0f The included starts are used up, so the next one costs $0.05.")
        self.assertIn("This month: $7.50 used · 30 extra starts for $1.50 · auto top-up on", shown)
        self.assertEqual(shown[shown.index("Almost used up") + 1], "Included starts, today · 130 of 100 · resets in 20 min (Fri 00:00) | 0% left")

    def test_low_credit_is_a_second_window(self):
        shown = self.build(usage({"creditsUSD": 2, "usageCreditsUSD": 13}))
        self.assertEqual(shown[0], "\u26a0\ufe0f Instabox credit is low: $2.00.")
        self.assertIn("Plan month | 23% left", shown)

    def test_an_account_without_credit_is_a_plain_list(self):
        shown = self.build(usage({"allowanceUSD": 0, "creditsUSD": 0, "usageCreditsUSD": 0}), [VM])
        self.assertIn("Plan credit not read", shown)
        self.assertIn("VMs, with paused ones · 3 of 50", shown)

    def test_fields_that_instabox_leaves_out_when_zero_or_off(self):
        answer = usage()
        del answer["cost"]["usageCreditsUSD"], answer["cost"]["autoTopUp"], answer["cost"]["starts"]["extraDayCapUSD"]
        shown = self.build(answer)
        self.assertEqual(shown[0], "$12.50 of $17.50 credit left")
        self.assertIn("This month: $7.50 used · auto top-up off", shown)
        self.assertFalse([line for line in shown if "Dollars for extra starts" in line])

    def test_errors_and_unknown_answers_are_one_warning(self):
        self.assertEqual(self.build(None, errors={name: "not signed in" for name in instabox.CALLS}), ["\u26a0\ufe0f Could not read Instabox: not signed in."])
        self.assertEqual(self.build(None, errors={"VMs": "boom"}), ["\u26a0\ufe0f Could not read Instabox VMs: boom."])
        shown = self.build({"machines": 1})
        self.assertEqual(len(shown), 1)
        self.assertIn("a shape this version does not know (KeyError: 'cost')", shown[0])
        self.assertIn("a shape this version does not know (ValueError", self.build(usage({"costUSD": "7.50"}))[0])


class ReadTests(unittest.TestCase):
    def test_runs_the_command_that_install_found(self):
        with tempfile.TemporaryDirectory() as folder:
            tool = Path(folder, "tool")
            tool.write_text('#!/bin/sh\n[ "$1" = ls ] && echo "[]" || { echo "not signed in" >&2; exit 1; }\n')
            tool.chmod(0o755)
            with mock.patch.dict(os.environ, {"T3_INSTABOX_BIN": str(tool)}):
                self.assertEqual(lines(instabox.read_instabox()), ["\u26a0\ufe0f Could not read Instabox usage: not signed in."])

    def test_says_when_the_command_is_missing(self):
        with mock.patch.dict(os.environ, {"T3_INSTABOX_BIN": "", "PATH": "/nowhere", "HOME": "/nowhere"}):
            self.assertIn("is not installed", lines(instabox.read_instabox())[0])


if __name__ == "__main__":
    unittest.main()
