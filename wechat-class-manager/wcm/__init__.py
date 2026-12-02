"""wechat-class-manager (wcm) — turn a WeChat group into a class-management Agent Skill.

Three layers, one package:

    Layer 1  bridge      transport  : WeChat export -> normalized JSONL message stream
    Layer 2  classifier  cognitive  : intent / challenge / submission / Q&A extraction
    Layer 3  skills      delivery   : property-graph memory + agent-callable SKILL.md surface
    Layer 4  closure     autonomy   : watcher -> alerts -> reports -> dashboard

Everything here is standard library only, so the whole system runs on a bare
Python 3.10+ interpreter with no install step.
"""

__version__ = "0.2.0"
__all__ = [
    "bridge",
    "classifier",
    "linker",
    "detector",
    "qa",
    "graph",
    "query",
    "watcher",
    "alerts",
    "report",
    "dashboard",
]
