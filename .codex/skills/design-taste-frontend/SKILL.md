---
name: design-taste-frontend
description: Refine web-product visual composition, responsive layout, and interaction polish when design quality is part of the requested change.
---

# Design taste for product UI

Start with the user's task and the existing screen. Keep the product's behavior and information architecture unless the request asks for a change. Establish a small token set for type, color, spacing, radius, and elevation, then compose a hierarchy that is readable at a glance and resilient across widths.

Use semantic components with clear ownership and predictable states. Prefer CSS and platform primitives for ordinary motion; use a motion library only when it adds clear feedback or storytelling. Keep animation performant, respect reduced-motion preferences, and clean up subscriptions and effects. Avoid speculative abstractions.

Use measured constraints rather than slogans: readable line lengths, comfortable touch targets, visible focus, sufficient contrast, and layouts that collapse without overflow. Vary density according to the job (calm reading, everyday work, or information-dense operations) instead of applying one global scale.

Avoid default LLM patterns such as cloned cards, gratuitous borders, huge empty gaps, indistinct buttons, decorative effects without meaning, fake data, or arbitrary font bans. A requested brand or legacy convention may override these preferences. Keep copy concrete and preserve user-provided content.

For a visual review, run the app and inspect the important user journey at desktop and mobile widths. Fix the highest-impact defects, then recheck interaction, accessibility, and visual continuity. Use screenshots or other rendered evidence when a claim depends on appearance.

For client work, inspect the supplied files before dealing directions. Give the deal the logo filename, ink, paper and supplied typefaces in `brand`. Use `have` for assets the client owns. Keep a bold option that changes the composition or interaction. Inspect the sources credited in the deal and carry a specific observation into the page.

Use `neyvia.design.check` at 1440 and 390. Read each viewport's `measured.repetition` beside its screenshots. Numbering has a job in recipes and itineraries. Arrows can distinguish outgoing links. Fix an observed problem, then repeat the same user action and inspect the resulting state at both widths.
