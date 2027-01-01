"""Checkpoint branch progress and release test results only when every branch succeeds."""

import argparse
from collections.abc import Callable
from copy import deepcopy
import json
import math
import os
from pathlib import Path, PureWindowsPath
import re
import sys
import tempfile
from typing import Any


JsonObject = dict[str, Any]
ARM_FILENAME = re.compile(r"[A-Za-z0-9_-]+")


def _object(pairs: list[tuple[str, Any]]) -> JsonObject:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _finite_json(value: Any) -> None:
    if isinstance(value, dict):
        for key, entry in value.items():
            if not isinstance(key, str):
                raise ValueError("JSON object keys must be strings")
            _finite_json(entry)
    elif isinstance(value, list):
        for entry in value:
            _finite_json(entry)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("nonfinite JSON number")
    elif value is not None and not isinstance(value, (str, int, bool)):
        raise ValueError("unsupported JSON value")


def _read_object(path: Path) -> JsonObject:
    with path.open(encoding="utf-8") as source:
        value = json.load(source, object_pairs_hook=_object)
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    _finite_json(value)
    return value


def _arms(payload: JsonObject) -> dict[str, JsonObject]:
    arms = payload.get("arms")
    if not isinstance(arms, dict) or not arms:
        raise ValueError("arms must be a nonempty object")
    for name, arm in arms.items():
        if not isinstance(name, str) or not name:
            raise ValueError("each branch needs a nonempty name")
        if not isinstance(arm, dict) or not isinstance(arm.get("final"), dict) or "test" in arm:
            raise ValueError("each branch requires a final object and no preexisting test")
    return arms


def _save(path: Path, data: JsonObject, *, exclusive: bool) -> None:
    staged = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="\n", dir=path.parent, prefix=".stage-vault-",
        delete=False,
    )
    temporary_path = Path(staged.name)
    try:
        with staged:
            json.dump(data, staged, allow_nan=False, indent=2)
            staged.write("\n")
            staged.flush()
            os.fsync(staged.fileno())
        if not exclusive:
            os.replace(temporary_path, path)
        elif os.name == "nt":
            os.rename(temporary_path, path)
        else:
            os.link(temporary_path, path)
        if os.name == "posix":
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        temporary_path.unlink(missing_ok=True)


def finish_report(out: Path, payload: JsonObject,
                  evaluate: Callable[[str, JsonObject], JsonObject]) -> JsonObject:
    partial = out.with_name(out.name + ".partial.json")
    for destination in (out, partial):
        if os.path.lexists(destination):
            raise FileExistsError(destination)
    if not isinstance(payload, dict) or {"completed", "failure", "finished", "test"} & payload.keys():
        raise ValueError("expected a report object without reserved state fields")
    _finite_json(payload)
    state = deepcopy(payload)
    arms = _arms(state)
    finished: list[str] = []
    state.update(completed=False, finished=finished)
    _save(partial, state, exclusive=True)

    tests = {}
    for name, arm in arms.items():
        try:
            result = evaluate(name, deepcopy(arm["final"]))
            if not isinstance(result, dict):
                raise ValueError("evaluation must return a JSON object")
            _finite_json(result)
            tests[name] = deepcopy(result)
        except BaseException as exc:
            state["failure"] = {"arm": name, "error_class": type(exc).__name__}
            _save(partial, state, exclusive=False)
            raise
        finished.append(name)
        _save(partial, state, exclusive=False)

    report = deepcopy(state)
    report["arms"] = {name: {**arm, "test": tests[name]}
                      for name, arm in report["arms"].items()}
    report["completed"] = True
    _save(out, report, exclusive=True)
    state["completed"] = True
    _save(partial, state, exclusive=False)
    return report


def _summary(partial: JsonObject) -> JsonObject:
    arms = _arms(partial)
    completed = partial.get("completed")
    finished = partial.get("finished")
    if not isinstance(completed, bool) or not isinstance(finished, list):
        raise ValueError("invalid checkpoint progress")
    if any(not isinstance(name, str) or name not in arms for name in finished):
        raise ValueError("checkpoint names an unknown branch")
    names = set(finished)
    if len(names) != len(finished):
        raise ValueError("duplicate finished branch")
    pending = [name for name in arms if name not in names]
    failure = partial.get("failure")
    if failure is not None and (
        not isinstance(failure, dict) or set(failure) != {"arm", "error_class"}
        or failure["arm"] not in pending or not isinstance(failure["error_class"], str)
    ):
        raise ValueError("invalid checkpoint failure")
    if completed and (pending or failure is not None):
        raise ValueError("inconsistent completion state")
    return {"completed": completed, "finished": finished, "pending": pending, "failure": failure}


def _run(input_path: Path, results_dir: Path, out: Path) -> None:
    payload = _read_object(input_path)
    filenames: set[str] = set()
    for name in _arms(payload):
        if not ARM_FILENAME.fullmatch(name) or PureWindowsPath(name).is_reserved():
            raise ValueError("invalid branch filename")
        filename = os.path.normcase(name)
        if filename in filenames:
            raise ValueError("branch names resolve to the same filename")
        filenames.add(filename)
    directory = results_dir.resolve()

    def read_test(name: str, final: JsonObject) -> JsonObject:
        path = (directory / (name + ".json")).resolve()
        if path.parent != directory:
            raise ValueError("result file escapes its directory")
        return _read_object(path)

    finish_report(out, payload, read_test)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="read per-branch test results and release a report")
    run.add_argument("input", type=Path, metavar="INPUT.json")
    run.add_argument("results", type=Path, metavar="RESULTS_DIR")
    run.add_argument("output", type=Path, metavar="OUT.json")
    inspect = commands.add_parser("inspect", help="summarize a checkpoint without showing test values")
    inspect.add_argument("partial", type=Path, metavar="PARTIAL.json")
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            _run(args.input, args.results, args.output)
        else:
            print(json.dumps(_summary(_read_object(args.partial)), allow_nan=False))
    except (ValueError, OSError, RecursionError) as exc:
        print(f"stage_vault: {type(exc).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
