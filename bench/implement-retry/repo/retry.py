def retry(times: int):
    """Decorator: call the function up to ``times`` times until it doesn't raise.

    Re-raise the last exception if every attempt fails. Keep the wrapped
    function's name and docstring. ``times`` must be at least 1 (ValueError).
    """
    raise NotImplementedError
