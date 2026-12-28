# NxOnboarding

First start, and Setup from Settings: two questions, each on its own screen and each skippable.

- **Public API:** `NxOnboarding`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [onboarding.cl](../../manuals/cl/onboarding.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `onboarding.first-result`, `onboarding.tour-independent-read`.
- **Dependencies:** [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.NxOnboardingConnections](../surface.NxOnboardingConnections/README.md), [surface.NxOnboardingDownloads](../surface.NxOnboardingDownloads/README.md), [surface.NxOnboardingPacks](../surface.NxOnboardingPacks/README.md), [surface.NxOnboardingThisComputer](../surface.NxOnboardingThisComputer/README.md), [surface.NxOnboardingWelcome](../surface.NxOnboardingWelcome/README.md), [surface.NxOwnerOnly](../surface.NxOwnerOnly/README.md), [surface.NxPage](../surface.NxPage/README.md), [surface.NxTour](../surface.NxTour/README.md), [surface.ProviderMark](../surface.ProviderMark/README.md), [surface.neyviaBoot](../surface.neyviaBoot/README.md), [surface.nxApi](../surface.nxApi/README.md), [surface.nxFirstAsk](../surface.nxFirstAsk/README.md), [surface.nxFirstRun](../surface.nxFirstRun/README.md), [surface.nxNewChatDefaults](../surface.nxNewChatDefaults/README.md), [surface.nxNewDraft](../surface.nxNewDraft/README.md), [surface.nxOnboardingModel](../surface.nxOnboardingModel/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxOwner](../surface.nxOwner/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxServiceFetch](../surface.nxServiceFetch/README.md), [surface.nxSpeechSetup](../surface.nxSpeechSetup/README.md).
- **Owner:** Neyvia / NxOnboarding.
- **Files:** [web/src/neyvia/next/NxOnboarding.jsx](../../web/src/neyvia/next/NxOnboarding.jsx).

# nxOnboarding

Setup (first start, and Settings > Updates and help > Setup) and the tour.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [onboarding.cl](../../manuals/cl/onboarding.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `calm.setup.window`.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / onboarding.
- **Files:** [web/src/neyvia/next/nxOnboarding.css](../../web/src/neyvia/next/nxOnboarding.css).
