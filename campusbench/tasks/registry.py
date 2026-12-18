"""Task specification dataclass and modular registry for CampusBench v0.5.0."""
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional


@dataclass(frozen=True)
class TaskSpec:
    task_id: str
    title: str
    category: str
    tier: str
    max_points: int
    stages: List[Dict[str, Any]]
    prepare: Callable  # (ws_dir: Path) -> dict (initial metadata)
    grade: Callable    # (answers_by_stage: list, stage_evidence: list, ws_dir: Path) -> dict (TaskResult)
    verify_stage: Optional[Callable] = None  # (stage_idx: int, ws_dir: Path, answer: Any, prev_ev: list) -> dict
    is_continuous: bool = False
    arena_eligible: bool = False
    arena_context: str = ""
    task_version: str = "0.5.0"
    requires_vision: bool = False
    tags: tuple = field(default_factory=tuple)


class TaskRegistry:
    def __init__(self):
        self._tasks: Dict[str, TaskSpec] = {}

    def register(self, spec: TaskSpec):
        if spec.task_id in self._tasks:
            raise ValueError(f"重复注册任务: {spec.task_id}")
        self._tasks[spec.task_id] = spec
        return spec

    def get(self, task_id: str) -> TaskSpec:
        if task_id not in self._tasks:
            raise ValueError(f"未知任务编号: {task_id}")
        return self._tasks[task_id]

    def list_ids(self) -> List[str]:
        return list(self._tasks.keys())

    def suite_ids(self, suite: str, include_vision: bool = True) -> List[str]:
        if suite == "flagship":
            ids = [tid for tid, sp in self._tasks.items() if sp.tier == "flagship"]
        elif suite == "v05":
            ids = [tid for tid, sp in self._tasks.items() if sp.tier in ("flagship", "tier3")]
        elif suite == "full":
            ids = list(self._tasks.keys())
        else:
            raise ValueError(f"未知赛道 suite={suite}（可选 flagship / v05 / full / legacy）")
        if not include_vision:
            ids = [tid for tid in ids if not self._tasks[tid].requires_vision]
        return ids
