"""Reusable inference resources. No ownership of capture sessions."""

from pathlib import Path

from dataset_paths import DATASET
from ext_intf.launch import LaunchError

from .observation import observe
from .visual import WindowsOCR


class VisualProcessor:
    def __init__(
        self, *, ocr=None, model=None, guide=None, assets=None, candidates=None, line_ocr=True
    ):
        self._ocr = ocr
        self.line_ocr = line_ocr
        self.candidates = candidates
        self.assets = Path(assets) if assets is not None else DATASET
        self._pipeline = None
        if isinstance(guide, (str, Path)):
            from .games.guide_model import GuideModel

            guide = GuideModel.load(guide)
        self.guide = guide
        if isinstance(model, (str, Path)):
            try:
                from .games.relic_model import Classifier

                model = Classifier.load(model)
            except (ImportError, KeyError, ValueError, OSError, TypeError) as exc:
                raise LaunchError("INVALID_MODEL", f"无法加载遗器识别模型。{exc}") from exc
        self.model = model

    @property
    def ocr(self):
        if self._ocr is None:
            self._ocr = WindowsOCR()
        return self._ocr

    def _v2(self):
        if self._pipeline is None:
            from .levels import Pipeline

            self._pipeline = Pipeline(self, self.assets)
        return self._pipeline

    def prepare(self, game):
        """Preload the L1 adapter before the first time-sensitive frame."""
        return self._v2().prepare(game)

    async def process(
        self,
        frame,
        *,
        brief=False,
        evidence=False,
        level=None,
        requested=None,
        temporal=False,
    ):
        """Opt into v2 using level/fields. Preserve the existing Star Rail v1 default."""
        if (
            level is not None
            or requested is not None
            or temporal
            or frame.window.game in ("wuthering", "zzz", "genshin", "nte", "silverpalace")
        ):
            if brief:
                raise ValueError("brief is v1 only. Select L1 explicitly for v2.")
            return await self._v2().run(
                frame,
                level=level,
                requested=requested,
                evidence=evidence,
                temporal=temporal,
            )
        return await observe(
            frame,
            self.ocr,
            brief=brief,
            collect_evidence=evidence,
            line_ocr=self.line_ocr and not brief,
            model=self.model,
            guide=self.guide,
        )

    async def metadata(
        self,
        frame,
        *,
        brief=False,
        evidence=False,
        trace_root=None,
        level=None,
        requested=None,
        temporal=False,
    ):
        obs = await self.process(
            frame,
            brief=brief,
            evidence=evidence or trace_root is not None,
            level=level,
            requested=requested,
            temporal=temporal,
        )
        data = obs.as_dict(evidence=evidence)
        if trace_root is not None:
            from .trace import save_trace

            data["trace_path"] = str(save_trace(obs, Path(trace_root)))
        return data
