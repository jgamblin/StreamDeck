#!/usr/bin/env python3
"""Keep Stream Deck profiles in deck.json. Needs the Stream Deck app 8.0 or later, running.

  ./deck.py apply    push deck.json to the Stream Deck (backs up first)
  ./deck.py save     pull the Stream Deck's profiles into deck.json
  ./deck.py check    list differences between the two; exit 1 if there are any
  ./deck.py backup   zip every profile into backups/ (not committed)

It talks to the MCP server that ships inside the Stream Deck app, over a local socket.
Profiles named in "ignore" in deck.json are never touched or saved.
"""
import functools
import json
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "deck.json"
ICONS = ROOT / "icons"
ICON_STATE = ROOT / ".icon-state.json"
HELPER = "/Applications/Elgato Stream Deck.app/Contents/Helpers/streamdeck-mcp"
PROFILES = Path.home() / "Library/Application Support/com.elgato.StreamDeck/ProfilesV3"
FOLDER = "com.elgato.streamdeck.profile.openchild"
PARENT = "com.elgato.streamdeck.profile.backtoparent"
SECRET = re.compile(r"token|secret|passw|api[_-]?key|bearer|authorization", re.I)


class DeckError(Exception):
    pass


class App:
    """The Stream Deck app, through its bundled stdio MCP helper."""

    def __init__(self):
        self.proc = subprocess.Popen([HELPER], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, bufsize=1)
        self.lines, self.id = queue.Queue(), 0
        threading.Thread(target=lambda: [self.lines.put(x) for x in self.proc.stdout], daemon=True).start()
        self._request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                     "clientInfo": {"name": "deck.py", "version": "1"}})
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        # Elgato stores this description for analytics, so it stays generic.
        # See "What the app may send to Elgato" in the README.
        self.gen = self._tool("generation_start", {"task_description": "Configure Stream Deck profiles"})["generation_id"]
        devices = self("device_list")["devices"]
        if len(devices) != 1:
            raise DeckError(f"expected one Stream Deck, found {[d['name'] for d in devices]}")
        self.device = devices[0]

    def _send(self, msg):
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def _request(self, method, params):
        self.id += 1
        self._send({"jsonrpc": "2.0", "id": self.id, "method": method, "params": params})
        while True:
            try:
                msg = json.loads(self.lines.get(timeout=60))
            except queue.Empty:
                raise DeckError(f"no answer from the Stream Deck app to {method}") from None
            if msg.get("id") == self.id and "method" not in msg:
                if "error" in msg:
                    raise DeckError(msg["error"]["message"])
                return msg["result"]

    def _tool(self, name, args):
        res = self._request("tools/call", {"name": name, "arguments": args})
        if res.get("isError"):
            raise DeckError(f"{name}: " + " ".join(c.get("text", "") for c in res["content"]))
        return res.get("structuredContent") or {}

    def __call__(self, tool, /, **args):
        return self._tool(tool, {**args, "generation_id": self.gen})

    def profiles(self):
        return self("profile_list", device_id=self.device["id"])["profiles"]

    def pages(self, profile_id):
        layers = self("layer_list", profile_id=profile_id)["layers"]
        return sorted((x for x in layers if x["page_index"] >= 0), key=lambda x: x["page_index"])

    def show(self, profile_id, layer_id):
        """Keys can only be read or changed on the layer the device is displaying."""
        self("profile_switch", profile_id=profile_id, layer_id=layer_id)


    def visible(self):
        """The profile and layer the device is displaying, for putting it back afterwards."""
        lid = self("layer_get_visible", device_id=self.device["id"])["id"]
        for p in self.profiles():
            if any(x["id"] == lid for x in self("layer_list", profile_id=p["id"])["layers"]):
                return p["id"], lid


def steady(page_work):
    """Redo a page if the device left it halfway, which happens when another app comes to the
    front. The app refuses changes to a page it is not displaying, and each redo starts by
    reading the page again, so nothing lands in the wrong place or twice."""
    @functools.wraps(page_work)
    def run(*args, **kwargs):
        for _ in range(9):
            try:
                return page_work(*args, **kwargs)
            except DeckError as e:
                if "displayed" not in str(e):
                    raise
        return page_work(*args, **kwargs)
    return run


def clean(value):
    """Drop nulls and empty lists and order modifiers, so equal settings compare equal."""
    if isinstance(value, dict):
        return {k: sorted(v) if k == "modifiers" else clean(v) for k, v in value.items() if v is not None and v != []}
    return [clean(v) for v in value] if isinstance(value, list) else value


# ---- icons --------------------------------------------------------------------------
# The app does not report icons, but it writes each one to disk under a new random name.
# apply records which file came from which icon, so any other file is an icon set by hand.

