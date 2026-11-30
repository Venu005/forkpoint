import functools


def retry(times: int):
    """Decorator: call the function up to ``times`` times until it doesn't raise.

    Re-raise the last exception if every attempt fails. Keep the wrapped
    function's name and docstring. ``times`` must be at least 1 (ValueError).
    """
    if times < 1:
        raise ValueError("times must be at least 1")

    def decorate(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            for attempt in range(times):
                try:
                    return func(*args, **kwargs)
                except Exception:
                    if attempt == times - 1:
                        raise
            return None

        return wrapper

    return decorate
