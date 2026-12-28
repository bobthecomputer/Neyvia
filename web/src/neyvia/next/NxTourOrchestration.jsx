import { OrchestraHeader } from "./NxOrchestraHeader.jsx";
import { AgentBlock, GoalBlock, TaskBlock } from "./NxOrchestraBlocks.jsx";
import { docFromMission, numbering } from "./nxOrchestraModel.js";
import "./nxOrchestra.css";

const NOOP = () => {};

// The same document and controls opened by the composer's Orchestrate action, with example state only.
export function TourOrchestration({ mission, sessionId }) {
  const doc = docFromMission(mission, sessionId);
  const marks = numbering(doc.blocks);
  const agents = doc.blocks.filter(block => block.type === "agent");
  const tasks = doc.blocks.filter(block => block.type === "task");
  return <>
    <OrchestraHeader doc={doc} mission={mission} diff={{ kind: "same" }} problems={[]} busy="" inline
      missions={[]} superseded={new Set()} scope={sessionId} onOpen={NOOP} onStart={NOOP} onControl={NOOP} onFold={NOOP} />
    <section className="nx-or is-inline" aria-label="Orchestration document">
      <div className="nx-or-page">
        {doc.blocks.filter(block => ["goal", "agent", "task"].includes(block.type)).map(block => <div key={block.id} className="nx-or-block">
          <div className="nx-or-gutter" /><div className="nx-or-block-body">
            {block.type === "goal" ? <GoalBlock block={block} patch={NOOP} folders={[]} slash={NOOP} locked />
              : block.type === "agent" ? <AgentBlock block={block} label={marks.agents.get(block.id)} patch={NOOP} slash={NOOP} models={{}} />
                : <TaskBlock block={block} label={marks.tasks.get(block.id)} patch={NOOP} slash={NOOP} agents={agents} tasks={tasks} numbering={marks}
                  goal={mission.goal} live={mission.tasks.find(task => task.id.endsWith(`:${block.key}`))} runChats={{}} onOpenChat={NOOP} />}
          </div>
        </div>)}
      </div>
    </section>
  </>;
}
