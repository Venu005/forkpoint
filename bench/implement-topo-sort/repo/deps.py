class CycleError(ValueError):
    """Raised when dependencies form a cycle; ``cycle`` lists it, e.g. ['a', 'b', 'a']."""

    def __init__(self, cycle: list[str]):
        super().__init__(" -> ".join(cycle))
        self.cycle = cycle


def build_order(deps: dict[str, list[str]]) -> list[str]:
    """Order tasks so each comes after its dependencies.

    ``deps`` maps a task to the tasks it depends on; tasks that only appear as
    dependencies count too. Among tasks that are ready at the same time, pick
    alphabetically. Raise CycleError if there is a cycle.
    """
    raise NotImplementedError
