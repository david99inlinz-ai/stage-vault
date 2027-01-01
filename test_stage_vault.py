import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from stage_vault import finish_report


def inputs():
    return {
        "source": "synthetic",
        "arms": {
            "left": {"final": {"revision": 3}, "trajectory": [1, 2, 3]},
            "right": {"final": {"revision": 8}, "trajectory": [4, 8]},
        },
    }


class ReportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.out = self.folder / "run.json"
        self.partial = self.folder / "run.json.partial.json"
        self.source = self.folder / "input.json"
        self.source.write_text(json.dumps(inputs()), encoding="utf-8")

    def read_partial(self):
        data = json.loads(self.partial.read_bytes())
        self.assertEqual(data["arms"], inputs()["arms"])
        self.assertNotIn("SECRET_MARKER", str(data))
        return data

    def cli(self, *args):
        return subprocess.run(
            [sys.executable, "-B", str(Path(__file__).with_name("stage_vault.py")), *map(str, args)],
            check=False, capture_output=True,
        )

    def test_success_observes_progress_and_returns_all_results(self):
        values = inputs()
        returned = {}

        def evaluate(name, final):
            checkpoint = self.read_partial()
            self.assertFalse(checkpoint["completed"])
            self.assertEqual(checkpoint["finished"], [] if name == "left" else ["left"])
            self.assertFalse(self.out.exists())
            final["revision"] = 20
            returned["value"] = name
            return returned

        report = finish_report(self.out, values, evaluate)
        self.assertEqual(values, inputs())
        self.assertEqual(report, json.loads(self.out.read_bytes()))
        self.assertTrue(report["completed"])
        self.assertTrue(self.read_partial()["completed"])
        for name, arm in report["arms"].items():
            self.assertEqual(arm["test"], {"value": name})
            self.assertEqual(arm["final"], inputs()["arms"][name]["final"])

    def test_failure_after_first_result_leaves_no_test_numbers(self):
        error = RuntimeError("SECRET_MARKER")

        def evaluate(name, final):
            if name == "right":
                raise error
            return {"metric": "SECRET_MARKER"}

        with self.assertRaises(RuntimeError) as result:
            finish_report(self.out, inputs(), evaluate)
        self.assertIs(result.exception, error)
        saved = self.read_partial()
        self.assertFalse(saved["completed"])
        self.assertEqual(saved["finished"], ["left"])
        self.assertEqual(saved["failure"], {"arm": "right", "error_class": "RuntimeError"})
        self.assertFalse(self.out.exists())

    def test_interrupt_is_propagated(self):
        def interrupted(*args):
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            finish_report(self.out, inputs(), interrupted)
        self.assertEqual(self.read_partial()["finished"], [])
        self.assertFalse(self.out.exists())

    def test_preexisting_paths_skip_callbacks(self):
        for existing in (self.out, self.partial):
            existing.write_bytes(b"prior")
            with self.assertRaises(FileExistsError):
                finish_report(self.out, inputs(), lambda *_: self.fail("must not call"))
            self.assertEqual(existing.read_bytes(), b"prior")
            existing.unlink()

    def test_newly_created_destination_wins(self):
        def evaluate(name, final):
            if name == "right":
                self.out.write_bytes(b"other writer")
            return {}

        with self.assertRaises(FileExistsError):
            finish_report(self.out, inputs(), evaluate)
        self.assertEqual(self.out.read_bytes(), b"other writer")
        self.assertFalse(self.read_partial()["completed"])
        self.assertEqual(list(self.folder.glob(".stage-vault-*")), [])

    def test_invalid_payload_stops_before_start(self):
        bad = [dict(), {"arms": {}}, {"arms": {"": {"final": {}}}},
               {"arms": {"A": {"final": {}, "test": {}}}}, {"arms": {"A": {"final": None}}}]
        bad.extend({**inputs(), key: None} for key in ("finished", "test", "failure", "completed"))
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError):
                finish_report(self.out, value, lambda *_: {})
            self.assertFalse(self.partial.exists())

    def test_reject_invalid_evaluation(self):
        with self.assertRaises(ValueError):
            finish_report(self.out, inputs(), lambda *_: {"bad": float("inf")})
        self.assertFalse(self.out.exists())
        self.assertEqual(self.read_partial()["failure"]["error_class"], "ValueError")

    def test_cli_missing_file_and_inspection(self):
        (self.folder / "left.json").write_bytes(b'{"metric":"SECRET_MARKER"}')
        run = self.cli("run", self.source, self.folder, self.out)
        self.assertNotEqual(run.returncode, 0)
        self.assertNotIn(b"SECRET_MARKER", run.stderr)
        self.assertFalse(self.out.exists())
        self.read_partial()
        view = self.cli("inspect", self.partial)
        self.assertEqual(view.returncode, 0)
        self.assertEqual(json.loads(view.stdout), {
            "completed": False, "finished": ["left"], "pending": ["right"],
            "failure": {"arm": "right", "error_class": "FileNotFoundError"},
        })

    def test_cli_success(self):
        for name in ("left", "right"):
            (self.folder / (name + ".json")).write_bytes(b'{"count":7}')
        self.assertEqual(self.cli("run", self.source, self.folder, self.out).returncode, 0)
        self.assertEqual(json.loads(self.out.read_bytes())["arms"]["right"]["test"], {"count": 7})
        self.assertEqual(json.loads(self.cli("inspect", self.partial).stdout)["pending"], [])

    def test_cli_rejects_ambiguous_input(self):
        for data in (b'{"arms":1,"arms":{}}', b'{"arms":{"../a":{"final":{}}}}',
                     b'{"arms":{"left":{"final":{"x":1e9999}}}}'):
            self.source.write_bytes(data)
            self.assertNotEqual(self.cli("run", self.source, self.folder, self.out).returncode, 0)
            self.assertFalse(self.partial.exists())

    def test_cli_rejects_malformed_result(self):
        (self.folder / "left.json").write_bytes(b'{"a":1,"a":2}')
        self.assertNotEqual(self.cli("run", self.source, self.folder, self.out).returncode, 0)
        self.assertEqual(self.read_partial()["failure"]["arm"], "left")

    def test_inspect_rejects_inconsistent_progress(self):
        data = copy.deepcopy(inputs())
        data.update(completed=True, finished=["left"])
        self.partial.write_text(json.dumps(data), encoding="utf-8")
        self.assertNotEqual(self.cli("inspect", self.partial).returncode, 0)


if __name__ == "__main__":
    unittest.main()
