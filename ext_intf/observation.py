"""Compatibility bridge. New callers import from visual_processing."""

from visual_processing.observation import SCHEMA, Observation, Reader, compact, observe

__all__ = ["SCHEMA", "Observation", "Reader", "compact", "observe"]
