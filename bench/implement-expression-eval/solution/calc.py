import re

_TOKEN = re.compile(r"\s*(?:(\d+\.?\d*|\.\d+)|(.))")


def _tokens(expression: str) -> list[str]:
    tokens = []
    for number, op in _TOKEN.findall(expression):
        if number:
            tokens.append(number)
        elif op.strip():
            if op not in "+-*/()":
                raise ValueError(f"unexpected character {op!r}")
            tokens.append(op)
    return tokens


def evaluate(expression: str) -> float:
    """Evaluate an arithmetic expression such as "2 + 3 * (4 - 1)".

    Supports + - * /, parentheses, unary minus and spaces; / is true division.
    Raise ValueError for malformed input or division by zero.
    """
    tokens = _tokens(expression)
    position = 0

    def peek():
        return tokens[position] if position < len(tokens) else None

    def take():
        nonlocal position
        if position >= len(tokens):
            raise ValueError("unexpected end of expression")
        position += 1
        return tokens[position - 1]

    def expr():
        value = term()
        while peek() in ("+", "-"):
            value = value + term() if take() == "+" else value - term()
        return value

    def term():
        value = factor()
        while peek() in ("*", "/"):
            if take() == "*":
                value *= factor()
            else:
                divisor = factor()
                if divisor == 0:
                    raise ValueError("division by zero")
                value /= divisor
        return value

    def factor():
        token = take()
        if token == "-":
            return -factor()
        if token == "(":
            value = expr()
            if take() != ")":
                raise ValueError("missing )")
            return value
        try:
            return float(token)
        except ValueError:
            raise ValueError(f"unexpected token {token!r}") from None

    result = expr()
    if position != len(tokens):
        raise ValueError(f"unexpected token {tokens[position]!r}")
    return result
