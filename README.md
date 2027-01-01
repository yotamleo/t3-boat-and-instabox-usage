# Boat and Instabox usage for T3 Code

See your [Boat](https://boat.dev) and [Instabox](https://instabox.sh) credit, running VMs, and plan limits on [T3 Code](https://github.com/pingdotgg/t3code)'s **Usage > Limits** page, next to your Claude and Grok limits. Each service gets a card of its own. Install one or both.

![The Boat card and the Instabox card](docs/both.png)

The names and numbers in these pictures are made up. This one shows the cards in a copy of the page's structure, not in T3 itself.

This is a fork of [cpugenius/t3-boat-usage](https://github.com/cpugenius/t3-boat-usage), which made the Boat card and its look. The fork adds the Instabox card, a theme for machines that have none, and more columns for long VM lists. We offered these changes to the original project too.

## What you need

- T3 Code. The original was tested on 0.1.17 and 0.1.18. We use this fork on nightly 0.1.19.
- Linux with systemd, or macOS.
- Python 3.9 or newer. There is nothing else to install.
- For the Boat card, the `boat` command, signed in with `boat login`. A key made with `boat api-key create <name> --preset ci` can also read everything the card shows.
- For the Instabox card, the `instabox` command, signed in with `instabox login`.
- A T3 theme that is not built in, if you want the look above. T3's built-in themes accept no css, so with those you get the plain text version. If you have no theme of your own, `install` adds one in T3 Code's colors, "T3 Code + Boat". Choose it under **Settings > Appearance**. The script only sees themes in `~/.t3/userdata/themes`, not one that you imported in the app. To use the cards with an imported theme, copy its file there under a new name, then run `install`. T3 prefers the imported theme if both have the same name.

## Install

Run this on the machine where T3 Code's server runs:

```bash
git clone https://github.com/yotamleo/t3-boat-usage
cd t3-boat-usage
./t3-boat-usage install           # the Boat card
./t3-boat-usage install instabox  # the Instabox card
```

Open **Usage > Limits** in T3. The cards show up within a few seconds, with no restart. If T3 asks "Show agent usage?", answer that first, because the question covers the page. Keep the folder, because T3 gets its numbers from the code in it. To update, run `git pull` and then the same `install` commands again.

| Command | What it does |
| --- | --- |
| `./t3-boat-usage install` | Adds the Boat card on this machine |
| `./t3-boat-usage install instabox` | Adds the Instabox card on this machine |
| `./t3-boat-usage style` | Adds only the look, for a machine whose T3 shows another machine's card |
| `./t3-boat-usage remove` | Undoes all of it for Boat. Add `instabox` for the other card |
| `./t3-boat-usage print` | Prints the answer T3 gets for Boat, and changes nothing. Add `instabox` for the other card |

Install it on one machine only. T3's Limits page combines every connected machine, so a second install shows the same card twice.

## How to read it

- **Credit bar.** The bar is the plan credit you have left. The white line is how much of the month is left. If the bar ends before the line, you are spending faster than the month passes.
- **Amber.** The credit bar turns amber when plan credit and wallet together are under $5. A plan limit with 10% or less left moves to an amber "Almost used up" list.
- **VMs.** Each line is a VM you started and the time it stops. The next one to stop is first. VMs that Boat started for CI are only counted.
- **Starts.** Boat counts the starts of the last 24 hours, hour, and minute, so they never reset all at once. Each start frees up when it is that old. When a limit is full, the line says in how many hours the next start frees up, and at what time.
- **Warnings.** The card warns about a VM with auto-stop turned off, a VM in trouble, a CI job that Boat refused or paused, a payment that is past due, and anything it could not read. A CI job that ran and failed is only counted.

![The Boat card with warnings, low credit, and limits that are almost used up](docs/warnings.png)

### What differs on the Instabox card

- **Credit** is the plan's monthly allowance and the credit you bought, together.
- **VMs** with the same metadata share a line, so `create --meta job=web-tests` groups the VMs that a script starts.
- **Starts** take the place of the CI jobs, with what you used this month and whether auto top-up is on. The day's starts reset at midnight UTC, and the line says in how many hours that is, and the time on the machine that runs the card. The hour and the minute work like Boat's.
- **Warnings** also tell you when the included starts are used up and the next one costs money.

## On your phone

T3's phone app draws sources like this one as plain text, and takes no css. So the text carries its own bar and dots there. This picture is a drawing made to match the app, not a screenshot.

The bar is 15 squares long, to fit small iPhones. T3 does not say how wide your phone is, so if the bar stops short of the right edge on yours, make it longer:

```bash
echo 19 > phone-squares
```

Run it in this folder. If the bar wraps onto a second line, use a smaller number.

<img src="docs/phone.png" width="400" alt="The card as plain text, with a bar of blue squares and green dots for running VMs">

## How it works

T3 Code can poll an "HTTP quota source", a local address that answers with percentages. `install` sets up three things:

1. systemd or launchd listens on `127.0.0.1:8791` for Boat and `127.0.0.1:8792` for Instabox. Each request starts `lib/card.py` or `lib/instabox.py`, which runs a few read-only `boat` or `instabox` commands, answers, and exits. Nothing keeps running in between.
2. T3's `settings.json` gets a usage source named `boat` or `instabox`. The script saves a backup next to the file first.
3. Your own T3 themes get `lib/card.css`, between two marker comments. The script backs up each theme the first time. Removing the last card takes the css out again, and deletes the theme that `install` added unless you changed it.

T3 polls every 5 minutes by default, so a short CI job may never show as active.

The answer contains the names of your VMs, repos, and CI jobs, and the metadata values of Instabox VMs that share a line. It has no password. It listens only on your own machine and refuses requests for any other host name, but any program or user on that machine can read it.

Set `T3_BOAT_PORT` or `T3_INSTABOX_PORT` to use another port, and `T3CODE_HOME` if T3's home folder is not `~/.t3`.

## Known limits

- The css finds the card by the shape of T3's page. If a T3 update changes that, the card falls back to plain text or looks wrong until the css is fixed.
- The css also applies to any other HTTP quota source you add, and it will look wrong there.
- Boat reports when the billing period ends but not when it starts, so the pace line assumes it started one calendar month earlier.
- The Boat card was tested on the $20 and $100 plans. The hourly VM prices are in `lib/boat.py`, as of December 2026.
- The css cannot tell the two cards apart by name. It gives the second one the Instabox icon and color, so an Instabox card without a Boat card looks like Boat's.
- The Instabox card was tested on the Pro plan only.
- It does not support Windows.

## Develop

```bash
python3 -I tests/test_card.py
python3 -I tests/test_instabox.py
```

`lib/card.css` contains two small fonts that draw nothing and only set character widths. `tools/make_fonts.py` builds them.

This is a personal project. It is not made or endorsed by Boat, Instabox, or T3 Code. MIT license, like the original by [cpugenius](https://github.com/cpugenius).
