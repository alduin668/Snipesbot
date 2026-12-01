# SnipesBot cleanup notes

This cleanup makes `snipesbot/` the single canonical application source tree.
The former duplicate top-level `analysis/`, `services/`, `store/`, `web/`, and
`slack_app/` trees (plus their duplicate single-file modules) were removed.
The newer Graph and Compare implementation was merged into the canonical
package before those duplicates were removed, including the SQL graph store,
roster and name-matching services, API blueprints, and frontend modules.

Other organization changes:

- Removed the generated `.pytest_cache/` directory.
- Removed obsolete JSON-era files under `old/` and the superseded one-time
  `install_name_matching.py` patch helper.
- Moved the historical `snipesbot-changes.patch` into
  `docs/archive/patches/`; it is reference material, not runtime code.
- Updated systemd units to run the package CLI from `/opt/snipesbot` and its
  `venv`, matching the current deployment layout.
- Updated the README's project map and deployment description.

No `.env`, database, archive, photos, or user data were included or changed.

## Validation performed

- Python `compileall`: passed.
- CLI `python -m snipesbot --help`: passed (with temporary local Slack SDK
  import stubs because the sandbox could not install external packages).
- 168 Python tests passed with temporary local Slack SDK/Bolt import stubs;
  three tests were deselected because Flask and the real Bolt request classes
  are not installed in this sandbox.
- SQL Graph aggregation/true-matrix merge and name-matching smoke checks: passed.
- Graph frontend layout tests: 10 passed.
- Frontend JavaScript syntax checks: passed.

The complete web/API and jsdom integration suites still need the project
runtime/dev dependencies from `requirements-dev.txt` and
`tests/frontend/package.json`. The sandbox had no package-network access, so
those dependency-backed integration tests could not be run here.
