# FilmCraft mod

Optional Neyvia mod that drives the user's own copy of [storytold/filmcraft](https://github.com/storytold/filmcraft)
headless. FilmCraft is a clean-room Rust video editor by the ArtCraft team (storytold), MIT OR Apache-2.0;
all credit for the editor, codecs and renderer goes to its authors. Neyvia never downloads, builds or bundles it:
link an install folder, a portable zip or `filmcraft-cli.exe` with `neyvia.mod.filmcraft.link` (or every Craft app
at once with `neyvia.mod.craft.link`). This folder holds only Neyvia's thin wrapper, manual and contract.

The wrapper is shared by all thirteen Craft mods: `src/grant_agent/craft_apps.py`. Every run is headless
(`CREATE_NO_WINDOW`, no stdin, its own scratch folder under `.agent_control/craft/runs`), and every file an action
writes is read again by Neyvia itself (ffprobe for video), never trusted from the app's exit code.

## Actions

`neyvia.mod.filmcraft.*`: `status`, `link`, `commands`, `info`, `run`, `convert`, `verify`, plus
`assemble` (real clips → a new sequence with in/out cuts, an optional span razored out and ripple-deleted, a centred
title), `export` (accepted only when ffprobe finds the sequence's size, frame count and duration), `inspect`
(the sequence as a CL Scene) and `frames` (stills plus a contact sheet, extracted by ffmpeg).

The starter workflow `config/workflows/film-cut-title.json` chains assemble → export → probe → frames; the
contract `craft.filmcraft.cut-title-export` (config/proofs/craft-apps.json) runs it through Neyvia's workflow engine.
