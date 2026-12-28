# nxBus

Command bus client (11-tonight contract).

- **Public API:** `ackPane`, `ackTimer`, `approveUiRequest`, `busClientId`, `callJbheavenAction`, `callJbheavenRead`, `deliver`, `isReplay`, `listMissions`, `missionRequest`, `recoverPendingPane`, `reportAppState`, `sessionAction`, `startBus`, `subscribeTeam`, `subscribeTimers`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [proofs.cl](../../manuals/cl/proofs.cl), [settings.cl](../../manuals/cl/settings.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `notify.catchup`, `settings.saved-look-replay`.
- **Dependencies:** [surface.nxApi](../surface.nxApi/README.md), [surface.nxAtOnce](../surface.nxAtOnce/README.md), [surface.nxBusMock](../surface.nxBusMock/README.md), [surface.nxNotifications](../surface.NxNotifications/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxRequestPriority](../surface.nxRequestPriority/README.md), [surface.nxSettingsApi](../surface.nxSettingsApi/README.md), [surface.nxShellObserve](../surface.nxShellObserve/README.md), [surface.nxSummaryCadence](../surface.nxSummaryCadence/README.md), [surface.nxVisibleStream](../surface.nxVisibleStream/README.md).
- **Owner:** Neyvia / nxBus.
- **Files:** [web/src/neyvia/next/nxBus.js](../../web/src/neyvia/next/nxBus.js).
