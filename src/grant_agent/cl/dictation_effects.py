"""CL effect family for file transcription (plan 37, B13).

dictation.transcribe sends an audio file to the local speech engine and writes a durable receipt
(.neyvia/dictation-transcripts.json, read back with dictation.receipt) plus the language history the
prompt policy keeps. The effect is observed through that receipt, reread after the action: a new receipt
exists, it names the same file, its sha256 and size equal the bytes on disk before and after the call
(the audio was not swapped or changed), and its text is the text the action returned. Whether the text
says the right words is the procedure's goal check (heard), never this adapter.
"""
from __future__ import annotations

from pathlib import Path

SUPPORTED = {'neyvia.dictation.transcribe'}


def readonly(name, args):
    return True if name == 'neyvia.dictation.receipt' else None


def _audio(path):
    from ..neyvia_dictation import _audio_digest
    source = Path(str(path or '')).expanduser()
    if not source.is_file():
        return None
    return {'path': str(source.resolve()), **_audio_digest(source)}


def _receipts(protocol):
    from ..neyvia_dictation import _read_policy
    return [row for row in _read_policy(protocol.gateway.root, 'transcripts', []) if isinstance(row, dict)]


def snapshot_for(protocol, name, args):
    return {'audio': _audio(args.get('path')), 'receipts': [row.get('id') for row in _receipts(protocol)]}


def checks_for(protocol, name, args):
    if name not in SUPPORTED:
        return []

    def verify(arguments, value, previous):
        if not isinstance(value, dict) or not isinstance(previous, dict) or not previous.get('audio'):
            return False
        wanted = (value.get('receipt') or {}).get('id')
        if not wanted or wanted in previous['receipts']:
            return False
        row = next((row for row in _receipts(protocol) if row.get('id') == wanted), None)
        now = _audio(arguments.get('path'))
        before = previous['audio']
        return bool(row and now and now == before
                    and row.get('path') == before['path'] and row.get('audioSha256') == before['sha256']
                    and row.get('audioBytes') == before['bytes']
                    and row.get('text') == str(value.get('text') or '')
                    and row.get('requestedEngine') == str(arguments.get('engine') or 'auto'))

    return [{'name': 'dictation-transcribe-effect', 'observer': True, 'effect': True, 'deferred': False,
             'subjectKey': 'dictation-transcript:' + str(args.get('path') or ''),
             'subject': {key: args[key] for key in ('path', 'engine') if key in args},
             'observerTool': 'neyvia.dictation.receipt',
             'expectation': 'A new transcription receipt names the same unchanged audio bytes and the returned text',
             'check': verify}]
