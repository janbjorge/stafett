# 0019 — No globals, rich types, no pseudo-private attributes

**Status:** accepted (2026-08-03)

## Context

Three habits keep leaking in: `get_settings()` (`config.py:142`) fetched ad hoc
deep in adapters instead of injected; time spans as bare `float` named
`*_seconds` (`config.py:78–106`), re-wrapped as `timedelta` at every use
(`pgqueuer_worker.py:89–92`); and leading-underscore fields (`self._jobs`,
`StandardWebhooksSigner._webhook`) faking Java-style `private`, which Python
does not enforce.

## Decision

1. **Semi-hard ban on globals.** Dependencies are passed in, not fetched from
   module state. Banned: module-level mutable state; reaching for a singleton
   from below the composition root; monkeypatching globals to configure.
   Allowed: immutable constants (`Final`, enums) and the composition root
   (`app.py`, `worker_factory`) which reads config once and injects it. "Semi" =
   the existing `get_settings()` cache and `app` object stay as the one read
   point; every `get_settings()` call below it is debt, not a pattern to copy.

2. **Rich types over primitives.** Model the value with the type that carries
   its meaning. Time spans are `timedelta`, never a `float`/`int` with a
   `_seconds`/`_ms` suffix; points in time are aware `datetime` (`utcnow()`); ids
   are `NewType` (ADR 0008). Raw scalars get wrapped once, at the boundary (env,
   query string, DB column, wire).

3. **No pseudo-private attributes.** No leading-underscore instance attributes
   and no name-mangling dunders to fake privacy — attributes are public.
   Encapsulate by exposing less (narrow the class, hoist state, frozen
   dataclass), not by prefixing fields. Dunder *methods* (`__init__`) and
   throwaway `_` are unaffected.

## Consequences

- Signatures tell the truth; tests pass args instead of patching a cache.
- The checker enforces units — a `timedelta` can't be mistaken for a raw count.
- New code follows all three now; reviews reject violations. Migrate on-touch:
  `config.py` floats → `timedelta`, thread `Settings` from the composition root,
  rename `_`-attributes public. Don't churn untouched files for the rename.
