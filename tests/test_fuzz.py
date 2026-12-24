import importlib.util
from pathlib import Path


def _load_harness():
    path = Path(__file__).resolve().parents[1] / "scripts" / "fuzz_harness.py"
    spec = importlib.util.spec_from_file_location("fuzz_harness", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_fuzz_harness_smoke():
    harness = _load_harness()
    report = harness.run_fuzz(seed=2026, cases=40, target="all", timeout_s=15.0)
    assert report["ansi"]["cases"] >= 40
    assert report["profile"]["cases"] >= 40
    assert report["image"]["cases"] == 40
    assert report["export_cli"]["exported"] == 40
    assert report["export_cli"]["cli_checked"] >= 6
