# tasteskill v2 (vendored)

Source: https://github.com/Leonxlnx/taste-skill, commit a60a36dc2bb3bb77ccf17f2f62041f5ca8a458b9 (13 Oct 2026),
by Leonxlnx, MIT licence (LICENSE beside this file).

Neyvia adapts `scripts/draw.mjs` to reserve a feasible bold option, and `scripts/lib/rules.mjs` to classify findings with the authored CL manual.
Five composition notes in `library/directions.json` adapt the studied layouts to phone entry, booking and contribution tasks.
Other vendored files include `scripts/assets.mjs`, `scripts/lib/probe.mjs`,
`library/*.json`. Not copied: the skill text and references (Neyvia's `art-direction` manual states the method in its
own words), the inspector's own browser driver (`inspect.mjs`, `lib/cdp.mjs`; Neyvia runs the same measuring
functions in its headless renderer) and `lint.mjs`.

Used by `src/grant_agent/neyvia_design_taste.py` (tools `neyvia.design.*`) and `src/grant_agent/design_taste_rules.mjs`.
Set `NEYVIA_TASTE_SKILL_DIR` to a newer clone's `skills/taste-skill` folder to use it instead of this copy.
To update: copy the same files from a new upstream commit, update the commit above, run the `design-taste` contracts.
