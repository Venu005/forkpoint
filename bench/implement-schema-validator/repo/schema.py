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
    raise NotImplementedError
