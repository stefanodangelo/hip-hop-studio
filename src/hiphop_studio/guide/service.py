"""The help assistant: a question and a snapshot of the screen in, an answer and a tour out.

The steps, in order:
1. Search the wiki for the question. Nothing found: say the wiki does not cover it.
2. Ask the language model, in JSON that fits a schema built from what is on screen right now.
3. Check every tour step against the screen. If steps had to be dropped because of a wrong
   control or value, ask once more with the problems listed.
4. If the model cannot be reached at all, answer with the wiki's own words instead.

Whatever happens, the person gets an answer; a tour is a bonus that only appears when it holds up.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Sequence

from ..config import Settings
from .llm import LlmClient, LlmError, build_llm
from .models import AskRequest, AskResponse, Source, UiSnapshot
from .prompt import SYSTEM, build_user_prompt, rank_anchors
from .schema import build_schema
from .tour import Checked, check_tour, clip_words
from .wiki import Chunk, Hit, WikiIndex, folder_signature, tokens

HITS_WANTED = 5
MAX_PER_PAGE = 2
MAX_CONTROLS = 70
MAX_ANSWER_WORDS = 90
MAX_OUTPUT_TOKENS = 1100
NOT_COVERED = "The wiki doesn't cover this."


class Busy(RuntimeError):
    """A question is already being answered. One at a time keeps a CPU-bound model responsive."""


class HelpService:
    def __init__(
        self,
        settings: Settings,
        llm: LlmClient | None = None,
        index: WikiIndex | None = None,
    ) -> None:
        self.settings = settings
        self._llm = llm
        self._index = index
        self._fixed_index = index is not None  # given by the caller: never reloaded from disk
        self._index_lock = threading.Lock()
        self._busy = threading.Lock()

    # ---- parts -------------------------------------------------------------------------------

    @property
    def llm(self) -> LlmClient:
        if self._llm is None:
            self._llm = build_llm(self.settings)
        return self._llm

    def index(self) -> WikiIndex:
        """The wiki index, rebuilt when a page changes on disk (no restart needed after edits)."""
        if self._fixed_index and self._index is not None:
            return self._index
        folder = self.settings.help_wiki_dir
        with self._index_lock:
            signature = folder_signature(folder)
            if self._index is None or self._index.signature != signature:
                self._index = WikiIndex.load(folder, self.settings.help_wiki_url)
            return self._index

    def status(self) -> dict:
        index = self.index()
        llm = self.llm.status() if self.settings.help_enabled else None
        return {
            "enabled": self.settings.help_enabled,
            "wiki": {
                "dir": str(self.settings.help_wiki_dir),
                "pages": len(index.pages),
                "chunks": len(index.chunks),
            },
            "llm": None
            if llm is None
            else {
                "provider": self.llm.provider,
                "model": self.llm.model,
                "device": self.settings.help_device,
                "reachable": llm.reachable,
                "model_present": llm.model_present,
                "detail": llm.detail,
            },
        }

    # ---- retrieval ---------------------------------------------------------------------------

    def retrieve(self, query: str, ui: UiSnapshot) -> list[Hit]:
        """The best chunks for a question, nudged toward this screen, a few per page at most."""
        hits = self.index().search(query, limit=HITS_WANTED * 4)
        screen_words = set(tokens(f"{ui.screen_label} {ui.screen}"))
        labels = {" ".join(tokens(a.label)) for a in ui.anchors if len(a.label) >= 4}
        labels.discard("")

        def boosted(hit: Hit) -> float:
            c = hit.chunk
            score = hit.score
            if screen_words and screen_words & set(tokens(f"{c.page_title} {c.page}")):
                score *= 1.25  # the page about the screen the person is looking at
            text = " ".join(tokens(c.text))
            mentions = sum(1 for label in labels if label in text)
            return score * (1 + 0.06 * min(mentions, 5))

        ranked = sorted(hits, key=boosted, reverse=True)
        per_page: dict[str, int] = {}
        picked: list[Hit] = []
        for hit in ranked:
            if per_page.get(hit.chunk.page, 0) >= MAX_PER_PAGE:
                continue
            per_page[hit.chunk.page] = per_page.get(hit.chunk.page, 0) + 1
            picked.append(hit)
            if len(picked) == HITS_WANTED:
                break
        return picked

    @staticmethod
    def _sources(chunks: Sequence[Chunk], wanted: Sequence[str] | None) -> list[Source]:
        by_id = {c.id: c for c in chunks}
        chosen = [by_id[i] for i in dict.fromkeys(wanted or []) if i in by_id] or list(chunks[:3])
        seen: set[str] = set()
        out: list[Source] = []
        for c in chosen:
            if c.url in seen:
                continue
            seen.add(c.url or c.id)
            out.append(Source(chunk=c.id, title=c.page_title, heading=c.heading, url=c.url))
        return out[:4]

    # ---- asking ------------------------------------------------------------------------------

    def ask(self, req: AskRequest) -> AskResponse:
        if not self._busy.acquire(blocking=False):
            raise Busy("Still working on your last question.")
        try:
            return self._ask(req)
        finally:
            self._busy.release()

    def _ask(self, req: AskRequest) -> AskResponse:
        started = time.monotonic()
        ui = req.ui
        goal = req.continuation.goal if req.continuation else req.question
        hits = self.retrieve(goal, ui)
        if not hits:
            return AskResponse(mode="not_covered", answer=NOT_COVERED, ms=_ms(started))
        chunks = [h.chunk for h in hits]
        anchors = rank_anchors(goal, chunks, ui.anchors, MAX_CONTROLS)
        schema = build_schema(
            [a.id for a in anchors], [c.id for c in chunks], self.settings.help_max_steps
        )
        problems: list[str] = []
        best: tuple[dict, Checked] | None = None
        last_error = ""
        for attempt in range(2):
            prompt = build_user_prompt(
                req.question, ui, chunks, anchors, req.continuation, problems
            )
            try:
                raw = self.llm.chat_json(SYSTEM, prompt, schema, MAX_OUTPUT_TOKENS)
            except LlmError as exc:
                last_error = str(exc)
                break
            checked = check_tour(raw.get("tour"), anchors, self.settings.help_max_steps)
            if best is None or len(checked.steps) > len(best[1].steps):
                best = (raw, checked)
            retryable = [i for i in checked.issues if i.retryable] if anchors else []
            if not retryable or attempt == 1:
                break
            problems = [f"step {i.index + 1} ({i.target}): {i.message}" for i in retryable]
        if best is None:
            return self._search_only(chunks, last_error, started)
        raw, checked = best
        answer = clip_words(str(raw.get("answer") or ""), MAX_ANSWER_WORDS) or chunks[0].snippet()
        notes: list[str] = []
        dropped = sum(1 for i in checked.issues if i.retryable)
        if dropped:
            notes.append(f"Left out {dropped} step{'s' if dropped != 1 else ''} that did not fit.")
        if any(s.locked for s in checked.steps):
            notes.append("Some controls are locked right now, so their steps only explain them.")
        sources = raw.get("sources") if isinstance(raw.get("sources"), list) else None
        return AskResponse(
            mode="tour" if checked.steps else "answer",
            answer=answer,
            tour=checked.steps,
            sources=self._sources(chunks, sources),
            notes=notes,
            continues_on=checked.continues_on if checked.steps else None,
            model=self.llm.model,
            ms=_ms(started),
        )

    def _search_only(self, chunks: Sequence[Chunk], why: str, started: float) -> AskResponse:
        """No model: the wiki's own words, best matches first."""
        lead = why or "The help model is not available."
        lines = [f"{lead} Here is what the wiki says:"]
        lines += [f"{c.heading + ': ' if c.heading else ''}{c.snippet(220)}" for c in chunks[:3]]
        return AskResponse(
            mode="search",
            answer="\n".join(lines),
            sources=self._sources(chunks, None),
            ms=_ms(started),
        )


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)
