<div align="center">

# Lockdown

**Block the sites and apps that eat your day, and make it hard to talk yourself out of it.**

[**Download for Windows and Android**](https://github.com/Husarp/lockdown/releases/latest)

<img src="docs/img/dashboard.webp" width="98%" alt="Dashboard with today's screen time and limits">
<img src="docs/img/blocking.webp" width="48.5%" alt="List of blocked sites and apps"> <img src="docs/img/screentime.webp" width="48.5%" alt="Screen time over the last 30 days">

</div>

## Why

Most blockers are off again after two clicks. In Lockdown *you* decide beforehand how hard it should be to loosen a rule. Making a rule stricter always works at once.

| | |
|---|---|
| **Block what you like** | Sites, apps and games: for good, at certain hours or for a while. |
| **Set limits** | "An hour of YouTube a day", per day, week or month. |
| **One click to focus** | Modes for work, study or rest, also on a schedule. |
| **See where time goes** | Clear screen time for every app and site. |
| **Ask someone you trust** | A supervisor on another computer can approve more time. |

An emergency unlock is there for when you really need it.

## Install

1. Download `LockdownSetup` from [Releases](https://github.com/Husarp/lockdown/releases/latest) and run it.
2. Windows may warn you about a new app: *More info*, then *Run anyway*.
3. Pick your first site to block. Updates come inside the app.

**On your phone:** download `LockdownMobile` from the same page and open it. It works on its own and needs Android 8 or newer.

---

## In detail

<details><summary><b>Everything it can do</b></summary>

- **Blocking:** permanent, by hours and weekdays, temporary; single sites and apps or whole groups with shared rules
- **Site categories:** search by category name, such as news or shopping, and blocks for a whole category
- **Groups:** duplicates, rules copied between groups, and several apps or a pasted site list added together
- **Hours:** week view with presets for all day, work hours, evening and night
- **Limits:** time or number of openings, per day, week or month, with a different amount for each weekday
- **Ways to block:** close the app, minimise it, turn the screen grey or cut its internet; for sites, don't load, close the tab or go back
- **Protection lists:** scam, malware and adult sites, updated daily, with an optional news list, SafeSearch and blocked words
- **Modes:** work, study, focus with breaks, do not disturb, relax and custom modes, with a top bar menu
- **Batch actions:** disable, enable, move to a group or remove several items together
- **Pause:** all blocks off from the top bar, for 10 min to 4 h, an own time or the rest of the day
- **Reminders:** bedtime, breaks and your own
- **Screen time:** by app, site and category, with a calendar, export, and app and site details for the charts
- **Categories:** productive, neutral, games, video, social, distracting and custom, with Video and Social included in Distracting blocks
- **Network log:** which app connected where
- **Search and shortcuts:** Ctrl+K for search, Ctrl+N for a new block and ? for the shortcut list
- **On Android:** blocking, time limits, modes, reminders, screen time and widgets

</details>

<details><summary><b>How it blocks on Windows</b></summary>

- A small Windows service runs in the background and keeps your rules in force, also when the window is closed.
- **Sites** are blocked for the whole computer, without a browser extension. Pages that are already open lose their connection.
- **Protection lists** also block all subdomains of listed sites, such as shop.example.com for example.com.
- **With a VPN** connected, Lockdown sends site lookups through the VPN and does not change the VPN settings. Lookups that Windows sends directly to the VPN are not checked against the protection lists.
- **Apps** are recognised by their program. One that is open when its block begins is first asked to close, so you can save your work, and closed for you a few seconds later.
- **Internet blocks for apps** also apply when Windows Firewall is off.
- **Other DNS servers** are blocked while Lockdown checks site lookups. DNS servers from a connected VPN are allowed.
- **Limits** count only what is in front of you. Time on sites is counted in Chrome, Edge, Brave and Firefox.
- **Loosening a rule** asks for the challenge you chose, such as typing a long text or waiting for certain hours.
- **Rules and settings** are saved by the service. Programs without administrator rights have read access only, and the service undoes changes made outside Lockdown.

</details>

<details><summary><b>How it blocks on Android</b></summary>

- **Sites** go through a filter that runs on the phone itself. Android shows it as a VPN, but your traffic is not sent to another server.
- **Apps** are covered as soon as you open one that is blocked.
- Android asks you for a few permissions, and the app explains each one.

</details>

<details><summary><b>What it stores and sends</b></summary>

Your rules and statistics stay on your device. Lockdown goes online to check for updates, to refresh the protection lists, to fetch site icons (from Google), and to pass requests to a supervisor if you set one up. Automatic error reports are off unless you turn them on.

</details>

All rights reserved, see the [licence](LICENSE). [For developers](docs/DEVELOPMENT.md)
