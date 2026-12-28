"""Host-owned C13 draft, rendered difference and targeted repair completion gate.

Only host invocations create review evidence. HTML annotations and model-provided
round counters are never completion evidence. Restored rounds retain host seals.
"""
from __future__ import annotations

from copy import deepcopy
from html.parser import HTMLParser
import difflib
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
from urllib.parse import urlparse

from .subprocess_utils import hidden_windows_subprocess_kwargs

REPO = Path(__file__).resolve().parents[2]
AXES = ('fidelity', 'concept', 'content', 'density', 'illustration', 'motion', 'type', 'color', 'spacing', 'finish')
PRIMARY = {'paper', 'archive', 'author-repo'}




def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def save(path, value):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding='utf-8')


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()


def driver_view(report):
    """Every control/effect remains visible; omit repeated file hashes from prompts."""
    return {'engine':report.get('engine'),'passed':report['passed'],'errors':report.get('errors',[]),
            'inputProtocol': {'cross':report.get('crossProtocol','Press/start 8px before the left boundary, move across to 8px after it, release.')+' Touch retains the starting element as its event target; pointer capture also retargets to the capture element. Detect boundaries from clientX/clientY plus actual rectangles or hit-testing, not pointerenter or e.target.closest alone.',
                              'drag':'Press at control center and move to a distinct point inside a containing target, or the center of an external target, then release. data-c13-path can declare 2–16 normalized [x,y] points relative to the actual control, within -.25..1.25, starting inside it; the driver sends each segment through real browser input. Use this for advertised perpendicular or edge-crossing gestures, never as an assertion of success.',
                              'hold':'Hold for 900ms, capture the dwell-open state, stroke toward a distinct point if a target/path is declared, then capture release. A second stroke without intentional delay captures quick-result; actual elapsedMs and observedChanges are recorded. Without a target hold remains stationary. gestureStates.input records delivered start/end, moves and holdMs: dwell-open precedes movement, whereas distinct dwell-result endpoints establish a directional stroke. Do not infer a stationary release from a missing data-c13-path when a target is declared. Keyboard uses Space unless data-c13-key overrides.',
                              'activate':'Keyboard uses Space for buttons/focusable controls and Enter for links; data-c13-key can declare the real equivalent.'},
            'motion':report.get('motion'),
            'variants':[{**{key:variant.get(key) for key in ('viewport','theme','passed','coverage_complete','overflow','sections','errors','capabilities')},
                         'controls':[{'selector':control['id'],'label':control.get('label'),'action':control.get('action'),'path':control.get('path'),'target':control.get('target'),
                                      'dead':control.get('dead'),'undecided':control.get('undecided'),
                                      'modes':[{key:mode.get(key) for key in ('mode','action','effect','error','status','hit','preparation','observedChanges','acquisition','gestureStates','gestureInput')} for mode in control.get('modes',[])]}
                                     for control in variant.get('controls',[])]} for variant in report.get('variants',[])]}


