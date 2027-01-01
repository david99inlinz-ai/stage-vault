"""Replay the pinned report-writing path with synthetic objects and a local temporary folder."""

import argparse
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import traceback
from types import SimpleNamespace

VERSIONS = {
    "a92fc8c47dbe5836c93b150dff24eb7a3a07019a6cdd0bfa498a6c2a9ba24064": "original",
    "8eb44d895f78e6b9e597db58a6f917b340086b3b404f7a280f5b77ca858d7353": "patched",
}


def fragments(path: Path) -> tuple[str, str]:
    source = path.read_bytes().replace(b"\r\n", b"\n")
    version = VERSIONS.get(hashlib.sha256(source).hexdigest())
    if version is None:
        raise ValueError("Use the exact pinned source or the exact patched version.")
    lines = source.decode("utf-8").splitlines(keepends=True)
    end = 341 if version == "original" else 363
    return version, ("from __future__ import annotations\n" +
                     "".join(lines[51:68]) + "".join(lines[92:109]) +
                     "\ndef run_tail():\n" + lines[152] + "".join(lines[296:end]))


class Snapshot:
    def __init__(self, name: str):
        self.name = name

    def model_dump(self, *, mode: str, exclude=None):
        assert mode == "json"
        if self.name != "search":
            assert isinstance(exclude, dict)
            assert exclude["runs"]["__all__"]["infer_result"] == {
                "predictions", "probabilities", "true_labels"
            }
        return {"name": self.name}


def scenario(version: str, source: str, case: str, folder: Path, preexisting: bool):
    out = folder / "report.json"
    partial = folder / "report.partial.json"
    previous = b'{"earlier":true}'
    if preexisting:
        out.write_bytes(previous)
    calls: list[str] = []
    names = ("first", "second")
    completed = {k: {"weights_path": k + ".bin", "val_accuracy": 0.75,
                     "val_macro_auc": None} for k in names}
    args = SimpleNamespace(out_json=str(out), test_root=str(folder / "empty"))
    Path(args.test_root).mkdir()

    def ref(root, classes):
        calls.append("load")
        if case == "empty" and not any(Path(root).iterdir()):
            raise ValueError("empty synthetic folder")
        return SimpleNamespace(num_samples=2)

    def infer(path, test_ref):
        calls.append(path)
        if case == "interrupt":
            raise KeyboardInterrupt
        if case == "second" and path == "second.bin":
            raise RuntimeError("second result unavailable")
        return SimpleNamespace(accuracy=0.812375)

    ns: dict[str, object] = dict(os=os, sys=sys, traceback=traceback, json=json, args=args,
              time=SimpleNamespace(monotonic=lambda: 10.0), timings={"phase_a_s": 0.5},
              arm_states={k: Snapshot(k) for k in names}, arms_final=completed,
              classes=["synthetic"], result=Snapshot("search"), llm_id="stub",
              _ref=ref, _print_state=lambda *a: None,
              TorchInferBackend=lambda: SimpleNamespace(infer=infer),
              compute_analysis=lambda *a: SimpleNamespace(macro_auc=None, per_class={}, confusion_matrix=[]))
    exec(compile(source, "<pinned report path>", "exec"), ns)
    run_tail = ns["run_tail"]
    assert callable(run_tail)
    errors = io.StringIO()
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(errors):
        try:
            result = run_tail()
        except (KeyboardInterrupt, ValueError, RuntimeError) as error:
            result = type(error).__name__
    expected_calls = ["load"] if case == "empty" else ["load", "first.bin"]
    if case in ("success", "second"):
        expected_calls.append("second.bin")
    assert calls == expected_calls, calls
    if case == "success":
        assert result == 0 and not partial.exists()
        got = json.loads(out.read_bytes())
        assert set(got) == {"llm", "search", "arms", "timings_s"}
        for name in names:
            assert got["arms"][name]["test"]["test_accuracy"] == 0.812375
        return hashlib.sha256(out.read_bytes()).hexdigest()
    assert (out.read_bytes() == previous if preexisting else not out.exists())
    if case == "interrupt":
        assert result == "KeyboardInterrupt" and not partial.exists()
        return "interrupted"
    error_type = "ValueError" if case == "empty" else "RuntimeError"
    if version == "original":
        assert result == error_type and not partial.exists()
        return "no partial report"
    assert result == 1 and error_type in errors.getvalue() and "Traceback" in errors.getvalue()
    report = json.loads(partial.read_bytes())
    assert report["completed"] is False and report["failed_phase"] == "test_evaluation"
    assert report["error_class"] == error_type and report["search"] == {"name": "search"}
    assert set(report["arms"]) == set(names)
    for name in names:
        assert report["arms"][name] == {"final": completed[name], "trajectory": {"name": name}}
    assert b"0.812375" not in partial.read_bytes()
    return "two summaries, no test metrics"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("script", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("run with assertions enabled")
    version, source = fragments(args.script)
    print(version)
    for case in ("empty", "second", "interrupt", "success"):
        for old in (False, True):
            with tempfile.TemporaryDirectory() as d:
                print(case, "existing" if old else "new", scenario(version, source, case, Path(d), old))


if __name__ == "__main__":
    main()
