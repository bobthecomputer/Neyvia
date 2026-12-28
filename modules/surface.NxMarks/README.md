# NxMarks

Paul's marks on a page (plan 41 L4, backend view_marks.py): each tap or drawn box is numbered on the page and listed here with what it is on, and his note for it.

- **Public API:** `NxMarkPicture`, `NxMarksTray`, `NxSearchMarks`, `markLabel`, `markPin`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.NxServiceImg](../surface.NxServiceImg/README.md), [surface.nxBrowserApi](../surface.nxBrowserApi/README.md), [surface.nxErrorModel](../surface.nxErrorModel/README.md), [surface.nxGenUi](../surface.NxGenUi/README.md), [surface.nxMachine](../surface.nxMachine/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxStore](../surface.nxStore/README.md).
- **Owner:** Neyvia / NxMarks.
- **Files:** [web/src/neyvia/next/NxMarks.jsx](../../web/src/neyvia/next/NxMarks.jsx).

# nxMarks

Paul's marks on a page (NxMarks.jsx): a flat strip under the page, one row per numbered mark.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxMarks.css](../../web/src/neyvia/next/nxMarks.css).
