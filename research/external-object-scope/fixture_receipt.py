"""Reproduce the two synthetic bundle fixtures using the test harness."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from test_external_scope import fixture_result

if __name__ == "__main__":
    result = {}
    for fmt in ("sha1", "sha256"):
        with TemporaryDirectory() as d:
            result[fmt] = fixture_result(Path(d),fmt)
    print(json.dumps(result,sort_keys=True,indent=2))
