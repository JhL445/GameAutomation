"""Evidence strength and novelty flags. No thresholds here grant input authority."""

from dataclasses import dataclass, field
from math import isfinite


@dataclass
class Confidence:
    """Ordinal confidence, plus measured scores in their original units."""

    scene: str = "unknown"
    fields: dict[str, str] = field(default_factory=dict)
    scores: dict[str, float] = field(default_factory=dict)
    candidates: dict = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)
    rejected: dict[str, str] = field(default_factory=dict)

    def score(self, key, value):
        if isinstance(value, (float, int)) and isfinite(value):
            self.scores[key] = round(float(value), 5)

    def suspect(self, reason):
        if reason not in self.reasons:
            self.reasons.append(reason)

    def finish(self, obs):
        if obs.scene == "UNKNOWN":
            self.scene = "unknown"
            if not self.reasons:
                self.suspect("unrecognized_layout")
        elif self.scene == "unknown":
            self.scene = "high"  # Adapter has passed its own layout/text anchors.
        for conflict in ("conflicting_page_templates", "conflicting_anchors"):
            if conflict in obs.issues:
                self.scene = "low"
                self.suspect(conflict)
        for key, value in obs.facts.items():
            if value is None:
                self.fields[key] = "unknown"
        for issue in obs.issues:
            if issue.startswith("unknown:"):
                self.fields[issue.split(":", 1)[1]] = "unknown"
        if obs.requested:
            self.fields = {k: v for k, v in self.fields.items() if k in obs.requested}

    def metadata(self):
        return {
            "confidence": {
                "scene": self.scene,
                "fields": self.fields,
                "scores": self.scores,
            },
            "ood": {"suspected": bool(self.reasons), "reasons": self.reasons},
            "candidates": self.candidates,
            "rejected": self.rejected,
        }
