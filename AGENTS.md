# Project scope

This repository is donomii/linc on GitHub: a new Kitten-inspired programming
language, starting with a single-file C proof of concept. Keep changes small and
reviewable while building toward useful files, networking, and other facilities.
The runtime currently lives in kitten.c. Preserve this simple build while it is
useful; document intentional language changes and limitations.

# Sources

Use only public, open-source works as references. Record source URLs and licenses
in the README or relevant documentation. Do not consult private repositories,
unpublished work, or unrelated local implementations for design or code. Respect
licenses and attribution when incorporating upstream material.

# Development

- Read README.md and the current Git state before selecting an improvement.
- Preserve user edits. Do not reset, clean, or force-push to resolve conflicts.
- Add a focused behavioral regression test for a semantic change or bug fix.
- Run make test. Run make sanitize when its compiler runtimes are available;
  report missing runtimes honestly rather than claiming the check passed.
- Update examples and documentation with behavior changes.
- Commit coherent, tested changes and push to the existing branch when requested.
- Prefer meaningful progress over churn; do not manufacture changes for a timer.
