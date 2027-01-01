# Reproduce the report failure

Use a disposable, clean source copy of [ML4SCI/DeepLense-AI-Scientist at a23a3243](https://github.com/ML4SCI/DeepLense-AI-Scientist/commit/a23a3243d0016e86f749d4acdd31c7f825c86ae0). The reviewed source is [scripts/run_paper_experiment.py](https://github.com/ML4SCI/DeepLense-AI-Scientist/blob/a23a3243d0016e86f749d4acdd31c7f825c86ae0/scripts/run_paper_experiment.py#L297-L341). The patch is supplied here for local verification. No changes have been made to that repository.

The original script already saves partial progress in two earlier failure paths. An exception during the final evaluation escapes before the combined JSON is written. The patch catches ordinary evaluation exceptions, uses the existing partial writer, records the exception class, timings, search state and both completed branch summaries and trajectories, and returns 1. It includes no test metrics. The exception traceback goes to standard error. An interrupt still propagates. Input discovery stays in the original final phase.

## Replay in a scratch copy

Keep the Stage Vault folder alongside the source copy. Run these commands from the root of the source copy with LF line endings and no local edits to the target file.

```sh
python ../stage-vault/replay_report.py scripts/run_paper_experiment.py
git -c core.autocrlf=false apply --check ../stage-vault/phase-c.patch
git -c core.autocrlf=false apply ../stage-vault/phase-c.patch
python ../stage-vault/replay_report.py scripts/run_paper_experiment.py
git -c core.autocrlf=false apply -R ../stage-vault/phase-c.patch
```

The replay accepts only the original and patched file digests (SHA-256 after CRLF normalization). It compiles selected, reviewed lines for partial writing, the evaluation loop, the output path assignment and the final report path. It never imports the upstream package. Local stand-ins provide an empty-folder error, fake state serialization, a second-branch error, an interrupt and successful results. Each case runs both with an unused path and with an existing synthetic report.

| Case | Original | With patch |
|---|---|---|
| Empty synthetic folder | ValueError, no partial file | Both summaries, no test metrics |
| Second branch fails | RuntimeError, no partial file | Both summaries, no test metrics |
| Interrupt | Propagates | Propagates |
| Success | Complete report | Identical output bytes |

Existing final files survived all failed cases. With a successful run, the original script's normal overwrite behavior is unchanged. Its existing partial writer can replace an older partial file and still needs writable storage. The standalone CLI uses distinct exclusive output names and a different checkpoint scheme. Its file format is independent.

This verifies the report loss and recovery path. No model files, training data, remote services or actual evaluations were used. The test does not establish that weight files were deleted, and cannot recover unrecorded work from a past failure.

Original digest: `a92fc8c47dbe5836c93b150dff24eb7a3a07019a6cdd0bfa498a6c2a9ba24064`

Patched digest: `8eb44d895f78e6b9e597db58a6f917b340086b3b404f7a280f5b77ca858d7353`
