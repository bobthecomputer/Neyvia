"""Use already installed local OCR; never install/download recognizer weights."""
from __future__ import annotations

import csv
import io
import os
import shutil
import subprocess


def recognize(image, *, timeout=1):
    executable=shutil.which('tesseract')
    if not executable:raise RuntimeError('No installed local OCR; text remains unknown')
    encoded=io.BytesIO();image.convert('RGB').save(encoded,format='PNG')
    done=subprocess.run([executable,'stdin','stdout','--psm','11','tsv'],input=encoded.getvalue(),
        capture_output=True,timeout=timeout,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),
        env={**os.environ,'OMP_THREAD_LIMIT':'1'})
    if done.returncode:raise RuntimeError('Installed local OCR could not read this frame')
    grouped={}
    for row in csv.DictReader(io.StringIO(done.stdout.decode('utf-8')),delimiter='\t',quoting=csv.QUOTE_NONE):
        if not row.get('text','').strip() or float(row.get('conf',-1))<25:continue
        key=tuple(row[k] for k in ('block_num','par_num','line_num'))
        grouped.setdefault(key,[]).append((row['text'],*(int(row[k]) for k in ('left','top','width','height'))))
    return [(' '.join(word[0] for word in words),words) for words in grouped.values()]
