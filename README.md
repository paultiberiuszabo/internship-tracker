# Internship tracker

A small tracker that runs on a Raspberry Pi and finds finance internships for me. Every morning at 6:00 it:

1. **Collects** open roles from about 650 sources: firms' public careers pages plus a few public lists.
2. **Scores** the realistic ones from 0 to 100 against my CV and preferences, using Claude Code.
3. **Shows** them on a private page (desktop and iPhone) with three parts: *For you* (the best to apply to now, roles that fit next to lectures, and programmes opening soon), *All roles* (search and filters) and *My applications* (to apply, applied, interview, result).
4. **Messages** me on Telegram about new matches, and 7 and 2 days before a deadline.

Every Monday and Thursday Claude also searches the web for firms whose job pages cannot be read, for events and competitions, and for closing dates that an advert does not state.

If the Pi was off at 6:00, it runs the missed check once when it is back on.

## Files

| File | What it does |
|---|---|
| `collect.py` | Reads all sources and saves the roles |
| `readers.py` | One small reader per job system |
| `rules.py` | Which roles are kept, their category and closing date |
| `browser.py` | Opens pages that only show their jobs in a real browser |
| `web_client.py` | Polite web requests: robots.txt, waits, retries |
| `store.py` | The database, and hiding repeated adverts |
| `report.py` | Optional: adds roles from your own `seed.json` |
| `rank.py` | Asks Claude to score new roles |
| `firm_search.py` | The web searches on Monday and Thursday |
| `coverage.py` | How each firm is covered, for the Sources page |
| `web.py` | The private page (design in `page.css`, buttons in `page.js`) |
| `notify.py` | Telegram messages |
| `jobs.py` | The `myjobs` command and the daily run |
| `boards.json` | The list of sources |
| `search_first.json` | The firms to search first |
| `contact.json` | Small firms that rarely post roles, to write to directly |
| `units/` | systemd timers and services |

Python 3 standard library only, with SQLite for storage. `chromium-headless-shell` is optional: without it, pages that need a browser are skipped.

## Setup

Needs a Raspberry Pi with Raspberry Pi OS, [Tailscale](https://tailscale.com) and [Claude Code](https://claude.com/claude-code) signed in with a subscription.

```bash
git clone https://github.com/paultiberiuszabo/internship-tracker ~/jobs && cd ~/jobs
cp preferences.example.md preferences.md        # then edit it
sudo apt install chromium-headless-shell         # optional, for browser.py
mkdir -m 700 data && nano data/cv.txt           # paste your CV as plain text
mkdir -p ~/.local/bin ~/.config/systemd/user
printf '#!/bin/sh\nexec python3 ~/jobs/jobs.py "$@"\n' > ~/.local/bin/myjobs && chmod +x ~/.local/bin/myjobs
cp units/* ~/.config/systemd/user/
sudo loginctl enable-linger "$USER"             # keep it running when logged out
~/.local/bin/myjobs telegram                    # connect a Telegram bot
systemctl --user enable --now jobs-web.service jobs.timer jobs-catchup.timer
```

The page is then at `http://<your-pi-name>:8080`. `pi-setup.sh` is only needed if website lookups fail with Tailscale on Wi-Fi.

## Commands

`myjobs` best roles · `myjobs run` check now · `myjobs status` is everything working · `myjobs message` preview today's message

## Privacy and limits

- The page listens only on the Pi and its Tailscale address, not on the open internet.
- The CV, preferences, Telegram code and saved roles stay on the Pi and are not in this repository. The CV text and adverts are sent to Claude for scoring.
- Scoring refuses to run if it finds an API key, so it only uses the subscription.
- It follows robots.txt and does not work around blocked sites, so some firms have to be checked by hand. They are listed on the page.
- Scores are a first filter. Always read the advert.

## Credits

Extra roles and dates: [Trackr](https://app.the-trackr.com/uk-finance), [Veleta Finance](https://veletafinance.com/) and [Quant-Internships-2027](https://github.com/jordan-belfort-ai/Quant-Internships-2027). Some job board addresses come from the career-ops registry by Santiago Fernández de Valderrama (CC BY 4.0). Built with Claude Code.
