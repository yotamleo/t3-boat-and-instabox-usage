#!/usr/bin/env python3
"""Unit tests for lib/card.py. Run: python3 -I tests/test_card.py"""
import datetime as dt
import json
import os
import plistlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))
import card  # noqa: E402

card.SQUARES_FILE = os.devnull  # the folder's own file may set another length

os.environ["TZ"] = "UTC"
time.tzset()

NOW = dt.datetime(2026, 12, 24, 23, 40, 0, tzinfo=dt.timezone.utc)
# Field names and values below are from real `boat ... --json` output.
LIMITS = {
    "canStart": True,
    "activeSandboxes": 1,
    "maxActiveSandboxes": 100,
    "starts": {"day": {"limit": 200, "remaining": 162, "used": 38}, "hour": {"limit": 60, "remaining": 60, "used": 0},
               "minute": {"limit": 12, "remaining": 12, "used": 0}, "unlimited": False},
    "overagePrices": {"vmHourDollars": 0.036},
    "planIncluded": {"periodEnd": "2027-01-24T20:05:03.000Z", "vmHours": 555.56, "vmHoursRemaining": 527.72},
    "wallet": {"balanceDollars": 0},
}
VM = {
    "archiveAfter": "2026-12-25T02:29:28.875Z",
    "health": "ok",
    "id": "bx_a1b2c3d4",
    "labels": {"run": "web-tests"},
    "name": "web-tests",
    "state": "idle",
    "ttlSeconds": 10800,
    "type": "default",
}
CI = {
    "counts": {"active": 0, "all": 47, "failed": 1, "paused": 0},
    "jobs": [],
    "stats": {
        "costDollars": 0.3501868416666666,
        "jobs": 47,
        "perDay": [{"day": "2026-12-23", "failure": 0}, {"day": "2026-12-24", "failure": 1}],
        "running": 0,
    },
}
SNAPSHOTS = {"savedAllowance": {"extra": 0, "free": 10, "included": 10, "used": 0}}
JOB = {
    "finishedAt": None,
    "id": "100000000001",
    "jobName": "Storefront E2E (1/4)",
    "queuedAt": "2026-12-24T23:34:18.000Z",
    "repo": "acme/storefront",
    "runStartedAt": "2026-12-24T23:34:26.000Z",
    "state": "running",
}


BLUE, ORANGE = "\U0001f7e6", "\U0001f7e7"


def raw(**changes):
    answer = {
        "sandboxes": {"sandboxes": []},
        "limits": LIMITS,
        "CI jobs": CI,
        "active CI jobs": {"counts": {"active": 0}, "jobs": []},
        "snapshots": SNAPSHOTS,
    }
    answer.update(changes)
    return answer


def text(label):
    """A label without its invisible characters."""
    return re.sub("[\u2800\U000E0100-\U000E0164]", "", label)


def lines(answer):
    """The card as T3's phone app shows it: each line of a label, then "label | N% left" for each window."""
    shown = []
    for account in answer["accounts"]:
        shown += [" ".join(text(line).split()) for line in account["label"].split("\n")]
        shown += [" ".join(text(w["label"]).split()) + f" | {100 - w['usedPercent']:.0f}% left" for w in account["windows"]]
    return shown


def by_id(answer, id_):
    return next(a for a in answer["accounts"] if a["id"] == id_)


