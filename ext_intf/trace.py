"""Compatibility bridge for opt-in training traces."""

from visual_processing.trace import (
    SAMPLE_SCHEMA,
    SEMANTIC_FIELDS,
    TRACE_ROOT,
    load_sample,
    record_frame,
    replay,
    save_trace,
)

__all__ = [
    "SAMPLE_SCHEMA",
    "SEMANTIC_FIELDS",
    "TRACE_ROOT",
    "load_sample",
    "record_frame",
    "replay",
    "save_trace",
]
