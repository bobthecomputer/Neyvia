# NxNightCards

Night Shift inside the normal chat (ideas 17, 18, 19, 23, 24).

- **Public API:** `BudgetCard`, `ColleagueCard`, `InitiativeCard`, `NxNightCards`, `NxNightThreadCards`, `RecipesCard`, `ReviewCard`, `SaveRecipe`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `nightshift.org.chat-cards`.
- **Dependencies:** [surface.NxDisclosure](../surface.NxDisclosure/README.md), [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.nxErrorModel](../surface.nxErrorModel/README.md), [surface.nxNightCardsModel](../surface.nxNightCardsModel/README.md), [surface.nxNightShiftApi](../surface.nxNightShiftApi/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxStore](../surface.nxStore/README.md).
- **Owner:** Neyvia / NxNightCards.
- **Files:** [web/src/neyvia/next/NxNightCards.jsx](../../web/src/neyvia/next/NxNightCards.jsx).

# nxNightCards

Night Shift cards in the chat (NxNightCards.jsx): budget, colleague, recipes, morning review, proposals.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxNightCards.css](../../web/src/neyvia/next/nxNightCards.css).
