# t3-boat-usage

See your [Boat](https://boat.dev) credit, running VMs, active CI jobs, and plan limits on [T3 Code](https://github.com/pingdotgg/t3code)'s **Usage > Limits** page, next to your Claude and Grok limits.

![The Boat card on T3 Code's Limits page, under the Claude and Grok cards](docs/desktop.png)

The names in these pictures are made up.

This is a fork of [cpugenius/t3-boat-usage](https://github.com/cpugenius/t3-boat-usage), which made the card and its look. The fork adds a theme for machines that have none, more columns for long VM lists, and the time when a full start limit frees up.

For Instabox there is a separate project, [t3-instabox-usage](https://github.com/yotamleo/t3-instabox-usage). The two do not need each other, and both can run on one machine.

## What you need

- T3 Code. The original was tested on 0.1.17 and 0.1.18. We use this fork on nightly 0.1.19.
- Linux with systemd, or macOS.
- Python 3.9 or newer. There is nothing else to install.
- The `boat` command, signed in with `boat login`. A key made with `boat api-key create <name> --preset ci` can also read everything the card shows.
- A T3 theme that is not built in, if you want the look above. T3's built-in themes accept no css, so with those you get the plain text version. If you have no theme of your own, `install` adds one in T3 Code's colors, "T3 Code + Boat". Choose it under **Settings > Appearance**. The script only sees themes in `~/.t3/userdata/themes`, not one that you imported in the app. To use the card with an imported theme, copy its file there under a new name, then run `install`. T3 prefers the imported theme if both have the same name.

## Install

Run this on the machine where T3 Code's server runs:

```bash
git clone https://github.com/yotamleo/t3-boat-usage
cd t3-boat-usage
./t3-boat-usage install
```

Open **Usage > Limits** in T3. The card shows up within a few seconds, with no restart. If T3 asks "Show agent usage?", answer that first, because the question covers the page. Keep the folder, because T3 gets its numbers from the code in it. To update, run `git pull` and then `./t3-boat-usage install` again.

This repository used to have the Instabox card too. If you installed that card from here, update as above and then run `install` from [t3-instabox-usage](https://github.com/yotamleo/t3-instabox-usage), which takes over the old listener and settings. If you had only the Instabox card, run `./t3-boat-usage remove` here instead of `install`, to take out the old css.

| Command | What it does |
| --- | --- |
| `./t3-boat-usage install` | Adds the card on this machine |
| `./t3-boat-usage style` | Adds only the look, for a machine whose T3 shows another machine's card |
| `./t3-boat-usage remove` | Undoes all of it |
| `./t3-boat-usage print` | Prints the answer T3 gets, and changes nothing |

Install it on one machine only. T3's Limits page combines every connected machine, so a second install shows the same card twice.

## How to read it

- **Credit bar.** The bar is the plan credit you have left. The white line is how much of the month is left. If the bar ends before the line, you are spending faster than the month passes.
- **Amber.** The credit bar turns amber when plan credit and wallet together are under $5. A plan limit with 10% or less left moves to an amber "Almost used up" list.
- **VMs.** Each line is a VM you started and the time it stops. The next one to stop is first. VMs that Boat started for CI are only counted.
- **Starts.** Boat counts the starts of the last 24 hours, hour, and minute, so they never reset all at once. Each start frees up when it is that old. When a limit is full, the line says in how many hours the next start frees up, and at what time.
- **Warnings.** The card warns about a VM with auto-stop turned off, a VM in trouble, a CI job that Boat refused or paused, a payment that is past due, and anything it could not read. A CI job that ran and failed is only counted.

![The card with warnings, low credit, and limits that are almost used up](docs/warnings.png)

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

1. systemd or launchd listens on `127.0.0.1:8791`. Each request starts `lib/card.py`, which runs five read-only `boat` commands, answers, and exits. Nothing keeps running in between.
2. T3's `settings.json` gets a usage source named `boat`. The script saves a backup next to the file first.
3. Your own T3 themes get `lib/card.css`, between two marker comments. The script backs up each theme the first time. `remove` takes the css out again, and deletes the theme that `install` added unless you changed it.

T3 polls every 5 minutes by default, so a short CI job may never show as active.

The answer contains the names of your VMs, repos, and CI jobs. It has no password. It listens only on your own machine and refuses requests for any other host name, but any program or user on that machine can read it.

Set `T3_BOAT_PORT` to use another port, and `T3CODE_HOME` if T3's home folder is not `~/.t3`.

## Known limits

- The css finds the card by the shape of T3's page. If a T3 update changes that, the card falls back to plain text or looks wrong until the css is fixed.
- The css also applies to any other HTTP quota source you add, and it will look wrong there. The card of t3-instabox-usage is the exception.
- Boat reports when the billing period ends but not when it starts, so the pace line assumes it started one calendar month earlier.
- It was tested on Boat's $20 and $100 plans. The hourly VM prices are in `lib/boat.py`, as of December 2026.
- It does not support Windows.

## Develop

```bash
python3 -I tests/test_card.py
```

`lib/card.css` contains two small fonts that draw nothing and only set character widths. `tools/make_fonts.py` builds them.

This is a personal project. It is not made or endorsed by Boat or T3 Code. MIT license, like the original by [cpugenius](https://github.com/cpugenius).
