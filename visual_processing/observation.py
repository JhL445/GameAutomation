"""Versioned, single-frame observations. Reading a frame never sends input."""

from __future__ import annotations

import time
import unicodedata
from dataclasses import dataclass, field

from ext_intf.frame_capture import Frame
from ext_intf.launch import Rect

from .games import adapter_for
from .visual import Region, TextLine, WindowsOCR

SCHEMA = "gameautomation.observation.v1"


@dataclass
class Observation:
    """Keep the exact source in process. Only metadata crosses the JSON boundary."""

    frame: Frame = field(repr=False)
    scene: str = "UNKNOWN"
    detail: str = "full"
    facts: dict = field(default_factory=dict)
    elements: list[dict] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    evidence: dict = field(default_factory=dict, repr=False)
    elapsed_ms: float = 0

    @property
    def status(self):
        if self.scene in ("LOADING", "UNKNOWN"):
            return self.scene.lower()
        return "partial" if self.issues else "ok"

    def as_dict(self, *, evidence=False):
        window = self.frame.window
        result = {
            "schema": SCHEMA,
            "game_schema": adapter_for(window.game).GAME_SCHEMA,
            "source": {
                **self.frame.metadata(),
                "dpi": window.dpi,
                "window_mode": window.window_mode,
            },
            "scene": self.scene,
            "status": self.status,
            "detail": self.detail,
            "facts": self.facts,
            "elements": self.elements,
            "issues": self.issues,
            "elapsed_ms": self.elapsed_ms,
        }
        if evidence:
            result["evidence"] = self.evidence
        return result


def compact(text: str) -> str:
    """Chinese Windows OCR often inserts spaces between characters."""
    return "".join(unicodedata.normalize("NFKC", text).split())


class Reader:
    """One per frame. Reuse anchor reads when extracting additional fields."""

    def __init__(
        self,
        observation: Observation,
        ocr: WindowsOCR,
        *,
        evidence=True,
        model=None,
        guide=None,
        line_ocr=False,
    ):
        self.result = observation
        self.line_ocr = line_ocr
        self.guide = guide
        self.model = model
        self.ocr = ocr
        self.record_evidence = evidence
        self.probes = {}

    def once(self, key, fn, *args):
        """Only for deterministic pixel probes. Never cache decisions or observations."""
        token = ("probe", key)
        if token not in self.probes:
            self.probes[token] = fn(*args)
        return self.probes[token]

    def note(self, name, **data):
        if self.record_evidence:
            self.result.evidence[name] = data

    async def lines(self, name: str, rect: Rect, **options) -> list[TextLine]:
        key = ("ocr", rect, tuple(sorted(options.items())))
        if key not in self.probes:
            region = Region(self.result.frame, rect)
            self.probes[key] = tuple(await self.ocr.read(region, **options))
        lines = list(self.probes[key])
        if self.record_evidence:
            self.result.evidence[name] = {
                "method": "Windows.Media.Ocr",
                "roi_client": rect,
                "options": {
                    "language": getattr(self.ocr, "language", "zh-CN"),
                    "scale": 2,
                    "invert": False,
                    "dilate": False,
                    "threshold": None,
                    **options,
                },
                "lines": [{"text": line.text, "box_client": line.box_client} for line in lines],
            }
        return lines

    async def text(self, name: str, rect: Rect, **options) -> str:
        lines = await self.lines(name, rect, **options)
        return "".join(compact(line.text) for line in lines)


async def observe(
    frame: Frame,
    ocr: WindowsOCR | None = None,
    *,
    brief=False,
    collect_evidence=True,
    model=None,
    guide=None,
    line_ocr=False,
) -> Observation:
    """Inspect a captured frame. Reuse a WindowsOCR instance across frames for low latency."""
    adapter = adapter_for(frame.window.game)
    adapter.check_layout(frame)

    start = time.perf_counter_ns()
    result = Observation(frame, detail="brief" if brief else "full")
    reader = Reader(
        result,
        ocr if ocr is not None else WindowsOCR(),
        evidence=collect_evidence,
        line_ocr=line_ocr,
        model=model,
        guide=guide,
    )
    await adapter.extract(reader, brief=brief)
    if collect_evidence and not brief:
        from .badges import annotate

        annotate(reader)
    result.elapsed_ms = round((time.perf_counter_ns() - start) / 1e6, 2)
    return result
