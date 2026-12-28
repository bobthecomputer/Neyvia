import { useEffect, useState } from "react";
import { docsCall } from "./nxDocsApi.js";
import { VERDICT_COPY } from "./nxIdeaAtlasModel.js";
import { NxAtlasBrief } from "./NxAtlasBrief.jsx";

// Your games, from the Idea Atlas briefs. A row in Game Studio's list says where a game stands; opening it says what can be
// played now and what to build next, then shows the whole plan with every choice changeable. "Build the next piece" hands
// the step to the chat beside the screen, where the work happens.

/** Where a game stands, in the one line under its name. */
export const gameLine = game => (game.playable ? "Playable now" : (VERDICT_COPY[game.verdict] || VERDICT_COPY.rethink).label);

/** The sentence that starts the build in the chat: the game, its plan, the step, and the playable to continue from. */
export function buildMessage(game) {
  const from = game.playable ? ` A first playable exists at ${game.playable.path} (${game.playable.what}) Continue from it.` : "";
  return `Build the next playable piece of "${game.title}". Its plan is the Idea Atlas brief ${game.atlas}: read it with atlas brief first and keep to the choices in it. The step to build: ${game.first}${from} Show me the build to play when it runs.`;
}

export function useGames() {
  const [games, setGames] = useState(null);
  useEffect(() => {
    let live = true;
    docsCall("atlas", "games", {}).then(value => { if (live) setGames(value.games || []); }).catch(() => { if (live) setGames([]); });
    return () => { live = false; };
  }, []);
  return games;
}

export function GamePlan({ game, sessionId }) {
  return <div className="nx-desk-page nx-gd-plan">
    {game.playable ? <p className="nx-desk-copy"><strong>You can play:</strong> {game.playable.what}</p> : null}
    {game.first ? <p className="nx-desk-copy"><strong>Build next:</strong> {game.first}</p> : null}
    <NxAtlasBrief atlasId={game.atlas} sessionId={sessionId} />
  </div>;
}
