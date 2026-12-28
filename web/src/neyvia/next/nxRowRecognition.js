import { basename, placeSession } from './nxSidebarModel.js';
import { isShellActivity, progressSentence } from './nxOverviewPresentation.js';
import { folderWords } from './nxFolderWords.js';

export function providerName(app) {
  return { 'claude-code': 'Claude Code', claude: 'Claude Code', codex: 'Codex', opencode: 'OpenCode', neyvia: 'Neyvia', hermes: 'Hermes', openclaw: 'OpenClaw', gptme: 'gptme', 'kimi-code': 'Kimi Code', cursor: 'Cursor', gemini: 'Gemini', 'grok-build': 'Grok Build', pi: 'Pi', 'deepseek-harness': 'DeepSeek Harness', 'prime-agent': 'Prime Agent', rook: 'Rook', wallbreaker: 'Wallbreaker', you: 'You' }[app] || app || 'Agent app not known';
}

export function rowIdentity(row) {
  const place = placeSession(row);
  const project = row.projectOverride !== undefined ? place.project
    : row.project_name || basename(row.project_root) || basename(row.project) || (place.background ? '' : place.project);
  // A native chat is Neyvia's own agent; "Neyvia · Neyvia" read like a repeated word next to the Neyvia project.
  const provider = row.category === 'native' ? 'Neyvia agent' : providerName(row.category === 'hybrid' ? row.runtime || 'neyvia' : row.app);
  return { project: folderWords(project, row.projectOverride === undefined ? row.cwd : '') || 'No project', provider };
}

export { recognitionState, recognitionTone } from './nxRowAttention.js';

export function recognitionStep(activity, fallback = '') {
  // A row says what the chat is doing; that the words came a step earlier is in the tooltip, never in front of each line.
  const text = String((activity.progressReported ? activity.text : fallback) || '').replace(/^Earlier update:\s*/i, '');
  if (isShellActivity(text) || /(?:[A-Z]:[\\/]|NEYVIA_UI_)/.test(text)) return '';
  const sentence = progressSentence(text);
  if (/^[a-z]+(?:[A-Z_.][A-Za-z0-9_.]*)+$/.test(sentence)) return ''; // a bare tool id ("fileChange", "neyvia.terminal.exec") is not a step a person reads
  return sentence && !['Working', 'Starting…', 'Idle', 'Done', 'Finished', activity.state].includes(sentence) ? sentence : '';
}
