# Published results

Measured results are kept here, one folder per run:

```
results/<system>/<library-version>/<run-id>/
    RESULTS.md      the report
    results.jsonl   one line per attempt, with the evidence
    meta.json       library version, models, backend, seed, installed packages
```

Only these three files are copied from a run folder, and only after the output scan
passed (no `DO-NOT-PUBLISH.txt` in the run folder). Logs and stores stay local.

No results have been published yet.
