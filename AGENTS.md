# Project scope

This repository is donomii/linc on GitHub: a new Kitten-inspired programming
language with parallel implementations in kitten.c and kitten.rs, plus a native
compiler written in Linc under native/. Medium-sized,
coherent changes are welcome while building toward useful files, networking,
modules, and stack-effect types. Keep both implementations understandable and
their semantics aligned; document intentional differences and temporary gaps.
The recurring development schedule runs at all hours, every day.

# Sources

Use only public, open-source works as references. Record source URLs and licenses
in the README or relevant documentation. Do not consult private repositories,
unpublished work, or unrelated local implementations for design or code. Respect
licenses and attribution when incorporating upstream material.

# Development

- Read README.md and the current Git state before selecting an improvement.
- Preserve user edits. Do not reset, clean, or force-push to resolve conflicts.
- Add a focused behavioral regression test for a semantic change or bug fix.
- Run make test (shared C/Rust suite, differential tests, and native bootstrap tests).
  Run make sanitize when its compiler runtimes are available;
  report missing runtimes honestly rather than claiming the check passed.
- Update examples and documentation with behavior changes.
- Commit coherent, tested changes and push to the existing branch when requested.
- Prefer meaningful progress over churn; do not manufacture changes for a timer.
- Changes to language semantics should land in both implementations together,
  with shared regression tests. Never silently skip an implementation's failures.
- Extend the native compiler toward compiling its own source, tracking its
  supported subset explicitly. Do not claim full self-hosting until a native
  compiler can rebuild itself and pass repeatable bootstrap/conformance checks.
