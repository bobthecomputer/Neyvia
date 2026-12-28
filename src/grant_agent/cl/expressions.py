"""Alias of neyvia_cl.expressions: the CL kernel moved to the neyvia-cl package (src/neyvia_cl).

The module object itself is shared, so existing imports, private names and
monkeypatches of grant_agent.cl.expressions reach the same code.
"""
import sys

from neyvia_cl import expressions as _module

sys.modules[__name__] = _module
