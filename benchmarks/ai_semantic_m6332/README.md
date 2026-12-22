# Semantic generalization fixture groups

The development and reserved files were frozen before the M6.3.3.2 implementation. Two variants share each intent, operation and expected parameters. The split keeps whole groups together and uses separately authored reserved groups. The reserved file was not opened or executed during tuning. It is intended for an operator's independent review. Human semantic review and live provider accuracy are pending.

The fixtures contain synthetic wording and no account identifiers. The runner checks the SHA-256 of the selected file, rejects offline or mock execution of reserved groups, and requires explicit authorization and bounded budgets for live execution. It reports fixture case identifiers and measurements without storing provider output or application records. See the benchmark documentation for commands.
