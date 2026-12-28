# Working on the interface

Neyvia has one interface for the desktop app, the browser and the phone. Its source is `web/src`, built with
[Vite](https://vite.dev) and [React](https://react.dev).

## Start it

| What you want | Command | Address |
| --- | --- | --- |
| Change the interface and see it at once | `npm run web:backend` in one window, `npm run frontend:dev` in another | `http://127.0.0.1:1420/control` |
| See it as people get it: built, then served | `npm run web:serve` | `http://127.0.0.1:47880/control` |
| The desktop app with the live interface (needs [Rust](https://rustup.rs)) | `npm run tauri:dev` | its own window |
| Only build it, into `web/dist` | `npm run frontend:build` | |

The development server passes everything under `/api` to the service on port 47880. Set `FLUXIO_WEB_BACKEND_URL` to use a
service at another address.

To work on screens without a service or your own chats, open `http://127.0.0.1:1420/control?fixtures=1`. It shows made-up
chats in many states: working, waiting for an approval, failed, interrupted. They exist only in development and never
reach a build (`web/src/neyvia/next/nxDevFixtures.js`).

## Where things are

- `web/src/main.tsx` starts the page: `/phone` opens the phone's own page, everything else the workspace.
- `web/src/neyvia/NeyviaApp.tsx` holds the workspace, with an error screen around it that can start it again.
- `web/src/neyvia/next` holds the parts in use: the shell (`NxShell.jsx`), its pages, and the shared state (`nxStore.js`).
- `vite.config.mjs` sets the ports and how the desktop app picks its interface: from the running service when that is as new
  as its own copy, otherwise the copy inside the app. In a checkout, changing the interface therefore needs no new desktop build.

The page talks to the service with ordinary HTTP requests, in the desktop app too. What must stay on the computer (your
sign-ins, your files, the agents) stays in the service. A page served from another address, for example from a static host,
needs a service to talk to: name it with `VITE_FLUXIO_BACKEND_URL` when you build.

## Before you call a change done

1. Look at it in the browser at a wide and at a phone width, in a light and in a dark theme.
2. Run `npm run frontend:build`. It fails on code that does not build.
3. Run `npm run test:frontend`.
4. When a control moved, walk the tutorials again: their steps point at real controls. The
   [operator guide](NEYVIA_OPERATOR_GUIDE.md) says where they are.

## Further reading

- [Develop with Tauri](https://v2.tauri.app/develop/) and [Tauri with Vite](https://v2.tauri.app/start/frontend/vite/)
- [How Vite replaces code in a running page](https://vite.dev/guide/features.html#hot-module-replacement)
