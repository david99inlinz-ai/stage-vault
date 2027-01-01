# Stage Vault

A small, offline report assembler for jobs with several branches. Keep every branch's input summary if the last step fails. Publish result values together only after the entire set is ready.

Python 3.11+ with the standard library. Use a local directory that only you are writing to. No runner, external service or model is required.

## Try a failure first

Save this as `work.json` and create a directory named `results`.

```json
{
  "arms": {
    "left": {"final": {"revision": 3}},
    "right": {"final": {"revision": 8}}
  }
}
```

Put `{"score": 12}` in `results/left.json`. Leave the other file absent.

```sh
python stage_vault.py run work.json results first.json
python stage_vault.py inspect first.json.partial.json
```

The first command exits with a nonzero status. The second shows the completion order and failed branch.

```json
{"completed":false,"finished":["left"],"pending":["right"],"failure":{"arm":"right","error_class":"FileNotFoundError"}}
```

The checkpoint holds the input summaries and any supplied metadata, with no score from the first result. There is no new `first.json`. Put `{"score": 18}` in `results/right.json` and use a fresh output name.

```sh
python stage_vault.py run work.json results report.json
python stage_vault.py inspect report.json.partial.json
python -m unittest -v
```

Both scores are now present under `arms.<name>.test` in `report.json`. Its companion checkpoint records completion and names only, in addition to your original input. The earlier failed checkpoint stays untouched.

## Library

```python
from pathlib import Path
from stage_vault import finish_report

work = {"arms": {"a": {"final": {"revision": 2}}}}
report = finish_report(Path("new.json"), work, lambda name, final: {"revision_seen": final["revision"]})
```

Each callback receives a copy of one branch's final metadata. The tool saves the starting state before the first callback and records each completed name in input order. An exception preserves its type and branch in the checkpoint and propagates to the caller. Results stay in memory until the last callback succeeds. No callback is retried. If the job has side effects or a one-time evaluation policy, inspect the checkpoint and the external job state before deciding what to do next. There is no automatic resume.

## File contract

- Supply UTF-8 JSON objects with a nonempty `arms` mapping. Every branch must contain a `final` object. Reserve `test` on each arm and `test`, `failure`, `finished`, `completed` at the top level. Duplicate keys and nonfinite values are rejected. The CLI accepts ASCII letters, digits, underscores and hyphens in portable branch filenames.
- Each result is a JSON object in `RESULTS_DIR/NAME.json`. Input metadata is copied into the checkpoint. Leave confidential information and result values out of the input. Normal Python JSON number conversion applies. Encode precision-sensitive identifiers as strings.
- Final output and its checkpoint must both be new. The output directory must exist. The checkpoint is retained after success. On POSIX, the destination filesystem must support hard links and directory sync.
- Writes are staged and flushed locally. Each file is published separately. After interruption between publishing the final report and updating the checkpoint, a complete report can coexist with an older checkpoint. Check the final file first. A disk failure may leave only the last successfully saved state. This tool does not back up binary data or recreate missing files.

## Origin and reproducibility

[DeepLense-AI-Scientist #1339](https://github.com/ML4SCI/DeepLense-AI-Scientist/issues/1339) describes an evaluation failure before the combined report was saved. Stage Vault is a separate, general-purpose implementation. The optional [pinned patch and replay](REPLAY.md) demonstrate the original report-writing issue on synthetic inputs. They are independent of the CLI. See [NOTICE](NOTICE) for credit.