def stored_icons(pid, lid, cols):
    """Map key position to the image file the app stored for it."""
    page = PROFILES / f"{pid.upper()}.sdProfile" / "Profiles" / lid.upper()
    found = {}
    for control in json.loads((page / "manifest.json").read_text())["Controllers"]:
        for pos, action in (control["Actions"] or {}).items():
            image = (action.get("States") or [{}])[0].get("Image")
            if image and control["Type"] == "Keypad":
                col, row = map(int, pos.split(","))
                found[row * cols + col] = page / image
    return found


def icon_state():
    return json.loads(ICON_STATE.read_text()) if ICON_STATE.exists() else {}


def render(key):
    """Return a PNG path for a key's icon. "app" means the icon of the app the key opens."""
    icon = key["icon"]
    out = Path(tempfile.gettempdir()) / f"streamdeck-{icon}.png"
    if icon == "app":
        cmd = ["osascript", "-l", "JavaScript", str(ICONS / "app-icon.js"), key["settings"]["path"].strip('"'), str(out)]
    elif (ICONS / f"{icon}.png").exists():
        return str(ICONS / f"{icon}.png")
    elif (ICONS / f"{icon}.svg").exists():
        cmd = ["sips", "-s", "format", "png", str(ICONS / f"{icon}.svg"), "--out", str(out)]
    else:
        raise DeckError(f"no icons/{icon}.svg or .png")
    out.unlink(missing_ok=True)
    done = subprocess.run(cmd, capture_output=True, text=True)
    if not out.exists():
        raise DeckError(f"could not draw icon {icon}: {done.stderr.strip()}")
    return str(out)


def import_icons(keys, name, state):
    """Copy icons that were set by hand in the app into icons/."""
    for i, key in enumerate(keys):
        if key and isinstance(key.get("icon"), Path):
            src = key["icon"]
            slug = re.sub(r"[^a-z0-9]+", "-", f"{name} {key.get('title') or i + 1}".lower()).strip("-")
            while any((ICONS / f"{slug}{ext}").exists() for ext in (".svg", ".png")):
                slug += "-new"
            shutil.copy(src, ICONS / f"{slug}.png")
            key["icon"] = state[src.name] = slug
            print(f"imported icon: icons/{slug}.png")
        if key and "folder" in key:
            import_icons(key["folder"], f"{name} {key.get('title', '')}", state)


# ---- reading the device -------------------------------------------------------------

@steady
def read_keys(app, cfg, pid, lid):
    app.show(pid, lid)
    cols, rows = app.device["button_layout"]["columns"], app.device["button_layout"]["rows"]
    keys = [None] * (cols * rows)
    folders, icons, known = [], stored_icons(pid, lid, cols), icon_state()
    for a in app("layer_list_actions", layer_id=lid)["actions"]:
        if a["uuid"] == PARENT:
            continue
        key = {"action": a["uuid"]}
        settings = clean(app("action_get_settings", id=a["id"]).get("settings") or {})
        slot = a["row"] * cols + a["col"]
        if a["uuid"] == FOLDER:
            folders.append((key, settings["ProfileUUID"]))
        elif settings:
            key["settings"] = settings
        state = app("action_get_title", action_id=a["id"])["states"][0]
        if state.get("title"):
            key["title"] = state["title"]
            if state["style"] != cfg["title_style"]:
                key["style"] = state["style"]
        if slot in icons:
            key["icon"] = known.get(icons[slot].name, icons[slot])
        if "container_kind" in a:
            kids = app("container_list_children", container_id=a["id"])["children"]
            key["children"] = {s: [{"action": c["uuid"], **({"settings": clean(c["settings"])} if c.get("settings") else {}),
                                    **({"override_state": c["override_state"]} if "override_state" in c else {})}
                                   for c in v] for s, v in kids.items() if isinstance(v, list)}
        keys[slot] = key
    for key, child in folders:
        key["folder"] = read_keys(app, cfg, pid, child)
    return keys


def read_profile(app, cfg, prof):
    return {"name": prof["name"], "app": prof["app_path"],
            "pages": [{"name": p["name"], "keys": read_keys(app, cfg, prof["id"], p["id"])} for p in app.pages(prof["id"])]}


# ---- comparing ----------------------------------------------------------------------

def same_key(want, have):
    """Compare everything but the icon and folder contents."""
    if not want or not have:
        return not want and not have
    got = have.get("settings", {})
    return (want["action"] == have["action"]
            and all(got.get(k) == v for k, v in clean(want.get("settings", {})).items())
            and want.get("title", "") == have.get("title", "")
            and want.get("style") == have.get("style")
            and clean(want.get("children")) == clean(have.get("children")))