class Sections(HTMLParser):
    """Associate credits with the visible element's own semantic section."""
    def __init__(self, source):
        super().__init__()
        self.stack, self.records = [], []
        self.feed(source)

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag in {'section','article','figure'}:
            record = {'tag':tag,'depth':len(self.stack),'selectors':set(),'text':[],'heading':[],'links':set(),'linkTitles':{}}
            self.records.append(record)
        for record in self.records:
            if record['depth'] <= len(self.stack) and record.get('open',True):
                if attrs.get('id'): record['selectors'].add('#'+attrs['id'])
                record['selectors'].update('.'+name for name in attrs.get('class','').split())
                if attrs.get('href'): record['links'].add(attrs['href'])
                if tag == 'a' and attrs.get('href'):
                    record['activeLink'] = attrs['href']
        if tag not in {'area','base','br','col','embed','hr','img','input','link','meta','param','source','track','wbr'}:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag == 'a':
            for record in self.records: record.pop('activeLink',None)
        if tag not in self.stack:
            return
        depth = len(self.stack)-1-self.stack[::-1].index(tag)
        for record in self.records:
            if record['depth'] >= depth:
                record['open'] = False
        self.stack = self.stack[:depth]

    def handle_data(self, data):
        if any(tag in self.stack for tag in ('script','style')):
            return
        for record in self.records:
            if record.get('open',True):
                record['text'].append(data)
                if record.get('activeLink'):
                    record['linkTitles'].setdefault(record['activeLink'],[]).append(data)
                if self.stack and self.stack[-1] in {'h1','h2','h3'}:record['heading'].append(data)

    @staticmethod
    def citation_title(record, source):
        title = ' '.join(record['linkTitles'].get(source,[])).strip()
        if re.fullmatch(r'(?:ACM\s+)?DOI|(?:primary\s+)?link|(?:(?:CHI|UIST|ACM)\s+)?(?:paper|source)(?:\s+PDF)?',title,re.I):
            # A transport label is not a paper title. Prefer the actual visible
            # bibliographic quotation in the owning section, not a renamed guess.
            content=' '.join(record['text'])
            citation=content[content.lower().rfind('source:'):] if 'source:' in content.lower() else ''
            quoted=re.findall(r'[“"]([^”"]{12,})[”"]',citation)
            return quoted[-1].strip().rstrip(',.;') if quoted else ' '.join(record['heading']).strip()
        if not title or re.fullmatch(r'(?:read\s+)?(?:the\s+)?(?:(?:primary|original)\s+)?(?:paper|source)(?:\s*\(?PDF\)?)?',title,re.I):
            return ' '.join(record['heading']).strip()
        return title

    def paper_title(self, element):
        selectors = re.findall(r'[#.][\w-]+',element['selector'])
        for record in reversed(self.records):
            if selectors and all(selector in record['selectors'] for selector in selectors):
                title = self.citation_title(record,element['primarySource']) if element['primarySource'] in record['links'] else ''
                if title: return title
        return element['name']

    def credited(self, element):
        selectors = re.findall(r'[#.][\w-]+',element['selector'])
        for record in reversed(self.records):
            if not selectors or not all(selector in record['selectors'] for selector in selectors):
                continue
            content = ' '.join(record['text']).lower()
            if (element['primarySource'] in record['links'] and element['author'].lower() in content
                    and element['venue'].lower() in content and str(element['year']) in content):
                return True
        return False


