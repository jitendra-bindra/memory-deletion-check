# Contributing

Thank you for considering a contribution. The most useful ones are adapters for
further memory systems, new cases for the existing ones, and corrections to an
expectation that misreads a system's documentation.

## Setup

```sh
git clone https://github.com/jitendra-bindra/memory-deletion-check.git
cd memory-deletion-check
make dev        # uv sync --all-groups
make check      # format check, lint, type check, tests
```

The test suite needs no API key, no network and no Docker. It drives the whole
pipeline through the fake system in `adapters/_fake_adapter.py`.

## Project layout

| Path | Content |
|---|---|
| `src/memory_deletion_check/` | The core: canaries, manifests, judging, environments, run orchestration, report, output scan, command line |
| `adapters/` | One manifest and one adapter script per system, their lock files, and the shared entry point `_child.py` |
| `tests/` | Tests of the core through its public interfaces |
| `docs/` | Method, command-line reference, contracts, adapter guide |
| `results/` | Published results |

The core uses the standard library only and never imports a tested library. Please keep
it that way; a dependency of one system must not constrain another.

## Making a change

1. Open an issue first for anything larger than a small fix, so the approach can be
   agreed before you invest time.
2. Write the test first. Tests exercise behaviour through the command line or a
   module's public functions, not internals.
3. Run `make check`. Continuous integration runs the same commands.
4. Keep comments for what the code cannot say: a constraint, an invariant, a
   workaround. Do not narrate the code.

### Adding or changing an adapter

Follow [docs/adding-a-system.md](docs/adding-a-system.md). In the pull request:

- include the report (`RESULTS.md`) of one full run, with the library version and
  models it names;
- quote the documentation behind every expectation that is not `undocumented`, and add
  it to [docs/contracts.md](docs/contracts.md);
- confirm that `check` left nothing in the library's default paths.

### Changing the pinned version of a library

Update `default_version` in the manifest, run `make lock SYSTEM=<system>`, run `check`,
re-read the docstrings quoted in the manifest, and commit the manifest, the lock file
and any changed quotes together.

## Reporting what the tool finds

If a run shows residual data in a memory system, please report it to that project
through its own channel before publishing the result, and check its security policy
first: some projects ask for private reports of data that survives deletion.

## Publishing results

Copy only `RESULTS.md`, `results.jsonl` and `meta.json` from a run folder into
`results/<system>/<library-version>/<run-id>/`, and only when the run folder contains no
`DO-NOT-PUBLISH.txt`. Never commit the `attempts/` folder.

## Licence

By contributing you agree that your contribution is licensed under the Apache License
2.0, the licence of this project.
