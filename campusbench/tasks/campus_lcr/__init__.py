"""C5 Campus-LCR (Multi-Document Long-Context Reasoning & Honest Abstention)."""
from campusbench.tasks.campus_lcr.generator import DEFAULT_LCR_SEED, DOC_NAMES, generate_lcr_dataset
from campusbench.tasks.campus_lcr.task import C5_SPEC, DEFAULT_BUNDLE, evaluate_lcr_answers

__all__ = ["C5_SPEC", "DEFAULT_BUNDLE", "DEFAULT_LCR_SEED", "DOC_NAMES", "evaluate_lcr_answers", "generate_lcr_dataset"]
