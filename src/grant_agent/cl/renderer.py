"""Alias of neyvia_cl.renderer: the CL kernel moved to the neyvia-cl package (src/neyvia_cl).

The module object itself is shared, so existing imports, private names and
monkeypatches of grant_agent.cl.renderer reach the same code.
"""
import sys

from neyvia_cl import renderer as _module

sys.modules[__name__] = _module
