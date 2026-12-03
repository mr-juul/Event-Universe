"""Event sources. The ingestion engine depends only on `base`; implementations are looked up here."""
from __future__ import annotations

from typing import Callable

from .base import EventSource


def available_sources() -> dict[str, Callable[[], EventSource]]:
    from .huset import HusetSource
    from .parken import ParkenSource
    from .teater_hund import TeaterHundSource
    from .vega import VegaSource

    return {cls.info.source_id: cls for cls in (VegaSource, ParkenSource, TeaterHundSource, HusetSource)}
