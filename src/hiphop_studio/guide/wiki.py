"""The wiki as a searchable index: markdown files in a folder, split at headings, ranked with BM25.

Nothing here knows what the pages say or what they are called. Any folder of markdown works, so
the help assistant keeps working as pages are added, renamed or rewritten. Files whose name starts
with ``_`` (a sidebar, a footer) are not content and are skipped.

Authoring tips that make search better, none of them required:
- One topic per heading: a heading is what a chunk is named and weighted by.
- A line such as ``Also called: moody, dark, sad`` is plain text, so it makes the section findable
  by those words.
"""

from __future__ import annotations

import re
import sqlite3
import threading
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

MAX_CHUNK_CHARS = 1200
MIN_CHUNK_CHARS = 120
NAV_LINK_RATIO = 0.75  # a section where nearly every line is a link is navigation, not an answer
NAV_WEIGHT = 0.5
COMMON_WORD_SHARE = 0.3  # a word in more than this share of chunks tells chunks apart poorly

# Words people put around a question that say nothing about its subject.
_STOPWORDS = frozenset(
    """a about after all also am an and any are as at be been being but by can could did do does
    doing for from get got had has have how i if in into is it its just like make makes me more my
    of on one or our out over so some than that the their them then there these they this to up
    us want was we were what when where which who why will with would you your
    able add apply change changes choose chosen explain find give go help know let need needs
    option options pick please select set setting settings show should start tell thing things
    try use used using way ways input inputs""".split()
)

_FENCE = re.compile(r"^\s*(```|~~~)")
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_WIKILINK = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)?", re.UNICODE)


