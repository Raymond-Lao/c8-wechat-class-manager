"""Shared fixtures for the test suite.

The pipeline is deterministic and cheap (~0.3 s), so a module-level cache keeps the
suite fast without hiding bugs: individual tests still build their own objects when
they need isolation (watcher, graph, dashboard).
"""

from __future__ import annotations

import os
import sys
import tempfile
import uuid
from pathlib import Path

os.environ.setdefault("WCM_LOG_LEVEL", "WARNING")  # keep test output readable

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from wcm.config import Config  # noqa: E402
from wcm import pipeline  # noqa: E402

_CTX = None


def workspace_tmp(prefix: str = "case") -> Path:
    """A temp directory *inside* the repo.

    The OS temp dir is not always writable (sandboxes, locked-down classroom
    machines), and a test suite that fails for permission reasons teaches nobody
    anything.  Keeping scratch space under ``data/tmp_tests`` makes the suite
    portable; ``data/tmp_tests`` is git-ignored.
    """
    base = ROOT / "data" / "tmp_tests"
    base.mkdir(parents=True, exist_ok=True)
    for _ in range(20):
        candidate = base / f"{prefix}-{uuid.uuid4().hex[:8]}"
        try:
            candidate.mkdir()
            return candidate
        except FileExistsError:  # pragma: no cover
            continue
    return Path(tempfile.mkdtemp(prefix=prefix + "-"))


def get_context():
    """One shared pipeline run for read-only tests."""
    global _CTX
    if _CTX is None:
        cfg = Config(ROOT)
        _CTX = pipeline.run(cfg=cfg, use_llm=False, graph_path="data/test_graph.db")
    return _CTX


def fresh_context(messages=None):
    """An independent pipeline run (own graph file) for mutating tests."""
    return pipeline.run(cfg=Config(ROOT), use_llm=False, messages=messages,
                        graph_path=f"data/tmp_tests/graph_{uuid.uuid4().hex[:8]}.db")
