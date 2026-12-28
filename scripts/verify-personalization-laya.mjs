import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { resolveNeyviaPython } from './resolve-neyvia-python.mjs';

const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const root = mkdtempSync(path.join(tmpdir(), 'neyvia-personalization-'));
try {
  const python = resolveNeyviaPython(repo).python;
  const script = String.raw`
import json,sys
from pathlib import Path
from grant_agent.personalization import PersonalizationStore
from grant_agent.working_memory import WorkingMemoryStore
from grant_agent.collaboration_prompt import collaboration_instructions
from grant_agent.contextual_learning import ContextualLearningStore
root=Path(sys.argv[1]); store=PersonalizationStore(root)
initial=store.snapshot()
unauthorized=False
try: store.update({'visualDirection':'Warm typography'},expected_revision=0,operator_identity='')
except PermissionError: unauthorized=True
saved=store.update({'workingStyle':'Be concise','visualDirection':'Warm typography','visualAvoid':'Card piles'},expected_revision=0,operator_identity='operator')
conflict=False
try: store.update({'visualDirection':'Cold'},expected_revision=0,operator_identity='operator')
except ValueError: conflict=True
memory=WorkingMemoryStore(root,'conversation')
memory.record_decision('Keep the current visual hierarchy.',source='user',scope='visual')
before=root/'before.txt'; after=root/'after.txt'; before.write_text('Card pile',encoding='utf-8'); after.write_text('Clean hierarchy',encoding='utf-8')
taste=ContextualLearningStore(root/'.agent_control'/'contextual_learning'/'conversation.json',scope_root=root)
correction=taste.record_correction('product-ui',before_path='before.txt',after_path='after.txt',correction='Use clean hierarchy')
taste.record_preference(correction['correctionId'],preference=True,source='operator')
prompt=collaboration_instructions(root,'conversation',session_id='conversation',task_query='Improve the product interface design')
after.write_text('Changed artifact',encoding='utf-8')
stale_prompt=collaboration_instructions(root,'conversation',session_id='conversation',task_query='Improve the product interface design')
reopened=PersonalizationStore(root).snapshot()
print(json.dumps({'authRequired':unauthorized,'revisionCheck':conflict,'durableProfile':reopened['revision']==1 and reopened['preferences']==saved['preferences'],'promptProfile':'Warm typography' in prompt and 'Card piles' in prompt and 'authenticated_operator_workspace_profile' in prompt,'promptWorkingMemory':'Keep the current visual hierarchy.' in prompt and 'semantic.memory.retrieve' in prompt,'visualTasteApplied':'Use clean hierarchy' in prompt and 'transferVerified' in prompt,'staleTasteExcluded':'Use clean hierarchy' not in stale_prompt and correction['correctionId'] in stale_prompt},separators=(',',':')))
`;
  const result = spawnSync(python, ['-c', script, root], {
    cwd: repo, env: { ...process.env, PYTHONPATH: path.join(repo, 'src') },
    encoding: 'utf8', timeout: 30000,
  });
  assert.equal(result.status, 0, result.stderr || result.stdout || result.error?.message);
  const checks = JSON.parse(result.stdout.trim());
  for (const [name, passed] of Object.entries(checks)) assert.equal(passed, true, name);
  console.log(JSON.stringify({ status: 'verified', checks }));
} finally {
  rmSync(root, { recursive: true, force: true });
}
