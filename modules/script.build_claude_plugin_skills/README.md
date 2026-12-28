# build_claude_plugin_skills

Generate the agent skills: one page for Neyvia and one for each door an agent meets first.

- **Public API:** `empty_descriptions`, `families`, `inventory`, `is_case_family`, `main`, `manual_details`, `render`, `route_view`, `skill_names`, `sync_core`, `unopenable`, `write_pages`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `a-cli.mods.skills`, `harness-mods.skills.no-case-noise`, `mod.parity.complete`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.harness_mods](../backend.harness_mods/README.md), [backend.neyvia_manuals](../backend.neyvia_manuals/README.md), [backend.proofs_mod_parity](../backend.proofs_mod_parity/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/build_claude_plugin_skills.py](../../scripts/build_claude_plugin_skills.py).
