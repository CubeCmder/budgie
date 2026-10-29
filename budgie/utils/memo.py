from __future__ import annotations

import functools
from typing import Callable, Concatenate, ParamSpec, TypeVar

S = TypeVar("S")
P = ParamSpec("P")
R = TypeVar("R")


def instance_cache(method: Callable[Concatenate[S, P], R]) -> Callable[Concatenate[S, P], R]:
    """Memoize a method per instance, keyed by its arguments.

    The cache lives in the instance's own ``__dict__`` (the same trick
    ``functools.cached_property`` uses to work on frozen dataclasses), so it
    is garbage-collected with the instance. Unlike ``functools.lru_cache`` on
    a method, it never hashes or retains ``self`` and cannot leak instances.

    Intended for methods of immutable objects: since ``self`` never changes,
    a cached result never goes stale. Methods that raise are not cached, so
    validation failures are re-raised on every call.

    Parameters
    ----------
    method : Callable[Concatenate[S, P], R]
        The method to memoize. All arguments after ``self`` must be hashable.
        The instance must have a ``__dict__`` (i.e. no ``__slots__``).

    Returns
    -------
    Callable[Concatenate[S, P], R]
        A wrapper with the same signature. Repeated calls with equal
        arguments return the identical object computed by the first call,
        even when threads race (see the ``setdefault`` below).
    """
    attr = f"_instance_cache_{method.__qualname__}"

    @functools.wraps(method)
    def wrapper(self: S, *args: P.args, **kwargs: P.kwargs) -> R:
        cache: dict[tuple, R] = self.__dict__.setdefault(attr, {})
        key = (args, frozenset(kwargs.items()))
        try:
            return cache[key]
        except KeyError:
            pass
        # setdefault is atomic under the GIL: if two threads race, both get
        # back the first stored value, so callers always see one canonical object.
        return cache.setdefault(key, method(self, *args, **kwargs))

    return wrapper