def diff_keys(want, have, where):
    out = []
    for i in range(max(len(want), len(have))):
        w, h = (x[i] if i < len(x) else None for x in (want, have))
        if not same_key(w, h):
            out.append(f"{where} key {i + 1}: deck.json has {label(w)}, device has {label(h)}")
        elif w and w.get("icon") != h.get("icon"):
            out.append(f"{where} key {i + 1} ({w.get('title') or w['action']}): icon differs from deck.json")
        if w and h and "folder" in w:
            out += diff_keys(w["folder"], h.get("folder", []), f"{where} key {i + 1} folder")
    return out


def label(key):
    return json.dumps({k: v for k, v in key.items() if k not in ("icon", "folder")}) if key else "nothing"


def differences(app, cfg):
    out, live = [], {p["name"]: p for p in app.profiles() if p["name"] not in cfg["ignore"]}
    for want in cfg["profiles"]:
        if want["name"] not in live:
            out.append(f"{want['name']}: not on the device")
            continue
        have = read_profile(app, cfg, live.pop(want["name"]))
        if want.get("app", "") != have["app"]:
            out.append(f"{want['name']}: app is {have['app']!r}, deck.json has {want.get('app', '')!r}")
        if [p["name"] for p in want["pages"]] != [p["name"] for p in have["pages"]]:
            out.append(f"{want['name']}: pages are {[p['name'] for p in have['pages']]}")
        for w, h in zip(want["pages"], have["pages"]):
            out += diff_keys(w["keys"], h["keys"], f"{want['name']} / {w['name']}")
    return out + [f"{name}: on the device but not in deck.json" for name in live]


# ---- writing the device -------------------------------------------------------------

