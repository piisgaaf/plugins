#!/usr/bin/env python3
"""masterbase.py — master game studies (F40): one note per game, shown by an Obsidian Base,
and a guide per study.

Standard library only, except `count`, which needs python-chess (exit code 3 when it is
missing, as for the skill's other scripts).

Layout, under --dir (normally <folder>/Openings/Master_Games):

  Master_Games.base                 overview (copied once, never changed)
  <study>/<study>.md                the study: position, colour, filters, key ideas
  <study>/<study> - guide.md        the guide: when to play which idea (written by the coach)
  <study>/<year> <White> - <Black> (<id>).md   one note per game

Every write to these notes goes through this script. A note is never overwritten: `add`
skips games already in the study (by Lichess id); `store`/`fetch` only replace the
PGN block and the download fields; text under "Coach notes" is kept. `guide` only creates
the guide note; the coach writes it.

  masterbase.py --dir D init --study S --fen FEN --color white|black [--opening O]
                [--player NAME ...] [--min-rating N] [--max-rating N] [--since Y] [--until Y]
                [--top-players N] [--min-games N] [--idea TEXT ...]
  masterbase.py --dir D search --study S       search_master_games for the study, then the notes
  masterbase.py --dir D fetch --study S [--limit N]
                                               download the games not downloaded yet (PGN,
                                               at_position), 25 per call
  masterbase.py --dir D count --study S --idea P [--setup TOKEN ...] [--by N] [--at chance|move]
                                               the evidence for one idea: the opponent's set-up
                                               at the studied side's first chance to play it (or
                                               --at move: when it was played), whether it was
                                               played, and the scores
  masterbase.py --dir D guide --study S        create the guide note (once)
  masterbase.py --dir D filters --study S [--min-rating N|none] [--max-rating N|none]
                [--since Y|none] [--until Y|none] [--top-players N|none] [--min-games N|none]
                [--player NAME ... | --no-players] [--idea TEXT ...]
                                               change the search filters; then run search again
                                               (it adds games that now match and lists, in
                                               not_in_search, the notes that no longer match).
                                               --idea replaces the key ideas (e.g. to rename one);
                                               that needs no new search
  masterbase.py --dir D pending --study S [--limit N]
  masterbase.py --dir D status [--study S]
  masterbase.py --dir D add --study S          (a search_master_games result on stdin)
  masterbase.py --dir D store --study S        (a fetch_master_games result on stdin)

search and fetch call the chess-engine MCP server themselves (`--server HOST:PORT` or a
URL, may repeat; default: the hosts, port, path and TLS of the plugin's .mcp.json, two folders
above the skill, else 127.0.0.1:4100, then chesspi.local:4100), so the results go straight
into the notes. add and store are the fallback for when the script cannot
reach the server (Claude passes the tool result on stdin). count reads only the PGNs in the
notes: it needs no server.

Ideas for count (always played by the studied side):
  a route  "Nb1-d2-f1-g3"  one piece going from b1 via d2 and f1 to g3, move after move (other
                         pieces may move in between); no letter is a pawn ("f7-f5", "b2-b4")
  a move   "f5"  a pawn arriving on f5; "Nf4" a knight arriving on f4; "O-O", "O-O-O"
Set-up tokens (--setup, and the `tokens` list in the output), seen at the first chance, or with
--at move at the idea's first move in the games that played it (the others keep the chance):
  the opponent's "Bd3", "Nf3", "g3" (a piece or pawn on that square, not on its first square),
  "O-O"/"O-O-O" (castled); the studied side's own the same with "my " in front ("my O-O",
  "my g6"). Prefix "no " for the absence ("no g3").

init and filters refuse a pawn route of the studied side that starts on its starting rank when
that pawn is not there in the study position ("f2-f4" with the pawn on f3): no pawn can get back.
count adds a `warning` when no game had a chance to play the idea: check its name.

Output is JSON on stdout. Exit codes: 0 ok, 1 bad input, 2 server not reachable or tool
error, 3 python-chess missing.
"""
import argparse
import datetime
import io
import json
import os
import re
import shutil
import sys
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATES = os.path.join(HERE, "..", "templates")
FALLBACK_SERVERS = ["127.0.0.1:4100", "chesspi.local:4100"]
MCP_JSON = os.path.join(HERE, "..", "..", "..", ".mcp.json")


def default_servers(mcp_json=MCP_JSON):
    """The servers the plugin's bridge uses: MCP_HTTP_HOST (a comma-separated list), _PORT,
    _PATH and _TLS from the plugin's .mcp.json; the fallback list when it cannot be read."""
    try:
        with open(mcp_json, encoding="utf-8") as f:
            servers = json.load(f)["mcpServers"]
        env = next(iter(servers.values()))["env"]
        scheme = "https" if env.get("MCP_HTTP_TLS") == "1" else "http"
        port, path = env.get("MCP_HTTP_PORT", "4100"), env.get("MCP_HTTP_PATH", "/mcp")
        hosts = [h.strip() for h in env["MCP_HTTP_HOST"].split(",") if h.strip()]
        return [f"{scheme}://{h}:{port}{path}" for h in hosts] or FALLBACK_SERVERS
    except (OSError, ValueError, KeyError, StopIteration, AttributeError, TypeError):
        return FALLBACK_SERVERS
