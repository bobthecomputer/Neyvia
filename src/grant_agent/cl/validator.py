"""Alias of neyvia_cl.validator: the CL kernel moved to the neyvia-cl package (src/neyvia_cl).

The module object itself is shared, so existing imports, private names and
monkeypatches of grant_agent.cl.validator reach the same code.
"""
import sys

from neyvia_cl import validator as _module

sys.modules[__name__] = _module
