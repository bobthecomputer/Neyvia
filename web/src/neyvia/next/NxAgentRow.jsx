import { ErrorSummary } from './NxErrorNotice.jsx';
import { Row } from './NxPage.jsx';
import { StatusDot } from './nxPrimitives.jsx';
import { useNx } from './nxStore.js';
import { isShellActivity, openQuestion, overviewClock } from './nxOverviewPresentation.js';
import { homeActivity } from './nxPhoneOverviewModel.js';
import { ProviderMark } from './ProviderMark.jsx';
import { markFor } from './NxSidebarParts.jsx';
import { rowIdentity, recognitionStep } from './nxRowRecognition.js';
import { rowStanding } from './nxRowStanding.js';
import { cutLine } from './nxLineWords.js';
import './nxAgentRow.css';

/**
 * One chat as one line, the same on Home and in Activity: who runs it, its name and folder, what it is doing (or what
 * it asks, or what it left), and one fact at the end. `group` is the heading it sits under, so the row never repeats it.
 * `line` is what an ended or asking chat has to say; a working one says its own latest step. `room`: how many letters
 * the line has room for, so it ends at a word and not where the screen happens to stop.
 */
export function AgentRow({ row, onOpenChat, source = null, group = '', line = '', at = null, now = Date.now(), ready = false, room = 140, where, actions = null, current = false, children = null, ...rest }) {
  const thread = useNx(state => state.listThreads[row.id]);
  const run = useNx(state => state.runs[row.id]);
  const activity = homeActivity(row, thread, run, source);
  const standing = rowStanding({ row, activity, source, clock: overviewClock(row, activity, run || source), group, at, clockOnly: /^day:(?!Today)/.test(group), now });
  const identity = rowIdentity(row);
  // The step it is on; before the first one, its own one-line account of the job.
  const step = standing.wait || recognitionStep(activity) || source?.storySummary?.sentences?.[0]?.text || '';
  // A working row keeps room for its step, so nothing moves when the step arrives (`ready`: the PC has said what runs).
  const said = line || openQuestion(row, now) || (standing.live ? activity.error ? <ErrorSummary error={activity.error} /> : step || (!ready ? '\u00a0' : isShellActivity(source?.activity) ? 'Running a command.' : 'No step to show yet.') : '');
  return <Row className="nx-home-agent" data-home-agent={row.id} data-nx-state={row.status} data-home-stuck={standing.stuck || undefined}
    mark={<ProviderMark id={markFor(row)} size={18} />} title={row.title} where={where ?? identity.project} line={typeof said === 'string' && standing.tone !== 'needs' ? cutLine(said, room) : said} tone={standing.tone} current={current} actions={actions}
    meta={standing.word || standing.time ? <span title={standing.hint || undefined}>{standing.tone ? <StatusDot tone={standing.dot} /> : null}{[standing.word, standing.time].filter(Boolean).join(', ')}</span> : null}
    onOpen={() => onOpenChat(row.id)} {...rest}>{children}</Row>;
}
