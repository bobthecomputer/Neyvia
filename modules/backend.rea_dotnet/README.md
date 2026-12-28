# rea_dotnet

Execution-free .NET (ECMA-335) metadata and IL reader: assembly identity, types, members, signatures, calls, string literals, P/Invokes.

- **Public API:** `ManagedAssembly`, `managed_summary`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [rea.cl](../../manuals/cl/rea.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `rea.managed.il-trace`.
- **Dependencies:** [backend.rea_formats](../backend.rea_formats/README.md).
- **Owner:** Neyvia / rea.
- **Files:** [src/grant_agent/rea_dotnet.py](../../src/grant_agent/rea_dotnet.py).
