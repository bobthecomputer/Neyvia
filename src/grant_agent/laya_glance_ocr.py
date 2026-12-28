"""The text readers that come with macOS and Windows, for a computer with no other reader.

Both are reached through a program every such computer already has (osascript, Windows PowerShell), so nothing is
installed or downloaded and the picture stays on the computer. Both answer like laya_glance_image._recognize:
[(line, [(word, x, y, w, h)])] per picture, in that picture's pixels. A reader that fails raises; it never answers
with "no text".
"""
from __future__ import annotations

from difflib import SequenceMatcher
import io
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile

# Apple's reader shrinks every picture to one size first, so small letters vanish in a large picture without any
# error: 10 px text read 33 of 33 rows at 1280x750 and 0 of 33 at 2000x750. Pictures are therefore read in tiles.
TILE = (1280, 720)
OVERLAP = (320, 80)  # wider than a long word and taller than a line: each is whole in at least one tile
TILES_PER_RUN = 24
DOUBTED = 0.4  # Apple's own confidence is 0.3, 0.5 or 1; a line it doubts counts as not read
FIRST_SECONDS, LATER_SECONDS = 180, 45  # the first use after a start loads the reading model
# Apple's reader writes some Latin words in Cyrillic or Greek letters that look the same, "ACCEPT" and the P of "EPIPE" for example.
TWINS = str.maketrans('АВЕЅІЈКМНОРСТХаеорсухѕіјΑΒΕΖΗΙΚΜΝΟΡΤΥΧο', 'ABESIJKMHOPCTXaeopcyxsijABEZHIKMNOPTYXo')
_ready = False

_APPLE = r'''
ObjC.import('Vision'); ObjC.import('Foundation');
function run(sizes) {
  const input = $.NSFileHandle.fileHandleWithStandardInput.readDataToEndOfFile;
  let start = 0;
  return JSON.stringify(sizes.map(size => {
    const picture = input.subdataWithRange($.NSMakeRange(start, Number(size))); start += Number(size);
    const request = $.VNRecognizeTextRequest.alloc.init, failure = Ref(), lines = [];
    request.recognitionLevel = 0;  // accurate
    request.usesLanguageCorrection = false;  // error text must not be "corrected" into ordinary words
    if (request.respondsToSelector('setAutomaticallyDetectsLanguage:')) request.automaticallyDetectsLanguage = true;
    const handler = $.VNImageRequestHandler.alloc.initWithDataOptions(picture, $.NSDictionary.dictionary);
    if (!handler.performRequestsError($.NSArray.arrayWithObject(request), failure))
      return {error: ObjC.unwrap(failure[0].localizedDescription)};
    for (let i = 0; i < request.results.count; i++) {
      const line = request.results.objectAtIndex(i), best = line.topCandidates(1).objectAtIndex(0);
      const text = ObjC.unwrap(best.string), words = [];
      for (const word of text.matchAll(/\S+/g)) {
        const found = best.boundingBoxForRangeError($.NSMakeRange(word.index, word[0].length), Ref());
        const box = (found.isNil() ? line : found).boundingBox;
        words.push([word[0], box.origin.x, box.origin.y, box.size.width, box.size.height]);
      }
      lines.push({text, words, confidence: best.confidence});
    }
    return {lines};
  }));
}'''

