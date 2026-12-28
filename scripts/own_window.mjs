// For a check script that does the person's part in its own test service: setting it up, saving a draft, answering a card.
// Neyvia takes those only from its own window, which every browser names in two headers; a program sends neither and is
// refused with 403. These are that window's headers, for a service this check started. Never for the Neyvia a person uses:
// there a script stays a program.
const INSTALLED = new Set(['47880', '47881', '47926']);

export function ownWindow(base) {
  const { origin, hostname, port } = new URL(base);
  if (!['127.0.0.1', 'localhost', '[::1]'].includes(hostname) || !port || INSTALLED.has(port)) throw new Error(`${origin} is not a check's own test service`);
  return { Origin: origin, 'Sec-Fetch-Site': 'same-origin' };
}
