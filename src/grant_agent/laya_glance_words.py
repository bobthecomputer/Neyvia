"""Does the screenshot show the words of its page: all of them, and no others?

What observes a page cannot see what covers a text, nor what a frame, a canvas or a closed shadow root paints. The
screenshot shows both. So every word read in it must belong to a text of the page at that place, and every word of a
page text that should be visible must be read there.
"""
from __future__ import annotations

from collections import namedtuple
from difflib import SequenceMatcher
import re
import unicodedata

import numpy as np

# Elements whose words the page's observer does not report: the choice of a menu, the letters in a logo.
WORDLESS = {'img', 'image', 'picture', 'svg', 'select', 'combobox', 'listbox'}
REDACTED = '[redacted]'  # the observer writes this in place of a password
# Letters that look the same: no reader can tell "l" from "I", and Apple's often answers with the Cyrillic twin.
ALIKE = str.maketrans('i1ı0' 'авсенкмортхуіѕ', 'lllo' 'abcehkmoptxyls')
Word = namedtuple('Word', 'key raw exact')
MARGIN = 6  # times the letter size: about as much of a scrolled text as a header or a footer of the page may hide
MOST_PAIRS = 250_000  # letters times letters: two long texts without a common word are not worth a closer look


def words(text):
    text = unicodedata.normalize('NFKD', str(text or '').replace(REDACTED, ' ').casefold())
    found = re.findall(r'[^\W_]+', ''.join(c for c in text if not unicodedata.combining(c)))
    # One wrong letter in a long word is a slip of the reader; in "40" or "now" it makes another word.
    return [Word(w.translate(ALIKE), w, len(w) < 8 or not w.isascii() or bool(re.search(r'\d', w))) for w in found]


def counts(word):
    """A single letter is no evidence: readers skip "a" and take icons for "Q" or "x". A digit is an amount."""
    return len(word.raw) > 1 or not word.raw.isascii() or word.raw.isdigit()


def differences(page, seen):
    """(places of page words that are not in the picture, places of picture words that are not the page's).
    Readers join and split words, so where the two differ they are compared letter by letter. A word must stand there in
    one piece: the letters of a covered "no" can be found one by one in any other text."""
    lost, strange = set(), set()
    for tag, a, b, c, d in SequenceMatcher(None, [w.key for w in page], [w.key for w in seen], autojunk=False).get_opcodes():
        if tag == 'equal':
            continue
        one, two = ''.join(w.key for w in page[a:b]), ''.join(w.key for w in seen[c:d])
        to_two, to_one = [None] * len(one), [None] * len(two)
        if len(one) * len(two) <= MOST_PAIRS:
            for x, y, n in SequenceMatcher(None, one, two, autojunk=False).get_matching_blocks():
                to_two[x:x + n], to_one[y:y + n] = range(y, y + n), range(x, x + n)
        odd = _broken_up(seen[c:d], to_one)
        strange.update(c + k for k in odd)
        # A picture word that is only partly the page's is another word: "notes" does not show "no".
        owner = [k for k, word in enumerate(seen[c:d]) for _ in word.key]
        lost.update(a + k for k in _broken_up(page[a:b], [None if y is None or owner[y] in odd else y for y in to_two]))
    return lost, strange


def _broken_up(part, places):
    """Which of these words do not stand in one piece in the other text, given the place of each letter there?"""
    out, at = set(), 0
    for k, word in enumerate(part):
        found = [y for y in places[at:at + len(word.key)] if y is not None]
        slip = 0 if word.exact else 1
        if len(word.key) - len(found) > slip or found[-1] - found[0] >= len(word.key) + slip:
            out.add(k)
        at += len(word.key)
    return out


def drawn(node):
    """Is this a text that the page paints? Words for screen readers sit in a box of one pixel, and the value of a tick
    box ("on") is reported but never shown."""
    m, b = node['measurements'], node['attributes'].get('bounds')
    return bool(b and node['attributes'].get('text') and m.get('source') == 'dom' and m.get('opacity') != 0 and max(b['w'], b['h']) >= 4
                and not (node['kind'] == 'input' and max(b['w'], b['h']) <= 24))


def out_of_sight(node):
    """A text that its own colour does not show, or that is scrolled away or cut, perhaps as a whole."""
    return any(node['measurements'].get(fact) for fact in ('transparentText', 'scrolledOut', 'clippedText'))


