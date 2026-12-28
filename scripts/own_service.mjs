// The address of a script's own test service, once the service there has said it is one (worker_wall.own_service in JS).
// A missing address and port 47881, the Neyvia in use, stop the script before anything is sent; only /health is read.
export async function ownService(url) {
  if (!url) throw new Error('No address for the test service. Nothing was sent.');
  const { hostname, port } = new URL(url);
  if (!['127.0.0.1', 'localhost', '[::1]'].includes(hostname) || !port) throw new Error(`${url} is not a service on this PC with a port of its own. Nothing was sent.`);
  if (port === '47881') throw new Error('Port 47881 is the Neyvia in use. Start a test service. Nothing was sent.');
  const said = (await (await fetch(url.replace(/\/$/, '') + '/health')).json()).walled;
  if (!said) throw new Error(`The service on port ${port} does not run on a marked test folder (worker_wall.mark_walled). Only its health was read.`);
  return url.replace(/\/$/, '');
}
