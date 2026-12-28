# nxOnboardingModel

First-run setup, pure parts: what interests recommend, how long the tour lasts, and what the download and runtime cards say.

- **Public API:** `PART_WORDS`, `STEPS`, `TOUR_MAX_MS`, `TOUR_MIN_MS`, `UNLOCKS`, `componentGroups`, `componentView`, `downloadView`, `essentialsView`, `formatBytes`, `interestsFor`, `largeWords`, `listWords`, `locate`, `packShortName`, `packView`, `packWords`, `packsBusy`, `plainMissing`, `recommend`, `runtimeHeadline`, `sceneKey`, `setupSummary`, `speechHere`, `stepFor`, `timeline`, `toggle`, `tourLength`, `uniqueChapters`, `versionWords`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [onboarding.cl](../../manuals/cl/onboarding.cl), [slim-installer.cl](../../manuals/cl/slim-installer.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `onboarding.downloadView`, `onboarding.interestsFor`, `onboarding.locate`, `onboarding.packView`, `onboarding.plainMissing`, `onboarding.recommend`, `onboarding.runtimeHeadline`, `onboarding.timeline`, `onboarding.tour-replay`, `p22.onboarding.first-run-snapshot`.
- **Dependencies:** [surface.nxProofsEContracts](../surface.nxProofsEContracts/README.md).
- **Owner:** Neyvia / nxOnboardingModel.
- **Files:** [web/src/neyvia/next/nxOnboardingModel.js](../../web/src/neyvia/next/nxOnboardingModel.js).
