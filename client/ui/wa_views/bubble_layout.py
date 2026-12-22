"""Measuring and placing message bubbles. Arithmetic only: the caller hands in
how wide a text is and how tall a line, so all of it is tested without wx.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache


# ── Lines ────────────────────────────────────────────────────────────────────

def _joins_previous(char: str) -> bool:
    """Whether *char* belongs to the character before it (accent, emoji skin
    tone, variation selector, zero-width joiner)."""
    return (unicodedata.combining(char) != 0 or unicodedata.category(char) in ("Mn", "Me", "Mc")
            or char == "\u200d" or 0x1F3FB <= ord(char) <= 0x1F3FF)


#: Marks kept on one letter. No writing needs as many; a letter with some
#: thousands of them takes Windows seconds to measure and to draw.
MAX_MARKS = 8


@lru_cache(maxsize=256)
def tame(text: str) -> str:
    """*text* as it is drawn: without endless marks on one letter."""
    if text.isascii():
        return text
    out, run = [], 0
    for char in text:
        run = run + 1 if unicodedata.category(char) in ("Mn", "Me", "Mc", "Cf") else 0
        if run <= MAX_MARKS:
            out.append(char)
    return "".join(out)


def _regional(char: str) -> bool:
    return 0x1F1E6 <= ord(char) <= 0x1F1FF


def safe_cut(text: str, cut: int) -> int:
    """The last place at or before *cut* that does not split a character made
    of several code points; *cut* itself when there is none."""
    place = cut
    while 0 < place < len(text):
        if _joins_previous(text[place]) or text[place - 1] == "\u200d":
            place -= 1
            continue
        if _regional(text[place]):          # flags are pairs of these letters
            run = 0
            while place - run - 1 >= 0 and _regional(text[place - run - 1]):
                run += 1
            if run % 2:
                place -= 1
                continue
        return place
    return place if place > 0 else cut


def fitting(text: str, width: int, measure) -> int:
    """How many leading characters of *text* fit in *width* (at least one).
    Never measures more than about twice what fits: measuring the whole of a
    long unbroken text again for each of its lines froze the window."""
    high = 1
    while high < len(text) and measure(text[:high]) <= width:
        high *= 2
    if high >= len(text) and measure(text) <= width:
        return len(text)
    low, high = max(1, high // 2), min(high, len(text))
    while low < high:
        middle = (low + high + 1) // 2
        if measure(text[:middle]) <= width:
            low = middle
        else:
            high = middle - 1
    return max(1, safe_cut(text, low))


def wrap_text(text: str, width: int, measure) -> "list[str]":
    """Greedy word wrap; words longer than a line are broken by characters."""
    space = measure(" ")
    widths = {}
    lines = []
    for paragraph in (text or "").replace("\r\n", "\n").split("\n"):
        line, line_width = [], 0
        for word in paragraph.split(" "):
            word_width = widths.get(word)
            if word_width is None:
                word_width = widths[word] = measure(word) if len(word) <= 200 else width + 1
            if line and line_width + space + word_width <= width:
                line.append(word)
                line_width += space + word_width
                continue
            if line:
                lines.append(" ".join(line))
            while word_width > width and len(word) > 1:
                cut = fitting(word, width, measure)
                if cut == len(word):
                    break
                lines.append(word[:cut])
                word = word[cut:]
                word_width = measure(word) if len(word) <= 200 else width + 1
            line = [word]
            line_width = min(word_width, width) if len(word) > 200 else word_width
        lines.append(" ".join(line))
    return lines


def reads_right_to_left(text: str) -> bool:
    """By the first letter that has a direction, as WhatsApp aligns a text."""
    for char in text or "":
        direction = unicodedata.bidirectional(char)
        if direction in ("R", "AL"):
            return True
        if direction == "L":
            return False
    return False


# ── One bubble ───────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Content:
    """What one row of the conversation shows."""
    kind: str                   # "in", "out" or "pill" (dates, events, notices)
    body: str = ""
    sender: str = ""
    lead: str = ""              # pinned, forwarded
    quote: str = ""
    notes: str = ""             # comments, label, upload
    meta: str = ""              # edited, starred, time
    stage: str = ""
    reactions: str = ""
    chosen: bool = False


@dataclass
class Bubble:
    width: int
    height: int                 # the bubble alone
    total: int                  # with the reactions hanging under it
    #: [(what, [lines], y inside the bubble)], what being a font name
    blocks: list = field(default_factory=list)
    meta: list = field(default_factory=list)    # its lines, at the bottom right


#: Which font each part is written in.
FONT_OF = {"lead": "meta", "sender": "sender", "quote": "meta", "body": "body", "notes": "meta"}


def tick_space(stage: str, line_height: int) -> int:
    """Room for the ticks beside a line of text that high."""
    return int(1.4 * line_height) if stage else 0


def layout_bubble(content: Content, width: int, measure, line_height, unit: int = 4) -> Bubble:
    """Lay *content* out in a conversation *width* wide.

    *measure* is {font name: text -> width}, *line_height* {font name: height}
    and *unit* four pixels at 100 %."""
    pad = 2 * unit
    if content.kind == "pill":
        lines = wrap_text(content.body, max(10 * unit, width - 16 * unit), measure["meta"])
        widest = max(measure["meta"](line) for line in lines)
        height = len(lines) * line_height["meta"] + 3 * unit
        return Bubble(int(widest + 6 * unit), height, height, [("pill", lines, int(1.5 * unit))])

    inner = max(15 * unit, min(int(width * 0.72), 180 * unit) - 2 * pad)
    y, widest, blocks = pad - 1, 0, []
    for what in ("lead", "sender", "quote", "body", "notes"):
        text = getattr(content, what)
        if not text:
            continue
        font = FONT_OF[what]
        inset = 3 * unit if what == "quote" else 0
        lines = wrap_text(text, inner - inset, measure[font])
        blocks.append((what, lines, y))
        widest = max(widest, inset + max(measure[font](line) for line in lines))
        y += len(lines) * line_height[font] + (unit if what == "quote" else 0)
    ticks = tick_space(content.stage, line_height["meta"])
    meta = wrap_text(content.meta, inner - ticks, measure["meta"]) if content.meta or ticks else []
    meta_width = max((measure["meta"](line) for line in meta), default=0) + ticks
    if meta_width:
        # The time goes after the last line when there is room, else below it.
        last = 0
        if blocks and blocks[-1][0] != "quote":
            what, lines, _y = blocks[-1]
            right_to_left = reads_right_to_left(getattr(content, what))
            last = inner if right_to_left else measure[FONT_OF[what]](lines[-1])
        if blocks and len(meta) == 1 and last + 3 * unit + meta_width <= inner:
            widest = max(widest, last + 3 * unit + meta_width)
        else:
            y += len(meta) * line_height["meta"]
            widest = max(widest, meta_width)
    height = int(y + pad - 1)
    hanging = line_height["meta"] + unit if content.reactions else 0
    return Bubble(int(widest + 2 * pad), height, height + hanging, blocks, meta)


def lines_in_view(count: int, top: float, height: int, view: int) -> range:
    """Which of *count* lines, the first one at *top*, are on screen: drawing
    all the lines of a very long message took a second."""
    first = min(count, max(0, int(-top // height)))
    return range(first, max(first, min(count, int((view - top) // height) + 1)))


def bubble_gap(previous_kind: str, kind: str, unit: int = 4) -> int:
    """Space above a row: less between two messages of the same side."""
    return max(1, unit // 2) if previous_kind == kind != "pill" else 2 * unit


# ── Scrolling ────────────────────────────────────────────────────────────────

class RowScroller:
    """Which rows of different heights are on screen, and where.

    It keeps one row (the anchor) and how far above the top it starts, so only
    the rows on screen are ever measured, and nothing moves when a row off
    screen changes its height or one arrives below."""

    def __init__(self, height_of):
        self.height_of = height_of      # index -> pixels, its gap included
        self.count = 0
        self.view = 0
        self.anchor = 0
        self.offset = 0                 # of the anchor's top, 0 or less

    def reset(self, count: int):
        self.count, self.anchor, self.offset = count, 0, 0

    def rows(self) -> "list[tuple[int, int, int]]":
        """[(index, y, height)] of the rows on screen."""
        self._settle()
        out, y, index = [], self.offset, self.anchor
        while index < self.count and y < self.view:
            height = self.height_of(index)
            out.append((index, y, height))
            y += height
            index += 1
        return out

    def _back(self):
        while self.offset > 0 and self.anchor > 0:
            self.anchor -= 1
            self.offset -= self.height_of(self.anchor)
        if self.offset > 0:
            self.offset = 0

    def _settle(self):
        if self.count <= 0:
            self.anchor = self.offset = 0
            return
        if self.anchor >= self.count:
            self.anchor, self.offset = self.count - 1, 0
        self._back()
        while self.anchor < self.count - 1 and self.offset + self.height_of(self.anchor) <= 0:
            self.offset += self.height_of(self.anchor)
            self.anchor += 1
        y, index = self.offset, self.anchor
        while index < self.count and y < self.view:
            y += self.height_of(index)
            index += 1
        if index == self.count and y < self.view:
            self.offset += self.view - y    # no empty space under the last row
            self._back()

    def scroll(self, pixels: int):
        """Move the view down by *pixels* (up when negative)."""
        self.offset -= pixels
        self._settle()

    def at_bottom(self) -> bool:
        rows = self.rows()
        if not rows:
            return True
        index, y, height = rows[-1]
        return index == self.count - 1 and y + height <= self.view + 2

    def to_bottom(self):
        if self.count:
            self.anchor = self.count - 1
            self.offset = self.view - self.height_of(self.anchor)
            self._settle()

    def show(self, index: int, over: "int | None" = None):
        """Bring row *index* into view, moving as little as possible; a row
        taller than the view shows its start. *over* is a height the row
        should also cover when it can: where the native list has that row,
        which is where a screen magnifier looks."""
        if not 0 <= index < self.count or self.view <= 0:
            return
        height = self.height_of(index)
        at = next((y for i, y, _h in self.rows() if i == index), None)
        if height >= self.view:
            wanted = 0
        else:
            low, high = 0, self.view - height
            if over is not None:
                low, high = max(low, min(over - height, high)), min(high, max(over, low))
            if at is None:
                at = low if index < self.anchor else high
            wanted = max(low, min(at, high))
        self.anchor, self.offset = index, wanted
        self._settle()

    def inserted(self, index: int):
        self.count += 1
        if index <= self.anchor and self.count > 1:
            self.anchor += 1

    def deleted(self, index: int):
        self.count = max(0, self.count - 1)
        if index < self.anchor:
            self.anchor -= 1
        elif index == self.anchor:
            self.offset = 0

    def thumb(self) -> "tuple[float, float]":
        """(start, length) of a scroll bar, as parts of the whole; (0, 1) when
        everything is on screen."""
        rows = self.rows()
        if not rows or (len(rows) == self.count and rows[0][1] >= 0
                        and rows[-1][1] + rows[-1][2] <= self.view + 2):
            return 0.0, 1.0
        first = rows[0][0] - rows[0][1] / max(1, rows[0][2])
        last = rows[-1][0] + min(1.0, (self.view - rows[-1][1]) / max(1, rows[-1][2]))
        return first / self.count, (last - first) / self.count
