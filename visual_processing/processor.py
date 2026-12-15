"""Reusable inference resources. No ownership of capture sessions."""

from pathlib import Path

from ext_intf.launch import LaunchError
from .observation import observe
from .visual import WindowsOCR


class VisualProcessor:
    def __init__(self, *, ocr=None, model=None, guide=None):
        self.ocr = ocr if ocr is not None else WindowsOCR()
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

    async def process(self, frame, *, brief=False, evidence=False):
        return await observe(
            frame,
            self.ocr,
            brief=brief,
            collect_evidence=evidence,
            model=self.model,
            guide=self.guide,
        )

    async def metadata(self, frame, *, brief=False, evidence=False, trace_root=None):
        obs = await self.process(frame, brief=brief, evidence=evidence or trace_root is not None)
        data = obs.as_dict(evidence=evidence)
        if trace_root is not None:
            from .trace import save_trace

            data["trace_path"] = str(save_trace(obs, Path(trace_root)))
        return data
