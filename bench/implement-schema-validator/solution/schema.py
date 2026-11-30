_CHECKS = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}


def validate(value, schema: dict, path: str = "$") -> list[str]:
    """Return a list of error strings (empty when ``value`` is valid).

    Supported schema keys:
      type: "object" | "array" | "string" | "integer" | "number" | "boolean" | "null"
      properties: {name: schema}   (object)
      required: [names]            (object)
      items: schema                (array; applied to every element)
      enum: [allowed values]
    Errors look like "$.user.age: expected integer" or "$.tags[1]: expected string",
    "$: missing required property 'id'", "$.color: 'pink' is not one of ['red', 'blue']".
    Booleans are not integers or numbers. Unknown keys are ignored.
    """
    expected = schema.get("type")
    if expected is not None and not _CHECKS[expected](value):
        return [f"{path}: expected {expected}"]
    errors = []
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} is not one of {schema['enum']!r}")
    if isinstance(value, dict):
        for name in schema.get("required", []):
            if name not in value:
                errors.append(f"{path}: missing required property {name!r}")
        for name, sub in schema.get("properties", {}).items():
            if name in value:
                errors.extend(validate(value[name], sub, f"{path}.{name}"))
    if isinstance(value, list) and "items" in schema:
        for index, item in enumerate(value):
            errors.extend(validate(item, schema["items"], f"{path}[{index}]"))
    return errors
