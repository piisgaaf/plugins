# 1.  F40 — Learn from Master Games

## 1.1.  User question

> "Study the master games in this position: when do they play Nb1-d2-f1-g3?"
> "When should I play ...f5 in the King's Indian, and when not?"
> "Which specialists play this line as Black, and what do they do?"
> "Learn this opening from the masters, 2500+."
> "Go on with my master games study." / "Download the rest of the games."
> "In this position, describe the main ideas, when to use them and when not: f2-f4-f5, e4-e5, a2-a4 followed by Nb1-a3." (without "master games": arrives here when the user chooses the master games in "Ideas and when to play them", [SKILL.md §1.5](../SKILL.md#15--workflow-entrypoint))

## 1.2.  Capability unlocked

The user learns an opening's **key ideas** and how to recognise **when to play them**, from the games of the masters who play it. The result is a **guide** per study: for each idea, what it does, the signs to play it and the signs not to (with what to play instead), what the engine says, the key games and how sure we are; with several ideas, a table of **when to play which**. The masters' games and the engine only **verify** the rules: the guide is not a list of which game played what.

The **summary** goes where the user looks for an opening's explanations: the opening card ([F36](f36-opening-notebook.md)), in a "Which plan when" section under "My plan", linked to the guide. The **details** (engine checks, key games, how sure we are) stay in the guide, as the evidence behind the card.

The games come from the Lichess masters database: the games that reached a position, for one colour, filtered by rating (both players), players and years, optionally only the **specialists** (the players with the most games in the line). Each game is a note with its PGN, shown in an Obsidian Base; the folder is the record of progress, so a study can be continued in a later session.

## 1.3.  Validation

A correct implementation demonstrates:

- The study's position is checked (`fen_to_board`) and named (`identify_opening`) before the search; the user agrees the colour, level, specialists and key ideas, each named from that position (pawn routes from where the pawn stands)
- Every write to a study or game note goes through `scripts/masterbase.py`; the guide note is created by the script and written below its marker
- All games are downloaded before an idea is counted; games that did not really reach the position (`at_position: false`) are left out of the counts
- Each idea starts with a rule in board terms, and the rule is checked with `count` and with the engine at two moments (the decision, and once the pieces are committed)
- Every count and every claim about a game in the guide matches `count`'s output or the game's PGN; groups of fewer than five games are called small
- Game links appear only under "Key games", as Markdown links to the game notes
- The summary ("Which plan when": table, questions at the board, one or two lines per idea, link to the guide) goes in the opening card under "My plan", only after the user's yes; without a card, F36 is offered first; the guide links back to the card
- No centipawns in the guide or the answer
- Changed filters keep the games already in the study; notes that no longer match are listed, never deleted by the coach
- Without a working folder nothing is written to disk that is meant to last, and the guide is given in the chat

---

## 1.4.  Where the files live

All paths are relative to the **working folder** ([SKILL.md §1.7.1](../SKILL.md#171--working-folder-decide-once-per-conversation)). `D` below is `<working folder>/Openings/Master_Games`.

```
Openings/
  Master_Games/
    Master_Games.base                                   ← overview of all studies (created once)
    Ruy Lopez, Closed (White)/
      Ruy Lopez, Closed (White).md                      ← the study: position, colour, filters, ideas
      Ruy Lopez, Closed (White) - guide.md              ← the guide (written by the coach)
      1987 Karpov - Kasparov (abc123de).md              ← one note per game, with its PGN
      …
```

**Study name:** `<opening> (<Colour>)`, e.g. `Ruy Lopez, Closed (White)`; add a short suffix when the position is a later one (`King's Indian, Classical, 9.Ne1 (Black)`).

Templates are in this skill's `templates/` folder: [master-study.md](../templates/master-study.md), [master-game.md](../templates/master-game.md), [master-guide.md](../templates/master-guide.md) and [Master_Games.base](../templates/Master_Games.base). The script fills them; never write these notes by hand. The summary goes in the opening card (`Openings/White/` or `Openings/Black/`, [F36](f36-opening-notebook.md)), not here: see Step 5.6. You only write below the `<!-- coach notes ... -->` line of a game note, the `<!-- notes ... -->` line of the study note, and the `<!-- guide ... -->` line of the guide.

## 1.5.  Tools used

| Tool | When |
|---|---|
| [scripts/masterbase.py](../scripts/masterbase.py) | Every step. Run it as `python3 -I <skill-folder>/scripts/masterbase.py --dir "D" <command> ...` with its absolute path (`<skill-folder>` is the folder that contains `SKILL.md`). Output is JSON. Exit code 2: no server answered or a tool failed (see the fallback in Step 4); exit code 3: python-chess is missing (`pip install chess`, then retry) |
| `fen_to_board`, `identify_opening` | Step 1: check and name the position. `fen_to_board` also before reasoning about any position in Step 5 |
| Show the board as an **SVG image** ([show-board.md](../rendering/show-board.md)) | Step 1: the study's position, from the studied side |
| `search_master_games`, `fetch_master_games` | Called by the script (`search`, `fetch`). Call them yourself only in the fallback (Step 4) |
| `compare_moves` | Step 5.3: the idea's first move against the main alternatives, depth 22, one call per position |
| `get_variation` | Step 5.3: the refutation of an idea the masters avoided |

**Lichess only through the chess-engine server.** The script talks to the chess-engine MCP server (the hosts in the plugin's connector settings), which talks to Lichess; never fetch Lichess yourself (`curl`, Python, a web fetch).

---

## 1.6.  Workflow

### 1.6.1.  Step 1 — Set up the study (new study only)

For an existing study, `masterbase.py --dir D status --study S` gives its position, colour, filters, ideas and counts: continue from the first step not done (`search_complete`, `games_downloaded`). `status` without `--study` lists the studies.

Agree with the user, in one short exchange:
- **Position:** a FEN, or the moves to it. Check it with `fen_to_board`, name it with `identify_opening`, and show the board as an **SVG image** ([show-board.md](../rendering/show-board.md)).
- **Colour** studied (`white`/`black`).
- **Players and level:** a list of players, and/or a rating floor. Default: `min_rating` 2500, which applies to **both** players: the opening played at that level, against that level.
- **Specialists:** `top_players` (default 5) = the players of that colour with the most games; `min_games` (default 3).
- **Years** (optional).
- **Key ideas:** the plans the user wants to understand, in their words (e.g. "the knight manoeuvre Nb1-d2-f1-g3" in a Ruy Lopez, "the minority attack b4-b5" in the Queen's Gambit Exchange, "the ...f5 break" in a King's Indian). If the user has an opening card for this position ([F36](f36-opening-notebook.md), `Openings/White/` or `Openings/Black/`), read it: its plans and "(to check)" points are the starting rules.

```
masterbase.py --dir D init --study S --fen FEN --color C --opening "<identify_opening name>" \
  [--player NAME ...] [--min-rating N] [--max-rating N] [--since Y] [--until Y] \
  [--top-players N] [--min-games N] --idea "<idea>" [--idea "<idea>" ...]
```

**Name each idea from this position.** Check it against the board before `init`: a pawn route starts where the pawn stands now (`f3-f4-f5` when White's f-pawn is already on f3, not `f2-f4-f5`). A piece route may start on a square the piece only reaches later (`Nd7-f8-g6` while the knight is still on b8). `init` refuses a pawn route from the starting rank when that pawn is not there, and suggests the corrected name: agree it with the user and run `init` again. To rename an idea in an existing study: `masterbase.py --dir D filters --study S --idea "<idea>" [--idea ...]` (it replaces the whole list and needs no new search).

### 1.6.2.  Step 2 — Search

```
masterbase.py --dir D search --study S
```

calls `search_master_games` with the study's filters (repeating while it is not complete; a popular opening takes a minute or two) and makes one note per new game. Tell the user briefly: total games at the position, how many match, and the specialists (`players`: name, games, score). `games_unconfirmed` games were found only a few moves later and may come from another move order: say so when there are any.

**Too few games** (fewer than about 20 matching): for a rare position the specialists filter can leave only a handful. Agree with the user to drop it or lower the rating floor, before downloading:

```
masterbase.py --dir D filters --study S --top-players none [--min-rating 2400]
masterbase.py --dir D search --study S
```

`filters` changes only the filters named (`none` clears one; `--player` replaces the list, `--no-players` clears it; `--idea` replaces the key ideas). The next `search` adds the games that now match. When the filters got narrower, it lists in `not_in_search` the notes that no longer match: they are kept, and `count` still reads them. Tell the user; deleting them is up to the user.

### 1.6.3.  Step 3 — Download

```
masterbase.py --dir D fetch --study S [--limit 25]
```

downloads the next games through `fetch_master_games` (the PGN, and `at_position`: did the game really reach the study's position) into the notes, and prints `still_pending`. Repeat until nothing is pending: the counts only use downloaded games. A later session continues the same way.

### 1.6.4.  Step 4 — Fallback when the script cannot reach the server

When `search` or `fetch` exits with code 2 and says no server answered (in Cowork the code sandbox often cannot reach the server), call the tools yourself and pass each **whole** result to the script on stdin:

- `search_master_games` with the study's `fen`, `color` and filters (`status` shows them) and `max_games: 200`; while the reply says `complete: false`, call it again with the same arguments. Then `masterbase.py --dir D add --study S` with the last result on stdin.
- `fetch_master_games` with at most 25 ids from `masterbase.py --dir D pending --study S --limit 25`, the study's `fen` and `include_pgn: true`. Then `masterbase.py --dir D store --study S` with the result on stdin. Repeat for the next 25.

```
masterbase.py --dir D add --study S <<'JSON'
{...the search_master_games result...}
JSON
```

This passes every game through the conversation: tell the user it takes longer, and offer to download in batches.

### 1.6.5.  Step 5 — The guide, one idea at a time

`masterbase.py --dir D guide --study S` creates `<study> - guide.md` from [master-guide.md](../templates/master-guide.md) (once; it never overwrites). The layout to follow is in the comment at the top of that note. Work through the ideas one at a time, and show the user each idea's entry before going on to the next.

#### 5.1  State the rule

Before counting, write the rule you will test, in board terms: what must be true for the idea to work. E.g. "Nb1-d2-f1-g3 once the rook has left f1 and d4 is not under attack, so the knight reaches g3 in time to support f5", or "...f5 once the opponent has castled on that side and the f-pawn is not blocked by a knight". Start from the user's card, the user's words and general chess knowledge; say which.

#### 5.2  Check it against the masters

```
masterbase.py --dir D count --study S --idea IDEA [--setup TOKEN ...] [--by N] [--at chance|move]
```

- `--idea`: a route `Nb1-d2-f1-g3` (one piece, move after move), a move `Nf5` (a knight arriving on f5), or `O-O`. Always the studied side's idea. Write a **pawn break as a route** (`f7-f5`, `b2-b4`): the move `f5` also counts a pawn recapturing on f5. A route misses a pawn that went in two steps (`b7-b6`, later `b6-b5`): check the PGNs when that matters.
- **A `warning`** ("no game had a chance to play …") means the idea is probably named from the wrong square, or never possible here: check its name against the position (the warning lists where that piece or pawn stands), agree a corrected name with the user, rename it with `filters --idea` and count again. Never write "never played" from a count with this warning.
- For every downloaded game it finds the studied side's **first chance** to play the idea (the first move is legal, the later squares of a route are empty), and reports the set-up there.
- `--setup`: the set-up signs the rule names, as tokens: the opponent's `Bd3`, `g3`, `O-O`, the studied side's own `my O-O`, `my g6` (a piece or pawn standing on that square); `no g3` for the absence. Games are grouped by which signs were there. Start without `--setup`: the `tokens` list shows which signs go with the idea being played (compare `early` with `none`), and may show signs you did not think of.
- `--by N`: played by move N counts as early; later goes in `late`.
- Per group: `early`, `late`, `partial` and `none`, each with the number of games and the studied side's average score. `games_list` gives per game the first move of the idea, the set-up at the chance (`setup`, `my_setup`), the `chance_fen`, the idea's `steps` with `fen_before` (the position before its first move) and the `trail` (where the piece went next: did it find its target?). For a route only the full route counts as played; `partial` means the piece went elsewhere after the first move, which is usually not the idea.
- The set-up is the one at the **first chance**: a bishop that came to d3 a move later is not in it. When the idea starts with an ordinary move that is possible long before it means anything (a knight's first step to its usual square, a pawn break), add `--at move`: the games that played it are then grouped by the set-up at its first move (the others keep the set-up at their first chance). Run both when in doubt. Read the games of a group (their notes) before drawing a conclusion from a count.
- **Small numbers:** with fewer than five games in a group, say so, and look at who played: one player's taste, or stronger opposition, can make a difference look like a rule.
- **A plan with several parts** (a knight route plus a pawn break): count each part as its own idea and put the results side by side per game (same `note`). Compare competing plans in the same set-up: that comparison is what "When to play which idea" needs.
- **A move played in nearly every game** (say, in 40 of 47) is no sign of anything: say that it fits every set-up, and do not build a rule on it.
- **An idea the masters never or hardly played** (0 or 1 game): find out why with the engine (`compare_moves`, then `get_variation` on the refutation) and say what the piece did instead (count its other routes). The entry then says when not to play it; "Key games" says none.
- **"X followed by Y"** (a pawn push, then a piece to a square): count both parts; when the masters followed X with something else, the entry is about X and what really follows it.

#### 5.3  Check it with the engine

Take two or three positions on either side of the rule (a group where it says yes, one where it says no; the `chance_fen` of a key game) and run `compare_moves` with the idea's first move and the main alternatives, depth 22. Check a position with `fen_to_board` before reasoning about it; candidates must be legal there. Test two moments: the **decision** (which plan to start) and a few moves later, once the pieces are **committed** (is switching to the other plan now worse?). When the difference lies in the opponent's answer, compare the opponent's replies after the idea's first move too. Describe the result in words or pawns, never in centipawns.

#### 5.4  Write the entry

Fill the idea's section in the guide, as in the template: the idea, signs to play it, signs not to (with what to play instead), what the engine says, **key games** (the only place with game links: Markdown links to the game notes, `[open game](<note file name.md>)`), and how sure we are (confirmed by games and engine / supported by the games / to check). Counts stay short ("3½ out of 5"); never list games outside "Key games". Check every count and every claim about a game against `count`'s output or the game's PGN before writing it.

#### 5.5  When to play which idea

Once two or more ideas have entries, fill "When to play which idea" at the top: a table from the situation (the opponent's set-up, or the position itself when the first decision is the studied side's own move) to the idea, with a short count, and three to five questions at the board in the order to ask them.

#### 5.6  The summary in the opening card

The user reads an opening's explanations in its card ([F36](f36-opening-notebook.md), listed in `Openings.base`), so the summary goes there; the guide keeps the details.

1. **Find the card** for the study's position, in the folder of the studied side (`Openings/White/` or `Openings/Black/`), as F36 Step 3 does: by its starting position or a key position, transpositions included.
2. **No card:** offer to make one first: *"There is no opening card for this position yet. Shall I make one (F36), with the summary of this guide in it?"* On yes, follow F36 Steps 1–6, then continue here. On no, the summary stays in the guide only: say so in one line.
3. **Write the section** "### Which plan when" at the end of the card's "My plan", in this layout:
   - one line: what it is based on (e.g. "Based on 17 master games and engine tests."), and that these are guides, not rules;
   - the table "Situation | Main plan | In the games" from the guide's "When to play which idea", with its short counts;
   - "Questions at the board:" with the same numbered questions;
   - per idea one or two bullets: when to play it and when not, with what to play instead; mark a point the guide calls "to check" with "(to check)";
   - last line: `Details, engine checks and key games: [[<study> - guide]]`.

   No engine lines, evaluations, game links or FENs: those stay in the guide. With one idea only, leave out the table and keep the questions and bullets.
4. **Show it first:** show the section and ask *"Add this to your opening card?"*; write only after the user's yes. If the card already has a "Which plan when" section, show what changes (new rows, changed counts, new bullets) and replace the section only after the yes: it is the one part of a card that F40 rewrites. Update "In short" from it as F36 does (Step 5), and the card's `updated`.
5. **Link back:** below the guide's marker, the first line is `Opening card: [[<side folder>/<card name>]]`.
6. Where the guide contradicts a bullet elsewhere in the card (e.g. under "Piece placement and pawn breaks"), say so and leave that bullet as it is: changing it is F36's work, on the user's request.

### 1.6.6.  Without a working folder

Follow [SKILL.md §1.7.3](../SKILL.md#173--without-a-working-folder). With a code sandbox, run the same steps with `D` a temporary directory (`mktemp -d`), using the fallback of Step 4 for the tools, and download one batch of 25 games only; give the guide in the chat instead of a note (no card is written), and say once that the study is not kept. Without code execution, only report the search (Step 2: matching games and the specialists) and say that the guide needs Cowork with a project folder.

---

## 1.7.  Practical notes

- The masters database has no time control: rapid and blitz events are included (the `event` field shows it after download).
- Even complete searches can miss a few games that the explorer only lists at later positions; `games_unconfirmed` games may be transpositions, and `fetch` marks those that never reached the position (`at_position: false`).
- A study can be extended later: new ideas are counted from the same notes (`count` needs no server); new games come from `filters` and `search`.

## 1.8.  Quality checklist

- [ ] The position was checked, named and shown before the search
- [ ] Every note was written by the script; the coach wrote only below the markers
- [ ] All games were downloaded before counting
- [ ] Each idea has a rule, a count, and engine checks at the decision and once committed
- [ ] Every count and claim in the guide was checked against `count` or the PGN; small groups are called small
- [ ] Game links only under "Key games"; no centipawns
- [ ] With two or more ideas: "When to play which idea" is filled
- [ ] The summary is in the opening card's "Which plan when" (written after the user's yes, linked to the guide), or the user declined a card
- [ ] The rest of the opening card was not changed
