CL 1
-- MODREL3: optional UI preparation cannot prevent bootstrap 200/304 or native
-- tool registration. Five fresh Haiku 5.5 sessions per supported route must
-- each list and resolve a real comment; later/resumed turns retain tools.
-- Owner interpreter metadata is prepared at authenticated bootstrap; no action runs.
-- MODREL first-turn contract: await bootstrap registration before reporting session start;
-- recover missing registrations at prompt.context; discovery tools are explicitly nondeferred.
-- Pending/empty MCP servers do not describe mod tool readiness. Five fresh real Haiku 5.5
-- first turns must each receive a successful Neyvia tool result; retain paired transcripts.
L claude-mod-awareness v1 -- Cold Claude Code workspace awareness through the real Neyvia mod, Haiku 5.5 low
A awareness.observe() -> json -- Read the authenticated mod snapshots, run records and real Claude transcript receipt
I awareness.observe reads:task-local-receipts
P verify(): awareness.observe()
C claude-mod-awareness.verify cold-question: awareness.observe().coldQuestion == true
C claude-mod-awareness.verify correct-model: awareness.observe().haikuLow == true
C claude-mod-awareness.verify discovery: awareness.observe().usedToolSearch == true
C claude-mod-awareness.verify native-activity: awareness.observe().calledActivity == true
C claude-mod-awareness.verify names-both: awareness.observe().namedBoth == true
C claude-mod-awareness.verify concurrent: awareness.observe().twoRunningDuringAnswer == true
C claude-mod-awareness.verify live-context: awareness.observe().liveContextNamesBoth == true
C claude-mod-awareness.verify bounded: awareness.observe().liveContextCharacters <= 600
C claude-mod-awareness.verify millisecond-hooks: awareness.observe().hotP95Ms < 200
C claude-mod-awareness.verify empty-omitted: awareness.observe().emptyOmitted == true
C claude-mod-awareness.verify stale-omitted: awareness.observe().staleOmitted == true
C claude-mod-awareness.verify no-duplicate: awareness.observe().liveOccursOnce == true
C claude-mod-awareness.verify refused-omitted: awareness.observe().refusedOmitted == true
C claude-mod-awareness.verify nightshift-state: awareness.observe().nightShiftReported == true
C claude-mod-awareness.verify mounted-apps: awareness.observe().openAppsReported == true
C claude-mod-awareness.verify token-accounting: awareness.observe().recordedFirstRequestTokens == true
M claude-mod-awareness "The executable receipt reader is D:/NeyviaRuns/29-MODAWARE/verify.mjs; raw transcripts and API observations remain alongside its receipt. This proves the local mod route and model turn, not public release." src:authored-contract state:verified

A comment_sessions.observe() -> json -- Read paired real Claude transcripts and fresh durable comments observers
I comment_sessions.observe reads:task-local-receipts
P verify-comments(): comment_sessions.observe()
C claude-mod-awareness.verify-comments sdk-five: comment_sessions.observe().sdkFresh == 5
C claude-mod-awareness.verify-comments terminal-five: comment_sessions.observe().terminalFresh == 5
C claude-mod-awareness.verify-comments unique-sessions: comment_sessions.observe().uniqueFresh == 10
C claude-mod-awareness.verify-comments exact-model: comment_sessions.observe().haiku55 == true
C claude-mod-awareness.verify-comments listed-read-resolved: comment_sessions.observe().listedReadResolved == true
C claude-mod-awareness.verify-comments resumed-sdk: comment_sessions.observe().resumedSdk == true
C claude-mod-awareness.verify-comments resumed-terminal: comment_sessions.observe().resumedTerminal == true
C claude-mod-awareness.verify-comments native-call-target: comment_sessions.observe().nativeCallTarget == true
C claude-mod-awareness.verify-comments stale-ui-discovery: comment_sessions.observe().staleUiDiscovery == true
C claude-mod-awareness.verify-comments stale-ui-refused: comment_sessions.observe().staleUiRefused == true
C claude-mod-awareness.verify-comments unknown-id-refused: comment_sessions.observe().unknownIdRefused == true
M claude-mod-awareness "MODREL3 receipt reader: D:/NeyviaRuns/MODREL3/check_contracts.py. It pairs successful agent tool replies with durable comment rows; a successful model answer alone is insufficient. The stale UI manual remains strictly refused. Native tools_call names its target toolName because tool is reserved by the hook event." src:authored-contract state:verified

A mod_lanes.observe() -> json -- Read receipts of real calls through /api/ui/claude-code/mod/tool and /mod/lanes (no fixtures)
I mod_lanes.observe reads:task-local-receipts
P verify-lanes(): mod_lanes.observe()
C claude-mod-awareness.verify-lanes catalog-names: mod_lanes.observe().catalogAliases == true
C claude-mod-awareness.verify-lanes unknown-refused: mod_lanes.observe().unknownNameRefused == true
C claude-mod-awareness.verify-lanes pixel-art-runs: mod_lanes.observe().pixelartRuns == true
C claude-mod-awareness.verify-lanes pixel-art-recovery: mod_lanes.observe().pixelartRecoveryExecutable == true
C claude-mod-awareness.verify-lanes cutout-runs: mod_lanes.observe().cutoutRuns == true
C claude-mod-awareness.verify-lanes cutout-recovery: mod_lanes.observe().cutoutRecoveryExecutable == true
C claude-mod-awareness.verify-lanes heavy-bounded: mod_lanes.observe().heavyPeak == 3
C claude-mod-awareness.verify-lanes heavy-queued-not-refused: mod_lanes.observe().heavyAllDone == true
C claude-mod-awareness.verify-lanes light-not-behind-heavy: mod_lanes.observe().lightNotBehindHeavy == true
C claude-mod-awareness.verify-lanes slot-released: mod_lanes.observe().slotReleased == true
C claude-mod-awareness.verify-lanes hangup-leaves-queue: mod_lanes.observe().hangupLeavesQueue == true
C claude-mod-awareness.verify-lanes cl-never-silent: mod_lanes.observe().clNeverSilent == true
C claude-mod-awareness.verify-lanes check-line-explained: mod_lanes.observe().checkLineExplained == true
M claude-mod-awareness "22 Oct harness lanes (grant_agent.mod_call_lanes, neyvia_cl.owner_slot, cl/gameart_effects.py, FIFO image provider slots): the driver D:/NeyviaRuns/d19/harness-lanes/drive.py makes real HTTP calls on one web session (the old shared-cookie shape) and check_contracts.py <port> derives these fields from receipts/<port>-*.json. Scratch 48297 passed all of them on 22 Oct 13:40: 5 LAYA makers at once ran 3 + 2, light calls on the same busy session answered in 0.03-8.6 s, a caller that hung up while queued left within 2 s and never ran. Live 47881 (release 20261022-150550) passed all of them on 22 Oct 15:40: 5 makers ran 3 + 2 (heavy peak 3, 2 queued), light calls answered in at most 10.7 s, the hung-up queued call left and never ran. Image provider parallelism (NEYVIA_IMAGE_SLOTS, default 3) is observed from the lanes' real jobs on 47881 (GET /api/ui/claude-code/mod/lanes provider.peak), not driven here; peak was still 1 after 2 jobs at 15:42." src:authored-contract state:verified
