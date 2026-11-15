# Upstream Bug Report & Fix PR Status (`OpenMinion/openminion`)

- **Filed Upstream Issue:** [`OpenMinion/openminion#766`](https://github.com/openminion/openminion/issues/766)
- **Tested Fix Branch (Ready on Fork):** [`pandu926/openminion@fix/empty-storage-path-default`](https://github.com/pandu926/openminion/tree/fix/empty-storage-path-default) (commit `8d449a3d`, `7 passed` in `tests/test_ecc403_storage_session_env_owner.py`)
- **PR Submission Protocol (Hackathon #5 Bonus Rule):**
  1. Upstream issue `#766` has been opened with minimal reproduction, expected vs actual behavior, and root cause.
  2. **Wait for an OpenMinion or Cortensor maintainer to acknowledge `#766` and confirm that a fix is in scope** (required by the Hackathon #5 Bonus rules).
  3. Once acknowledged, open the Pull Request against `dev` via:
     `https://github.com/openminion/openminion/compare/dev...pandu926:openminion:fix/empty-storage-path-default?expand=1`

---

## Issue Title
`storage: empty storage.path ("") in agents.json resolves to data_root directory and crashes RecordStoreSQLite with OperationalError`

## Issue Body

### Environment
- `openminion` version: `0.1.22` (also reproduced on `main` commit `1e058f16`)
- Python: `3.12.3`
- OS: Linux (`x86_64`)

### Description
In `agents.json`, optional path fields across OpenMinion (`runtime.memory_root_path`, `runtime.telemetry_db_path`, `runtime.session_archive_root_path`, `identity.root`, `identity.db_path`, `runtime.daemon_log_file`) use `""` (empty string) to mean *"fall back to the default path under `OPENMINION_DATA_ROOT`"*.

Because `openminion setup` writes an absolute host-specific path into `storage.path` (e.g., `/Users/alice/.openminion/state/openminion.db` or `/tmp/.../openminion.db`), developers sharing a project-scoped `agents.json` in Git naturally clear `"storage": {"path": ""}` expecting `APIRuntime.from_config_path()` to fall back to `<data_root>/state/openminion.db`.

Instead, `resolve_database_path("")` treats `""` as `Path(".")`, joins `resolved_data_root / Path(".")`, and returns the **`resolved_data_root` directory itself**, causing `RecordStoreSQLite` to call `sqlite3.connect("<data_root>")` and crash with `sqlite3.OperationalError: unable to open database file`.

### Minimal Reproduction
```python
import tempfile
from pathlib import Path
from openminion.modules.storage.runtime.context import build_runtime_storage
from openminion.modules.storage.runtime.sqlite import resolve_database_path

with tempfile.TemporaryDirectory() as tmp:
    data_root = Path(tmp) / ".openminion"
    env = {"OPENMINION_HOME": tmp, "OPENMINION_DATA_ROOT": str(data_root)}

    # 1. Path resolution returns the directory instead of state/openminion.db:
    resolved = resolve_database_path("", env=env)
    print("Resolved path:", resolved)
    # Actual:   PosixPath('<tmp>/.openminion')
    # Expected: PosixPath('<tmp>/.openminion/state/openminion.db')

    # 2. Bootstrapping storage crashes SQLite:
    build_runtime_storage("", env=env)
    # Raises: sqlite3.OperationalError: unable to open database file
```

### Expected Behavior
`resolve_database_path("")` (and whitespace-only strings) should fall back to `resolved_data_root / DEFAULT_DATABASE_PATH` (`<data_root>/state/openminion.db`), matching `resolve_database_path(None)` and all other `""` default-path fields in `OpenMinionConfig`.

### Actual Behavior
`APIRuntime.from_config_path()` fails during bootstrap with:
```text
File ".../openminion/modules/storage/record_store.py", line 324, in __init__
    self._conn = sqlite3.connect(...)
sqlite3.OperationalError: unable to open database file
```

### Proposed Minimal Fix (`src/openminion/modules/storage/runtime/sqlite.py`)
```diff
--- a/src/openminion/modules/storage/runtime/sqlite.py
+++ b/src/openminion/modules/storage/runtime/sqlite.py
@@ -42,7 +42,7 @@ def resolve_database_path(
         env=resolved_env,
     )
 
-    if database_path is None:
+    if database_path is None or not str(database_path).strip():
         candidate = resolved_data_root / DEFAULT_DATABASE_PATH
     else:
         candidate = Path(database_path).expanduser()
```
