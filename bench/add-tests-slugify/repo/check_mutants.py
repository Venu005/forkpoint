"""Fails (exit 1) if any buggy version of slugify still passes the tests."""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ORIGINAL = Path("slugify.py").read_text()
MUTANTS = {
    "no lower-casing": ORIGINAL.replace("text = text.lower()", "text = text"),
    "punctuation kept": ORIGINAL.replace(r'r"[^a-z0-9\s-]"', r'r"[^a-zA-Z0-9\s\-!?.,]"'),
    "dashes not collapsed": ORIGINAL.replace(r'r"[\s-]+"', r'r"\s"'),
    "not trimmed": ORIGINAL.replace('text.strip("-")', "text"),
}

survivors = []
for name, source in MUTANTS.items():
    assert source != ORIGINAL, f"mutant {name!r} did not change the code"
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copytree(".", tmp, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
        Path(tmp, "slugify.py").write_text(source)
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"],
            cwd=tmp, capture_output=True, check=False,
        )
        if result.returncode == 0:
            survivors.append(name)

if survivors:
    print("Tests did not catch: " + ", ".join(survivors))
    sys.exit(1)
print("All mutants caught.")