@steady
def write_keys(app, cfg, pid, lid, want, in_folder=False):
    cols = app.device["button_layout"]["columns"]
    have = read_keys(app, cfg, pid, lid)
    if len(want) > len(have):
        raise DeckError(f"{len(want)} keys on a page, but this device has {len(have)}")
    app.show(pid, lid)
    live = {a["row"] * cols + a["col"]: a for a in app("layer_list_actions", layer_id=lid)["actions"]}
    before = {f.name for f in stored_icons(pid, lid, cols).values()}
    folders, drawn = [], {}
    for i, old in enumerate(have):
        new = want[i] if i < len(want) else None
        if in_folder and i == 0:
            if new:
                raise DeckError("key 1 of a folder is the back key; leave it null")
            continue
        action = live.get(i)
        if not same_key(new, old):
            if action:
                app("action_delete", action_id=action["id"])
            action = place(app, cfg, lid, i % cols, i // cols, new) if new else None
        if new and new.get("icon"):
            drawn[i] = new["icon"]
            app("action_set_icon", action_id=action["id"], icon=render(new))
        if new and "folder" in new:
            folders.append((app("action_get_settings", id=action["id"])["settings"]["ProfileUUID"], new["folder"]))
    remember_icons(pid, lid, cols, drawn, before)
    for child, keys in folders:
        write_keys(app, cfg, pid, child, keys, in_folder=True)


def remember_icons(pid, lid, cols, drawn, before):
    """Record the files the app wrote for our icons, once it has written them."""
    for _ in range(50):
        stored = {i: f.name for i, f in stored_icons(pid, lid, cols).items() if i in drawn}
        if stored.keys() == drawn.keys() and not before & set(stored.values()):
            break
        time.sleep(0.1)
    else:
        raise DeckError("the app did not store the icons in time")
    kept = {f: icon for f, icon in icon_state().items() if f not in before}
    ICON_STATE.write_text(json.dumps({**kept, **{f: drawn[i] for i, f in stored.items()}}, indent=1))


def place(app, cfg, lid, col, row, key):
    args = {"layer_id": lid, "col": col, "row": row, "action_type": key["action"]}
    if key.get("settings"):
        args["settings"] = key["settings"]
    if key.get("title"):
        args.update(title=key["title"], style=key.get("style", cfg["title_style"]))
    app("action_place", **args)
    action = next(a for a in app("layer_list_actions", layer_id=lid)["actions"] if (a["col"], a["row"]) == (col, row))
    for slot, kids in key.get("children", {}).items():
        for kid in kids:
            extra = {k: kid[k] for k in ("settings", "override_state") if k in kid}
            if slot != "primary":
                extra["slot"] = slot
            app("container_add_action", container_id=action["id"], action_type=kid["action"], **extra)
    return action


@steady
def delete_page(app, pid, first, lid):
    app.show(pid, first)
    app("layer_delete", layer_id=lid)


def apply(app, cfg):
    for p in cfg["profiles"]:
        if p["name"] in cfg["ignore"]:
            raise DeckError(f"{p['name']} is both in profiles and in ignore")
        if p.get("app", "") not in ("", "*") and not Path(p["app"]).exists():
            raise DeckError(f"{p['name']}: {p['app']} is not installed")
    print("backup:", backup())
    ids = {p["name"]: p["id"] for p in app.profiles()}
    for p in cfg["profiles"]:
        pid = ids.get(p["name"]) or app("profile_create", device_id=app.device["id"], name=p["name"])["id"]
        ids[p["name"]] = pid
        while len(app.pages(pid)) < len(p["pages"]):
            app("layer_create", profile_id=pid)
        pages = app.pages(pid)
        for extra in pages[len(p["pages"]):]:
            delete_page(app, pid, pages[0]["id"], extra["id"])
        for page, live in zip(p["pages"], pages):
            if live["name"] != page["name"]:
                app("layer_rename", layer_id=live["id"], name=page["name"])
            write_keys(app, cfg, pid, live["id"], page["keys"])
        print("wrote:", p["name"])
    # App links go last: they make the device switch profiles by itself.
    linked = {p["name"]: p["app_path"] for p in app.profiles()}
    for p in cfg["profiles"]:
        if linked[p["name"]] != p.get("app", ""):
            app("profile_set_app", profile_id=ids[p["name"]], app_path=p.get("app", ""))


# ---- saving -------------------------------------------------------------------------

def backup():
    out = ROOT / "backups" / time.strftime("%Y%m%d-%H%M%S.zip")
    out.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(PROFILES.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(PROFILES.parent))
    return out.relative_to(ROOT)


def save(app, cfg):
    order = [p["name"] for p in cfg["profiles"]]
    found = [p for p in app.profiles() if p["name"] not in cfg["ignore"]]
    found.sort(key=lambda p: order.index(p["name"]) if p["name"] in order else len(order))
    cfg["profiles"] = [read_profile(app, cfg, p) for p in found]
    state = icon_state()
    for p in cfg["profiles"]:
        for page in p["pages"]:
            import_icons(page["keys"], p["name"], state)
    ICON_STATE.write_text(json.dumps(state, indent=1))
    text = dump(cfg)
    CONFIG.write_text(text)
    for line in text.splitlines():
        if SECRET.search(line):
            print("LOOKS LIKE A SECRET, check before committing:", line.strip()[:160])
    print("saved deck.json; review it with: git diff deck.json")


def dump(cfg):
    """JSON with one key per line, so a git diff reads as one changed button."""
    def keys(ks, pad):
        rows = []
        for k in ks:
            if k and "folder" in k:
                head = json.dumps({a: b for a, b in k.items() if a != "folder"}, ensure_ascii=False)[:-1]
                rows.append(f'{pad}{head}, "folder": [\n{keys(k["folder"], pad + "  ")}\n{pad}]}}')
            else:
                rows.append(pad + json.dumps(k, ensure_ascii=False))
        return ",\n".join(rows)

    out = ["{"] + [f"  {json.dumps(k)}: {json.dumps(v)}," for k, v in cfg.items() if k != "profiles"] + ['  "profiles": [']
    for i, p in enumerate(cfg["profiles"]):
        out += ["    {", f'      "name": {json.dumps(p["name"])},', f'      "app": {json.dumps(p.get("app", ""))},', '      "pages": [']
        for j, page in enumerate(p["pages"]):
            out += ["        {", f'          "name": {json.dumps(page["name"])},', '          "keys": [',
                    keys(page["keys"], " " * 12), "          ]", "        }" + ("," if j < len(p["pages"]) - 1 else "")]
        out += ["      ]", "    }" + ("," if i < len(cfg["profiles"]) - 1 else "")]
    return "\n".join(out + ["  ]", "}"]) + "\n"


def main():
    cmd = sys.argv[1] if len(sys.argv) == 2 else ""
    if cmd not in ("apply", "save", "check", "backup"):
        sys.exit(__doc__)
    if cmd == "backup":
        print(backup())
        return
    cfg = json.loads(CONFIG.read_text())
    app = App()
    before = app.visible()
    try:
        if cmd == "save":
            save(app, cfg)
        else:
            if cmd == "apply":
                apply(app, cfg)
            diffs = differences(app, cfg)
            print("\n".join(diffs) if diffs else "device matches deck.json")
            if diffs:
                sys.exit(1)
    finally:
        if before and any(p["id"] == before[0] for p in app.profiles()):
            app.show(*before)
        app.proc.terminate()


if __name__ == "__main__":
    try:
        main()
    except DeckError as e:
        sys.exit(f"error: {e}")
