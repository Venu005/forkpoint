from notes_cli import main


def test_add_and_list(tmp_path):
    path = tmp_path / "notes.json"
    assert main(["add", "buy milk"], path) == "added note 1"
    main(["add", "call Ada"], path)
    assert main(["list"], path) == "1. buy milk\n2. call Ada"
