#!/usr/bin/env python3
"""Answer one T3 Code "HTTP quota source" request with Boat credit, running VMs, and active CI jobs.

T3 polls the URL and draws each account on Usage > Limits: its label, then a row per window with the
window's label on the left and "N% left" on the right.
systemd or launchd starts this script once per request with the connection on stdin (`./t3-boat-usage install`
sets that up), so nothing stays running and every request uses the code in this folder.

T3's format: {"version": 1, "accounts": [{"id", "label", "windows": [{"id", "kind", "label",
"usedPercent", "resetsAt"}]}]}. T3 drops the whole answer if one field is invalid, and it gives up
after 10 seconds. An account may have no windows, so a VM or job without a real percentage is a plain
line.

Read-only. Python 3.9+, standard library only. To see the answer: ./t3-boat-usage print
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import socket
import sys
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler
from typing import Any, Callable

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import boat  # noqa: E402

BOAT_TIMEOUT = 8  # seconds, inside T3's 10
MAX_LINES = 20  # VMs and jobs listed before "N more not shown"
NAME_CHARS = 60
NOTE_CHARS = 300
LOW_CREDIT = 5.0  # dollars of plan credit and wallet together that turn the bar amber
ALMOST_USED_UP = 10.0  # percent left at or below which a limit moves to "Almost used up"
SIGN = "\u26a0\ufe0f"  # a warning sign, in color on the phone
# Marks for the phone, which the css hides: U+2003 and U+2009 are spaces that no name keeps after _text().
RUNNING, WAITING = "\U0001f7e2\u2009\u2009", "\U0001f7e1\u2009\u2009"  # a green and a yellow dot
INDENT = "      \u2009"  # as wide as a dot. A browser drops plain spaces at the start of a line.
BLANK = "\u2800"  # an empty character that T3 does not trim, unlike a space
UNDER = BLANK + "\u2003"  # an indent as wide, for a label that starts with it
BLUE, ORANGE = "\U0001f7e6", "\U0001f7e7"  # squares, the only colored bar that plain text allows
SQUARES = 15  # in a full bar on the phone, unless the file below says otherwise. This fits small iPhones.
SQUARES_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "phone-squares")
ROLLING = {"day": "each frees after 24 h", "hour": "each frees after 1 h", "minute": "each frees after 1 min"}  # no reset
LINES_PER_SQUARE = 1.54  # how many characters of the thin line are as wide as a square, on an iPhone
CALLS = {
    "sandboxes": ["list", "--filter", "re"],
    "limits": ["limits", "--all"],
    "CI jobs": ["ci"],
    "active CI jobs": ["ci", "--state", "active", "--limit", "100"],
    "snapshots": ["snapshots", "--limit", "1"],
}


def _text(title: str, details: str = "") -> str:
    """One line on the phone, and a title over quiet details with the css, which breaks the line at a plain
    space. So the only plain space is the one between the two, and every other one is U+2005, which looks
    the same. T3 drops the whole answer if a label starts or ends with a space, or with U+FEFF."""
    parts = ["\u2005".join(part.replace("\ufeff", " ").split()) for part in (title, details)]
    return " ".join(part for part in parts if part)


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def _name(*options: Any) -> str:
    """The first of these that is not blank, cut to fit a line."""
    return _cut(next(filter(None, (_text(str(option or "")) for option in options)), "?"), NAME_CHARS)


def _account(id_: str, label: str, windows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"id": id_, "label": label, "windows": windows or []}


def _window(id_: str, kind: str, label: str, used: float, resets_at: dt.datetime | None = None) -> dict[str, Any]:
    window: dict[str, Any] = {
        "id": id_,
        "kind": kind,
        "label": label,
        "usedPercent": round(min(max(used, 0.0), 100.0), 1),
    }
    if resets_at is not None:
        window["resetsAt"] = resets_at.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    return window


def _bar(percent: float, letter: str = BLANK) -> str:
    """A letter that carries a bar's length for the css, in the variation selector 17 + percent after it. The font
    in lib/card.css makes that pair percent/100 em wide. Everywhere else it looks like the letter alone."""
    return letter + chr(0xE0100 + round(max(0.0, min(100.0, percent))))


def _squares() -> int:
    try:
        with open(SQUARES_FILE, encoding="utf-8") as f:
            return max(5, min(40, int(f.read())))
    except (OSError, ValueError):
        return SQUARES


def _phone_bar(left: float, month: float | None, low: bool, size: int) -> str:
    """The credit bar on the phone: squares for what is left, a thin line for the rest, and a tick for the share of
    the month that is left. It is never wider than `size` squares and a tick, which is as wide as one character of
    the line."""
    full = max(round(left / 100 * size), 1 if left > 0 else 0)
    squares, line = [ORANGE if low else BLUE] * full, []
    in_squares = month is not None and (round(month / 100 * size) < full or full == size)
    if full < size:
        line = ["\u2500"] * int(LINES_PER_SQUARE * (size - full) + (0 if in_squares else 1))
    if in_squares:
        squares.insert(round(month / 100 * size), "\u2503")
    elif month is not None:
        line[min(round(LINES_PER_SQUARE * max(month / 100 * size - full, 0)), len(line) - 1)] = "\u2542"
    return "".join(squares + line)


def _clock(moment: dt.datetime, now: dt.datetime) -> str:
    local = moment.astimezone()
    return local.strftime("%H:%M" if local.date() == now.astimezone().date() else "%a %H:%M")


def _countdown(moment: dt.datetime, now: dt.datetime) -> str:
    minutes = max(1, round((moment - now).total_seconds() / 60))
    left = f"{minutes} min" if minutes < 60 else f"{round(minutes / 60)} h"
    return f"in {left} ({_clock(moment, now)})"


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _month_left(end: dt.datetime | None, now: dt.datetime) -> float | None:
    """Percent of the monthly plan period still to come. The period starts one calendar month before its end,
    on the same day or the month's last day (an end on 31 March starts on 28 or 29 February)."""
    if end is None:
        return None
    year, month = (end.year, end.month - 1) if end.month > 1 else (end.year - 1, 12)
    days = (dt.date(year + month // 12, month % 12 + 1, 1) - dt.timedelta(days=1)).day
    start = end.replace(year=year, month=month, day=min(end.day, days))
    return max(0.0, min(100.0, 100.0 * (end - now) / (end - start)))


def _pace(left: float, month: float) -> str:
    """T3's own words and its 5 points of slack, from the percents of the credit and of the month that are left."""
    return "Ahead of pace" if month - left > 5 else "Under pace" if left - month > 5 else "On pace"


def _credit_account(limits: dict[str, Any], credit: dict[str, Any], low: bool, now: dt.datetime) -> dict[str, Any]:
    """The credit with the phone's bar under it, a window that carries both ends of the css's bar, the credit and
    the month left, and when evaluate() warns, a second window with the month, which turns the css's bar amber."""
    plan = _dict(limits.get("planIncluded"))
    hours = boat.num(plan.get("vmHours"))
    hours_left = boat.num(plan.get("vmHoursRemaining"))
    dollars_left = credit.get("includedDollarsRemaining")
    wallet = credit.get("walletDollars")
    if not hours or hours_left is None or dollars_left is None:
        return _account("credit", _text("Plan credit", "not read"))
    hour_price = boat.num(_dict(limits.get("overagePrices")).get("vmHourDollars")) or boat.DEFAULT_VM_HOUR_DOLLARS
    details = f"of ${hours * hour_price:.2f} credit left" + (f" · wallet ${wallet:.2f}" if wallet else "")
    left = max(0.0, min(100.0, 100.0 * hours_left / hours))
    resets = boat.parse_iso(plan.get("periodEnd"))
    month = _month_left(resets, now)
    name = _pace(left, month) if month is not None else "Plan credit"
    name = _bar(left, name[0]) + _text(name[1:]) + (_bar(min(month, 99.0)) if month is not None else "")
    windows = [_window("plan", "monthly", name, 100.0 - left, resets)]
    if low and month is not None:
        windows.append(_window("month", "monthly", _text("Plan month"), 100.0 - month))
    return _account("credit", _text(f"${dollars_left:.2f}", details) + "\n" + _phone_bar(left, month, low, _squares()), windows)


def _limit_window(id_: str, name: str, used: Any, total: Any, resets: str = "") -> dict[str, Any] | None:
    used, total = boat.num(used), boat.num(total)
    if used is None or not total:
        return None
    left = max(0.0, 100.0 - 100.0 * used / total)
    return _window(id_, "other", _bar(left) + UNDER[1:] + _text(f"{name} · {used:.0f} of {total:.0f}" + (f" · {resets}" if resets else "")), 100.0 - left)


def _limit_accounts(raw: dict[str, Any], now: dt.datetime) -> list[dict[str, Any]]:
    """The plan limits as rows of one account. Those with 10% or less left get their own account before it,
    which the css draws in amber. "VMs at once" is with the VMs. Boat counts starts over rolling windows, so they never
    reset at once. It says when the next one frees only for a window that is full."""
    rows = []
    limits = _dict(raw.get("limits"))
    starts, full = _dict(limits.get("starts")), _dict(limits.get("startWindowFull"))
    frees = boat.parse_iso(full.get("freesAt"))
    if starts and not starts.get("unlimited"):
        for key, name in (("day", "Starts, last 24 hours"), ("hour", "Starts, last hour"), ("minute", "Starts, last minute")):
            resets = f"next frees {_countdown(frees, now)}" if frees and full.get("window") == key else ROLLING[key]
            rows.append(_limit_window(f"starts-{key}", name, _dict(starts.get(key)).get("used"), _dict(starts.get(key)).get("limit"), resets))
    allowance = _dict(_dict(raw.get("snapshots")).get("savedAllowance"))
    rows.append(_limit_window("snapshots", "Saved snapshots", allowance.get("used"), allowance.get("included")))
    return _limit_groups(rows)


def _limit_groups(rows: list[dict[str, Any] | None]) -> list[dict[str, Any]]:
    almost = [row for row in rows if row and 100.0 - row["usedPercent"] <= ALMOST_USED_UP]
    rest = [row for row in rows if row and row not in almost]
    accounts = [_account("almost", _text("Almost used up"), almost), _account("limits", _text("Plan limits"), rest)]
    return [account for account in accounts if account["windows"]]


def _vm_accounts(raw: dict[str, Any], report: dict[str, Any], now: dt.datetime, cards: bool) -> list[dict[str, Any]]:
    """The count, then a list with a line per VM you started, the next to stop first. Identical healthy ones share
    a line with a count. One that a warning names has its own line with a sign, and the warning gives its bx_ id.
    CI VMs are only counted. "VMs at once" ends the list, which is how the css finds it. Without that limit, or
    without cards, the count and the list are one account."""
    sandboxes, limits = raw.get("sandboxes"), _dict(raw.get("limits"))
    running = [vm for vm in report["runningSandboxes"] if vm["state"] != "error"]
    active = limits.get("activeSandboxes") if sandboxes is None else len(running)
    at_once = _limit_window("vms-at-once", "VMs at once", active, limits.get("maxActiveSandboxes"))
    rows = [at_once] if at_once else []
    if sandboxes is None:
        return [_account("vms", _text("VMs", "not read"), rows)]
    by_id = {str(vm.get("id") or "unknown"): vm for vm in boat.as_list(sandboxes, "sandboxes", "items", "data")}
    warned = " ".join(report["warnings"])
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for vm in running:
        if vm["isCi"]:
            continue
        source = by_id.get(vm["id"], {})
        stops_at = boat.parse_iso(source.get("archiveAfter") or source.get("autoStopAt"))
        problem = not stops_at or f"sandbox {vm['id']} (" in warned
        key = (vm["id"],) if problem else (vm["name"], vm["type"], vm["hourlyRate"], _clock(stops_at, now))
        groups.setdefault(key, []).append(dict(vm, stops_at=stops_at, problem=problem))
    soonest = sorted(groups.values(), key=lambda vms: vms[0]["stops_at"] or now)
    lines = []
    for vms in soonest[:MAX_LINES]:
        vm = vms[0]
        mark = SIGN + "\u2005" if vm["problem"] else RUNNING
        name = _name(vm["name"], vm["id"]) + (f" ×{len(vms)}" if len(vms) > 1 else "")
        lines.append(mark + _text(name + (f" · until {_clock(vm['stops_at'], now)}" if vm["stops_at"] else " · no auto-stop")))
    rest = sum(len(vms) for vms in soonest[MAX_LINES:])
    if rest:
        lines.append(INDENT + _text(f"{rest} more not shown"))
    rate = sum(vm["hourlyRate"] for vm in running)
    ci_count = sum(1 for vm in running if vm["isCi"])
    details = " · ".join(["running"] + ([f"${rate:.3f}/h"] if running else []) + ([f"{ci_count} for CI"] if ci_count else []))
    title = _text(f"{len(running)} {'VM' if len(running) == 1 else 'VMs'}", details)
    if not (lines and rows and cards):
        return [_account("vms", "\n".join([title, *lines]), rows)]
    return [_account("vms", title), _account("vm-list", "\n".join(lines), rows)]


def _ci_accounts(ci: Any, active: Any, now: dt.datetime) -> list[dict[str, Any]]:
    """The count, one account per repo and state with its active jobs, and the 7-day figures, always last."""
    if active is None:
        accounts = [_account("ci", _text("CI jobs", "not read"))]
    else:
        jobs = boat.as_list(active, "jobs")
        count = max(int(boat.num(_dict(_dict(active).get("counts")).get("active")) or 0), len(jobs))
        accounts = [_account("ci", _text(f"{count} CI {'job' if count == 1 else 'jobs'}", "active"))]
        lists: dict[tuple[str, str], list[str]] = {}
        for job in jobs[:MAX_LINES]:
            since = boat.parse_iso(job.get("runStartedAt") or job.get("queuedAt"))
            line = _name(job.get("jobName"), job.get("id"), "job") + (f" · since {_clock(since, now)}" if since else "")
            repo = _name(str(job.get("repo") or "").split("/")[-1], "unknown repo")
            lists.setdefault((repo, str(job.get("state") or "active")), []).append(INDENT + _text(line))
        for n, ((repo, state), lines) in enumerate(lists.items()):
            dot = RUNNING if state == "running" else WAITING
            accounts.append(_account(f"jobs-{n}", "\n".join([dot + _text(f"{repo} · {state}"), *lines])))
        rest = count - len(jobs[:MAX_LINES])
        if rest:
            accounts.append(_account("jobs-more", _text(f"{rest} more not shown")))
    stats = _dict(_dict(ci).get("stats"))
    total = boat.num(stats.get("jobs"))
    if total is None:
        return [*accounts, _account("ci-week", UNDER + _text("Last 7 days: not read"))]
    failed = sum(boat.num(day.get("failure")) or 0 for day in boat.as_list(stats, "perDay"))
    parts = [f"{total:.0f} {'job' if total == 1 else 'jobs'}", f"{failed:.0f} failed"]
    cost = boat.num(stats.get("costDollars"))
    if cost is not None:
        parts.append(f"${cost:.2f}")
    return [*accounts, _account("ci-week", UNDER + _text("Last 7 days: " + " · ".join(parts)))]


def _notes(errors: dict[str, str], warnings: list[str], service: str = "Boat", calls: int = len(CALLS)) -> list[str]:
    if errors and len(errors) == calls and len(set(errors.values())) == 1:
        notes = [f"Could not read {service}: {next(iter(errors.values()))}"]
    else:
        notes = [f"Could not read {service} {name}: {message}" for name, message in errors.items()]
    notes += [warning[:1].upper() + warning[1:] for warning in warnings]
    return [note if note.endswith((".", "!", "?")) else note + "." for note in notes]


def _drop_windows(accounts: list[dict[str, Any]]) -> None:
    """Make every window a line of its account, for the css's plain list."""
    for account in accounts:
        rows = [INDENT + re.sub(f"^{BLANK}.\u2003", "", window["label"]) for window in account["windows"]]
        label = account["label"].split("\n")[0] if account["id"] == "credit" else "\n".join([account["label"], *rows])
        account.update(label=label, windows=[])


def _with_warnings(notes: list[str], accounts: list[dict[str, Any]]) -> dict[str, Any]:
    """The answer, with an account per warning first. The sign is for the phone. The css draws its own."""
    labels = [_text(_cut(note, NOTE_CHARS)) for note in notes]
    if labels and not any(account["windows"] for account in accounts):  # then the css finds only one warning
        labels = [("\n" + INDENT).join(labels)]
    warnings = [_account(f"note-{n}", f"{SIGN} {label}") for n, label in enumerate(labels)]
    return {"version": 1, "accounts": warnings + accounts}


def build(raw: dict[str, Any], errors: dict[str, str], now: dt.datetime | None = None) -> dict[str, Any]:
    """Turn Boat's answers, keyed as in CALLS, into T3's format. A failed call becomes a visible line.

    T3's phone app shows each label in white and each window as a grey row, so this must read well as plain
    text. lib/card.css sees only structure, so the order is fixed: a line per warning, credit, the VM
    count and list, the CI count and lists, the 7-day line, "Almost used up", and the limits. Without the credit
    or "VMs at once", no account keeps a window: rows become lines, all warnings are one account, and the css draws one plain list."""
    now = now or dt.datetime.now(dt.timezone.utc)
    report = boat.evaluate(
        sandboxes_raw=raw.get("sandboxes"),
        limits_raw=raw.get("limits"),
        ci_raw=raw.get("CI jobs"),
        warn_credit=LOW_CREDIT,
        now=now,
    )
    notes = _notes(errors, report["warnings"])
    accounts = []
    if len(errors) < len(CALLS):
        low = any("credit is low" in warning for warning in report["warnings"])
        credit = _credit_account(_dict(raw.get("limits")), report["credit"], low, now)
        vms = _vm_accounts(raw, report, now, cards=bool(credit["windows"]))
        accounts = [credit, *vms, *_ci_accounts(raw.get("CI jobs"), raw.get("active CI jobs"), now), *_limit_accounts(raw, now)]
        if not (credit["windows"] and vms[-1]["windows"]):
            _drop_windows(accounts)
            if "limits" not in errors:
                notes.append("Boat's limits did not include the plan credit or the VM limit.")
    return _with_warnings(notes, accounts)


def read_boat(runner: Callable[..., tuple[Any | None, str | None]] = boat.run_boat_json) -> dict[str, Any]:
    """Run the Boat calls at the same time and build the answer."""
    binary = boat.find_boat_binary()
    if not binary:
        missing = "the boat command is not installed, see boat.dev"
        return build({}, {name: missing for name in CALLS})
    with ThreadPoolExecutor(len(CALLS)) as pool:
        futures = {name: pool.submit(runner, binary, args, BOAT_TIMEOUT) for name, args in CALLS.items()}
        results = {name: future.result() for name, future in futures.items()}
    return build(
        {name: payload for name, (payload, error) in results.items() if not error},
        {name: error for name, (_, error) in results.items() if error},
    )


class Handler(BaseHTTPRequestHandler):
    timeout = 5
    read = staticmethod(read_boat)

    def do_GET(self) -> None:
        # A page in a browser can point its own domain at 127.0.0.1, so answer only to the local names.
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        if host not in ("127.0.0.1", "localhost"):
            self.send_error(403)
            return
        if self.path != "/quota":
            self.send_error(404)
            return
        body = json.dumps(self.read()).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        pass


def main(argv: list[str], handler: type[Handler] = Handler) -> int:
    if argv == ["--print"]:
        print(json.dumps(handler.read(), indent=2))
        return 0
    if argv:
        print("usage: %s [--print]" % os.path.basename(sys.argv[0]), file=sys.stderr)
        return 1
    with socket.socket(fileno=os.dup(0)) as connection:
        handler(connection, connection.getpeername(), None)  # type: ignore[arg-type]
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