def expected(node, count, view):
    """(how many of its words a drawn text must show at least, may its first words be missing, may its last ones). All
    must be there, unless a part is scrolled away or out of the window, and then only the part on that side is excused."""
    m, b = node['measurements'], node['attributes']['bounds']
    if m.get('clippedText'):
        return 0, True, True
    room = max(b['w'] - (m.get('paddingLeft') or 0) - (m.get('paddingRight') or 0), 1)
    rows = max(1, (m.get('naturalTextWidth') or 0) / room)
    away = bool(m.get('scrolledOut'))
    if rows > 1.02 and (node['kind'] in ('input', 'textarea') or m.get('textOverflow') == 'ellipsis'):
        text = str(node['attributes']['text'])  # one row; the word at its end is cut, and letters differ in width
        return 0 if away else sum(word.end() <= .85 * len(text) / rows - 3 for word in re.finditer(r'[^\W_]+', text)), away, True
    height, width = view.get('height') or 1e9, view.get('width') or 1e9
    down = max(0, min(b['y'] + b['h'], height) - max(b['y'], 0)) / b['h']
    across = max(0, min(b['x'] + b['w'], width) - max(b['x'], 0)) / b['w']
    font = m.get('fontSize') or 16
    if away:  # the page does not say where its scrolling area ends
        return int(across > .98 and down * b['h'] > MARGIN * font), True, True
    if min(down, across) > .98:
        return count, False, False
    need = count * down * across - (count / rows if down <= .98 else 1)  # the row or word on the edge of the window is cut
    if b['y'] >= 0 and across > .98 and down * b['h'] > 2.5 * font:
        need = max(need, 1)  # the text begins in the window, in a box that may be higher than it
    return need, b['y'] < 0 or b['x'] < 0, b['y'] + b['h'] > height or b['x'] + b['w'] > width


def _blank(node, boxes, before, after, view):
    """Is there a wide blank in the window where the missing first or last words of a long text should go on?"""
    b, room = node['attributes']['bounds'], MARGIN * (node['measurements'].get('fontSize') or 16)
    top, bottom = min(y for _, y, _, _ in boxes), max(y + h for _, y, _, h in boxes)
    return before and top - max(b['y'], 0) > room or after and min(b['y'] + b['h'], view.get('height') or 1e9) - bottom > room


def compare(nodes, lines, view):
    """Compare the page's texts with ``lines`` read in its picture, [[(word, (x, y, w, h))]] in the page's coordinates.

    ``foreign``: the words of each line that belong to no text of the page, {box: word}. ``hidden``: (node of a page text,
    its missing words, or '' when most are missing). ``boxes``: where the words of each page text were read. ``partial``:
    ids of the texts that were not read whole.
    """
    seen = [(word, box, number, text) for number, line in enumerate(lines) for text, box in line for word in words(text)]
    x, y, w, h = np.array([box for _, box, _, _ in seen], dtype=float).reshape(-1, 4).T
    cx, cy, free = x + w / 2, y + h / 2, np.ones(len(seen), bool)
    inside = lambda b: (abs(cx - b['x'] - b['w'] / 2) <= b['w'] / 2 + 4) & (abs(cy - b['y'] - b['h'] / 2) <= b['h'] / 2 + 4)
    hidden, boxes, partial = [], {}, set()
    # One word of the picture speaks for one text only: a covered "Delete" is not shown by another "Delete" beside it. The
    # smallest box comes first, and texts that may be out of sight come last.
    for node in sorted(filter(drawn, nodes), key=lambda n: (out_of_sight(n), n['attributes']['bounds']['w'] * n['attributes']['bounds']['h'])):
        # A text in a transparent colour paints nothing itself: a gradient, a canvas or another text shows its words.
        lent = bool(node['measurements'].get('transparentText'))
        page, here = words(node['attributes']['text']), np.flatnonzero((free | lent) & inside(node['attributes']['bounds']))
        lost, strange = differences(page, [seen[k][0] for k in here])
        mine = [k for j, k in enumerate(here) if j not in strange]
        free[mine] = False
        boxes[node['id']] = [seen[k][1] for k in mine]
        lost = sorted(k for k in lost if counts(page[k]))
        if not lost:
            continue
        partial.add(node['id'])
        read = [k for k in range(len(page)) if k not in lost and counts(page[k])]
        need, start, end = expected(node, len(page), view)
        covered = read and (any(not (start and k < read[0]) and not (end and k > read[-1]) for k in lost)
                            or _blank(node, boxes[node['id']], lost[0] < read[0], lost[-1] > read[-1], view))
        if need == len(page) or len(page) - len(lost) < need or covered:
            hidden.append((node, ' '.join(page[k].raw for k in lost) if len(lost) < len(page) / 2 else ''))
    # A line of the page on the edge of the window is cut through its letters and reads as something else.
    for b in (n['attributes']['bounds'] for n in filter(drawn, nodes)):
        if b['y'] < 0 or b['y'] + b['h'] > (view.get('height') or 1e9):
            free &= ~(inside(b) & ((y <= 1) | (y + h >= (view.get('height') or 1e9) - 1)))
    # A menu or a logo has its own words when it is hardly higher than they are. On a large picture they may be a notice.
    for n in nodes:
        b = n['attributes'].get('bounds')
        if n['kind'] in WORDLESS and b and not n['attributes'].get('text'):
            free &= ~(inside(b) & (x >= b['x'] - 2) & (x + w <= b['x'] + b['w'] + 2) & (b['h'] <= 3 * h))
    foreign = {}
    for k in np.flatnonzero(free):
        word, box, number, text = seen[k]
        marker = re.fullmatch(r'\d{1,3}[.)]', text) and (k == 0 or seen[k - 1][2] != number)  # the page does not report "1." of a list
        if counts(word) and not marker:
            foreign.setdefault(number, {})[box] = text  # one entry for each word of the picture, as it was read
    return {'foreign': list(foreign.values()), 'hidden': hidden, 'boxes': boxes, 'partial': partial}
