#!/usr/bin/env python3
"""Answer one T3 Code "HTTP quota source" request with Instabox (instabox.sh) credit, running VMs, and starts.

This is card.py for another service, and lib/card.css draws both. So build() sends the order that the css
expects, with the starts where Boat has its CI jobs:
  warnings | credit | VM count | VM list | starts today | this month | almost used up | plan limits

Read-only: it runs `instabox usage` and `instabox ls`. To see the answer: ./t3-boat-usage print instabox
"""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import boat  # noqa: E402
import card  # noqa: E402
from card import _account, _clock, _countdown, _limit_window, _name, _text  # noqa: E402

CALLS = {"usage": ["usage", "--json"], "VMs": ["ls", "--json"]}
PAUSED = {"stopped", "suspended", "paused"}
BROKEN = {"error", "failed"}


def find_binary() -> str | None:
    """A service gets a short PATH, so `install` passes on the place it found."""
    for name in (os.environ.get("T3_INSTABOX_BIN"), "instabox", os.path.expanduser("~/.local/bin/instabox")):
        found = shutil.which(name) if name else None
        if found:
            return found
    return None


def run_json(binary: str, args: list[str]) -> tuple[Any, str | None]:
    try:
        done = subprocess.run([binary, *args], capture_output=True, encoding="utf-8", errors="replace", timeout=card.BOAT_TIMEOUT)
    except subprocess.TimeoutExpired:
        return None, f"timed out after {card.BOAT_TIMEOUT}s running {' '.join(args)}"
    except OSError as error:
        return None, f"failed to run {binary}: {error}"
    if done.returncode:
        return None, (done.stderr or done.stdout).strip() or f"instabox {' '.join(args)} exited {done.returncode}"
    try:
        return json.loads(done.stdout), None
    except ValueError:
        return None, f"could not parse JSON from instabox {' '.join(args)}"


def _credit(cost: dict[str, Any], now: dt.datetime) -> tuple[dict[str, Any], float]:
    """The plan's allowance and the credit you bought, as one bar. Credit that paid the plan's fee is not in it."""
    left = cost["creditRemainingUSD"] + cost["creditsUSD"]
    total = cost["allowanceUSD"] + cost["creditsUSD"] + cost.get("usageCreditsUSD", 0)  # Instabox leaves out a zero
    limits = {  # at one dollar an hour, card.py's hours are dollars
        "planIncluded": {"vmHours": total, "vmHoursRemaining": left, "periodEnd": cost["periodEnd"]},
        "overagePrices": {"vmHourDollars": 1.0},
    }
    credit = {"includedDollarsRemaining": left, "walletDollars": None}
    return card._credit_account(limits, credit, left < card.LOW_CREDIT, now), left


def _vms(vms: list[dict[str, Any]], usage: dict[str, Any], now: dt.datetime, cards: bool) -> tuple[list[dict[str, Any]], list[str]]:
    """The count, then the list: VMs that never stop, the next to stop, and those that only pause when idle. VMs with the same metadata share a line under its values,
    because a script that starts many tends to give each its own name. Without cards, or without the limit, the
    count and the list are one account, as in card.py."""
    awake = [vm for vm in vms if vm["state"] not in PAUSED | BROKEN]
    warnings = [f"VM {vm['name']} is in state {vm['state']}" for vm in vms if vm["state"] in BROKEN]
    groups: dict[str, list[dict[str, Any]]] = {}
    for vm in awake:
        groups.setdefault(json.dumps(vm.get("metadata") or vm["id"], sort_keys=True), []).append(vm)
    rows = []
    for group in groups.values():
        name = _name(group[0]["name"], group[0]["id"])
        if len(group) > 1:
            name = _name(" ".join(str(value) for value in group[0]["metadata"].values()), name) + f" ×{len(group)}"
        endless = sum(
            not vm.get("deleteAt") and not vm.get("autoSuspendAfterSeconds") and (vm.get("maxRunMinutes") or -1) < 0
            for vm in group
        )
        if endless:
            warnings.append(f"{name} has auto-stop disabled" if len(group) == 1 else f"{endless} of {name} have auto-stop disabled")
        ends = sorted(end for end in (boat.parse_iso(vm.get("deleteAt")) for vm in group) if end)
        until = ""
        if ends:
            first, last = _clock(ends[0], now), _clock(ends[-1], now)
            until = f" · until {first}" + (f" to {last}" if last != first else "")
        elif endless:
            until = " · no auto-stop"
        mark = card.SIGN + "\u2005" if endless else card.RUNNING
        order = (0 if endless else 1 if ends else 2, ends[0] if ends else now)
        rows.append((order, mark + _text(name + until), len(group)))
    rows.sort(key=lambda row: row[0])
    lines = [line for _, line, _ in rows[: card.MAX_LINES]]
    rest = sum(count for _, _, count in rows[card.MAX_LINES:])
    if rest:
        lines.append(card.INDENT + _text(f"{rest} more not shown"))
    paused = sum(vm["state"] in PAUSED for vm in vms)
    cores = sum(vm.get("vcpus") or 0 for vm in awake)
    details = " · ".join(["running"] + ([f"{cores} vCPUs"] if cores else []) + ([f"{paused} paused"] if paused else []))
    title = _text(f"{len(awake)} {'VM' if len(awake) == 1 else 'VMs'}", details)
    total = _limit_window("vms-total", "VMs, with paused ones", usage["machines"], usage["limits"]["maxMachines"])
    windows = [total] if total else []
    if not (lines and windows and cards):
        return [_account("vms", "\n".join([title, *lines]), windows)], warnings
    return [_account("vms", title), _account("vm-list", "\n".join(lines), windows)], warnings


