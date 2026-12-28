"""Recipe-local memoization of successful immutable-model lookups.

The recipe's original type/field/signature methods remain the authority. No
function lookup, failed lookup, model data, generated identity or manifest is
cached. Attach only while the recipe's original model type table is immutable.
"""
from __future__ import annotations

from functools import wraps


class _LookupCache:
    def __init__(self, recipe):
        self.recipe = recipe
        self.values = {name: {} for name in ("type", "field", "signature")}
        self.calls = {name: 0 for name in self.values}
        self.hits = {name: 0 for name in self.values}
        self.originals = {name: getattr(recipe, name) for name in self.values}

    def call(self, name, key, *args):
        self.calls[name] += 1
        cache = self.values[name]
        if key is not None and key in cache:
            self.hits[name] += 1
            return cache[key]
        # Exceptions propagate unchanged and never publish a cached result.
        result = self.originals[name](*args)
        if key is not None:
            cache[key] = result
        return result

    def report(self):
        return {name: {"calls": self.calls[name], "hits": self.hits[name],
                       "successfulEntries": len(self.values[name])}
                for name in self.values}


def attach(recipe):
    """Attach once to this recipe, preserving exact original lookup semantics.

    Standard strings/integers/list-of-integer signatures get bounded-by-model
    memoization. Unusual argument types bypass the cache so their original
    equality/indexing/exception behavior is preserved. Signature lookup still
    returns the first original match when duplicate signatures exist.
    """
    existing = getattr(recipe, "_recipe_lookup_cache", None)
    if existing is not None:
        if not isinstance(existing, _LookupCache) or existing.recipe is not recipe:
            raise ValueError("Conflicting recipe lookup cache owner")
        return existing
    cache = _LookupCache(recipe)

    @wraps(cache.originals["type"])
    def type_lookup(name):
        return cache.call("type", name if type(name) is str else None, name)

    @wraps(cache.originals["field"])
    def field_lookup(ti, name):
        key = (ti, name) if type(ti) is int and type(name) is str else None
        return cache.call("field", key, ti, name)

    @wraps(cache.originals["signature"])
    def signature_lookup(args, ret):
        key = ((tuple(args), ret) if type(args) is list and type(ret) is int
               and all(type(arg) is int for arg in args) else None)
        return cache.call("signature", key, args, ret)

    recipe.type = type_lookup
    recipe.field = field_lookup
    recipe.signature = signature_lookup
    recipe._recipe_lookup_cache = cache
    return cache
