from people import sort_people


def test_order():
    people = [
        {"name": "Cy", "age": 30},
        {"name": "Ann", "age": 41},
        {"name": "Bo", "age": 30},
        {"name": "Al", "age": 25},
    ]
    assert [p["name"] for p in sort_people(people)] == ["Al", "Bo", "Cy", "Ann"]


def test_does_not_mutate():
    people = [{"name": "B", "age": 2}, {"name": "A", "age": 1}]
    sort_people(people)
    assert people[0]["name"] == "B"
