// Executable witness for control.reading-freshness; uses the production model and observer.
import { readingState, currentLimits } from '../web/src/neyvia/next/nxReadingModel.js';
import { limitTone } from '../web/src/neyvia/next/nxDashboardModel.js';
const now = Date.now();
const row = { at: new Date(now - 120000).toISOString(), usedPercent: 71, resetsAt: new Date(now + 600000).toISOString() };
const require = (value, message) => { if (!value) throw new Error('control.reading-freshness: ' + message); };
require(readingState(row, 'limits', now).text === 'read 2 min ago', 'visible relative age changed');
require(!readingState(row, 'limits', now).stale, 'fresh reading greyed early');
require(readingState(row, 'limits', now + 241000).stale, 'retained reading did not age without a refresh');
require(readingState(row, 'limits', now + 241000).text.includes('may be out of date'), 'stale label missing');
require(readingState({}, 'health', now).stale, 'unknown read time looked current');
require(currentLimits([{ ...row, resetsAt: new Date(now - 1).toISOString() }], now).length === 0, 'reset reading survived');
require(limitTone({ ...row, at: new Date(now - 7200000).toISOString() }) === 'idle', 'old warning stayed coloured');
require(limitTone({ usedPercent: 3 }) === 'idle', 'unlabelled number looked current');
console.log(JSON.stringify({ ok: true, visibleAge: 'read 2 min ago', agesOffline: true, resetDropped: true, missingTimeGrey: true }));
