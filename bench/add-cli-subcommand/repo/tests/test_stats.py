from notes_cli import main


def test_stats(tmp_path):
    path = tmp_path / "notes.json"
    main(["add", "buy milk"], path)
    main(["add", "call Ada about the release"], path)
    assert main(["stats"], path) == "notes: 2, words: 7, longest: 5"


def test_stats_empty(tmp_path):
    assert main(["stats"], tmp_path / "none.json") == "notes: 0, words: 0, longest: 0"
