"""Default task registry for CampusBench v0.5.0."""
from campusbench.tasks.campus_lcr import C5_SPEC
from campusbench.tasks.canteen_queue import C1_SPEC
from campusbench.tasks.course_opt import C2_SPEC
from campusbench.tasks.legacy_core import H1_QUEUE_SPEC, H3_QUEUE_SPEC
from campusbench.tasks.paired_style import C4_SPEC
from campusbench.tasks.paper_audit import C3_SPEC
from campusbench.tasks.registry import TaskRegistry


def build_default_registry() -> TaskRegistry:
    reg = TaskRegistry()
    reg.register(C1_SPEC)
    reg.register(C2_SPEC)
    reg.register(C3_SPEC)
    reg.register(C5_SPEC)
    reg.register(C4_SPEC)
    reg.register(H1_QUEUE_SPEC)
    reg.register(H3_QUEUE_SPEC)
    return reg