class TasteGate:
    def __init__(self, root, since, *, policy=None):
        self.root = Path(root).resolve() if root else None
        self.since = since
        policy_path = os.environ.get('NEYVIA_TASTE_POLICY')
        self.policy = policy if policy is not None else (json.loads(Path(policy_path).read_text(encoding='utf-8')) if policy_path else {})
        self.rounds, self.anchor_reports, self.repairs = {}, {}, {}
        self.touched_html = set()
        self.concept, self.research = None, None
        self.started = time.monotonic()
        self._seal_key = secrets.token_bytes(32)
        self.manual_overlay = self._select_manual_overlay()
        self.model_budget = None  # Runtime authority; never serialized into sealed policy.
        self.anchor_projections = {}

    def _lesson_registry(self):
        return self.root/'.neyvia/taste/admitted-manuals/index.json' if self.root else None

    def _select_manual_overlay(self):
        """Capture an admitted manual only at a new host/task boundary."""
        registry=self._lesson_registry()
        if not registry or not registry.is_file(): return None
        from .taste_judge import admit_lesson
        try:
            data=json.loads(registry.read_text(encoding='utf-8'))
            if data.get('schema')!='neyvia.admitted-taste-manuals.v1': return None
            records=data['admissions']
            for record in reversed(records):
                if (digest(record['sourceManualPath'])==record['sourceManualSha256']
                        and digest(record['manualOverlay'])==record['manualOverlaySha256']
                        and admit_lesson(record['admissionEvidence'])['accepted']):
                    return deepcopy(record)
        except (OSError,KeyError,TypeError,ValueError):
            pass
        return None

    def _seal(self, value):
        return hmac.new(self._seal_key, canonical({k: v for k, v in value.items() if k != 'hostSeal'}), hashlib.sha256).hexdigest()

    def export_state(self):
        """For the host's persisted completion bus, never the model projection."""
        return {'schema': 'neyvia.taste-host-state.v1', 'sealKey': self._seal_key.hex(),
                'policy': deepcopy(self.policy), 'rounds': deepcopy(self.rounds),
                'anchorReports': deepcopy(self.anchor_reports),
                'manualOverlay':deepcopy(self.manual_overlay),
                'touchedHtml': sorted(self.touched_html),
                'concept': deepcopy(self.concept), 'research': deepcopy(self.research), 'repairs': deepcopy(self.repairs)}

    def restore_state(self, state):
        if state.get('schema') != 'neyvia.taste-host-state.v1':
            raise ValueError('Unsealed legacy taste state cannot complete a task; review again')
        self._seal_key = bytes.fromhex(state['sealKey'])
        self.policy = deepcopy(state['policy'])
        self.rounds, self.repairs = deepcopy(state['rounds']), deepcopy(state.get('repairs', {}))
        self.anchor_reports = deepcopy(state.get('anchorReports',{}))
        self.manual_overlay=deepcopy(state.get('manualOverlay'))
        self.touched_html = set(state.get('touchedHtml', []))
        self.concept, self.research = deepcopy(state.get('concept')), deepcopy(state.get('research'))
        for records in self.rounds.values():
            for row in records:
                if not hmac.compare_digest(row.get('hostSeal', ''), self._seal(row)):
                    raise ValueError('Restored taste review seal mismatch')

    def files(self, candidates=None):
        if not self.root:
            return []
        if self.policy.get('files'):
            return [self.path(name) for name in self.policy['files']]
        observed = {path for path in map(self.path, self.touched_html) if path.exists()}  # one deleted since needs no review
        if candidates is not None:
            # The CL host's scoped done() file set (what its actions wrote plus its bounded sweep of the chat
            # folder); only HTML inside this task root can carry taste evidence. No walk of the root here.
            root = self.root.resolve()
            files = [Path(path).resolve() for path in candidates if Path(path).suffix.lower() in {'.html', '.htm'}]
            files = [path for path in files if path.is_relative_to(root)]
        else:
            from .neyvia_language import task_artifacts
            files, complete = task_artifacts(self.root, self.since, suffixes={'.html', '.htm'})
            if not complete:
                raise ValueError('Taste artifact scan incomplete; narrow the task root')
        evidence = self.out()
        observed.update(path for path in files if not path.resolve().is_relative_to(evidence))
        return sorted(observed)

    def observe_write(self, name):
        # Called after the change was made, so a page outside this task's folder (another project's) is passed over: it is
        # not reviewed here, and refusing it here told the agent that a page it had just published was not published.
        if self.root and isinstance(name,str) and Path(name).suffix.lower()=='.html':
            path=(self.root / name).resolve()
            if path.is_relative_to(self.root):
                self.touched_html.add(str(path.relative_to(self.root)))

    def path(self, name):
        path = (self.root / name).resolve()
        if not path.is_relative_to(self.root) or path.suffix.lower() != '.html':
            raise ValueError('Taste review requires an HTML deliverable inside the task root')
        return path

    def out(self):
        from .taste_memory import state_dir
        path = Path(self.policy.get('evidenceDir', state_dir(self.root) / 'reviews')).resolve()
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _fresh_folder(self, path):
        destination,attempt=Path(path),1
        while destination.exists():
            attempt+=1
            destination=Path(str(path)+'-attempt-'+str(attempt))
        destination.mkdir(parents=True,exist_ok=False)
        return destination

    def manual(self):
        path = Path(self.policy.get('manual', str(REPO / 'manuals/cl/taste.cl')))
        if self.manual_overlay and path.resolve()==Path(self.manual_overlay['sourceManualPath']).resolve():
            if digest(path)!=self.manual_overlay['sourceManualSha256'] or digest(self.manual_overlay['manualOverlay'])!=self.manual_overlay['manualOverlaySha256']:
                raise ValueError('Admitted manual lineage changed; rerun C9 admission')
            path=Path(self.manual_overlay['manualOverlay'])
        if not path.is_file():
            raise ValueError('C13 taste manual missing: ' + str(path))
        return path, path.read_text(encoding='utf-8')

    def _stamp(self, value):
        result = {'record': deepcopy(value), 'writtenAt': time.time(), 'briefSha256': hashlib.sha256(self.policy.get('brief', '').encode()).hexdigest()}
        result['hostSeal'] = self._seal(result)
        return result

    def record_concept(self, record):
        if any(p.exists() for p in self.files()):
            raise ValueError('Concept must be recorded before the first deliverable write')
        if (not isinstance(record, dict) or not all(record.get(key) for key in ('idea', 'subject', 'bold', 'quiet', 'rejected'))
                or len(record['idea'].split()) > 25 or len(set(record.get('vernacular', []))) < 3):
            raise ValueError('Concept requires one idea <=25 words, subject, three or more vernacular terms the page uses, bold, quiet, rejected defaults')
        self.concept = self._stamp(record)
        save(self.out() / 'concept.json', self.concept)
        return deepcopy(self.concept['record'])

    def record_research(self, rows):
        if any(p.exists() for p in self.files()):
            raise ValueError('Research must precede the draft')
        if not isinstance(rows, list) or any(not isinstance(row, dict) or not row.get('name') for row in rows):
            raise ValueError('Research requires named candidate records')
        self.research = self._stamp(rows)
        save(self.out() / 'research.json', self.research)
        return {'candidates': len(rows), 'used': sum(bool(row.get('used')) for row in rows)}

    def commonness(self):
        path = Path(self.policy.get('commonness', REPO / 'config/c13/commonness.json'))
        return path, json.loads(path.read_text(encoding='utf-8'))['interactions']

    def _common(self, name):
        _, groups = self.commonness()
        normalized = re.sub(r'[^a-z0-9]+', ' ', name.lower()).strip()
        for group in groups:
            for alias in [group['name'], *group.get('aliases', [])]:
                alias = re.sub(r'[^a-z0-9]+', ' ', alias.lower()).strip()
                if normalized == alias or re.search(r'\b' + re.escape(alias) + r'\b', normalized):
                    return group['name']
        return None

    def _render_ports(self):
        """The render driver's page and engine ports: the policy's, otherwise the first free pair in its range.

        The engine takes its port seconds after the page server, so the pairs do not share one: a second review
        starting in between must not take it."""
        if 'port' in self.policy:
            port = int(self.policy['port'])
            if port not in range(48801, 48810):
                raise ValueError('C13 requires an explicit assigned port 48801-48809')
            return port, int(self.policy.get('enginePort', port + 1))
        from .browser_obscura import loopback_port_free
        for port in range(48801, 48809, 2):
            if loopback_port_free(port) and loopback_port_free(port + 1):
                return port, port + 1
        raise ValueError('No free port pair in 48801-48809; review again when another page render has finished')

    def render(self, path, out, *, capture_only=False):
        port, engine_port = self._render_ports()
        if self.policy.get('contextMode')=='bounded':
            # Resume a failed *text* stage without re-exercising unchanged HTML.
            # Changed artifacts never match this cache; raw failures are retained.
            scope='reference-capture' if capture_only else 'candidate-interactions'
            candidates=([*self.out().glob('anchor-'+path.stem+'*/report.json'),
                         *(REPO/'proof/r10').glob('*/T*/evidence/anchor-'+path.stem+'*/report.json')]
                        if capture_only else (self.out()/path.stem).glob('round-*/render/report.json'))
            for prior in sorted(candidates,reverse=True):
                try:
                    report=json.loads(prior.read_text(encoding='utf-8'))
                    if (report.get('html_sha256')!=digest(path) or report.get('scope')!=scope or
                        (not capture_only and report.get('observer_sha256')!=digest(REPO/'scripts/c13_observed.mjs')) or
                        report.get('engine')!='obscura' or report.get('adapter_sha256')!=digest(REPO/'src/grant_agent/browser_render_profile.js')):
                        continue
                    self._image_set(report,'Cached render')
                    self._critique_images(report,'Cached render',actions=not capture_only)
                    report={**report,'reusedFrom':str(prior),'reusedReportSha256':digest(prior)}
                    save(out/'report.json',report)
                    return report
                except (OSError,ValueError,KeyError):
                    continue
        from .browser_obscura import ENGINE_MISSING, engine_present
        if not engine_present():
            raise ValueError(ENGINE_MISSING)
        command = ['node', str(REPO / 'scripts/c13_render.mjs'), '--html', str(path), '--out', str(out), '--port', str(port),
                   '--engine-port', str(engine_port)]
        if capture_only:
            command += ['--capture-only', 'true', '--reference-only', 'true']
        result = subprocess.run(command,
                                capture_output=True, text=True, encoding='utf-8', timeout=self.policy.get('renderTimeoutSec', 600),
                                env={**os.environ, 'NEYVIA_C13_PYTHON': os.environ.get('NEYVIA_C13_PYTHON') or sys.executable},
                                **hidden_windows_subprocess_kwargs())
        if not (out / 'report.json').is_file():
            raise ValueError('Neyvia browser render failed: ' + result.stderr[-1200:])
        report = json.loads((out / 'report.json').read_text(encoding='utf-8'))
        if report.get('html_sha256') != digest(path) or 'obscura' not in report.get('engine', '').lower():
            raise ValueError('Render must be hash-bound and produced by Neyvia Obscura')
        self._image_set(report, 'Rendered artifact')
        return report

    def record_repair(self, name, edits):
        """Attest exact edits after workspace.patch, against prior CL difference rows."""
        path = self.path(name)
        previous = self.rounds.get(str(path), [])
        pending = self.repairs.get('triage:' + str(path))
        if pending:
            if pending.get('hostSeal') != self._seal(pending):
                raise ValueError('Host-bound triage evidence changed')
            previous = [pending]
        if not previous:
            raise ValueError('A repair requires a rendered draft and difference report')
        prior = previous[-1]
        old = (Path(prior['folder']) / 'artifact.html').read_text(encoding='utf-8')
        expected = old
        by_id = {row['rowId']: row for row in prior['critique']['differences']}
        touched, spans, changed = [], [], 0
        if not edits:
            raise ValueError('Unchanged output cannot count as a repair')
        for edit in edits:
            row = by_id.get(edit.get('rowId'))
            if not row or row['cause'] == 'keep' or edit.get('old') == edit.get('new'):
                raise ValueError('Each repair must name an actionable prior difference row')
            if not edit.get('old') or expected.count(edit['old']) != 1:
                raise ValueError('Each repair must replace one unique nonempty substring')
            if old.count(edit['old']) != 1:
                raise ValueError('Repair OLD must belong to the reviewed source, not another edit')
            start = old.index(edit['old']); end = start + len(edit['old'])
            if any(start < right and end > left for left,right in spans):
                raise ValueError('Repair spans in the reviewed source must not overlap')
            spans.append((start,end))
            # Exact mapped regions give a conservative source-change bound. A
            # whole-page character diff is quadratic on repetitive inline JS.
            matcher = difflib.SequenceMatcher(None, edit['old'], edit['new'], autojunk=False)
            changed += sum(max(b-a,d-c) for tag,a,b,c,d in matcher.get_opcodes() if tag != 'equal')
            expected = expected.replace(edit['old'], edit['new'], 1)
            touched.append(edit['rowId'])
        if expected != path.read_text(encoding='utf-8'):
            raise ValueError('Artifact contains edits not mapped to the difference report')
        old_lines, new_lines = old.splitlines(), expected.splitlines()
        lines = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
        changed_lines = sum(max(b-a, d-c) for tag,a,b,c,d in lines.get_opcodes() if tag != 'equal')
        record = {'beforeSha256': prior['sha256'], 'afterSha256': digest(path), 'rowsTouched': touched,
                  'charChurn': changed / max(1, len(old)), 'lineChurn': changed_lines / max(1, len(old_lines)),
                  'charChurnBasis':'Conservative sum within disjoint mapped regions of the reviewed source',
                  'unmapped': 0, 'edits': deepcopy(edits)}
        record['targeted'] = record['charChurn'] <= .5 and record['lineChurn'] <= .5
        inherited = pending.get('priorChange') if pending else None
        if inherited:
            record['beforeSha256'] = inherited['beforeSha256']
            record['charChurn'] += inherited['charChurn']
            record['lineChurn'] += inherited['lineChurn']
            record['rowsTouched'] = list(dict.fromkeys(inherited['rowsTouched'] + record['rowsTouched']))
            record['targeted'] = inherited['targeted'] and record['charChurn'] <= .5 and record['lineChurn'] <= .5
        record['hostSeal'] = self._seal(record)
        self.repairs[str(path)] = record
        self.repairs.pop('triage:' + str(path), None)
        save(self.out() / path.stem / ('repair-' + str(len(previous)) + '.json'), record)
        return deepcopy(record)



    def _inspection_checks(self, critique, inspections):
        if any('noteId' not in note for record in inspections for note in record['observations']):
            raise ValueError('Review predates explicit inspection dispositions; review again')
        expected = {note['noteId'] for record in inspections for note in record['observations']}
        if not expected: return
        responses = critique.get('inspectionResponses',[])
        if len(responses)!=len(expected) or {row.get('noteId') for row in responses}!=expected:
            observed = {str(row.get('noteId')) for row in responses}
            raise ValueError('Explicit dispositions require exactly '+json.dumps(sorted(expected))+
                             '; missing='+json.dumps(sorted(expected-observed))+
                             '; unexpected='+json.dumps(sorted(observed-expected)))
        differences = {row['rowId']:row for row in critique['differences']}
        for response in responses:
            if len(response.get('evidence',[])) < 2:
                raise ValueError('Inspection disposition requires current render and source/effect evidence')
            if response.get('verdict') not in {'confirmed','resolved','uncertain'}:
                raise ValueError('Invalid inspection disposition')
            if response['verdict']!='resolved':
                row=differences.get(response.get('differenceRowId'))
                if not row or row['gap']<2 or row['cause']=='keep':
                    raise ValueError('Confirmed or uncertain inspection finding requires its differenceRowId to name a non-keep targeted row with gap>=2')


    def inspection_notes(self, current_sha, previous, folder=None):
        """Bind bounded supervisor observations; they never replace image judgement."""
        accepted, files = [], []
        permitted = {current_sha}
        if previous: permitted.add(previous['sha256'])
        for source in sorted((self.out()/'inspection-notes').glob('*.json')):
            if source.stat().st_size > 32768:
                raise ValueError('Inspection notes exceed bounded context')
            value = json.loads(source.read_text(encoding='utf-8'))
            if value.get('artifactSha256') not in permitted: continue
            notes = value.get('observations')
            if not isinstance(notes,list) or not 1 <= len(notes) <= 20 or any(
                    not isinstance(note,dict) or not isinstance(note.get('selector'),str) or
                    not isinstance(note.get('observation'),str) or not note['observation'] or
                    len(note['observation']) > 1200 for note in notes):
                raise ValueError('Inspection notes require bounded selector/observation rows')
            value = deepcopy(value)
            for index,note in enumerate(value['observations']): note['noteId']=source.stem+'-'+str(index+1)
            if folder is not None:
                copy = folder/'inspection-notes'/source.name
                save(copy,value)
                files.append(copy)
            accepted.append({**value,'currentArtifact':value['artifactSha256']==current_sha})
        return accepted, files

    def pending_inspections(self, path, last):
        notes, _ = self.inspection_notes(digest(path), None)
        def identity(value):
            return canonical({key:item for key,item in value.items() if key != 'currentArtifact'})
        bound = {identity(value) for value in last.get('inspectionNotes', [])}
        return any(identity(value) not in bound for value in notes)

    def _image_set(self, report, label):
        shots=report.get('screenshots',[])
        required={(viewport,theme) for viewport in ('desktop','phone') for theme in ('light','dark')}
        observed={(row.get('viewport'),row.get('theme')) for row in shots}
        if not required.issubset(observed):
            raise ValueError(label+' requires actual desktop/phone light/dark image sets; missing '+str(sorted(required-observed)))
        images=[]
        for row in shots:
            path=Path(row['path'])
            if not path.is_file() or digest(path)!=row['sha256'] or not path.read_bytes().startswith(b'\x89PNG\r\n\x1a\n'):
                raise ValueError(label+' screenshot missing, changed or not PNG: '+str(path))
            images.append(str(path))
        return images

    def _critique_images(self, report, label, *, actions):
        """Send legible viewport tiles; retain hash bindings for every captured image."""
        self._image_set(report,label)
        selected,all_images,manifest=[],[],[]
        def register(row,description,attach=True):
            path=Path(row['path'])
            if not path.is_file() or digest(path)!=row['sha256'] or not path.read_bytes().startswith(b'\x89PNG\r\n\x1a\n'):
                raise ValueError('Invalid '+label+' tile/action image: '+str(path))
            if str(path) not in all_images: all_images.append(str(path))
            if attach and str(path) not in selected:
                selected.append(str(path)); manifest.append({'side':label,'path':str(path),'observation':description})
        for shot in report['screenshots']:
            register(shot,label+' '+shot['viewport']+' '+shot['theme']+' stitched overview',False)
            tiles=shot.get('tiles',[]) or [shot]
            for tile in tiles:
                register(tile,label+' '+shot['viewport']+' '+shot['theme']+' rest tile y='+str(tile.get('y',0)),False)
            if shot['theme']=='light': chosen=range(len(tiles))
            else: chosen=sorted({0,len(tiles)//2,len(tiles)-1})
            for index in chosen:
                register(tiles[index],label+' '+shot['viewport']+' '+shot['theme']+' rest tile y='+str(tiles[index].get('y',0)))
        action_shots=[]
        for variant in report.get('variants',[]):
            for control in variant.get('controls',[]):
                for mode in control.get('modes',[]):
                    for state in mode.get('gestureStates',[]):
                        if state.get('screenshot'):
                            description=label+' '+variant['viewport']+' '+variant['theme']+' '+mode['mode']+' '+state['phase']+' '+control.get('id','')
                            register(state['screenshot'],description,False)
                            if actions and mode['mode']=='pointer':
                                action_shots.append((control.get('id')+':'+state['phase'],state['screenshot'],description))
                    if mode.get('screenshot'):
                        description=label+' '+variant['viewport']+' '+variant['theme']+' '+mode['mode']+' after '+str(control.get('action'))+' '+control.get('id','')
                        register(mode['screenshot'],description,False)
                        if actions and mode['mode']=='pointer' and not control.get('href'):
                            action_shots.append((control.get('id'),mode['screenshot'],description))
        seen=set()
        for identity,shot,description in action_shots:
            if identity in seen: continue
            seen.add(identity); register(shot,description)
            if len(seen)>=64: break
        for frame in report.get('motion',{}).get('frames',[]):
            register(frame,label+' desktop light NORMAL motion frame +'+str(frame['offsetMs'])+'ms',actions)
        return selected,all_images,manifest

    def review(self, name):
        """Product review: measured defects, then an optional proven comparison.

        The existing model transport and frozen study judges remain available
        to their offline callers; the product has one measured review path.
        """
        from .taste_checks import page_checks, gate_reasons
        from .creative_guard import normalize, mention_once
        from .taste_judge_pair import judge
        path = self.path(name)
        brief = self.policy.get('brief') or ''
        brief_data = brief if isinstance(brief, dict) else {'outcome': brief}
        on_purpose = brief_data.get('onPurpose', self.policy.get('onPurpose', []))
        rounds = self.rounds.setdefault(str(path), [])
        folder = self._fresh_folder(self.out() / path.stem / ('round-' + str(len(rounds) + 1)))
        (folder / 'artifact.html').write_bytes(path.read_bytes())
        interaction = self.render(path, folder / 'render')
        checks = page_checks(path, interaction, on_purpose=on_purpose, require_controls=True)
        save(folder / 'page-checks.json', checks)
        observed = [normalize({'check': row['check'], 'kind': row['kind'], 'where': str(path),
                               'value': len(row['hits']), 'passed': row['passed'], 'silenced': row['silenced']}, on_purpose)
                    for row in checks['checks'] if not row['passed']]
        current = {'id': digest(path), 'kind': 'interface', 'findings': observed,
                   'measured': {'checks': {r['check']: len(r['hits']) for r in checks['checks']}},
                   'screens': [{'screenshot': r['path'], 'size': r['viewport']} for r in interaction.get('screenshots', [])]}
        reported = mention_once(observed, 'taste-review:' + str(path), root=self.root)
        prior_version = rounds[-1].get('version', {'id': rounds[-1]['sha256']}) if rounds else None
        compared = judge(prior_version, current, {**brief_data, 'kind': 'interface'}, root=self.root) if rounds else {
            'better': 'unsure', 'why': 'There is no earlier version to compare.'}
        from .taste_memory import comparison_usage
        usage = comparison_usage('interface', prior_version, current, root=self.root) if rounds else {'modelCalls': 0, 'costUsd': 0}
        reasons = gate_reasons(checks)
        row = {'round': len(rounds) + 1, 'sha256': digest(path), 'folder': str(folder), 'version': current,
               'interaction': interaction, 'pageChecks': checks, 'pairwise': compared,
               'critique': {'passes': not reasons, 'better': compared['better'], 'difference': compared['why'],
                            'differences': [{'rowId': 'host-' + r['check'], 'kind': r['kind'], 'cause': r['kind'],
                                             'repair': r.get('fix', ''), 'selector': 'body', 'scope': 'section'} for r in reported]},
               'fidelity': {'passed': not reasons, 'issues': reasons}, 'change': self.repairs.get(str(path)),
               'qualityGain': None, 'usage': usage,
               'evidenceFiles': [{'path': str(file), 'sha256': digest(file)} for file in
                                 (folder / 'artifact.html', folder / 'render/report.json', folder / 'page-checks.json',
                                  *(shot['path'] for shot in interaction.get('screenshots', [])))]}
        row['hostSeal'] = self._seal(row)
        rounds.append(row)
        save(folder / 'round.json', row)
        save(self.out() / 'rounds.json', self.rounds)
        return row




    def quarantine(self, row, brief):
        for index, lesson in enumerate(row['critique']['lessons'][:3]):
            identity = hashlib.sha256((lesson+row['sha256']).encode()).hexdigest()[:16]
            proposal = 'M taste ' + json.dumps(lesson) + f' src:{row["differenceCl"]}#{min(index+1,len(row["critique"]["differences"]))} check:"C taste.make goal" author:'+self.policy.get('model','gpt-6-luna')+' state:quarantine'
            record = {'schema':'neyvia.lesson.v1','id':identity,'state':'quarantined','manual':'skill:taste',
                      'kind':'guidance','cl':proposal,'manualPatchProposal':{'target':'manuals/cl/taste.cl','append':proposal,'applied':False},
                      'evidence':{'taskText':brief,'outputSha256':row['sha256'],'differenceCl':row['differenceCl'],'round':row['round']},
                      'admission':{'sourceTaskRerunRequired':True,'frozenSuiteRerunRequired':True,'noise':0},'evolver':None}
            save(self.out()/'lessons'/(identity+'.json'), record)

    def admit_lesson(self, identity, evidence):
        """C9 admission creates an overlay for a later task, never edits the manual."""
        if not re.fullmatch('[a-f0-9]{16}', identity):
            raise ValueError('Unknown lesson identity')
        path = self.out()/'lessons'/(identity+'.json')
        lesson = json.loads(path.read_text(encoding='utf-8'))
        if hashlib.sha256(Path(evidence['taskPath']).read_bytes()).hexdigest() != hashlib.sha256(lesson['evidence']['taskText'].encode()).hexdigest():
            raise ValueError('Lesson admission must rerun its exact source brief')
        from .taste_judge import admit_lesson
        result = admit_lesson(evidence)
        lesson['evolver'] = result
        if result['accepted']:
            source_path, source = self.manual()
            overlay = self.out()/'admitted-manuals'/(identity+'.cl')
            overlay.parent.mkdir(parents=True,exist_ok=True)
            overlay.write_text(source+'\n'+lesson['cl'].replace('state:quarantine','state:verified')+'\n',encoding='utf-8')
            lesson['state'] = 'verified'
            lesson['manualPatchProposal'].update(admittedOverlay=str(overlay),overlaySha256=digest(overlay))
            result = {**result,'manualOverlay':str(overlay),'manualOverlaySha256':digest(overlay),
                      'scope':'task-local overlay for a subsequent task; authoritative manual unchanged'}
            registry=self._lesson_registry()
            base_path=Path(self.policy.get('manual',REPO/'manuals/cl/taste.cl')).resolve()
            registered=json.loads(registry.read_text(encoding='utf-8')) if registry.is_file() else {'schema':'neyvia.admitted-taste-manuals.v1','admissions':[]}
            registered['admissions'].append({'lessonId':identity,'sourceManualPath':str(base_path),
                                             'sourceManualSha256':digest(base_path),'manualOverlay':str(overlay),
                                             'manualOverlaySha256':digest(overlay),'admissionEvidence':deepcopy(evidence),
                                             'admissionEvidenceSha256':result['evidenceSha256'],'admittedAt':time.time()})
            save(registry,registered)
        save(path,lesson)
        return result

    def gate(self, candidates=None):
        try:
            return self._gate(candidates)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            return False, 'X taste evidence unavailable or invalid: ' + str(exc) + '\n'

    def _gate(self, candidates=None):
        """Unusual findings and taste opinions cannot block completion."""
        from .taste_checks import gate_reasons
        files = self.files(candidates)
        if not files and not self.policy.get('required'):
            return None, ''
        from .browser_obscura import engine_present
        # Without the render engine on this PC no review can run: say so, and leave completion to the other checks.
        measurable = self.policy.get('required') or engine_present()
        reasons, unmeasured = [] if files else ['No required HTML deliverable'], []
        for path in files:
            rows = self.rounds.get(str(path), [])
            if not rows:
                (reasons if measurable else unmeasured).append(path.name + ': no measured render')
                continue
            row = rows[-1]
            if row.get('hostSeal') != self._seal(row) or digest(path) != row.get('sha256'):
                reasons.append(path.name + ': current artifact has no intact rendered evidence')
                continue
            if any(not Path(item['path']).is_file() or digest(item['path']) != item['sha256'] for item in row.get('evidenceFiles', [])):
                reasons.append(path.name + ': rendered evidence changed')
            reasons.extend(gate_reasons(row.get('pageChecks', {'checks': []})))
        note = ''.join('I taste ' + row + ', the browser engine is not installed on this PC\n' for row in unmeasured)
        return (None if unmeasured and not reasons else not reasons,
                ''.join('X taste ' + reason + ' -> repair and remeasure\n' for reason in reasons) + note)

    def _legacy_gate(self):
        """Historical scores cannot change completion authority."""
        return self._gate()
