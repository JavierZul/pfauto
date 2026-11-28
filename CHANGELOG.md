# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.0] - 2026-11-29

First public release: a library to automate DIgSILENT PowerFactory 2026 SP3
through its Python API, mainly in engine mode. Grid-specific names and limits
live in `config/settings.toml` (or are passed as parameters), never in the code.

### Added

- **Connection and projects**: engine-mode connection with Python version and
  licence checks; project activation, scenario iteration that restores the
  active scenario, and write protection for listed projects and diagrams
  (`[protection]`).
- **Load flow and limits**: voltage, loading, generator cos φ and
  interconnection checks per operation scenario, with stable English result
  columns and states (`OK`, `LOW`, `HIGH`, `OVERLOAD`, ...).
- **N-1 contingency analysis**: regeneration of the study case contingencies,
  tripping of generators isolated by a step-up transformer outage, island
  classification and separate N-1 limits.
- **Short circuit**: three-phase Ik'' at every bus against breaking capacities.
- **Optimal power flow** (minimum losses) compared with the manual dispatch.
- **Quasi-dynamic simulation** of hourly load / wind / solar series (native
  `ComStatsim` or one load flow per hour), with merit-order dispatch.
- **Pruning**: which lines, transformers or units can be removed without
  violations (one by one or greedy).
- **Checks** of demand composition (`[demand]`) and design requirements
  (`[design]`).
- **Exports**: grid JSON, component and dispatch tables (Excel/CSV), a
  multi-scenario HTML/Excel report, pandapower (with load-flow comparison) and
  `.pfd` (with re-import and comparison).
- **Single-line diagram tools**: rearrange existing symbols, widen and copy
  labels, each with a restore log.
- **Model changes**: reinforcements (duplicate, new line, change type, move,
  delete), element renaming from a CSV table and temporary changes that are
  written back afterwards.
- **Validation**: a two-bus case compared with an analytic solution
  (`scripts/validate_two_bus.py`), which cleans up after itself in the
  PowerFactory recycle bin.
- **Command-line scripts** in `scripts/` sharing common options
  (`--project`, `--study-case`, `--scenario`, `--all-scenarios`, `--apply`,
  `--confirm`) through `pfauto.cli`.
- Unit tests that need no PowerFactory (fake objects and an invented grid),
  run in GitHub Actions on Windows and Ubuntu.

[Unreleased]: https://github.com/JavierZul/pfauto/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/JavierZul/pfauto/releases/tag/v0.2.0
