from schema import validate

USER = {
    "type": "object",
    "required": ["id", "name"],
    "properties": {
        "id": {"type": "integer"},
        "name": {"type": "string"},
        "score": {"type": "number"},
        "tags": {"type": "array", "items": {"type": "string"}},
        "role": {"enum": ["admin", "user"]},
        "address": {"type": "object", "required": ["city"], "properties": {"city": {"type": "string"}}},
    },
}


def test_valid():
    assert validate({"id": 1, "name": "Ada", "score": 9.5, "tags": ["x"], "role": "admin"}, USER) == []


def test_type_errors_with_paths():
    errors = validate({"id": "1", "name": "Ada", "tags": ["ok", 2]}, USER)
    assert errors == ["$.id: expected integer", "$.tags[1]: expected string"]


def test_missing_required_and_nested():
    errors = validate({"name": "Ada", "address": {}}, USER)
    assert errors == ["$: missing required property 'id'", "$.address: missing required property 'city'"]


def test_enum():
    assert validate({"id": 1, "name": "A", "role": "root"}, USER) == ["$.role: 'root' is not one of ['admin', 'user']"]


def test_booleans_are_not_numbers():
    assert validate(True, {"type": "integer"}) == ["$: expected integer"]
    assert validate(True, {"type": "number"}) == ["$: expected number"]
    assert validate(3, {"type": "number"}) == []


def test_null_and_wrong_container():
    assert validate(None, {"type": "null"}) == []
    assert validate([], {"type": "object"}) == ["$: expected object"]
