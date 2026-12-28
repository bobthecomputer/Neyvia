# Make your own mod

Copy this folder to a place of your own and edit `neyvia.module.json`:

- choose a unique `id`, a `name`, a `purpose` and your action name (`neyvia.mod.<namespace>.<verb>`);
- list your own files, relative to the new folder. Python files beside your main one can be imported as usual
  (`from words import WORD` for `words.py`);
- keep `requires`: it says which Neyvia the mod works with. Neyvia does not install a mod without it.

Then replace the greeting in `greeting.py` and describe your action in `manual.cl`, with a check and a procedure. A mod is
your own code and runs with Neyvia's rights; it is not kept in a sandbox.

To install it, open **Apps and mods** in Neyvia, choose **Add your own** and give the folder. A new mod starts switched off: switch it on, then restart
Neyvia so that chats see the action. Its code first runs when you switch it on; if it cannot start, Neyvia says why and leaves it off. Neyvia keeps its own copy, so choose **Check for an update** after you change your folder.

## To add it to Neyvia's own source instead

Copy the folder into `apps/<your-module-id>`, put its manual in `manuals/cl/<your-module-id>.cl`, add that manual to
`config/neyvia_manuals.json`, and run from the top of the repository:

```
uv run python scripts/cl_compile_manuals.py
uv run python scripts/generate_module_map.py
uv run python scripts/cl_compile_manuals.py --check
```

Services an app or mod can use are described in [Building apps and mods](../../docs/BUILDING_APPS_AND_MODS.md).
