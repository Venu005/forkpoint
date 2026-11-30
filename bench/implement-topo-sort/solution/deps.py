import heapq


class CycleError(ValueError):
    """Raised when dependencies form a cycle; ``cycle`` lists it, e.g. ['a', 'b', 'a']."""

    def __init__(self, cycle: list[str]):
        super().__init__(" -> ".join(cycle))
        self.cycle = cycle


def _find_cycle(deps: dict[str, list[str]]) -> list[str]:
    state: dict[str, int] = {}
    stack: list[str] = []

    def visit(node: str) -> list[str] | None:
        state[node] = 1
        stack.append(node)
        for dep in deps.get(node, []):
            if state.get(dep) == 1:
                return stack[stack.index(dep):] + [dep]
            if dep not in state and (found := visit(dep)):
                return found
        state[node] = 2
        stack.pop()
        return None

    for node in sorted(deps):
        if node not in state and (found := visit(node)):
            return found
    return []


def build_order(deps: dict[str, list[str]]) -> list[str]:
    """Order tasks so each comes after its dependencies.

    ``deps`` maps a task to the tasks it depends on; tasks that only appear as
    dependencies count too. Among tasks that are ready at the same time, pick
    alphabetically. Raise CycleError if there is a cycle.
    """
    nodes = set(deps) | {d for ds in deps.values() for d in ds}
    remaining = {n: set(deps.get(n, [])) for n in nodes}
    dependents: dict[str, set[str]] = {n: set() for n in nodes}
    for node, ds in remaining.items():
        for dep in ds:
            dependents[dep].add(node)
    ready = [n for n, ds in remaining.items() if not ds]
    heapq.heapify(ready)
    order = []
    while ready:
        node = heapq.heappop(ready)
        order.append(node)
        for child in sorted(dependents[node]):
            remaining[child].discard(node)
            if not remaining[child]:
                heapq.heappush(ready, child)
    if len(order) != len(nodes):
        raise CycleError(_find_cycle(deps))
    return order
