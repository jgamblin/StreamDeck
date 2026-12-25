# StreamDeck

My Stream Deck Mini layout, kept in one file: [deck.json](deck.json). It covers Claude Code,
Zoom and a few everyday keys, and needs no paid plugins.

[deck.py](deck.py) copies the layout to and from the device through the MCP server built into
the Stream Deck app. It needs macOS, Stream Deck 8.0 or later (running, one device connected)
and Python 3.9 or later. There are no Python packages to install.

```bash
./deck.py apply    # deck.json to the device (makes a backup first)
./deck.py save     # the device to deck.json, including edits made in the app
./deck.py check    # list differences, exit 1 if there are any
./deck.py backup   # zip every profile into backups/
```

The device flips through its pages while `apply`, `save` and `check` run, because the app can
only read or change the page on display. It then goes back to the page it was showing.

## Layout

Each profile is linked to an app and appears when that app comes to the front. Home covers
everything else. **Close or minimize the Stream Deck window for this to work**: Elgato
[turns switching off](https://www.elgato.com/us/en/explorer/products/stream-deck/smart-profiles-stream-deck/)
while the window is open. When I closed it, the app kept running and switching worked.

| Profile | Linked app | Keys |
| - | - | - |
| Home | any other app | Claude, iTerm, Zoom, Slack, Capture, More: volume, CPU, RAM |
| Claude Desktop | Claude | New, Next, Stop, Diff, Mode, Terminal |
| Claude Code CLI | iTerm 2 | Claude, Enter, Stop, Mode, Compact, More: Continue, Log, Usage, Clear, Ctrl C |
| Zoom | zoom.us | Mute, Video, Share, Hand, Chat, People |

- The shortcut and text keys send ordinary keystrokes to whichever app is in front. The Stream
  Deck app needs Accessibility permission in macOS for that.
- Enter accepts the highlighted answer in a Claude Code permission prompt. Read the prompt first.
- Clear types `/clear` but leaves Enter to you.
- The CPU and RAM keys use the free Native Hardware Monitor plugin, so install it from the
  Elgato Marketplace before running `apply`, or remove those two keys.

## Changing it

Edit a key in the Stream Deck app and run `./deck.py save`, or edit `deck.json` and run
`./deck.py apply`. Keys are listed left to right, top row first, and `null` is an empty key.

`"icon": "mic"` uses `icons/mic.svg` (or a PNG of the same name). `"icon": "app"` draws the icon
of the app the key opens. `save` copies icons you set in the app into `icons/`.

`apply` makes the profiles named in `deck.json` match the file, so it deletes keys and pages that
aren't in it. Run `save` first if you changed something in the app. Other profiles are left alone,
and profiles listed under `ignore` are never saved.

## What the app may send to Elgato

`apply`, `save` and `check` use the Stream Deck app's interface for AI tools, and the app makes
trace records of those calls. This is what I found in version 8.0.0 on macOS on 2026-12-24,
signed in to an Elgato account:

- A record appears to hold the names of a call's arguments and its outcome, plus the task
  description `deck.py` sends, which is always "Configure Stream Deck profiles". I found no sign
  that key settings are recorded, but error text may be. I got this from reading the app's
  binary. I haven't seen the contents of an upload.
- The log shows five upload attempts, one to two minutes after `deck.py` ran. All five were
  refused with HTTP 429 (too many requests). Successful uploads may not be logged.
- The app's messages suggest these records are dropped when you are signed out. I haven't tested
  that. I found no setting to turn them off, but I didn't check every screen in the app.

`backup` only copies local files, so it doesn't use that interface.

## Before committing

This repo is public. `save` writes key settings as they are, so a URL or text key with a password
in it would land in `deck.json`. It warns about lines containing words like "token" or
"password", but it can't spot a bare password, so read the diff too. `backups/` is ignored by git because it holds the device serial number.
