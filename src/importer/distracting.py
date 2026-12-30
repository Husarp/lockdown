"""Sites and apps that are Distracting by default: only ones that are purely for fun (games, game stores / launchers,
streaming video, short-video apps) - not ones many people also use for work or school (YouTube, Reddit, X, Discord,
Spotify, Pinterest...). Your Steam games go to Games instead (they used to be Distracting, before that category
existed, and seed_games moves the ones you never changed). Video and Social sites get those 2 categories (seed_kinds)
where no block changes. Missing defaults are added to your categories, and your own choices are not changed. Modes
that block "Distracting" use these categories. Globals: VERSION, SITES, APPS, GAME_SITES, GAME_APPS, video_social,
seed, seed_kinds, seed_games."""

VERSION = 3
VERSION_KEY = "categories.defaults"   # the list version already imported
GAMES_VERSION = 2                     # the version that added Games
KINDS_OF_LIST = {"Video & streaming": "video", "Social": "social"}   # names of the 2 kinds in the built-in site list
KINDS_OF_QUICK = {"Streaming": "video", "Social": "social"}          # popular.POPULAR_SITES' names for them

# Games go to Games (the same place your Steam library goes); stores, launchers and streaming stay Distracting,
# because they are not the game itself.
GAME_SITES = ["roblox.com", "poki.com", "crazygames.com", "miniclip.com", "y8.com", "friv.com"]
SITES = [
    "tiktok.com", "snapchat.com", "9gag.com", "twitch.tv", "kick.com", "netflix.com", "disneyplus.com", "hulu.com",
    "max.com", "hbomax.com", "primevideo.com", "crunchyroll.com", "steamcommunity.com",
    "store.steampowered.com", "epicgames.com", "ign.com",
]
GAME_APPS = [
    "league of legends.exe", "valorant.exe", "valorant-win64-shipping.exe", "fortniteclient-win64-shipping.exe",
    "robloxplayerbeta.exe", "minecraft.exe", "osu!.exe", "cs2.exe", "dota2.exe", "gta5.exe", "rocketleague.exe",
    "overwatch.exe", "genshinimpact.exe", "r5apex.exe", "rainbowsix.exe",
    "worldoftanks.exe", "worldoftankslauncher.exe", "wotlauncher.exe",
]
APPS = [
    "steam.exe", "epicgameslauncher.exe", "battle.net.exe", "riotclientservices.exe", "leagueclient.exe",
    "minecraftlauncher.exe", "eadesktop.exe", "origin.exe", "upc.exe", "ubisoftconnect.exe", "galaxyclient.exe",
    "wgc.exe",
]


def video_social() -> dict[str, str]:
    """{host: "video" | "social"}: every domain of the built-in site list's Video & streaming and Social sites
    (assets/sites/sites.json), then the quick-list's Streaming and Social sites (popular.POPULAR_SITES) that the site
    list does not file under something else."""
    from importer import popular
    out, elsewhere = {}, set()
    for site in popular.load_sites():
        kind = KINDS_OF_LIST.get(site.get("category"))
        for host in site.get("domains", []):
            if kind:
                out.setdefault(host.lower(), kind)
            else:
                elsewhere.add(host.lower())
    for group, kind in KINDS_OF_QUICK.items():
        for hosts in popular.POPULAR_SITES.get(group, {}).values():
            for host in hosts:
                if host.lower() not in elsewhere:
                    out.setdefault(host.lower(), kind)
    return out


def seed(db) -> int:
    """Add missing defaults without replacing the owner's choices. Returns how many categories were added or moved.
    Version 2 added the Games category: a game the list had put in Distracting and you never changed moves
    over, and your own choices are not changed. Version 3 added Video and Social (seed_kinds)."""
    was = int(db.get_setting(VERSION_KEY, "0") or 0)
    saved = db.categories()
    kinds = video_social()
    added = 0
    for kind, names, category in (("site", SITES, "distracting"), ("app", APPS, "distracting"),
                                  ("site", GAME_SITES, "games"), ("app", GAME_APPS, "games")):
        for name in names:
            if kind == "site" and name in kinds:
                continue                               # (a Video or Social site: seed_kinds)
            if (kind, name) not in saved:
                db.set_category(kind, name, category)
                added += 1
            elif 0 < was < GAMES_VERSION and category == "games" and saved[(kind, name)] == "distracting":
                db.set_category(kind, name, "games")   # the list put it there before Games existed
                added += 1
    added += seed_kinds(db, was, kinds)
    if was < VERSION:
        db.set_setting(VERSION_KEY, str(VERSION))
    return added


def seed_kinds(db, was: int, kinds: dict[str, str]) -> int:
    """Set Video and Social for the sites in `kinds` (video_social) where no block changes: sites this list files as
    Distracting, and sites on your blocklist with no category. Your other choices are not changed, and a site without
    a block is left as Not assigned. All moves are checked against the modes and rules (modes.keeps_protection), and
    no blocklist item may become Distracting through a move (modes.item_category). Returns the number of sites with a
    new category."""
    import modes
    saved, items = db.categories(), db.list_items()
    blocked = [h.lower() for i in items if i["item_type"] == "site" and not i.get("disabled") for h in i["target"].split()]
    mode_list, ours, moved = modes.load(db), set(SITES), 0
    family = modes.category_keys({"distracting"})
    sites = [i for i in items if i["item_type"] != "category"]
    for host, kind in sorted(kinds.items()):
        key = ("site", host)
        if key not in saved:
            if host not in ours and not any(host == h or host.endswith("." + h) for h in blocked):
                continue
        elif not (saved[key] == "distracting" and host in ours and 0 < was < VERSION):
            continue
        after = {**saved, key: kind}
        joins = any(modes.item_category(i, saved) not in family and modes.item_category(i, after) in family for i in sites)
        if not joins and modes.keeps_protection(items, mode_list, saved, after):
            db.set_category("site", host, kind)
            saved = after
            moved += 1
    return moved


GAMES_KEY = "categories.steam_games"   # the one-off pass below has run
SEEN_KEY = "categories.steam_seen"     # the Steam games already given a category once


def seed_games(db, exes) -> int:
    """Your installed games (exe names) go into Games unless you chose otherwise - each game only once, so changing
    one sticks. Games seeded as Distracting before that category existed are moved over, unless you have since
    put them somewhere else. A game on your blocklist with no category counts as Distracting and moves to Games only
    where all modes and rules still block the game (modes.keeps_protection)."""
    import json
    import modes
    done = set(json.loads(db.get_setting(SEEN_KEY, "[]")))
    saved = db.categories()
    items = db.list_items()
    listed = [i for i in items if i["item_type"] == "app"]
    mode_list = None
    added = 0
    if db.get_setting(GAMES_KEY, "") != "1":
        for exe in done:
            if saved.get(("app", exe)) == "distracting":
                db.set_category("app", exe, "games")
                added += 1
        db.set_setting(GAMES_KEY, "1")
    for exe in exes:
        if exe in done:
            continue
        done.add(exe)
        if ("app", exe) in saved:
            continue
        after = {**saved, ("app", exe): "games"}
        if any(modes.item_category(i, saved) != modes.item_category(i, after) for i in listed):
            mode_list = modes.load(db) if mode_list is None else mode_list
            if not modes.keeps_protection(items, mode_list, saved, after):
                continue
        db.set_category("app", exe, "games")
        saved = after
        added += 1
    db.set_setting(SEEN_KEY, json.dumps(sorted(done)))
    return added