# Windows.Media.Ocr is the reader the winrt packages reach; Windows PowerShell reaches the same one without them.
_WINDOWS = r'''
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Foundation.IAsyncOperation`1, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Storage.Streams.RandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
$awaiter = [WindowsRuntimeSystemExtensions].GetMember('GetAwaiter').Where({
  $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' }, 'First')[0]
function Wait-For($operation, $type) { $awaiter.MakeGenericMethod($type).Invoke($null, @($operation)).GetResult() }
$tags = @([Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | ForEach-Object { $_.LanguageTag })
if ($tags.Count -eq 0) { throw 'No Windows OCR language is installed' }
$tag = @('en-US', 'en-GB', 'en' | Where-Object { $tags -contains $_ }) + $tags | Select-Object -First 1
$language = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | Where-Object { $_.LanguageTag -eq $tag } | Select-Object -First 1
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($language)
$pages = @(Get-ChildItem -LiteralPath $env:NEYVIA_READ_FOLDER -Filter *.png | Sort-Object Name | ForEach-Object {
  $file = Wait-For ([Windows.Storage.StorageFile]::GetFileFromPathAsync($_.FullName)) ([Windows.Storage.StorageFile])
  $stream = Wait-For ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
  $decoder = Wait-For ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
  $bitmap = Wait-For ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
  $read = Wait-For ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
  $stream.Dispose()
  @{ angle = $read.TextAngle; lines = @($read.Lines | ForEach-Object { @{ text = $_.Text; words = @($_.Words | ForEach-Object {
    @{ text = $_.Text; x = $_.BoundingRect.X; y = $_.BoundingRect.Y; w = $_.BoundingRect.Width; h = $_.BoundingRect.Height } }) } }) }
})
ConvertTo-Json -InputObject $pages -Depth 8 -Compress
'''


def _answer(command, seconds, **options):
    try:
        done = subprocess.run(command, capture_output=True, timeout=seconds,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), **options)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f'The text reader of this computer did not answer within {seconds} seconds') from None
    except OSError as exc:
        raise RuntimeError(f'The text reader of this computer could not be started: {exc}') from exc
    try:
        return json.loads(done.stdout.decode('utf-8'))
    except ValueError:
        said = done.stderr.decode('utf-8', 'replace').strip()
        raise RuntimeError('The text reader of this computer failed: ' + (said[:300] or f'exit code {done.returncode}')) from None


def apple(images):
    """Read pictures with the Mac's own Vision framework."""
    global _ready
    # A picture lower or narrower than 8 px holds no letter, and Apple's reader crashes on a 1 px one.
    tiles = [(k, tile) for k, image in enumerate(images) if min(image.size) >= 8 for tile in _tiles(image.size)]
    readings = []
    for first in range(0, len(tiles), TILES_PER_RUN):
        encoded = []
        for k, (x, y, right, bottom, _) in tiles[first:first + TILES_PER_RUN]:
            data = io.BytesIO()
            images[k].crop((x, y, right, bottom)).convert('RGB').save(data, 'BMP')
            encoded.append(data.getvalue())
        readings += _answer(['/usr/bin/osascript', '-l', 'JavaScript', '-e', _APPLE, *(str(len(data)) for data in encoded)],
                            LATER_SECONDS if _ready else FIRST_SECONDS, input=b''.join(encoded))
        _ready = True
    failed = [r['error'] for r in readings if 'error' in r]
    if failed:
        raise RuntimeError('The text reader of this Mac could not read the picture: ' + str(failed[0])[:300])
    pieces = [[] for _ in images]
    for (k, tile), reading in zip(tiles, readings):
        x, y, right, bottom, _ = tile
        w, h = right - x, bottom - y
        pieces[k].append((tile, [(row['text'], [(t, x + a * w, y + (1 - b - c) * h, d * w, c * h) for t, a, b, d, c in row['words']])
                                 for row in reading['lines'] if row['confidence'] >= DOUBTED and row['words']]))
    return [_latin(_joined(rows)) for rows in pieces]


def _latin(lines):
    """Undo the look-alikes: in a word with Latin letters, and in every word when nothing in the picture can only be
    Cyrillic or Greek."""
    foreign = any('\u0370' <= c <= '\u052f' for text, _ in lines for c in text.translate(TWINS))

    def plain(word):
        latin = word.translate(TWINS)
        mixed = any(c.isascii() and c.isalpha() for c in word)
        return latin if (mixed or not foreign) and not any('\u0370' <= c <= '\u052f' for c in latin) else word
    return [(' '.join(map(plain, text.split(' '))), [(plain(word), *box) for word, *box in words]) for text, words in lines]