@dataclass(frozen=True)
class Chunk:
    id: str
    page: str  # file stem, e.g. "Brief"
    page_title: str
    heading: str  # nearest heading, "" for text before the first one
    trail: tuple[str, ...]  # headings from the page title down to this chunk
    text: str
    url: str | None = None
    weight: float = 1.0  # below 1 for chunks that are mostly links, such as a table of contents

    def snippet(self, limit: int = 240) -> str:
        """The first sentences, for places that cannot show a whole chunk."""
        flat = " ".join(self.text.split())
        if len(flat) <= limit:
            return flat
        cut = flat[:limit]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        return (cut[: end + 1] if end > limit // 2 else cut.rsplit(" ", 1)[0] + "…").strip()


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float  # higher is better


def slugify(text: str) -> str:
    """A heading as GitHub makes its anchor: lowercase, words joined by hyphens."""
    words = _WORD.findall(text.casefold())
    return "-".join(words) or "section"


def tokens(text: str) -> list[str]:
    """The words of a question that are worth searching for, in order, without repeats."""
    seen: dict[str, None] = {}
    for raw in _WORD.findall(text.casefold()):
        word = raw.replace("'", "")
        if word in _STOPWORDS or (len(word) < 2 and not word.isdigit()):
            continue
        seen.setdefault(word)
    return list(seen)


def _fts_query(words: Sequence[str]) -> str:
    parts: list[str] = []
    for word in words:
        if not word.isalnum():  # keep the query grammar trivially safe
            continue
        parts.append(f'"{word}"')
        if len(word) >= 6:  # "moodier" should still find "mood"
            parts.append(f"{word[: max(4, len(word) - 3)]}*")
    return " OR ".join(dict.fromkeys(parts))


def _clean_inline(line: str) -> str:
    line = _IMAGE.sub("", line)
    line = _LINK.sub(r"\1", line)
    line = _WIKILINK.sub(lambda m: m.group(2) or m.group(1), line)
    line = re.sub(r"</?[a-zA-Z][^>]*>", "", line)  # stray html tags
    line = line.replace("`", "").replace("**", "").replace("__", "")
    line = re.sub(r"(?<![\w*])\*(?=\S)([^*]+?)(?<=\S)\*(?![\w*])", r"\1", line)
    return line.strip()


def _cells(row: str) -> list[str]:
    row = row.strip()
    if row.startswith("|"):
        row = row[1:]
    if row.endswith("|"):
        row = row[:-1]
    return [_clean_inline(c) for c in row.split("|")]


def _body_lines(raw: Iterable[str]) -> list[str]:
    """Markdown lines as plain text. A table row becomes ``Header: value; Header: value``."""
    out: list[str] = []
    header: list[str] | None = None
    in_fence = False
    lines = list(raw)
    for i, line in enumerate(lines):
        if _FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            out.append(line.rstrip())
            continue
        if "|" in line and line.strip().startswith("|"):
            nxt = lines[i + 1] if i + 1 < len(lines) else ""
            if header is None and _TABLE_SEP.match(nxt):
                header = _cells(line)
                continue
            if _TABLE_SEP.match(line):
                continue
            cells = _cells(line)
            if header and len(header) == len(cells):
                pairs = [f"{h}: {c}" for h, c in zip(header, cells, strict=True) if c]
                out.append("- " + "; ".join(pairs))
            else:
                out.append("- " + "; ".join(c for c in cells if c))
            continue
        header = None
        stripped = line.lstrip("> ").rstrip()
        out.append(_clean_inline(stripped) if stripped.strip() else "")
    return out


def _split(text: str, limit: int) -> list[str]:
    """Cut long text at paragraph breaks into parts of at most about ``limit`` characters."""
    if len(text) <= limit:
        return [text]
    parts: list[str] = []
    current: list[str] = []
    size = 0
    for para in re.split(r"\n\s*\n", text):
        if current and size + len(para) > limit:
            parts.append("\n\n".join(current))
            current, size = [], 0
        current.append(para)
        size += len(para) + 2
    if current:
        parts.append("\n\n".join(current))
    return parts


@dataclass
class _Section:
    heading: str
    trail: tuple[str, ...]
    lines: list[str]


def _link_ratio(lines: Sequence[str]) -> float:
    """The share of a section's lines that carry a link: high for a table of contents."""
    body = [
        ln
        for ln in lines
        if ln.strip() and not _TABLE_SEP.match(ln) and not _IMAGE.fullmatch(ln.strip())
    ]
    linked = sum(1 for ln in body if _LINK.search(ln) or _WIKILINK.search(ln))
    return linked / len(body) if body else 0.0


def _sections(text: str, fallback_title: str) -> tuple[str, list[_Section]]:
    text = _COMMENT.sub("", text)
    if text.startswith("---"):  # front matter
        end = text.find("\n---", 3)
        if end != -1:
            text = text[end + 4 :]
    title = ""
    trail: list[str] = []
    sections = [_Section("", (), [])]
    in_fence = False
    for line in text.splitlines():
        if _FENCE.match(line):
            in_fence = not in_fence
        m = None if in_fence else _HEADING.match(line)
        if m is None or len(m.group(1)) > 3:
            sections[-1].lines.append(line)
            continue
        level, heading = len(m.group(1)), _clean_inline(m.group(2))
        if level == 1 and not title:
            title = heading
        del trail[level - 1 :]
        while len(trail) < level - 1:
            trail.append("")
        trail.append(heading)
        sections.append(_Section(heading, tuple(t for t in trail if t), []))
    return title or fallback_title, sections


def parse_page(path: Path, base_url: str | None = None) -> list[Chunk]:
    """One markdown file as chunks: one per heading, long ones cut, tiny ones merged forward."""
    stem = path.stem
    fallback = stem.replace("-", " ").replace("_", " ")
    title, sections = _sections(path.read_text(encoding="utf-8", errors="replace"), fallback)
    pieces: list[tuple[str, tuple[str, ...], str, float]] = []
    for sec in sections:
        body = "\n".join(_body_lines(sec.lines)).strip()
        body = re.sub(r"\n{3,}", "\n\n", body)
        if body:  # a heading with no text of its own is already in the trail of what follows
            nav = _link_ratio(sec.lines) > NAV_LINK_RATIO
            pieces.append((sec.heading, sec.trail, body, NAV_WEIGHT if nav else 1.0))
    merged: list[tuple[str, tuple[str, ...], str, float]] = []
    carry, carry_weight = "", 1.0
    for heading, trail, body, weight in pieces:
        if carry:
            body = f"{carry}\n\n{body}".strip()
            carry = ""
        if len(body) < MIN_CHUNK_CHARS and heading:
            carry, carry_weight = f"{heading}: {body}", weight
            continue
        merged.append((heading, trail, body, weight))
    if carry:
        if merged:  # nothing follows: fold it into the section before
            h, t, b, w = merged[-1]
            merged[-1] = (h, t, f"{b}\n\n{carry}".strip(), w)
        else:  # a page that is nothing but small sections
            merged.append(("", (), carry, carry_weight))
    chunks: list[Chunk] = []
    used: dict[str, int] = {}
    for heading, trail, body, weight in merged:
        if not body:
            continue
        base = f"{slugify(stem)}#{slugify(heading) if heading else 'intro'}"
        for part in _split(body, MAX_CHUNK_CHARS):
            used[base] = used.get(base, 0) + 1
            cid = base if used[base] == 1 else f"{base}-{used[base]}"
            url = None
            if base_url:
                url = f"{base_url.rstrip('/')}/{quote(stem)}"
                if heading:
                    url += f"#{slugify(heading)}"
            chunks.append(Chunk(cid, stem, title, heading, trail or (title,), part, url, weight))
    return chunks


def folder_signature(folder: Path) -> tuple[tuple[str, int, int], ...]:
    """Names, sizes and times of the pages, so a change on disk is noticed without a restart."""
    if not folder.is_dir():
        return ()
    return tuple(
        (p.name, p.stat().st_size, p.stat().st_mtime_ns)
        for p in sorted(folder.glob("*.md"))
        if not p.name.startswith("_")
    )


class WikiIndex:
    """BM25 search over the chunks of every page in a folder."""

    def __init__(self, chunks: Sequence[Chunk], signature: tuple = ()) -> None:
        self.chunks: dict[str, Chunk] = {c.id: c for c in chunks}
        self.signature = signature
        self._doc_freq: dict[str, int] = {}
        for c in chunks:
            for word in set(tokens(" ".join((c.heading, c.text)))):
                self._doc_freq[word] = self._doc_freq.get(word, 0) + 1
        self._lock = threading.Lock()
        self._db = sqlite3.connect(":memory:", check_same_thread=False)
        self._db.execute(
            "CREATE VIRTUAL TABLE docs USING fts5("
            "id UNINDEXED, heading, trail, body, tokenize='porter unicode61 remove_diacritics 2')"
        )
        self._db.executemany(
            "INSERT INTO docs(id, heading, trail, body) VALUES (?, ?, ?, ?)",
            [(c.id, c.heading, " ".join(c.trail), c.text) for c in chunks],
        )

    @classmethod
    def load(cls, folder: Path, base_url: str | None = None) -> WikiIndex:
        chunks: list[Chunk] = []
        if folder.is_dir():
            for path in sorted(folder.glob("*.md")):
                if not path.name.startswith("_"):
                    chunks.extend(parse_page(path, base_url))
        return cls(chunks, folder_signature(folder))

    @property
    def pages(self) -> list[str]:
        return sorted({c.page for c in self.chunks.values()})

    def informative(self, query: str) -> list[str]:
        """The query's words minus the ones found in much of the wiki (the product's own name,
        say), which say little about what is being asked. All of them are kept if all are common."""
        words = tokens(query)
        limit = COMMON_WORD_SHARE * max(len(self.chunks), 1)
        rare = [w for w in words if self._doc_freq.get(w, 0) <= limit]
        return rare or words

    def search(self, query: str, limit: int = 8) -> list[Hit]:
        """Chunks that share words with the query, best first. Empty when nothing matches."""
        match = _fts_query(self.informative(query))
        if not match or not self.chunks:
            return []
        with self._lock:
            rows = self._db.execute(
                "SELECT id, bm25(docs, 3.0, 1.0, 1.0) FROM docs WHERE docs MATCH ? "
                "ORDER BY bm25(docs, 3.0, 1.0, 1.0) LIMIT ?",
                (match, limit),
            ).fetchall()
        hits = [Hit(self.chunks[cid], -float(rank) * self.chunks[cid].weight) for cid, rank in rows]
        return sorted(hits, key=lambda h: h.score, reverse=True)

    def close(self) -> None:
        self._db.close()
