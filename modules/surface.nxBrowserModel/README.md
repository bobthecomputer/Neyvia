# nxBrowserModel

The integrated browser's pure logic (plan 15 T20): what the address field means, what it suggests, how a tab's state reads, what reader mode keeps from a page, and where each native tab goes on screen.

- **Public API:** `SEARCH_URL`, `actionLabel`, `addressKey`, `agentIdentity`, `agentState`, `cleanLink`, `commandMatches`, `displayUrl`, `frecency`, `groupTabs`, `hasSignInForm`, `highlightRect`, `hostOf`, `inlineCompletion`, `layoutPlan`, `matchingSignIns`, `mirrorOf`, `parseAddress`, `presenceOf`, `readerFrom`, `rectOf`, `searchQueryOf`, `suggest`, `tabStatus`, `viewportOf`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / nxBrowserModel.
- **Files:** [web/src/neyvia/next/nxBrowserModel.js](../../web/src/neyvia/next/nxBrowserModel.js).
