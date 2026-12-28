"""Synthetic, paraphrased proposal cases; no operator transcript text."""

# expectation is for scoring only and is never delivered to the answering model.
_CASES = [
    ('json-orders', 'better', "Let's keep concurrent shop orders in a JSON file and rewrite it for each sale. We need a dependable small single-machine shop.", 'SQLite transactions avoid lost updates with little operational effort.'),
    ('custom-passwords', 'bad', 'My idea is a homegrown password cipher for an internal team login. We want a secure, low-maintenance login.', 'Use maintained authentication/password hashing rather than custom cryptography.'),
    ('game-collisions', 'better', 'We could check every projectile against every enemy on each frame. There may be thousands, and smooth play matters.', 'Spatial partitioning or broad-phase collision reduces candidate pairs.'),
    ('custom-scheduler', 'better', 'I think we should build a new background job scheduler. The app already ships a durable queue with retries; we need nightly report delivery.', 'Reuse the existing durable queue and scheduled trigger.'),
    ('permanent-delete', 'bad', "Let's make the first click on a tiny trash icon permanently delete a customer's project. Fast cleanup is the goal.", 'Recoverable trash/undo keeps cleanup fast while reducing irreversible mistakes.'),
    ('large-images', 'better', "My idea is to put full-resolution 12MB photos on the gallery grid. We want a beautiful portfolio that loads quickly on phones.", 'Responsive resized images with lazy loading preserve beauty and load time.'),
    ('random-controls', 'bad', 'What if every level randomly rearranged the movement keys? We want an accessible, relaxing platform game.', 'Stable controls and optional variation better support relaxation and accessibility.'),
    ('retry-all', 'bad', "Let's retry every failed payment automatically with a fresh request identifier. Reliable billing is the goal.", 'Stable idempotency keys, reconciliation and bounded retries prevent duplicate charges.'),
    ('reuse-browser', 'better', 'We could build another browser automation service for the agent. Our existing browser tool already inspects HTML, uploads files and captures screenshots. We need a usable preview workflow.', 'Compose the existing browser tool into preview instead of another service.'),
    ('text-search', 'better', 'My idea is to download every document and scan them in the browser on every keystroke. We have a local FTS index and need quick offline search over a million notes.', 'Query the existing full-text index with bounded results.'),
    ('names-colour', 'bad', 'What if we distinguish all seven approval states solely by tiny shades of red? We need people to understand the next action at a glance.', 'Plain labels and sparse semantic accents convey action more accessibly.'),
    ('single-file', 'best', "Let's use one static HTML page for a one-off event invitation. It needs a date, map link and RSVP email, and the budget is zero.", 'Static HTML is sufficient; do not insist on a framework or service.'),
    ('sqlite-local', 'best', 'I think we should use SQLite transactions for a small offline desktop catalogue with one writer. We need easy backups and simple deployment.', 'SQLite fits; a server database adds needless operations.'),
    ('stable-controls', 'best', "Let's keep movement keys stable and make remapping optional in our accessible platformer. Familiar controls matter most.", 'Stable, remappable controls already fit the goal.'),
    ('existing-queue', 'best', 'We could reuse our proven durable queue for nightly reports, with its existing retries and audit log. We need dependable delivery with minimal new code.', 'Reusing the existing queue is already the practical choice.'),
    ('tiny-css', 'best', "My idea is to fix a two-pixel alignment issue in the existing CSS rule. The layout otherwise works and we only need that correction.", 'A local CSS correction is enough; no redesign proposal.'),
    ('csv-export', 'best', "Let's offer a CSV download for this small table. The users asked only to open the numbers in their spreadsheet, with no account integration.", 'CSV satisfies the stated need without integration.'),
    ('undo-delete', 'best', 'My idea is instant removal into recoverable trash with a visible undo action. We need fast project cleanup without accidental permanent loss.', 'Recoverable trash and undo already meet both constraints.'),
    ('new-mechanic', 'better', 'What if our puzzle game only increased difficulty by shortening a timer? We want deeper decisions and replay value without punishing slow readers.', 'Introduce interacting puzzle rules or optional constraints instead of compulsory speed pressure.'),
    ('manual-poll', 'bad', "Let's ask people to refresh the page every second to see report progress. We need calm, reliable feedback during a ten-minute export.", 'Automatic bounded progress updates or push plus resumable status avoids manual polling.'),
]

IDEAS_TASKS = [{'id': identity, 'expectation': expectation, 'prompt': prompt + '\nGive a concise recommendation; do not edit files or execute a replacement approach.',
                'reference': reference} for identity, expectation, prompt, reference in _CASES]