def _starts(cost: dict[str, Any], now: dt.datetime) -> tuple[list[dict[str, Any]], list[str]]:
    """The starts today, the month in dollars, and the limits. A start past the included ones can cost money.
    The day is the calendar day in UTC. The hour and the minute are rolling windows."""
    starts = cost["starts"]
    by_window = {window["window"]: window for window in starts["windows"]}
    today = by_window["day"]
    month = [f"${cost['costUSD']:.2f} used"]
    if starts["extraMonth"]:
        month.append(f"{starts['extraMonth']} extra starts for ${starts['extraMonthUSD']:.2f}")
    month.append(f"auto top-up {'on' if cost.get('autoTopUp') else 'off'}")
    accounts = [
        _account("ci", _text(f"{today['used']} {'start' if today['used'] == 1 else 'starts'}", f"today · {today['included']} included")),
        _account("ci-week", card.UNDER + _text("This month: " + " · ".join(month))),
    ]
    midnight = (now.astimezone(dt.timezone.utc) + dt.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    resets = dict(card.ROLLING, day=f"resets {_countdown(midnight, now)}")
    rows = [
        _limit_window(f"starts-{key}", name, by_window[key]["used"], by_window[key]["included"], resets[key])
        for key, name in (("day", "Included starts, today"), ("hour", "Included starts, last hour"), ("minute", "Starts, last minute"))
        if key in by_window
    ]
    rows.append(_limit_window("starts-extra", "Dollars for extra starts, today", starts["extraDayUSD"], starts.get("extraDayCapUSD", 0), resets["day"]))
    price = starts["nextStartUSD"]
    warnings = [f"The included starts are used up, so the next one costs ${price:.2f}"] if price else []
    return accounts + card._limit_groups(rows), warnings


def build(usage: Any, vms: Any, errors: dict[str, str], now: dt.datetime | None = None) -> dict[str, Any]:
    """Turn Instabox's two answers into T3's format. If one is missing or has another shape, the card is a warning."""
    now = now or dt.datetime.now(dt.timezone.utc)
    warnings: list[str] = []
    accounts: list[dict[str, Any]] = []
    if not errors:
        try:
            credit, left = _credit(usage["cost"], now)
            vm_accounts, vm_notes = _vms(vms, usage, now, cards=bool(credit["windows"]))
            start_accounts, start_notes = _starts(usage["cost"], now)
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            warnings.append(f"Instabox's answer has a shape this version does not know ({type(error).__name__}: {error})")
        else:
            if left < card.LOW_CREDIT:
                warnings.append(f"Instabox credit is low: ${left:.2f}")
            warnings += start_notes + vm_notes
            accounts = [credit, *vm_accounts, *start_accounts]
            if not (credit["windows"] and vm_accounts[-1]["windows"]):
                card._drop_windows(accounts)
    return card._with_warnings(card._notes(errors, warnings, "Instabox", len(CALLS)), accounts)


def read_instabox() -> dict[str, Any]:
    binary = find_binary()
    if not binary:
        return build(None, None, {name: "the instabox command is not installed, see instabox.sh" for name in CALLS})
    with ThreadPoolExecutor(len(CALLS)) as pool:
        results = dict(zip(CALLS, pool.map(lambda args: run_json(binary, args), CALLS.values())))
    errors = {name: error for name, (_, error) in results.items() if error}
    return build(results["usage"][0], results["VMs"][0], errors)


class Handler(card.Handler):
    read = staticmethod(read_instabox)


if __name__ == "__main__":
    raise SystemExit(card.main(sys.argv[1:], Handler))