class BuildTests(unittest.TestCase):
    def build(self, payload, errors=None):
        """build(), checked for what T3 and the css need."""
        answer = card.build(payload, errors or {}, NOW)
        self.assert_t3_accepts(answer)
        self.assert_css_can_find_the_cards(answer)
        return answer

    def assert_t3_accepts(self, answer):
        """T3 decodes the whole answer strictly, so one bad field hides everything."""
        self.assertEqual(answer["version"], 1)
        ids = [account["id"] for account in answer["accounts"]]
        self.assertEqual(len(ids), len(set(ids)))
        for account in answer["accounts"]:
            windows = account["windows"]
            self.assertEqual(len(windows), len({window["id"] for window in windows}))
            for label in [account["label"], *(window["label"] for window in windows)]:
                self.assertEqual(label, label.strip().strip("\ufeff"))  # JavaScript's trim() takes U+FEFF too
                self.assertTrue(label)
            for window in windows:
                self.assertIn(window["kind"], ("session", "weekly", "monthly", "other"))
                self.assertTrue(0 <= window["usedPercent"] <= 100)
                if "resetsAt" in window:
                    self.assertRegex(window["resetsAt"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.000Z$")

    def assert_css_can_find_the_cards(self, answer):
        """What lib/card.css relies on. The first account with a window is credit, with only warnings
        before it. "VMs at once" is in the VM list, or in the VM count when there is no list. The CI count is
        next. The last account without a window is the 7-day line, with only limits after it. Or no account has
        a window, and then there is no VM list."""
        ids = [a["id"] for a in answer["accounts"]]
        windowed = [a["id"] for a in answer["accounts"] if a["windows"]]
        self.assertTrue(windowed or "vm-list" not in ids)
        if windowed:
            credit, week = ids.index("credit"), ids.index("ci-week")
            vms = ["vms", "vm-list"] if "vm-list" in ids else ["vms"]
            self.assertTrue(all(i.startswith("note-") for i in ids[:credit]))
            self.assertEqual(ids[credit:credit + len(vms) + 2], ["credit", *vms, "ci"])
            self.assertTrue(all(i.startswith("jobs-") for i in ids[credit + len(vms) + 2:week]))
            self.assertIn(ids[week + 1:], ([], ["limits"], ["almost"], ["almost", "limits"]))
            self.assertEqual(windowed, ["credit", vms[-1], *ids[week + 1:]])
        for account in answer["accounts"]:
            # In a title, a plain space is where the css starts a new line. Other lines have it only as an indent.
            title, *rest = account["label"].split("\n")
            for label in [title, *(line.lstrip(" ") for line in rest), *(w["label"] for w in account["windows"])]:
                self.assertLessEqual(label.count(" "), 1)
            # The css takes back one line under the credit, so the phone's bar must be the only one there.
            self.assertEqual(len(rest), 1 if account["id"] == "credit" and account["windows"] else len(rest))

    def test_credit_vms_ci_and_limits(self):
        answer = self.build(raw(sandboxes={"sandboxes": [VM]}))
        self.assertEqual(lines(answer), [
            "$19.00 of $20.00 credit left",
            BLUE * 14 + "\u2500\u2542",
            "On pace | 95% left",
            "1 VM running · $0.036/h",
            "\U0001f7e2 web-tests · until Fri 02:29",
            "VMs at once · 1 of 100 | 99% left",
            "0 CI jobs active",
            "Last 7 days: 47 jobs · 1 failed · $0.35",
            "Plan limits",
            "Starts, last 24 hours · 38 of 200 · each frees after 24 h | 81% left",
            "Starts, last hour · 0 of 60 · each frees after 1 h | 100% left",
            "Starts, last minute · 0 of 12 · each frees after 1 min | 100% left",
            "Saved snapshots · 0 of 10 | 100% left",
        ])
        plan, = by_id(answer, "credit")["windows"]
        self.assertEqual((plan["usedPercent"], plan["resetsAt"]), (5.0, "2027-01-24T20:05:03.000Z"))
        self.assertEqual(plan["label"], card._bar(95, "O") + "n\u2005pace" + card._bar(99))
        # T3 says "resets in" for resetsAt, which is true only for the credit.
        self.assertEqual([w["id"] for a in answer["accounts"] for w in a["windows"] if "resetsAt" in w], ["plan"])

    def test_the_css_breaks_a_title_from_its_details(self):
        answer = self.build(raw(sandboxes={"sandboxes": [dict(VM, name="my  own\nvm")]}))
        plain = [by_id(answer, id_)["label"].split("\n")[0].replace("\u2005", "_") for id_ in ("credit", "vms", "vm-list", "ci")]
        self.assertEqual(plain, ["$19.00 of_$20.00_credit_left", "1_VM running_·_$0.036/h", card.RUNNING + "my_own_vm_·_until_Fri_02:29", "0_CI_jobs active"])

    def test_the_css_hides_every_mark_for_the_phone(self):
        css = (ROOT / "lib/card.css").read_text(encoding="utf-8")
        ranges = re.search(r'"Boat Hide";.*?unicode-range: ([^;]*);', css, re.S).group(1)
        hidden = [[int(end, 16) for end in part[2:].split("-")] for part in ranges.split(", ")]
        jobs = [JOB, dict(JOB, id="2", state="queued")]
        for left in (555, 527, 50):
            limits = dict(LIMITS, planIncluded=dict(LIMITS["planIncluded"], vmHoursRemaining=left))
            answer = self.build(raw(limits=limits, sandboxes={"sandboxes": [VM]}, **{"active CI jobs": {"jobs": jobs}}))
            labels = [label for a in answer["accounts"] if not a["id"].startswith("note-") for label in [a["label"], *(w["label"] for w in a["windows"])]]
            shown = {c for c in "".join(labels) if not any(r[0] <= ord(c) <= r[-1] for r in hidden)}
            self.assertIn(labels[0][-1], "\u2503\u2542")  # the pace tick, one kind on squares and one on the line
            self.assertEqual({c for c in shown if ord(c) > 126}, {"·", "\u2005"} | {c for c in shown if ord(c) >= 0xE0100})
        self.assertFalse(any(r[0] <= ord(" ") <= r[-1] for r in hidden))  # or it would set the line height

    def test_the_phones_bar_has_a_tick_at_the_pace(self):
        for left, month, low, bar in (
            (62, 51, False, BLUE * 8 + "\u2503" + BLUE + "\u2500" * 9),
            (16, 76, True, ORANGE * 2 + "\u2500" * 14 + "\u2542" + "\u2500" * 6),
            (1, 50, True, ORANGE + "\u2500" * 10 + "\u2542" + "\u2500" * 11),
            (0, 0, True, "\u2542" + "\u2500" * 23),
            (100, 100, False, BLUE * 15 + "\u2503"),
            (100, 40, False, BLUE * 6 + "\u2503" + BLUE * 9),
            (40, None, False, BLUE * 6 + "\u2500" * 14),
        ):
            with self.subTest(left=left, month=month):
                self.assertEqual(card._phone_bar(left, month, low, 15), bar)
        # Widths in pixels from a screenshot of a phone whose card is 773 wide inside, where 19 squares fit.
        for size, room in ((15, 610), (19, 773)):
            for left in range(101):
                for month in (None, *range(101)):
                    bar = card._phone_bar(left, month, False, size)
                    self.assertEqual(sum(c in "\u2503\u2542" for c in bar), month is not None)
                    width = sum(38.93 if c == BLUE else 25.3 for c in bar)
                    self.assertTrue(room - 40 < width <= room, (size, left, month, width))

    def test_a_file_sets_how_long_the_phones_bar_is(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(card, "SQUARES_FILE", os.path.join(folder, "phone-squares")):
            self.assertEqual(card._squares(), 15)
            for content, squares in (("19\n", 19), ("", 15), ("wide", 15), ("0", 5), ("999", 40)):
                Path(card.SQUARES_FILE).write_text(content)
                self.assertEqual(card._squares(), squares)
            Path(card.SQUARES_FILE).write_text("19")
            limits = dict(LIMITS, planIncluded=dict(LIMITS["planIncluded"], vmHoursRemaining=555.56))
            self.assertEqual(lines(self.build(raw(limits=limits)))[1], BLUE * 19 + "\u2503")

    def test_a_bar_is_two_characters_that_the_font_knows(self):
        self.assertEqual([card._bar(n) for n in (-5, 0, 62.4, 100, 120)], ["\u2800" + chr(0xE0100 + n) for n in (0, 0, 62, 100, 100)])
        css = (ROOT / "lib/card.css").read_text(encoding="utf-8")
        self.assertIn("U+2800, U+E0100-E0164;", css)
        self.assertEqual(text(card._bar(62, "U") + "nder pace"), "Under pace")

    def test_limits_almost_used_up_come_first_in_their_own_account(self):
        limits = dict(LIMITS, starts=dict(LIMITS["starts"], day={"limit": 200, "used": 188, "remaining": 12}))
        answer = self.build(raw(limits=limits, snapshots={"savedAllowance": {"used": 10, "included": 10}}))
        self.assertEqual([w["id"] for w in by_id(answer, "almost")["windows"]], ["starts-day", "snapshots"])
        self.assertEqual([w["id"] for w in by_id(answer, "limits")["windows"]], ["starts-hour", "starts-minute"])

    def test_a_full_start_window_says_when_the_next_start_frees(self):
        limits = dict(LIMITS, starts=dict(LIMITS["starts"], day={"limit": 200, "used": 200, "remaining": 0}),
                      startWindowFull={"window": "day", "limit": 200, "freesAt": "2026-12-25T04:04:32.830Z"})
        shown = lines(self.build(raw(limits=limits)))
        self.assertIn("Starts, last 24 hours · 200 of 200 · next frees in 4 h (Fri 04:04) | 0% left", shown)
        self.assertIn("Starts, last hour · 0 of 60 · each frees after 1 h | 100% left", shown)

    def test_unlimited_starts_and_unread_snapshots_are_left_out(self):
        payload = raw(limits=dict(LIMITS, starts=dict(LIMITS["starts"], unlimited=True)))
        del payload["snapshots"]
        answer = self.build(payload, {"snapshots": "timed out after 8s"})
        self.assertEqual(lines(answer)[0], "\u26a0\ufe0f Could not read Boat snapshots: timed out after 8s.")
        self.assertEqual([a["id"] for a in answer["accounts"]][-1], "ci-week")
        self.assertIn("VMs at once · 0 of 100 | 100% left", lines(answer))

    def test_without_credit_or_the_vm_limit_no_account_has_a_window(self):
        unread = raw(sandboxes={"sandboxes": [VM]})
        del unread["limits"]
        no_credit = raw(limits={k: v for k, v in LIMITS.items() if k not in ("planIncluded", "wallet")})
        no_vm_limit = raw(sandboxes={"sandboxes": [VM]}, limits={k: v for k, v in LIMITS.items() if k != "maxActiveSandboxes"})
        missing = "\u26a0\ufe0f Boat's limits did not include the plan credit or the VM limit."
        for payload, errors, note, credit, row in (
            (unread, {"limits": "boom"}, "\u26a0\ufe0f Could not read Boat limits: boom.", "Plan credit not read", "\U0001f7e2 web-tests · until Fri 02:29"),
            (no_credit, {}, missing, "Plan credit not read", "Starts, last 24 hours · 38 of 200 · each frees after 24 h"),
            (no_vm_limit, {}, missing, "$19.00 of $20.00 credit left", "\U0001f7e2 web-tests · until Fri 02:29"),
        ):
            with self.subTest(note=note, credit=credit):
                answer = self.build(payload, errors)
                self.assertEqual(lines(answer)[:2], [note, credit])
                self.assertIn(row, lines(answer))
                self.assertNotIn("\n", by_id(answer, "credit")["label"])  # the css has no place for the phone's bar here
                self.assertFalse(any(a["windows"] or re.search("[\U000E0100-\U000E0164]", a["label"]) for a in answer["accounts"]))

    def test_pace_is_the_share_of_the_month_left(self):
        end = dt.datetime(2027, 1, 9, 20, 5, 3, tzinfo=dt.timezone.utc)
        self.assertAlmostEqual(card._month_left(end, NOW), 100 * (end - NOW) / dt.timedelta(days=31))
        self.assertAlmostEqual(card._month_left(end, end - dt.timedelta(days=31)), 100.0)  # day one
        self.assertEqual(card._month_left(end, end + dt.timedelta(days=1)), 0.0)
        self.assertIsNone(card._month_left(None, NOW))
        march = dt.datetime(2027, 3, 31, tzinfo=dt.timezone.utc)  # the period starts on 28 February
        self.assertAlmostEqual(card._month_left(march, march - dt.timedelta(days=31)), 100.0)
        self.assertAlmostEqual(card._month_left(march, march - dt.timedelta(days=15.5)), 50.0)

    def test_pace_uses_t3s_words(self):
        self.assertEqual([card._pace(left, 50) for left in (44, 45, 55, 56)], ["Ahead of pace", "On pace", "On pace", "Under pace"])

    def test_no_period_end_means_no_pace_line(self):
        answer = self.build(raw(limits=dict(LIMITS, planIncluded=dict(LIMITS["planIncluded"], periodEnd=None))))
        plan, = by_id(answer, "credit")["windows"]
        self.assertEqual(plan["label"], card._bar(95, "P") + "lan\u2005credit")
        self.assertEqual(lines(answer)[1:3], [BLUE * 14 + "\u2500" * 2, "Plan credit | 95% left"])

    def test_low_credit_is_a_second_window(self):
        answer = self.build(raw(limits=dict(LIMITS, planIncluded=dict(LIMITS["planIncluded"], vmHoursRemaining=50))))
        self.assertTrue(lines(answer)[0].startswith("\u26a0\ufe0f Boat remaining credit is low"))
        self.assertEqual([w["id"] for w in by_id(answer, "credit")["windows"]], ["plan", "month"])
        self.assertIn("Plan month | 100% left", lines(answer))
        self.assertIn(ORANGE, by_id(answer, "credit")["label"])

    def test_limits_without_a_plan_do_not_claim_low_credit(self):
        shown = lines(self.build(raw(limits={k: v for k, v in LIMITS.items() if k != "planIncluded"})))
        self.assertFalse(any("credit is low" in line for line in shown))

    def test_a_job_boat_refused_warns_and_one_that_failed_does_not(self):
        jobs = [dict(JOB, state="refused", error="out of credit"), dict(JOB, id="2", state="failure", jobName="Lint")]
        shown = lines(self.build(raw(**{"CI jobs": dict(CI, jobs=jobs)})))
        self.assertEqual([line for line in shown if line.startswith("\u26a0")],
                         ["\u26a0\ufe0f Boat CI job refused in acme/storefront (Storefront E2E (1/4)): out of credit."])

    def test_identical_vms_share_a_line_and_warned_ones_do_not(self):
        vms = [dict(VM, id=f"bx_{n}") for n in range(3)] + [
            dict(VM, id="bx_ill", health="degraded"), dict(VM, id="bx_open", name="open", archiveAfter=None)]
        shown = lines(self.build(raw(sandboxes={"sandboxes": vms})))
        self.assertIn("\U0001f7e2 web-tests ×3 · until Fri 02:29", shown)
        self.assertIn("\u26a0\ufe0f web-tests · until Fri 02:29", shown)
        self.assertIn("\u26a0\ufe0f open · no auto-stop", shown)
        for problem in ("bx_ill (web-tests) is degraded", "bx_open (open, default, $0.036/h) has auto-stop disabled"):
            self.assertTrue(any(line.startswith("\u26a0") and problem in line for line in shown), problem)

    def test_a_warning_marks_only_the_vm_it_names(self):
        vms = [dict(VM, id=None, name="no id"), dict(VM, id="bx_1", name="fine"), dict(VM, id="bx_12", name="ill", state="error")]
        shown = lines(self.build(raw(sandboxes={"sandboxes": vms})))
        self.assertIn("in error state: unknown error", shown[0])
        self.assertIn("\U0001f7e2 no id · until Fri 02:29", shown)
        self.assertIn("\U0001f7e2 fine · until Fri 02:29", shown)

    def test_without_windows_all_warnings_are_one_account(self):
        payload = raw(sandboxes={"sandboxes": [dict(VM, archiveAfter=None)]})
        del payload["limits"]
        answer = self.build(payload, {"limits": "timed out after 8s"})
        self.assertEqual([a["id"] for a in answer["accounts"][:2]], ["note-0", "credit"])
        self.assertEqual(lines(answer)[0], "\u26a0\ufe0f Could not read Boat limits: timed out after 8s.")
        self.assertIn("has auto-stop disabled", lines(answer)[1])

    def test_the_next_vm_to_stop_is_first(self):
        late = dict(VM, id="bx_late", name="late", archiveAfter="2026-12-25T04:00:00Z")
        shown = lines(self.build(raw(sandboxes={"sandboxes": [late, VM]})))
        self.assertEqual(shown[4:6], ["\U0001f7e2 web-tests · until Fri 02:29", "\U0001f7e2 late · until Fri 04:00"])

    def test_active_jobs_are_listed_by_repo_and_state_and_ci_vms_are_only_counted(self):
        jobs = [JOB, dict(JOB, id="2", state="queued", runStartedAt=None), dict(JOB, id="3", jobName="Lint"),
                dict(JOB, id=None, jobName=None, repo=None, queuedAt=None, runStartedAt=None)]
        shown = lines(self.build(raw(**{
            "sandboxes": {"sandboxes": [dict(VM, id="bx_ci", name="ci-100000000001")]},
            "active CI jobs": {"counts": {"active": 4}, "jobs": jobs},
        })))
        self.assertEqual(shown[3:14], [
            "1 VM running · $0.036/h · 1 for CI",
            "VMs at once · 1 of 100 | 99% left",
            "4 CI jobs active",
            "\U0001f7e2 storefront · running",
            "Storefront E2E (1/4) · since 23:34",
            "Lint · since 23:34",
            "\U0001f7e1 storefront · queued",
            "Storefront E2E (1/4) · since 23:34",
            "\U0001f7e2 unknown repo · running",
            "job",
            "Last 7 days: 47 jobs · 1 failed · $0.35",
        ])

    def test_a_vm_without_auto_stop_warns_first(self):
        shown = lines(self.build(raw(sandboxes={"sandboxes": [dict(VM, archiveAfter=None)]})))
        self.assertIn("has auto-stop disabled", shown[0])
        self.assertIn("bx_a1b2c3d4 (web-tests", shown[0])
        self.assertIn("\u26a0\ufe0f web-tests · no auto-stop", shown)

    def test_a_failed_call_shows_a_line_and_keeps_the_rest(self):
        for name, line, wrong in (
            ("sandboxes", "VMs not read", "0 VMs"),
            ("active CI jobs", "CI jobs not read", "0 CI jobs"),
            ("CI jobs", "Last 7 days: not read", "0 failed"),
        ):
            with self.subTest(name=name):
                payload = raw()
                del payload[name]
                shown = lines(self.build(payload, {name: "timed out after 8s"}))
                self.assertEqual(shown[:2], [f"\u26a0\ufe0f Could not read Boat {name}: timed out after 8s.", "$19.00 of $20.00 credit left"])
                self.assertIn(line, shown)
                self.assertFalse(any(wrong in other for other in shown))

    def test_counts_of_one_and_zero_read_right(self):
        ci = {"stats": {"jobs": 1, "costDollars": 0, "perDay": []}}
        shown = lines(self.build(raw(**{"CI jobs": ci, "active CI jobs": {"counts": {"active": 1}, "jobs": [JOB]}})))
        for line in ("0 VMs running", "1 CI job active", "Last 7 days: 1 job · 0 failed · $0.00"):
            self.assertIn(line, shown)

    def test_signed_out_is_one_line(self):
        answer = self.build({}, {name: "not signed in" for name in card.CALLS})
        self.assertEqual(lines(answer), ["\u26a0\ufe0f Could not read Boat: not signed in."])

    def test_more_hours_left_than_the_plan_has_is_a_full_bar(self):
        shown = lines(self.build(raw(limits=dict(LIMITS, planIncluded=dict(LIMITS["planIncluded"], vmHoursRemaining=900)))))
        self.assertEqual(shown[1:3], [BLUE * 15 + "\u2503", "On pace | 100% left"])

    def test_used_up_plan_and_wallet(self):
        limits = dict(LIMITS, planIncluded=dict(LIMITS["planIncluded"], vmHoursRemaining=0), wallet={"balanceDollars": 12.5})
        shown = lines(self.build(raw(limits=limits)))
        self.assertEqual(shown[:3], ["$0.00 of $20.00 credit left · wallet $12.50", "\u2500" * 23 + "\u2542", "Ahead of pace | 0% left"])

    def test_odd_names_do_not_break_the_answer(self):
        jobs = [dict(JOB, id=str(n), jobName=name, queuedAt=None, runStartedAt=None) for n, name in enumerate(("build\ufeff", " "))]
        vms = [dict(VM, id="bx_1", name=" "), dict(VM, id=None, name="no id")]
        shown = lines(self.build(raw(**{"sandboxes": {"sandboxes": vms}, "active CI jobs": {"jobs": jobs}})))
        self.assertEqual(shown[shown.index("build") + 1], "1")  # its id
        self.assertIn("\U0001f7e2 bx_1 · until Fri 02:29", shown)
        self.assertIn("\U0001f7e2 no id · until Fri 02:29", shown)

    def test_the_rest_is_counted_in_vms_and_jobs(self):
        vms = [dict(VM, id=f"bx_{n}", name=f"pair-{n // 2}") for n in range(50)]
        jobs = [dict(JOB, id=str(n)) for n in range(30)]
        shown = lines(self.build(raw(**{"sandboxes": {"sandboxes": vms}, "active CI jobs": {"counts": {"active": 120}, "jobs": jobs}})))
        self.assertIn("10 more not shown", shown)
        self.assertIn("100 more not shown", shown)

    def test_long_lists_and_names_are_cut(self):
        vms = [dict(VM, id=f"bx_{n}", name=f"{n}" + "x" * 300) for n in range(25)]  # distinct, so none share a row
        jobs = [dict(JOB, id=str(n), jobName=f"{n}" + "y" * 300) for n in range(25)]
        shown = lines(self.build(raw(**{"sandboxes": {"sandboxes": vms}, "active CI jobs": {"jobs": jobs}})))
        self.assertEqual((sum("xxx" in line for line in shown), sum("yyy" in line for line in shown)), (20, 20))
        self.assertEqual(shown.count("5 more not shown"), 2)  # VMs and jobs
        self.assertLess(max(len(line) for line in shown), 100)


class ReadTests(unittest.TestCase):
    def test_passes_results_and_errors_by_call(self):
        def runner(binary, args, timeout):
            return (None, "boom") if args[0] == "limits" else ({}, None)

        with mock.patch.object(card.boat, "find_boat_binary", return_value="/bin/boat"):
            answer = card.read_boat(runner)
        self.assertEqual(lines(answer)[0], "\u26a0\ufe0f Could not read Boat limits: boom.")


    def test_finds_the_boat_command_that_install_found(self):
        with tempfile.TemporaryDirectory() as folder:
            tool = Path(folder, "boat")
            tool.write_text("#!/bin/sh\n")
            tool.chmod(0o755)
            for where, found in ((str(tool), str(tool)), (folder + "/gone", None), ("", None)):
                with mock.patch.dict(os.environ, {"T3_BOAT_BIN": where, "PATH": "/nowhere", "HOME": folder}), \
                        mock.patch.object(card.boat.os.path, "isfile", return_value=False):
                    self.assertEqual(card.boat.find_boat_binary(), found)

    def test_reads_utf8_in_any_locale_and_survives_bad_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            tool = Path(folder, "boat")
            tool.write_bytes(b"#!/bin/sh\ncat <<'EOF'\n{\"name\": \"caf\xc3\xa9 \xff\"}\nEOF\n")
            tool.chmod(0o755)
            self.assertEqual(card.boat.run_boat_json(str(tool), ["list"], 8), ({"name": "caf\u00e9 \ufffd"}, None))


class HandlerTests(unittest.TestCase):
    def ask(self, path, host="127.0.0.1:8791"):
        client, server = socket.socketpair()
        with client, server, mock.patch.object(card.Handler, "read", staticmethod(lambda: {"version": 1, "accounts": []})):
            client.sendall(f"GET {path} HTTP/1.1\r\nHost: {host}\r\n\r\n".encode())
            card.Handler(server, ("127.0.0.1", 0), None)
            server.close()
            answer = b""
            while chunk := client.recv(4096):
                answer += chunk
        head, _, body = answer.partition(b"\r\n\r\n")
        return int(head.split()[1]), body

    def test_answers_only_quota_and_only_local_names(self):
        status, body = self.ask("/quota")
        self.assertEqual((status, json.loads(body)), (200, {"version": 1, "accounts": []}))
        self.assertEqual(self.ask("/")[0], 404)
        self.assertEqual(self.ask("/quota", "evil.example:8791")[0], 403)


class InstallTest(unittest.TestCase):
    """./t3-boat-usage in a throwaway home folder, with every command that reaches outside it stubbed."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.themes = self.home / ".t3/userdata/themes"
        self.themes.mkdir(parents=True)
        self.settings = self.home / ".t3/userdata/settings.json"
        self.settings.write_text("{}")
        self.checkout = self.home / "my 100% $HOME"
        (self.checkout / "lib").mkdir(parents=True)
        shutil.copy2(ROOT / "t3-boat-usage", self.checkout)
        shutil.copy2(ROOT / "lib/theme.json", self.checkout / "lib")
        self.css = self.checkout / "lib/card.css"
        self.css.write_text("section { color: red }\n")
        (self.checkout / "lib/card.py").write_text("")
        self.stub("boat")
        self.stub("systemctl")
        self.stub("launchctl", '[ "$1" != print ]')  # `print` fails when launchd does not have the job
        (self.home / "answer.json").write_text(json.dumps({"accounts": [{"label": "▸ $19.00\ncredit left · é"}]}))  # escaped, as the listener sends it
        self.stub("curl", f"cat '{self.home}/answer.json'")

    def stub(self, name, body=""):
        path = self.home / "stub" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def run_t3(self, command="install", fails=False, service=()):
        env = dict(os.environ, HOME=str(self.home), LC_ALL="C", PYTHONUTF8="0", PYTHONCOERCECLOCALE="0",
                   PATH=f"{self.home / 'stub'}:{os.environ['PATH']}")
        env.pop("T3CODE_HOME", None)
        env.pop("T3_BOAT_PORT", None)
        env.pop("T3_INSTABOX_PORT", None)
        done = subprocess.run([str(self.checkout / "t3-boat-usage"), command, *service], env=env, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, int(fails), done.stderr)
        return done.stderr if fails else done.stdout

    def theme(self, name, theme, end=""):
        path = self.themes / f"{name}.json"
        path.write_text(json.dumps(theme, indent=2, ensure_ascii=False) + end, encoding="utf-8")
        return path

    def css_of(self, path):
        return json.loads(path.read_text(encoding="utf-8")).get("css", "")

    def test_install_and_remove_change_only_the_boat_source(self):
        services = {"Linux": ".config/systemd/user/t3-boat-usage.socket",
                    "Darwin": "Library/LaunchAgents/t3-boat-usage.plist"}
        for system, service in services.items():
            for other in ({"hub": {"kind": "cliproxy"}}, {}, None):
                with self.subTest(system=system, other=other):
                    self.stub("uname", f"echo {system}")
                    before = {"theme": "Café", "usageLimitSources": other}
                    self.settings.write_text(json.dumps(before, ensure_ascii=False), encoding="utf-8")
                    self.assertIn("    ▸ $19.00 credit left · é\n", self.run_t3())
                    after = json.loads(self.settings.read_text(encoding="utf-8"))
                    boat = after["usageLimitSources"].pop("boat")
                    self.assertEqual((boat["kind"], boat["url"]), ("http", "http://127.0.0.1:8791/quota"))
                    self.assertEqual(after, dict(before, usageLimitSources=other or {}))
                    self.assertTrue((self.home / service).exists())
                    self.assertIn("T3 settings: no change", self.run_t3())
                    self.run_t3("remove")
                    self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8")), after)
                    self.assertFalse((self.home / service).exists())

    def test_instabox_is_a_second_card_after_boat(self):
        path = self.theme("mine", {"name": "Mine"})
        self.stub("instabox")
        for system in ("Linux", "Darwin"):
            with self.subTest(system=system):
                self.stub("uname", f"echo {system}")
                self.assertIn("Instabox says:", self.run_t3(service=["instabox"]))
                self.run_t3()
                sources = json.loads(self.settings.read_text())["usageLimitSources"]
                self.assertEqual([(name, source["url"][-10:]) for name, source in sources.items()],
                                 [("boat", "8791/quota"), ("instabox", "8792/quota")])
                self.settings.write_text(json.dumps({"usageLimitSources": dict(sources, hub={"kind": "cliproxy"})}))
                self.assertIn("T3 settings: no change", self.run_t3(service=["instabox"]))  # it stays before the hub
                self.settings.write_text(json.dumps({"usageLimitSources": sources}))
                if system == "Linux":
                    service = (self.home / ".config/systemd/user/t3-instabox-usage@.service").read_text()
                    self.assertIn('/lib/instabox.py"\n', service)
                    self.assertIn(f'env "T3_INSTABOX_BIN={self.home}/stub/instabox" "/', service)
                self.run_t3("remove")
                self.assertEqual(list(json.loads(self.settings.read_text())["usageLimitSources"]), ["instabox"])
                self.assertIn("section", self.css_of(path))  # the other card still needs it
                self.run_t3("remove", service=["instabox"])
                self.assertEqual(self.css_of(path), "")

    def test_the_service_finds_a_folder_with_an_odd_name(self):
        self.stub("uname", "echo Linux")
        self.run_t3()
        service = (self.home / ".config/systemd/user/t3-boat-usage@.service").read_text()
        self.assertIn('/my 100%% $$HOME/lib/card.py"\n', service)
        self.assertIn(f'env "T3_BOAT_BIN={self.home}/stub/boat" "/', service)
        self.stub("uname", "echo Darwin")
        self.run_t3()
        plist = plistlib.loads((self.home / "Library/LaunchAgents/t3-boat-usage.plist").read_bytes())
        self.assertEqual(Path(plist["ProgramArguments"][-1]).resolve(), (self.checkout / "lib/card.py").resolve())
        self.assertEqual(plist["EnvironmentVariables"], {"T3_BOAT_BIN": f"{self.home}/stub/boat"})
        self.assertEqual(plist["Sockets"]["Listeners"], {"SockNodeName": "127.0.0.1", "SockServiceName": "8791"})

    def test_remove_without_systemd(self):
        self.stub("uname", "echo Linux")
        self.stub("systemctl", "echo no bus >&2; exit 1")
        path = self.theme("mine", {"name": "Mine"})
        self.run_t3("style")
        self.assertIn("The listener is gone", self.run_t3("remove"))  # there never was one
        self.assertEqual(self.css_of(path), "")
        socket_file = self.home / ".config/systemd/user/t3-boat-usage.socket"
        socket_file.parent.mkdir(parents=True)
        socket_file.write_text("")
        self.assertIn("systemd did not stop the listener", self.run_t3("remove", fails=True))
        self.assertTrue(socket_file.exists())
        socket_file.unlink()
        service_file = socket_file.with_name("t3-boat-usage@.service")
        service_file.write_text("")
        self.run_t3("remove")
        self.assertFalse(service_file.exists())

    def test_remove_says_when_launchd_keeps_the_listener(self):
        self.stub("uname", "echo Darwin")
        self.run_t3()
        plist = self.home / "Library/LaunchAgents/t3-boat-usage.plist"
        self.stub("launchctl", '[ "$1" = print ]')
        self.assertIn("launchd did not stop the listener", self.run_t3("remove", fails=True))
        self.assertTrue(plist.exists())
        self.stub("launchctl", "exit 1")
        self.run_t3("remove")
        self.run_t3("remove")
        self.assertFalse(plist.exists())

    def test_t3_without_a_settings_file_gets_one(self):
        self.settings.unlink()
        self.run_t3()
        self.assertEqual(list(json.loads(self.settings.read_text())), ["usageLimitSources"])
        self.assertEqual(self.settings.stat().st_mode & 0o777, 0o600)

    def test_symlinks_are_kept_and_a_broken_one_does_not_stop_the_rest(self):
        real = self.home / "dotfiles.json"
        real.write_text("{}")
        self.settings.unlink()
        self.settings.symlink_to(real)
        (self.themes / "a-broken.json").symlink_to(self.home / "gone.json")
        mine = self.theme("mine", {"name": "Mine"})
        self.assertIn("a-broken.json: skipped", self.run_t3())
        self.assertTrue(self.settings.is_symlink())
        self.assertIn("boat", json.loads(real.read_text())["usageLimitSources"])
        self.assertIn("section", self.css_of(mine))
        self.assertIn("The listener is gone", self.run_t3("remove"))
        self.assertEqual(self.css_of(mine), "")

    def test_style_keeps_the_themes_own_css_and_is_replaced_not_repeated(self):
        path = self.theme("mine", {"version": 1, "name": "Café", "css": "body { color: blue }"})
        self.run_t3("style")
        self.assertTrue(self.css_of(path).startswith("body { color: blue }\n"))
        self.assertIn("section { color: red }", self.css_of(path))
        self.assertIn("no change", self.run_t3("style"))
        self.css.write_text("section { color: green }\n")
        self.run_t3("style")
        self.assertNotIn("red", self.css_of(path))
        self.assertEqual(self.css_of(path).count("section { color: green }"), 1)
        self.assertEqual(len(list(self.themes.parent.glob("mine.json.bak-*"))), 1)

    def test_the_card_uses_each_themes_own_body_font(self):
        self.assertIn("  --boat-font: var(--font-sans);", (ROOT / "lib/card.css").read_text(encoding="utf-8"))
        self.css.write_text("section { --boat-font: var(--font-sans); }\n")
        for css, font in (
            ('body, .side { color: red; font-family: "Fira Sans", serif; }\n.a h1 { font-family: Georgia }', '"Fira Sans", serif'),
            ("/* body { font-family: A } */ @media print { p { margin: 0 } } body { font-family: B }", "B"),
            ("tbody { font-family: C } .my-body { font-family: D } body { color: red } p { font-family: E }", "var(--font-sans)"),
            ("@import url(x);\nhtml, body { font-family: F } body code { font-family: G } body { --mono-font-family: H }", "F"),
            ("body { font-family: I } @media print { p { margin: 0 } body { font-family: J } }", "I"),
            ('body { font-family: ; } body { font-family: "K;L", serif } body { font-family: inherit }', "var(--font-sans)"),
            ("body " * 15_000, "var(--font-sans)"),
            *((f"body {{ font-family: {bad} }}", "var(--font-sans)") for bad in (
                "L /*", "var(--l", "[l", "Revert-Layer", "INHERIT", "L,", ", L", "'L", "L)", "url(x)", "L\\", "-", "--l", "'L\nM'")),
            ("body { font-family: 'M N', var(--m), Segoe UI, -apple-system !important }", "'M N', var(--m), Segoe UI, -apple-system"),
            ('@media print { .x::before { content: "}" } body { font-family: O } } .y::before { content: "{" } body { font-family: P }', "P"),
            ("", "var(--font-sans)"),
        ):
            with self.subTest(css=css):
                path = self.theme("mine", {"name": "Mine", "css": css})
                self.run_t3("style")
                self.assertIn(f"section {{ --boat-font: {font}; }}", self.css_of(path))
                self.assertIn("no change", self.run_t3("style"))

    def test_remove_restores_every_theme_byte_for_byte(self):
        paths = [self.theme("mine", {"name": "Café", "css": "body { color: blue }\n"}), self.theme("bare", {"name": "Bare"}, "\n")]
        before = [path.read_bytes() for path in paths]
        self.run_t3("style")
        self.assertNotEqual([path.read_bytes() for path in paths], before)
        self.run_t3("remove")
        self.assertEqual([path.read_bytes() for path in paths], before)

    def test_a_machine_without_a_theme_gets_one_and_remove_deletes_it(self):
        self.themes.rmdir()
        self.assertIn('Choose "T3 Code + Boat"', self.run_t3("style"))
        path = self.themes / "t3-boat-usage.json"
        self.assertIn("section { color: red }", self.css_of(path))
        theme = json.loads(path.read_text())
        self.assertEqual(len(theme["colors"]), 61)  # T3 takes a missing color from its T3 Chat theme
        self.assertEqual(theme["colors"].keys(), theme["variants"]["light"].keys())
        self.assertIn("no change", self.run_t3("style"))
        self.run_t3("remove")
        self.assertEqual(list(self.themes.parent.rglob("*t3-boat-usage*")), [])  # nor a backup

    def test_remove_keeps_the_added_theme_if_you_changed_it(self):
        self.run_t3("style")
        path = self.themes / "t3-boat-usage.json"
        path.write_text(json.dumps(dict(json.loads(path.read_text()), name="Mine")))
        self.run_t3("remove")
        self.assertEqual((json.loads(path.read_text())["name"], self.css_of(path)), ("Mine", ""))

    def test_a_machine_with_a_theme_gets_no_other(self):
        self.theme("mine", {"name": "Mine"})
        self.run_t3("style")
        self.assertEqual([path.name for path in self.themes.iterdir()], ["mine.json"])

    def test_unreadable_or_full_themes_are_left_alone(self):
        full = self.theme("full", {"name": "Full", "css": "x" * 99_990})
        broken = self.themes / "broken.json"
        broken.write_text("not json")
        before = full.read_bytes()
        out = self.run_t3("style")
        self.assertIn("full.json: skipped", out)
        self.assertIn("broken.json: skipped", out)
        self.assertEqual((full.read_bytes(), broken.read_text()), (before, "not json"))


if __name__ == "__main__":
    unittest.main()