BATCH = 25
PGN_BLOCK = re.compile(r"<!-- pgn:start -->.*?<!-- pgn:end -->", re.S)
BAD_FILE_CHARS = re.compile(r'[\\/:*?"<>|#^\[\]]')


def fail(msg, code=1):
    print(msg, file=sys.stderr)
    sys.exit(code)


def today():
    return datetime.date.today().isoformat()


def out(data):
    print(json.dumps(data, ensure_ascii=False, indent=2))


# ------------------------------------------------------------------ front matter
def yaml_value(v):
    """A YAML scalar or flow list: JSON is valid YAML for these. A date stays bare, so
    Obsidian reads it as a date."""
    if isinstance(v, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        return v
    return json.dumps(v, ensure_ascii=False)


def parse_value(raw):
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def split_note(text):
    if not text.startswith("---\n"):
        return None, text
    end = text.find("\n---", 4)
    if end < 0:
        return None, text
    return text[4:end], text[end + 4:]


def read_note(path):
    text = open(path, encoding="utf-8").read()
    front, body = split_note(text)
    if front is None:
        fail(f"{path}: no front matter")
    fields = []
    for line in front.split("\n"):
        key, sep, raw = line.partition(":")
        if sep and key and not key.startswith(" "):
            fields.append([key, raw.strip()])
    return fields, body


def get(fields, key, default=None):
    for k, raw in fields:
        if k == key:
            return parse_value(raw)
    return default


def put(fields, key, value):
    for f in fields:
        if f[0] == key:
            f[1] = yaml_value(value)
            return
    fields.append([key, yaml_value(value)])


def write_note(path, fields, body):
    front = "\n".join(f"{k}: {raw}" for k, raw in fields)
    with open(path, "w", encoding="utf-8") as f:
        f.write("---\n" + front + "\n---" + body)


def fill(template_name, values):
    """Fill a template. Front matter: {{key}} inside quotes gets the escaped text, without
    quotes a YAML value (a plain word or date stays bare). Body: plain text."""
    text = open(os.path.join(TEMPLATES, template_name), encoding="utf-8").read()
    front, body = split_note(text)

    def value(key):
        if key not in values:
            fail(f"template {template_name}: no value for {key}")
        return values[key]

    def escaped(m):
        v = value(m.group(1))
        return json.dumps("" if v is None else str(v), ensure_ascii=False)[1:-1]

    def front_line(line):
        key, sep, raw = line.partition(": ")
        whole = re.fullmatch(r"\{\{(\w+)\}\}", raw)
        if sep and whole:
            v = value(whole.group(1))
            return key + sep + (v if isinstance(v, str) and re.fullmatch(r"[\w-]+", v) else yaml_value(v))
        # inside a quoted value: escaped text
        return re.sub(r"\{\{(\w+)\}\}", escaped, line)

    front = "\n".join(front_line(line) for line in front.split("\n"))
    body = re.sub(r"\{\{(\w+)\}\}", lambda m: "" if value(m.group(1)) is None else str(value(m.group(1))), body)
    return "---\n" + front + "\n---" + body


# ------------------------------------------------------------------ MCP client
class Mcp:
    """A minimal MCP client over Streamable HTTP: initialize, then tools/call."""

    def __init__(self, servers):
        self.servers = servers or default_servers()
        self.url = None
        self.session = None
        self.next_id = 1

    @staticmethod
    def endpoint(server):
        return server if server.startswith("http") else f"http://{server}/mcp"

    def post(self, payload, timeout):
        headers = {"content-type": "application/json",
                   "accept": "application/json, text/event-stream"}
        if self.session:
            headers["mcp-session-id"] = self.session
        req = urllib.request.Request(self.url, data=json.dumps(payload).encode(), headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            self.session = resp.headers.get("mcp-session-id") or self.session
            text = resp.read().decode("utf-8")
        if not text.strip():
            return None
        if text.lstrip().startswith("{"):
            return json.loads(text)
        replies = [json.loads(line[5:]) for line in text.splitlines() if line.startswith("data:")]
        return next((r for r in replies if r.get("id") == payload.get("id")), None)

    def connect(self):
        errors = []
        for server in self.servers:
            self.url, self.session = self.endpoint(server), None
            try:
                self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                            "clientInfo": {"name": "masterbase", "version": "1"}},
                             timeout=5)
                self.post({"jsonrpc": "2.0", "method": "notifications/initialized"}, timeout=5)
                return server
            except (urllib.error.URLError, OSError, ValueError) as e:
                errors.append(f"{server}: {getattr(e, 'reason', e)}")
        fail("no chess-engine server answered (" + "; ".join(errors) + "); start it, or pass "
             "--server, or let Claude pass the tool result to add/store", 2)

    def request(self, method, params, timeout):
        payload = {"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params}
        self.next_id += 1
        reply = self.post(payload, timeout)
        if reply is None or "error" in reply:
            raise ValueError((reply or {}).get("error", {}).get("message", "no reply"))
        return reply["result"]

    def call(self, tool, arguments, timeout=300):
        if not self.url:
            self.connect()
        try:
            result = self.request("tools/call", {"name": tool, "arguments": arguments}, timeout)
        except (urllib.error.URLError, OSError, ValueError) as e:
            fail(f"{tool} failed: {getattr(e, 'reason', e)}", 2)
        if result.get("isError"):
            fail(f"{tool}: " + " ".join(c.get("text", "") for c in result.get("content", [])), 2)
        if "structuredContent" in result:
            return result["structuredContent"]
        return json.loads(result["content"][0]["text"])


# ------------------------------------------------------------------ studies and games
def study_dir(args):
    if not args.study or BAD_FILE_CHARS.search(args.study):
        fail(f"study name {args.study!r} is empty or has characters a file name cannot have")
    return os.path.join(args.dir, args.study)


def study_path(args):
    return os.path.join(study_dir(args), args.study + ".md")


def read_study(args):
    path = study_path(args)
    if not os.path.exists(path):
        fail(f"no study {args.study!r} in {args.dir}: run init first")
    fields, body = read_note(path)
    return path, fields, body


def game_notes(folder):
    """(path, fields, body) of every game note in a study folder."""
    found = []
    if os.path.isdir(folder):
        for name in sorted(os.listdir(folder)):
            if name.endswith(".md"):
                path = os.path.join(folder, name)
                front, _ = split_note(open(path, encoding="utf-8").read())
                if front is None:
                    continue
                fields, body = read_note(path)
                if get(fields, "lichess_id"):
                    found.append((path, fields, body))
    return found


def surname(name):
    return (name or "?").split(",")[0].strip() or "?"


def score(result, color):
    if result == "1/2-1/2":
        return 0.5
    return 1.0 if (result == "1-0") == (color == "white") else 0.0


def game_file(game):
    name = f"{game.get('year') or '?'} {surname(game['white'])} - {surname(game['black'])} ({game['id']}).md"
    return BAD_FILE_CHARS.sub("", name)


def update_counts(args, search=None):
    path, fields, body = read_study(args)
    games = game_notes(study_dir(args))
    put(fields, "games_listed", len(games))
    put(fields, "games_downloaded", sum(1 for _, f, _ in games if get(f, "downloaded") is True))
    if search is not None:
        put(fields, "games_total", search.get("total_games") or 0)
        put(fields, "search_complete", bool(search.get("complete")))
    put(fields, "updated", today())
    write_note(path, fields, body)
    return {k: get(fields, k) for k in ("games_total", "games_listed", "games_downloaded", "search_complete")}


# ------------------------------------------------------------------ commands
# ------------------------------------------------------------------ checking an idea's name
IDEA_ROUTE = re.compile(r"(?<![A-Za-z0-9])([KQRBN]?)([a-h])([1-8])((?:-[a-h][1-8])+)")


def board_of(fen):
    """{square name: piece letter} from a FEN's placement field (standard library only)."""
    squares = {}
    for i, row in enumerate(fen.split()[0].split("/")):
        file = 0
        for ch in row:
            if ch.isdigit():
                file += int(ch)
            else:
                squares["abcdefgh"[file] + str(8 - i)] = ch
                file += 1
    return squares


def where(fen, color, piece):
    """The squares of `color`'s pieces of one kind ("" = pawn) in `fen`, sorted."""
    letter = piece or "P"
    letter = letter if color == "white" else letter.lower()
    return sorted(sq for sq, p in board_of(fen).items() if p == letter)


def check_ideas(ideas, fen, color):
    """Refuse an idea that can never be played from `fen`: a pawn route of the studied side that
    starts on its own starting rank (2 for White, 7 for Black) without that pawn there now, as no
    pawn can arrive there later. Piece routes may start on a square the piece reaches later."""
    home = "2" if color == "white" else "7"
    board = board_of(fen)
    pawn = "P" if color == "white" else "p"
    for idea in ideas:
        for m in IDEA_ROUTE.finditer(idea):
            piece, file, rank = m.group(1), m.group(2), m.group(3)
            if piece or rank != home or board.get(file + rank) == pawn:
                continue
            route = m.group(0)
            on_file = [sq for sq in where(fen, color, "") if sq[0] == file]
            hint = ""
            if on_file:
                rest = m.group(4).split("-")[1:]
                fixed = "-".join([on_file[0]] + [sq for sq in rest if sq != on_file[0]])
                hint = f" (the {file}-pawn is on {on_file[0]}): did you mean {fixed}?"
            else:
                hint = f" (there is no {color} pawn on the {file}-file)"
            fail(f"idea {idea!r}: {color.capitalize()} has no pawn on {file}{rank} in this "
                 f"position{hint}")


def chance_warning(idea, fen, color):
    """Why no game had a chance to play `idea`: where its piece stands in the study position."""
    kind = {"": "pawns", "N": "knights", "B": "bishops", "R": "rooks", "Q": "queen", "K": "king"}
    letter = idea.text[0] if idea.text[0] in "KQRBN" and idea.kind != "castle" else ""
    text = f"no game had a chance to play {idea.text!r}: check its name."
    if idea.kind != "castle":
        squares = where(fen, color, letter)
        text += f" {color.capitalize()}'s {kind[letter]} in the study position: {', '.join(squares) or 'none'}."
    return text


def cmd_init(args):
    check_ideas(args.idea or [], args.fen, args.color)
    os.makedirs(study_dir(args), exist_ok=True)
    base = os.path.join(args.dir, "Master_Games.base")
    copied = False
    if not os.path.exists(base):
        shutil.copyfile(os.path.join(TEMPLATES, "Master_Games.base"), base)
        copied = True
    path = study_path(args)
    if os.path.exists(path):
        fields, _ = read_note(path)
        return out({"study": args.study, "created": False, "base_copied": copied,
                    "note": path, "fen": get(fields, "fen"), "color": get(fields, "color")})
    ideas = args.idea or []
    text = fill("master-study.md", {
        "study": args.study, "opening": args.opening or "", "fen": args.fen, "color": args.color,
        "color_name": args.color.capitalize(), "players": args.player or [],
        "min_rating": args.min_rating, "max_rating": args.max_rating, "since": args.since,
        "until": args.until, "top_players": args.top_players, "min_games": args.min_games,
        "ideas": ideas, "today": today(),
        "ideas_list": "\n".join(f"- {i}" for i in ideas) or "- (none yet)",
    })
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    out({"study": args.study, "created": True, "base_copied": copied, "note": path})


def add_games(args, search):
    _, fields, _ = read_study(args)
    color = get(fields, "color")
    if search.get("fen") and search["fen"] != get(fields, "fen"):
        fail(f"this search is for {search['fen']!r}, the study is for {get(fields, 'fen')!r}")
    have = {get(f, "lichess_id") for _, f, _ in game_notes(study_dir(args))}
    added, skipped = [], 0
    for game in search.get("games", []):
        if game["id"] in have:
            skipped += 1
            continue
        other = "black" if color == "white" else "white"
        text = fill("master-game.md", {
            "lichess_id": game["id"], "study": args.study, "color": color,
            "color_name": color.capitalize(),
            "player": game[color], "player_rating": game.get(f"{color}_rating"),
            "opponent": game[other], "opponent_rating": game.get(f"{other}_rating"),
            "white": game["white"], "white_rating": game.get("white_rating"),
            "black": game["black"], "black_rating": game.get("black_rating"),
            "white_surname": surname(game["white"]), "black_surname": surname(game["black"]),
            "year": game.get("year"), "month": game.get("month") or "",
            "result": game["result"], "score": score(game["result"], color),
            "at_position": game.get("at_position", True), "today": today(),
        })
        name = game_file(game)
        with open(os.path.join(study_dir(args), name), "w", encoding="utf-8") as f:
            f.write(text)
        have.add(game["id"])
        added.append(name)
    result = {"added": len(added), "skipped_existing": skipped}
    listed = {g["id"] for g in search.get("games", [])}
    if search.get("complete") and search.get("games_matching") == len(listed):
        # the search listed every game that matches: notes outside it no longer match the filters
        result["not_in_search"] = sorted(
            os.path.basename(p) for p, f, _ in game_notes(study_dir(args))
            if get(f, "lichess_id") not in listed)
    return {**result, **update_counts(args, search)}


def cmd_add(args):
    read_study(args)
    try:
        search = json.load(sys.stdin)
    except ValueError as e:
        fail(f"stdin is not JSON (the search_master_games result): {e}")
    out(add_games(args, search.get("structuredContent", search)))


def cmd_search(args):
    _, fields, _ = read_study(args)
    arguments = {"fen": get(fields, "fen"), "color": get(fields, "color"), "max_games": 200}
    for key in ("min_rating", "max_rating", "since", "until", "top_players", "min_games"):
        if get(fields, key) is not None:
            arguments[key] = get(fields, key)
    if get(fields, "players"):
        arguments["players"] = get(fields, "players")
    mcp = Mcp(args.server)
    for calls in range(1, 21):
        search = mcp.call("search_master_games", arguments)
        if not search.get("found"):
            fail(f"search_master_games: {search.get('reason')}", 2)
        if search.get("complete"):
            break
    summary = add_games(args, search)
    out({"calls": calls, "complete": search.get("complete"), "games_matching": search.get("games_matching"),
         "games_unconfirmed": search.get("games_unconfirmed"), "players": search.get("players"),
         **summary})


def pending(args):
    games = [(p, f, b) for p, f, b in game_notes(study_dir(args)) if get(f, "downloaded") is not True]
    games.sort(key=lambda g: (get(g[1], "year") or 0, get(g[1], "player") or ""))
    return games[: args.limit] if args.limit else games


def cmd_pending(args):
    read_study(args)
    out([{"id": get(f, "lichess_id"), "note": os.path.basename(p)} for p, f, _ in pending(args)])


def pgn_headers(pgn):
    return dict(re.findall(r'^\[(\w+) "([^"]*)"\]', pgn, re.M))


def store_pgn(path, fields, body, pgn, at_position=None):
    headers = pgn_headers(pgn)
    put(fields, "downloaded", True)
    put(fields, "event", headers.get("Event", ""))
    put(fields, "date", headers.get("Date", ""))
    if at_position is not None:
        put(fields, "at_position", bool(at_position))
    block = "<!-- pgn:start -->\n```pgn\n" + pgn.strip() + "\n```\n<!-- pgn:end -->"
    if PGN_BLOCK.search(body):
        body = PGN_BLOCK.sub(lambda _m: block, body, count=1)
    else:
        body = body.rstrip("\n") + "\n\n## Game\n" + block + "\n"
    write_note(path, fields, body)


def store_item(notes, item):
    """Write one fetch_master_games game into its note. Returns an error text or None."""
    path, fields, body = notes[item["id"]]
    if item.get("error"):
        return item["error"]
    if item.get("at_position") is not None:
        put(fields, "at_position", bool(item["at_position"]))
    for key in ("event", "date"):
        if item.get(key):
            put(fields, key, item[key])
    if item.get("pgn"):
        store_pgn(path, fields, body, item["pgn"])
    else:
        write_note(path, fields, body)
    return None


def store_games(args, games):
    notes = {get(f, "lichess_id"): (p, f, b) for p, f, b in game_notes(study_dir(args))}
    stored, unknown, errors = [], [], []
    for item in games:
        if item.get("id") not in notes:
            unknown.append(item.get("id"))
            continue
        error = store_item(notes, item)
        if error:
            errors.append({"id": item["id"], "error": error})
        else:
            stored.append(item["id"])
    return stored, unknown, errors


def cmd_store(args):
    read_study(args)
    try:
        items = json.load(sys.stdin)
    except ValueError as e:
        fail(f"stdin is not JSON (fetch_master_games result or a list of {{id, pgn}}): {e}")
    if isinstance(items, dict):
        items = items.get("structuredContent", items).get("games", [])
    stored, unknown, errors = store_games(args, items)
    out({"stored": len(stored), "unknown": unknown, "errors": errors, **update_counts(args)})


def run_fetch(args, ids, include_pgn):
    """fetch_master_games over `ids` in batches; stores every result."""
    _, fields, _ = read_study(args)
    mcp = Mcp(args.server)
    stored, errors, not_at_position = [], [], []
    for start in range(0, len(ids), BATCH):
        result = mcp.call("fetch_master_games", {
            "ids": ids[start:start + BATCH], "fen": get(fields, "fen"), "include_pgn": include_pgn})
        if not result.get("found"):
            fail(f"fetch_master_games: {result.get('reason')}", 2)
        done, _unknown, failed = store_games(args, result.get("games", []))
        stored += done
        errors += failed
        not_at_position += [g["id"] for g in result.get("games", []) if g.get("at_position") is False]
    return {"stored": len(stored), "errors": errors, "not_at_position": not_at_position}


def cmd_fetch(args):
    read_study(args)
    ids = [get(f, "lichess_id") for _, f, _ in pending(args)]
    if not ids:
        return out({"stored": 0, "message": "every game is downloaded", **update_counts(args)})
    result = run_fetch(args, ids, include_pgn=True)
    out({**result, "still_pending": len(pending(argparse.Namespace(**{**vars(args), "limit": None}))),
         **update_counts(args)})


# ------------------------------------------------------------------ count: the evidence for an idea
ROUTE = re.compile(r"([KQRBN]?)([a-h][1-8])((?:-[a-h][1-8])+)")
MOVE = re.compile(r"([KQRBN]?)([a-h][1-8])")
TRAIL = 4  # moves of the idea's piece shown after the idea
MIN_TOKEN_GAMES = 3
MAX_TOKENS = 40
COMMON = 0.9  # a token in more of the games tells nothing
PGN_CODE = re.compile(r"```pgn\n(.*?)```", re.S)


def load_chess():
    try:
        import chess
        import chess.pgn
    except ImportError:
        print("python-chess is not installed: run `pip install chess`", file=sys.stderr)
        sys.exit(3)
    return chess


class Idea:
    """A route ("Nb1-d2-f1-g3", "f7-f5"), a move ("Nf5") or castling ("O-O"), played by `color`."""

    def __init__(self, text, chess):
        self.text = text.strip()
        self.chess = chess
        types = {"": chess.PAWN, "N": chess.KNIGHT, "B": chess.BISHOP, "R": chess.ROOK,
                 "Q": chess.QUEEN, "K": chess.KING}
        route, move = ROUTE.fullmatch(self.text), MOVE.fullmatch(self.text)
        if self.text in ("O-O", "O-O-O"):
            self.kind, self.piece, self.squares = "castle", chess.KING, []
        elif route:
            self.kind, self.piece = "route", types[route.group(1)]
            self.squares = [chess.parse_square(s) for s in
                            [route.group(2)] + route.group(3).lstrip("-").split("-")]
        elif move:
            self.kind, self.piece = "move", types[move.group(1)]
            self.squares = [chess.parse_square(move.group(2))]
        else:
            fail(f"idea {text!r}: write a route (Nb1-d2-f1-g3, f7-f5), a move (Nf5) or O-O / O-O-O")

    def matches(self, board, move):
        """Whether `move` (by the side to move on `board`) is this idea's (first) move."""
        if self.kind == "castle":
            return board.is_castling(move) and board.is_kingside_castling(move) == (self.text == "O-O")
        piece = board.piece_at(move.from_square)
        if piece is None or piece.piece_type != self.piece or board.is_castling(move):
            return False
        if self.kind == "move":
            return move.to_square == self.squares[0]
        return move.from_square == self.squares[0] and move.to_square == self.squares[1]

    def chance(self, board):
        """Whether the side to move can start the idea now (for a route: the first move is legal
        and the later squares are empty)."""
        if not any(self.matches(board, m) for m in board.legal_moves):
            return False
        return all(board.piece_at(sq) is None for sq in self.squares[2:])


def move_label(board, move):
    n = board.fullmove_number
    return f"{n}.{board.san(move)}" if board.turn else f"{n}...{board.san(move)}"


def setup_tokens(board, color, chess):
    """The set-up on `board`: pieces and pawns off their first squares, and castling, for the
    opponent of `color` (plain) and for `color` itself ("my ...")."""
    letters = {chess.KNIGHT: "N", chess.BISHOP: "B", chess.ROOK: "R", chess.QUEEN: "Q"}
    homes = {chess.KNIGHT: "bg", chess.BISHOP: "cf", chess.ROOK: "ah", chess.QUEEN: "d"}
    tokens = []
    for side, prefix in ((not color, ""), (color, "my ")):
        first_rank = 0 if side == chess.WHITE else 7
        pawn_rank = 1 if side == chess.WHITE else 6
        for sq, piece in sorted(board.piece_map().items()):
            if piece.color != side:
                continue
            name, rank, file = chess.square_name(sq), chess.square_rank(sq), chess.square_name(sq)[0]
            if piece.piece_type == chess.PAWN and rank != pawn_rank:
                tokens.append(prefix + name)
            elif piece.piece_type in letters and not (rank == first_rank and file in homes[piece.piece_type]):
                tokens.append(prefix + letters[piece.piece_type] + name)
        king = chess.square_name(board.king(side))
        if king[1] == str(first_rank + 1) and king[0] in "gh":
            tokens.append(prefix + "O-O")
        elif king[1] == str(first_rank + 1) and king[0] in "abc":
            tokens.append(prefix + "O-O-O")
    return tokens


def same_position(board, fen):
    return board.fen().split()[:3] == fen.split()[:3]


def follow(board, moves, start, idea, chess):
    """The idea's piece from `start` (its first move) on: [(label, to_square, taken)]."""
    trail, square = [], None
    for i in range(start, len(moves)):
        move, mover = moves[i], board.turn
        if i == start:
            square = move.to_square
            trail.append((move_label(board, move), move.to_square, False))
        elif square is not None and mover == board.color_at(square) and move.from_square == square:
            trail.append((move_label(board, move), move.to_square, False))
            square = move.to_square
            if board.is_castling(move):
                square = None
        elif square is not None and move.to_square == square:
            trail.append((move_label(board, move) + " (taken)", move.to_square, True))
            square = None
        board.push(move)
        if square is None or len(trail) > len(idea.squares) + TRAIL:
            break
    return trail


def attempt(game, moves, ply, idea, chess):
    """Status and trail of the idea started at `ply`: full / partial for a route, else played."""
    board = game.board()
    for move in moves[:ply]:
        board.push(move)
    trail = follow(board, moves, ply, idea, chess)
    if idea.kind != "route":
        return "played", [trail[0][0]], [t[0] for t in trail[1:TRAIL + 1]]
    steps = idea.squares[1:]
    full = len(trail) >= len(steps) and all(
        not trail[k][2] and trail[k][1] == steps[k] for k in range(len(steps)))
    done = trail[:len(steps)] if full else trail[:1]
    after = trail[len(steps):] if full else trail[1:]
    return ("full" if full else "partial"), [t[0] for t in done], [t[0] for t in after[:TRAIL]]


def evidence(game, idea, fen, color, chess):
    """One game: None when it never reached the study position, else the first chance, whether
    and when the idea was played, and the set-up at the chance."""
    moves = list(game.mainline_moves())
    board = game.board()
    at = 0 if same_position(board, fen) else None
    chance = played = None
    for ply, move in enumerate(moves):
        if at is not None and board.turn == color:
            if chance is None and idea.chance(board):
                chance = (ply, board.fullmove_number, board.fen(), setup_tokens(board, color, chess))
            if idea.matches(board, move):
                if chance is None:  # played although a later square was taken
                    chance = (ply, board.fullmove_number, board.fen(), setup_tokens(board, color, chess))
                status, steps, trail = attempt(game, moves, ply, idea, chess)
                if played is None or (status == "full" and played["status"] != "full"):
                    played = {"status": status, "move": board.fullmove_number,
                              "label": move_label(board, move), "steps": steps,
                              "fen": board.fen(), "trail": trail,
                              "tokens": setup_tokens(board, color, chess)}
                if status != "partial":
                    break
        board.push(move)
        if at is None and same_position(board, fen):
            at = ply + 1
    if at is None:
        return None
    return {"chance": chance, "played": played}


def average(scores):
    return round(sum(scores) / len(scores), 2) if scores else None


def bucket(rows):
    return {"games": len(rows), "score": average([r["score"] for r in rows])}


def group_summary(rows, by):
    """Games, and per bucket the number of games and the average score of the studied side:
    played early (by move `by`, or at any time without it), played later, only started (a
    route whose piece went elsewhere after the first move: not the idea), not played."""
    played = [r for r in rows if r["status"] in ("full", "played")]
    early = [r for r in played if by is None or r["move"] <= by]
    return {"games": len(rows), "early": bucket(early),
            "late": bucket([r for r in played if r not in early]),
            "partial": bucket([r for r in rows if r["status"] == "partial"]),
            "none": bucket([r for r in rows if r["status"] == "none"])}


def cmd_count(args):
    chess = load_chess()
    _, fields, _ = read_study(args)
    fen, color_name = get(fields, "fen"), get(fields, "color")
    color = chess.WHITE if color_name == "white" else chess.BLACK
    idea = Idea(args.idea, chess)
    setup = [s[3:] if s.startswith("no ") else s for s in (args.setup or [])]
    rows, not_downloaded, not_at, no_chance = [], 0, [], []
    for path, f, body in game_notes(study_dir(args)):
        m = PGN_CODE.search(body)
        if not m:
            not_downloaded += 1
            continue
        game = chess.pgn.read_game(io.StringIO(m.group(1)))
        note = os.path.basename(path)
        if game is None:
            not_at.append(note)
            continue
        found = evidence(game, idea, fen, color, chess)
        if found is None:
            not_at.append(note)
            continue
        if found["chance"] is None:
            no_chance.append(note)
            continue
        _, number, chance_fen, tokens = found["chance"]
        played = found["played"] or {}
        if args.at == "move" and played:
            tokens = played["tokens"]
        rows.append({
            "note": note, "white": game.headers.get("White"), "black": game.headers.get("Black"),
            "year": get(f, "year"), "result": game.headers.get("Result"),
            "score": score(game.headers.get("Result"), color_name),
            "chance_move": number, "chance_fen": chance_fen,
            "status": played.get("status", "none"), "move": played.get("move"),
            "first_move": played.get("label"), "steps": played.get("steps", []),
            "fen_before": played.get("fen"), "trail": played.get("trail", []),
            "setup": " ".join(t for t in tokens if not t.startswith("my ")),
            "my_setup": " ".join(t[3:] for t in tokens if t.startswith("my ")),
            "_tokens": set(tokens)})

    groups = {}
    for r in rows:
        key = ", ".join(s if s in r["_tokens"] else "no " + s for s in setup) or "all games"
        groups.setdefault(key, []).append(r)
    counts = {}
    for r in rows:
        for t in r["_tokens"]:
            counts.setdefault(t, []).append(r)
    tokens = sorted(({"token": t, **group_summary(rs, args.by)} for t, rs in counts.items()
                     if MIN_TOKEN_GAMES <= len(rs) <= COMMON * len(rows)), key=lambda x: (-x["games"], x["token"]))
    for r in rows:
        del r["_tokens"]
    out({"study": args.study, "idea": idea.text, "color": color_name, "early_by": args.by,
         "setup_at": args.at,
         "not_downloaded": not_downloaded, "not_at_position": not_at, "no_chance": no_chance,
         "chances": len(rows), **group_summary(rows, args.by),
         "groups": [{"setup": k, **group_summary(rs, args.by), "games_list": rs}
                    for k, rs in sorted(groups.items(), key=lambda kv: -len(kv[1]))],
         "tokens": tokens[:MAX_TOKENS],
         **({"warning": chance_warning(idea, fen, color_name)} if not rows and no_chance else {})})


def guide_path(args):
    return os.path.join(study_dir(args), args.study + " - guide.md")


def cmd_guide(args):
    _, fields, _ = read_study(args)
    path = guide_path(args)
    if os.path.exists(path):
        return out({"study": args.study, "created": False, "note": path})
    ideas = get(fields, "ideas") or []
    color = get(fields, "color")
    text = fill("master-guide.md", {
        "study": args.study, "opening": get(fields, "opening") or "", "fen": get(fields, "fen"),
        "color": color, "color_name": color.capitalize(), "ideas": ideas, "today": today()})
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    out({"study": args.study, "created": True, "note": path})


FILTERS = ("players", "min_rating", "max_rating", "since", "until", "top_players", "min_games")


def number_or_none(text):
    if text.strip().lower() == "none":
        return None
    try:
        return int(text)
    except ValueError:
        fail(f"{text!r} is not a number (or none, to clear the filter)")


def cmd_filters(args):
    """Change the study's search filters. The next `search` uses them: it adds the games that
    now match and lists the notes that no longer match (they are kept)."""
    path, fields, body = read_study(args)
    changed = {}
    if args.no_players or args.player:
        changed["players"] = [] if args.no_players else args.player
    for key in FILTERS[1:]:
        value = getattr(args, key)
        if value is not None:
            changed[key] = number_or_none(value)
    if not changed and not args.idea:
        fail("no filter given: pass --min-rating N, --top-players none, --player NAME, --idea TEXT, ...")
    for key, value in changed.items():
        put(fields, key, value)
    if args.idea:
        check_ideas(args.idea, get(fields, "fen"), get(fields, "color"))
        put(fields, "ideas", args.idea)
        body = replace_ideas_list(body, args.idea)
        set_guide_ideas(args, args.idea)
    if changed:
        put(fields, "search_complete", False)
    put(fields, "updated", today())
    write_note(path, fields, body)
    result = {"study": args.study, "changed": changed, **{k: get(fields, k) for k in FILTERS}}
    if args.idea:
        result["ideas"] = args.idea
    if changed:
        result["next"] = "run search: it adds the games that now match and lists those that no longer do"
    out(result)


def replace_ideas_list(body, ideas):
    """The study note's "## Key ideas" list, replaced by `ideas`."""
    lines = "\n".join(f"- {i}" for i in ideas)
    new, n = re.subn(r"(## Key ideas\n)(?:- .*\n)+", lambda m: m.group(1) + lines + "\n", body, count=1)
    return new if n else body


def set_guide_ideas(args, ideas):
    """Keep the guide note's `ideas` field in step (its text below the marker is the coach's)."""
    path = guide_path(args)
    if os.path.exists(path):
        fields, body = read_note(path)
        put(fields, "ideas", ideas)
        write_note(path, fields, body)


def cmd_status(args):
    studies = [args.study] if args.study else sorted(
        d for d in os.listdir(args.dir) if os.path.isfile(os.path.join(args.dir, d, d + ".md"))
    ) if os.path.isdir(args.dir) else []
    result = []
    for s in studies:
        a = argparse.Namespace(**{**vars(args), "study": s})
        _, fields, _ = read_study(a)
        keys = ("fen", "color", "ideas", *FILTERS, "games_total", "games_listed",
                "games_downloaded", "search_complete", "updated")
        result.append({"study": s, **{k: get(fields, k) for k in keys}})
    out(result)


def main(argv):
    p = argparse.ArgumentParser(prog="masterbase.py")
    p.add_argument("--dir", required=True, help="the Master_Games folder")
    p.add_argument("--server", action="append", help="chess-engine MCP server, HOST:PORT or URL")
    sub = p.add_subparsers(dest="cmd", required=True)

    i = sub.add_parser("init")
    i.add_argument("--study", required=True)
    i.add_argument("--fen", required=True)
    i.add_argument("--color", required=True, choices=("white", "black"))
    i.add_argument("--opening")
    i.add_argument("--player", action="append")
    i.add_argument("--idea", action="append")
    for name in ("--min-rating", "--max-rating", "--since", "--until", "--top-players", "--min-games"):
        i.add_argument(name, type=int)

    for name in ("add", "store", "search"):
        sub.add_parser(name).add_argument("--study", required=True)
    for name in ("pending", "fetch"):
        c = sub.add_parser(name)
        c.add_argument("--study", required=True)
        c.add_argument("--limit", type=int, default=BATCH)
    c = sub.add_parser("count")
    c.add_argument("--study", required=True)
    c.add_argument("--idea", required=True)
    c.add_argument("--setup", action="append")
    c.add_argument("--by", type=int, help="played by this move counts as early")
    c.add_argument("--at", choices=("chance", "move"), default="chance",
                   help="read the set-up at the first chance (default) or, in the games where "
                        "the idea was played, at its first move")
    sub.add_parser("guide").add_argument("--study", required=True)
    sub.add_parser("status").add_argument("--study")
    c = sub.add_parser("filters")
    c.add_argument("--study", required=True)
    c.add_argument("--player", action="append", help="replaces the list of players")
    c.add_argument("--no-players", action="store_true", help="clear the list of players")
    c.add_argument("--idea", action="append", help="replaces the list of key ideas (no new search)")
    for name in ("--min-rating", "--max-rating", "--since", "--until", "--top-players", "--min-games"):
        c.add_argument(name, help="a number, or none to clear it")

    args = p.parse_args(argv)
    {"init": cmd_init, "add": cmd_add, "search": cmd_search, "pending": cmd_pending,
     "fetch": cmd_fetch, "count": cmd_count, "filters": cmd_filters, "guide": cmd_guide, "store": cmd_store,
     "status": cmd_status}[args.cmd](args)


if __name__ == "__main__":
    main(sys.argv[1:])
