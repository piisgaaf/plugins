---
opening: "{{opening name, exactly as identify_opening returns it for the starting position}}"
family: "{{the part of the opening name before the first ':', e.g. Sicilian Defense}}"
eco: {{ECO code, e.g. B90, or — when unknown}}
repertoire: {{white | black — the side the player plays; the card lives in Openings/White/ or Openings/Black/}}
moves: "{{the line from move 1 to the starting position, numbered SAN: 1.e4 c5 2.Nf3 d6 3.d4 cxd4 4.Nxd4 Nf6 5.Nc3 a6 6.Be3 e5}}"
fen: "{{full FEN of the starting position: where this card's plans are set}}"
parent: "{{for a branch card: link to the card it branches from, e.g. [[Black/Sicilian Defense, Najdorf Variation (B90)]]. Leave out the whole line for a top-level card}}"
positions:
{{one entry per key position, in the order they were added; the FEN as a quoted string. An empty list is written as `positions: []`}}
  - "{{full FEN of a key position}}"
tags: [opening-card]
created: {{YYYY-MM-DD}}
updated: {{YYYY-MM-DD}}
---
# {{card name}} ({{White | Black}})

{{for a branch card only: "Branch of [[<side folder>/<parent card name>]]: <the move(s) by which this line leaves the parent's line>"}}

![[{{<hash>.svg of the starting position, from the repertoire side (<hash>-black.svg for Black)}}|400]]

## In short
{{3–5 one-line takeaways: the ideas to remember even when the moves are forgotten. Rewritten on every save from the sections below; never something that is not in them}}
- {{takeaway}}

## Main line
{{the `moves` line, then one sentence on the position it leads to. No side lines, no engine lines}}

## Pawn structure
{{bullets: the typical structure, its weak squares and pawns, which side has more space}}

## My plan
{{bullets, for the repertoire side: where the play is, what to aim for}}

{{only when F40 (master games) wrote it, after the user's yes; otherwise leave out this whole subsection:
### Which plan when
Based on <n> master games and engine tests. These are guides, not rules.

| Situation | Main plan | In the games |
|---|---|---|

Questions at the board:
1. …

- <one or two bullets per idea: when to play it, when not and what instead>

Details, engine checks and key games: [[<study> - guide]]}}

## Opponent's plan
{{bullets, for the other side}}

## Piece placement and pawn breaks
{{bullets: the best squares for the pieces, typical manoeuvres, the pawn breaks for both sides and when they work}}

## Traps and tactical motifs
{{bullets: recurring tactics and traps for both sides, each with the idea in words (a move or two at most)}}

## Common mistakes
{{bullets: what club players typically get wrong here, from the repertoire side first}}

## Branches
{{one line per branch card, in the order they were added: where the opponent's choice changes the plan}}
- {{move(s) that leave this line, e.g. 7.Nf3}} → [[{{side folder}}/{{branch card name}}]]: {{how the plan changes, in one sentence}}

## Key positions
{{one block per key position, in the order they were added:}}
### {{numbered move sequence of the last three plies, e.g. 9.Qd2 Nbd7 10.f3}}
![[{{<hash>.svg — board from the repertoire side}}|400]]

{{1–2 sentences: the idea this position teaches}}

Reached by {{the moves from move 1, numbered SAN}} · added {{YYYY-MM-DD}}

## My notes
