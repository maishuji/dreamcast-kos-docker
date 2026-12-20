"""Compatibility alias: the job layer moved to :mod:`dcdocker.jobs` (ADR-0003)."""

import sys

from dcdocker import jobs as _jobs

sys.modules[__name__] = _jobs