def _spans(length, tile, overlap):
    """Evenly spaced (start, end, own start, own end): neighbours overlap, their own parts do not."""
    count = 1 if length <= tile else math.ceil((length - overlap) / (tile - overlap))
    starts = [round(i * (length - tile) / (count - 1)) for i in range(count)] if count > 1 else [0]
    cuts = [-math.inf, *((a + tile + b) / 2 for a, b in zip(starts, starts[1:])), math.inf]
    return [(s, min(length, s + tile), cuts[i], cuts[i + 1]) for i, s in enumerate(starts)]


def _tiles(size):
    return [(x, y, right, bottom, (left, top, end, low)) for y, bottom, top, low in _spans(size[1], TILE[1], OVERLAP[1])
            for x, right, left, end in _spans(size[0], TILE[0], OVERLAP[0])]


def _one_word(left, right):
    """A web address longer than the overlap is whole in no tile. The word of its two pieces, joined where they read the
    same, or None when they do not."""
    a, b, size = SequenceMatcher(None, left[0], right[0], autojunk=False).find_longest_match()
    return (left[0][:a + size] + right[0][b + size:], *left[1:3], right[1] + right[3] - left[1], left[4]) if size >= 4 else None


def _joined(tiles):
    """One reading from overlapping tiles: each word is taken from the tile that owns its centre, and a line cut
    between two tiles becomes one line again."""
    if len(tiles) == 1:
        return tiles[0][1]
    lines, border = [], []
    for number, ((*_, (left, top, end, low)), rows) in enumerate(tiles):
        for text, words in rows:
            kept = []
            for word in words:
                cx, cy = word[1] + word[3] / 2, word[2] + word[4] / 2
                inside = min(cx - left, end - cx, cy - top, low - cy)
                if inside < -4:
                    continue
                if inside <= 4:  # two tiles may both claim, or both leave, a word on their border
                    if any(n != number and abs(cx - x) < word[3] / 2 and abs(cy - y) < word[4] / 2 for n, x, y in border):
                        continue
                    border.append((number, cx, cy))
                kept.append(word)
            if kept:
                lines.append([number, text if len(kept) == len(words) else ' '.join(w[0] for w in kept), kept])
    joined = []
    for number, text, words in sorted(lines, key=lambda line: min(w[1] for w in line[2])):
        y0, y1 = min(w[2] for w in words), max(w[2] + w[4] for w in words)
        x0, height = min(w[1] for w in words), max(y1 - y0, 1)
        host = next((row for row in joined if row[0] != number and abs((row[3] + row[4]) / 2 - (y0 + y1) / 2) < height / 2
                     and x0 - row[5] < height and (x0 - row[5] > -height or _one_word(row[2][-1], words[0]))), None)
        if host:
            cut = x0 - host[5] <= -height
            host[2] = [*host[2][:-1], _one_word(host[2][-1], words[0]), *words[1:]] if cut else host[2] + words
            host[1] = ' '.join(w[0] for w in host[2]) if cut else host[1] + ' ' + text
            host[0], host[5] = number, max(w[1] + w[3] for w in words)
        else:
            joined.append([number, text, words, y0, y1, max(w[1] + w[3] for w in words)])
    return [(row[1], row[2]) for row in sorted(joined, key=lambda row: (row[3], row[2][0][1]))]


def windows(images):
    """Read pictures with Windows' own reader through Windows PowerShell, for an install without the winrt packages."""
    from .laya_glance_image import _image_box
    with tempfile.TemporaryDirectory(prefix='neyvia-read-') as folder:
        folder = os.path.realpath(folder)  # Windows refuses its own short folder names here
        for k, image in enumerate(images):
            image.convert('RGB').save(Path(folder) / f'{k:04d}.png', compress_level=1)
        pages = _answer(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', _WINDOWS], FIRST_SECONDS,
                        stdin=subprocess.DEVNULL, env={**os.environ, 'NEYVIA_READ_FOLDER': folder})
    if len(pages) != len(images):
        raise RuntimeError(f'The Windows text reader answered for {len(pages)} of {len(images)} pictures')
    return [[(line['text'], [(w['text'], *_image_box((w['x'], w['y'], w['w'], w['h']), page['angle'], *image.size))
                             for w in line['words']]) for line in page['lines'] if line['words']]
            for page, image in zip(pages, images)]
