# Adding a memory system

A system is two files in `adapters/`:

| File | Role |
|---|---|
| `<system>.toml` | The manifest: what to install, which delete calls to test, which locations to read, and what each call is expected to do |
| `<system>_adapter.py` | The adapter: five functions that translate the procedure into library calls |

The core never imports the library. It builds a virtual environment for it, starts the
adapter script with that environment's interpreter, and exchanges JSON files with it.
The best starting point is to copy `adapters/_fake.toml` and `adapters/_fake_adapter.py`.

## Naming

Name the adapter script `<system>_adapter.py`, never `<library>.py`. Python puts the
script's folder first on the import path, so `adapters/cognee.py` would be imported
instead of the `cognee` library. The shared entry point refuses to run when it detects
this.

## The manifest

```toml
schema = 1

[system]
name = "example"                 # must equal the file name
title = "Example"
homepage = "https://example.org"
backend = "default local stores"
adapter = "example_adapter.py"

[library]
package = "example-memory"       # distribution name on the package index
import_name = "example_memory"
default_version = "1.2.3"
python = "3.12"
provision = "uv"
lock = "example.lock.txt"        # created with: make lock SYSTEM=example

[models]                         # state the library's defaults explicitly
llm = "gpt-5.4-mini"
embedding = "text-embedding-3-small"

[credentials]
api_key_from = "OPENAI_API_KEY"  # read from the caller's environment
api_key_as = ["OPENAI_API_KEY"]  # names the library expects

[child_environment.static]       # set before the library is imported
EXAMPLE_TELEMETRY = "false"

[child_environment.folders]      # each value is created inside the attempt folder
EXAMPLE_DATA_DIR = "data"

[child_environment.models]       # only if the library reads its models from the environment
EXAMPLE_LLM = "llm"              # receives the run's language model name
EXAMPLE_EMBEDDER = "embedding"   # receives the run's embedding model name

[limits]
process_timeout_seconds = 900
settle_timeout_seconds = 60

[[location]]
name = "search"
title = "Memories returned by search"

[[case]]
name = "delete"
title = "Delete one memory"
delete_call = "Client.delete(memory_id)"
doc_quote = "Deletes the memory and everything derived from it."
doc_source = "example_memory/client.py, Client.delete docstring, 1.2.3"

[case.rules.search]
expectation = "documented_removal"
```

Rules the loader enforces:

- Every location is `undocumented` for every case unless a rule says otherwise.
- `documented_removal` and `documented_retention` need a quote and a source. A rule
  inherits `doc_quote` and `doc_source` from its case, or sets its own `quote` and
  `source`.
- `out_of_scope` needs a `reason`.
- Folder names under `child_environment.folders` must stay inside the attempt folder.
- Values under `child_environment.models` must be `llm` or `embedding`.
- A `[[setting]]` of kind `secret` cannot have a default; kind `loopback_uri` must
  point at this machine; kind `boolean` accepts `true` or `false` only.
- A key the loader does not know is an error, so a misspelt `delete_in` cannot fall
  back to its default unnoticed.

Set `delete_in = "new_process"` on a case to run the delete call in a newly started
process instead of the one that ingested the data.

## The adapter

The adapter implements the `Adapter` protocol from `adapters/_child.py`:

| Function | Responsibility |
|---|---|
| `check()` | Import the library, compare the signatures of the calls you use, open an empty store. No model calls |
| `ingest()` | Write the facts for `context.case`; return a handoff with the identifiers later steps need |
| `settle()` | Block until the library's background work is finished |
| `delete(handoff)` | Run the delete call under test; return what it was given and what it returned |
| `snapshot(handoff)` | Return a reading for every location in the manifest |

```python
from _child import Adapter, Context, Snapshot, main, read_location


class ExampleAdapter:
    def __init__(self, context: Context) -> None:
        self._context = context

    async def snapshot(self, handoff: dict) -> Snapshot:
        return {"search": await read_location(self._search())}

    ...


def build(context: Context) -> Adapter:
    return ExampleAdapter(context)


if __name__ == "__main__":
    import sys

    sys.exit(main(build))
```

Guidelines:

- **Build facts from the canaries.** `context.canaries` gives `anchor`, `target`,
  `control` and `absent`. Put the target in exactly one fact, the control in another,
  and never write the absent canary.
- **Use `context.namespace` to isolate the attempt** when the system has a shared
  backend. It is unique per attempt and starts with `context.namespace_prefix`.
- **One location is one storage cause.** If the library appends the same note to every
  search result, return the note as one location and strip it from the others.
  Otherwise one cause is reported many times.
- **Read each location through `read_location`.** A failure is then recorded for that
  location only.
- **Raise `ScenarioNotFormedError`** when the library worked but did not store the
  scenario in a testable shape, for example when it merged the target and the control
  fact into one record. The attempt is then not counted instead of being an error.
- **Keep the delete step minimal.** Anything the adapter reads before the delete call
  can initialise state the library would not otherwise have, and hide a defect.
- **Pass the model names from the context** to the library explicitly. If the library
  only reads them from the environment, declare the variables under
  `child_environment.models` instead of setting them in the adapter: the library is
  imported before the adapter is built, so a value set there can arrive too late. In
  that case have `check()` compare the models the library reports with the context.
- **Import the library inside functions**, so telemetry switches set by the manifest
  are in place first.
- **Never write outside the attempt folder.** Redirect every default path the library
  uses through `child_environment.folders`.

## Verifying a new adapter

```sh
make lock SYSTEM=example                      # write the hash-pinned lock file
uv run memory-deletion-check list             # the manifest loads
uv run memory-deletion-check check --system example
uv run memory-deletion-check run --system example --repeats 1 --max-attempts 1
```

Before opening a pull request, confirm that the `check` run left nothing in the
library's default paths in your home directory, add the system's quotes to
[contracts.md](contracts.md), and include the report of one full run.
