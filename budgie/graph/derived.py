"""``@derived``: a memoized pure function of a graph (design 3.8 and 3.10).

A derived value (a joined view, a sorted list, a total) is computed from the graph, never stored in it. The
cache lives *outside* the graph, in the decorated function, and holds three bounds:

* it is keyed by the graph **weakly**, so a graph that nothing else holds (an old undo step) takes its entries
  with it, and the cache never keeps a graph alive;
* each graph keeps at most ``entries`` results (least recently used goes first);
* at most ``graphs`` graphs are remembered at a time (the least recently used graph goes first), so a session
  that walks through 200 undo steps does not keep 200 caches.

Because the key is weak, **a result must not hold the graph that made it** (a ``Map`` from ``graph.all`` or a
list of records is fine; an object that stores ``graph`` is not): it would keep its own cache entry, and so the
graph, alive for ever.

The function must be pure: the same graph and arguments always give the same answer. Arguments must be
hashable. An exception is not cached. Several threads may call at once: lookups and updates take a lock, the
function itself runs outside it (so one derived function may call another), and when two threads miss on the
same key both compute and the first result stays.
"""
from __future__ import annotations

import functools
import threading
import weakref
from collections import OrderedDict
from collections.abc import Callable, Hashable
from typing import Any, Concatenate, NamedTuple, Protocol, overload

from budgie.graph.graph import Graph

#: Results kept for each graph, by default.
DEFAULT_ENTRIES = 128
#: Graphs remembered at a time, by default.
DEFAULT_GRAPHS = 8


class CacheInfo(NamedTuple):
    """What a derived function's cache holds and how it has been used.

    Attributes
    ----------
    hits : int
        Calls answered from the cache.
    misses : int
        Calls that computed (including ones that raised).
    graphs : int
        Live graphs with at least one entry now.
    entries : int
        Results held now, over all graphs.
    """

    hits: int
    misses: int
    graphs: int
    entries: int


class Derived[**P, R](Protocol):
    """A function of a graph that remembers its answers; calling it looks like calling the original."""

    __wrapped__: Callable[..., R]

    def __call__(self, graph: Graph, /, *args: P.args, **kwargs: P.kwargs) -> R:
        """The answer for ``graph`` and the arguments: remembered when it was computed before."""
        ...

    def cache_info(self) -> CacheInfo:
        """Counters and sizes of the cache."""
        ...

    def cache_clear(self) -> None:
        """Forget every answer for every graph."""
        ...


class _Cache[R]:
    """The bounded, weakly keyed store behind one derived function."""

    def __init__(self, entries: int, graphs: int) -> None:
        self._entries = entries
        self._graphs = graphs
        # Reentrant because a weakref callback may run (and want the lock) while this thread holds it.
        self._lock = threading.RLock()
        # Keyed by a weak reference: equal while the graph lives, so a fresh ``ref(graph)`` finds the entry.
        self._store: OrderedDict[weakref.ref[Graph], OrderedDict[Hashable, R]] = OrderedDict()
        self.hits = 0
        self.misses = 0

    def _forget(self, dead: weakref.ref[Graph]) -> None:
        """Weakref callback: the graph was collected, so drop its entries."""
        with self._lock:
            self._store.pop(dead, None)

    def lookup(self, graph: Graph, key: Hashable) -> tuple[bool, R | None]:
        """``(True, value)`` when the answer is held (and now the most recently used), else ``(False, None)``."""
        with self._lock:
            mine = self._store.get(weakref.ref(graph))
            if mine is not None and key in mine:
                self._store.move_to_end(weakref.ref(graph))
                mine.move_to_end(key)
                self.hits += 1
                return True, mine[key]
            self.misses += 1
            return False, None

    def remember(self, graph: Graph, key: Hashable, value: R) -> R:
        """Store an answer, evict past the bounds, and return the answer the cache now holds for the key."""
        with self._lock:
            handle = weakref.ref(graph, self._forget)
            mine = self._store.get(handle)
            if mine is None:
                mine = self._store[handle] = OrderedDict()
                while len(self._store) > self._graphs:
                    self._store.popitem(last=False)
            else:
                self._store.move_to_end(handle)
            if key in mine:  # another thread got there first: keep its answer so all callers agree
                return mine[key]
            mine[key] = value
            while len(mine) > self._entries:
                mine.popitem(last=False)
            return value

    def info(self) -> CacheInfo:
        with self._lock:
            return CacheInfo(self.hits, self.misses, len(self._store), sum(len(each) for each in self._store.values()))

    def clear(self) -> None:
        with self._lock:
            self._store.clear()
            self.hits = self.misses = 0


@overload
def derived[**P, R](function: Callable[Concatenate[Graph, P], R], /) -> Derived[P, R]: ...
@overload
def derived[**P, R](*, entries: int = ..., graphs: int = ...) -> Callable[[Callable[Concatenate[Graph, P], R]], Derived[P, R]]: ...
def derived(function: Callable[..., Any] | None = None, /, *, entries: int = DEFAULT_ENTRIES,
            graphs: int = DEFAULT_GRAPHS) -> Any:
    """Memoize a pure function whose first argument is a ``Graph``.

    Use it bare (``@derived``) or with bounds (``@derived(entries=16, graphs=4)``).

    Parameters
    ----------
    function : Callable[Concatenate[Graph, P], R] | None
        The function. Its first argument is the graph (passed by position); the others must be hashable.
    entries : int
        Results kept for each graph, at least 1. The least recently used is dropped first.
    graphs : int
        Graphs remembered at once, at least 1. The least recently used graph and its results are dropped first.

    Returns
    -------
    Derived[P, R]
        A function with the same signature that answers from the cache when the graph (by identity) and the
        arguments were seen, and that has ``cache_info()`` and ``cache_clear()``. With bounds and no function,
        the decorator to apply.

    Raises
    ------
    ValueError
        When a bound is below 1.
    TypeError
        When called with a first argument that is not a ``Graph``, or with an unhashable argument.
    """
    if entries < 1 or graphs < 1:
        raise ValueError("derived: entries and graphs must be at least 1")

    def decorate(inner: Callable[..., Any]) -> Any:
        cache: _Cache[Any] = _Cache(entries, graphs)

        @functools.wraps(inner)
        def wrapper(graph: Graph, /, *args: Any, **kwargs: Any) -> Any:
            if not isinstance(graph, Graph):
                raise TypeError(f"{inner.__qualname__} is derived: its first argument must be a Graph, not {graph!r}")
            key: Hashable = (args, frozenset(kwargs.items())) if kwargs else args
            hash(key)  # an unhashable argument fails here with Python's own message
            found, value = cache.lookup(graph, key)
            if found:
                return value
            return cache.remember(graph, key, inner(graph, *args, **kwargs))

        wrapper.cache_info = cache.info  # type: ignore[attr-defined]
        wrapper.cache_clear = cache.clear  # type: ignore[attr-defined]
        return wrapper

    return decorate if function is None else decorate(function)
