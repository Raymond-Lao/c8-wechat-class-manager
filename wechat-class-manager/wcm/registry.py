"""Skill registry — makes the skills machine-discoverable, not just documented.

Why this exists
---------------
`SKILL.md` is prose: an LLM can read it, but a runtime cannot *register* it.  A real
agent runtime needs a manifest it can validate, route on, and dry-run.  So every skill
gets a `skill.json` next to its `SKILL.md`:

    name             == directory name
    module           importable (checked, not declared)
    entrypoints.cli  -> `python -m wcm.cli <path>`
    triggers         natural-language utterances used for routing
    boundaries       what the skill must NOT do (the part everyone forgets)
    side_effects     files/tables it writes, so a caller can warn before running

`python -m wcm.cli skills --validate` is the gate: a manifest that lies about its
module or its Python requirement fails the build, exactly like a failing test.
"""

from __future__ import annotations

import importlib
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from .util import get_logger, project_root, read_json

log = get_logger("wcm.registry")

REQUIRED_FIELDS = (
    "name", "version", "description", "module", "entrypoints",
    "triggers", "capabilities", "boundaries", "requires",
)
_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{2,40}$")
_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")


@dataclass
class Skill:
    name: str
    version: str
    description: str
    module: str
    cli_path: list[str]
    python_entry: str | None
    triggers: list[str]
    capabilities: list[str]
    boundaries: list[str]
    requires_python: str
    requires_packages: list[str] = field(default_factory=list)
    side_effects: list[str] = field(default_factory=list)
    path: str = ""

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "module": self.module,
            "entrypoint": {"type": "cli", "command": ["python", "-m", "wcm.cli", *self.cli_path]},
            "python_entry": self.python_entry,
            "triggers": self.triggers,
            "capabilities": self.capabilities,
            "boundaries": self.boundaries,
            "requires": {"python": self.requires_python, "packages": self.requires_packages},
            "side_effects": self.side_effects,
            "manifest": self.path,
        }


class SkillRegistry:
    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root) if root else project_root()
        self.skills_dir = self.root / "skills"

    # -- discovery -------------------------------------------------------
    def manifest_paths(self) -> list[Path]:
        if not self.skills_dir.exists():
            return []
        return sorted(self.skills_dir.glob("*/skill.json"))

    def load(self) -> list[Skill]:
        skills: list[Skill] = []
        for path in self.manifest_paths():
            data = read_json(path, default=None)
            if data is None:
                raise ValueError(f"{path}: not valid JSON")
            skill = self._parse(data, path)
            skills.append(skill)
        return skills

    def _parse(self, data: dict, path: Path) -> Skill:
        missing = [key for key in REQUIRED_FIELDS if key not in data]
        if missing:
            raise ValueError(f"{path.parent.name}: missing fields {missing}")
        entry = data.get("entrypoints") or {}
        requires = data.get("requires") or {}
        return Skill(
            name=str(data["name"]),
            version=str(data["version"]),
            description=str(data["description"]),
            module=str(data["module"]),
            cli_path=list(entry.get("cli") or []),
            python_entry=entry.get("python"),
            triggers=list(data.get("triggers") or []),
            capabilities=list(data.get("capabilities") or []),
            boundaries=list(data.get("boundaries") or []),
            requires_python=str(requires.get("python") or ""),
            requires_packages=list(requires.get("packages") or []),
            side_effects=list(data.get("side_effects") or []),
            path=str(path.relative_to(self.root)),
        )

    # -- validation ------------------------------------------------------
    def validate(self) -> list[str]:
        """Return every problem found. Empty list == every manifest is truthful."""
        problems: list[str] = []
        skills = self.load()
        if not skills:
            return ["no skills/*/skill.json found"]
        names = set()
        for skill in skills:
            folder = Path(skill.path).parent.name
            if not _NAME_RE.match(skill.name):
                problems.append(f"{folder}: name {skill.name!r} must be kebab-case")
            if skill.name != folder:
                problems.append(f"{folder}: name {skill.name!r} != directory name")
            if skill.name in names:
                problems.append(f"{folder}: duplicate skill name {skill.name!r}")
            names.add(skill.name)
            if not _VERSION_RE.match(skill.version):
                problems.append(f"{folder}: version {skill.version!r} is not semver")
            if not (10 <= len(skill.description) <= 300):
                problems.append(f"{folder}: description must be 10..300 chars")
            if len(skill.triggers) < 3:
                problems.append(f"{folder}: need >=3 triggers, got {len(skill.triggers)}")
            if not skill.boundaries:
                problems.append(f"{folder}: boundaries must not be empty")
            if not skill.cli_path:
                problems.append(f"{folder}: entrypoints.cli must not be empty")
            problems.extend(self._check_module(folder, skill.module))
            problems.extend(self._check_python(folder, skill.requires_python))
            if not (self.root / "skills" / folder / "SKILL.md").exists():
                problems.append(f"{folder}: missing SKILL.md next to manifest")
        return problems

    @staticmethod
    def _check_module(folder: str, module: str) -> list[str]:
        try:
            importlib.import_module(module)
        except Exception as exc:  # pragma: no cover - depends on broken code
            return [f"{folder}: module {module!r} is not importable ({exc})"]
        return []

    @staticmethod
    def _check_python(folder: str, spec: str) -> list[str]:
        """Minimal PEP 440 subset: '>=3.10' style lower bounds."""
        match = re.match(r"^>=\s*(\d+)\.(\d+)$", spec.strip())
        if not match:
            return [f"{folder}: unsupported python specifier {spec!r} (expected '>=3.10')"]
        required = (int(match.group(1)), int(match.group(2)))
        if sys.version_info[:2] < required:
            return [f"{folder}: requires Python >= {required[0]}.{required[1]}"]
        return []

    # -- outputs ---------------------------------------------------------
    def manifest(self) -> dict:
        """The aggregate manifest an agent runtime would fetch once."""
        skills = self.load()
        return {
            "schema": "schemas/skill.schema.json",
            "generated_from": "skills/*/skill.json",
            "count": len(skills),
            "umbrella": {
                "name": "wechat-class-manager",
                "skill_md": "SKILL.md",
                "description": "把微信群变成可查询、可追踪、可行动的班级管理系统（伞状入口）",
            },
            "skills": [skill.to_dict() for skill in skills],
        }

    def route(self, utterance: str) -> list[tuple[str, int]]:
        """Cheap trigger matcher: how many trigger phrases each skill shares."""
        text = utterance.lower()
        scored: list[tuple[str, int]] = []
        for skill in self.load():
            hits = sum(1 for trigger in skill.triggers if trigger.lower() in text)
            if hits:
                scored.append((skill.name, hits))
        return sorted(scored, key=lambda item: -item[1])

    def write_manifest(self, path: str | Path | None = None) -> Path:
        target = Path(path) if path else self.skills_dir / "manifest.json"
        if not target.is_absolute():
            target = self.root / target
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(self.manifest(), ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8")
        return target


def load_manifest(path: str | Path) -> dict:
    return read_json(path, default={}) or {}
