# CLAUDE.md

Research prototype: life2vec-light + HL7 AI Transparency on FHIR (R4 4.0.1, IG `hl7.fhir.uv.aitransparency#1.0.0`).

## Ground rules
- Synthetic data only. Never fetch real registry data, CPR numbers or the restricted life2vec weights.
- Never invent FHIR profiles, canonical URLs or codes. Copy them from the pinned packages in `upstream-pins.json`. The GitHub `main` of aitransparency-ig is **not** 1.0.0.
- Don't modify `third_party/life2vec-light`. Extend it by subclassing in `adapters/life2vec/`.
- Never report validation success unless the HL7 validator actually ran. Keep L1 (validator) and L2 (app rules) results separate.
- Don't present mock inference as real. Don't present exploratory hypotheses as validated or causal.
- Don't push, publish or deploy without explicit permission.
- Keep `IMPLEMENTATION_STATUS.md` current after each phase, including test results that were actually run.

## Layout
See `docs/architecture.md`. Generated artifacts go under `var/`, which is git-ignored.
