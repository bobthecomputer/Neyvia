# NxLiveSwap

Live content that changes in place: a new version of a page or an image takes over only once it is ready, so an update never flashes white, blinks empty or remounts what is on screen.

- **Public API:** `Clock`, `LiveFrame`, `SwapImage`, `useAdaptivePoll`, `useNow`, `useOnScreen`, `useSwapSource`, `useWakeAt`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `pane.artifact.push`.
- **Dependencies:** [surface.NxServiceImg](../surface.NxServiceImg/README.md).
- **Owner:** Neyvia / NxLiveSwap.
- **Files:** [web/src/neyvia/next/NxLiveSwap.jsx](../../web/src/neyvia/next/NxLiveSwap.jsx).

# nxLiveSwap

LiveFrame: two stacked frames, the visible one in front; the next version loads behind it (painted but invisible).

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxLiveSwap.css](../../web/src/neyvia/next/nxLiveSwap.css).
