"""Run a Blender script with Blender as a Python module (``pip install bpy``), on a PC without the Blender program.

    python blender_module_runner.py script.py -- program.json out_dir

stands in for

    blender -b --factory-startup -noaudio --python script.py -- program.json out_dir

The script runs unchanged as ``__main__`` and finds its arguments after ``--`` in ``sys.argv``, as it does inside
Blender. ``bpy`` is imported here, in this child process, never in the Neyvia service. Blender's GPU engines (EEVEE,
Workbench) need a graphics context that a headless box does not have, and Blender aborts the whole process when it
cannot make one. So before the first render with such an engine, a second short process tries that engine on a 16 px
frame; only when that fails the render is done by Cycles on the CPU instead (few samples, the scene restored after).
The Blender program route never comes through here, so its engine is never changed.
"""
import os
import sys

if __name__ == "__main__" and sys.path and os.path.abspath(sys.path[0] or os.curdir) == os.path.dirname(os.path.abspath(__file__)):
    # Started by path, Python put this folder (Neyvia's own sources) first on sys.path, where a file such as
    # platform.py would shadow the standard library for the script. Blender does not add it either.
    del sys.path[0]

import json
import math
import subprocess
import tempfile
import types

GPU_ENGINES = ("BLENDER_WORKBENCH", "BLENDER_EEVEE", "BLENDER_EEVEE_NEXT")
CYCLES_SAMPLES = 32           # a preview, not a beauty render: about a second per 768 px frame on a CPU
PROBE_SECONDS = 90
RENDER_MARK = "NEYVIA_BLENDER_MODULE_RENDER"   # one stdout line per engine decision; neyvia_image_studio.run_blender reads it
_PROBE = (
    "import sys, bpy\n"
    "bpy.ops.wm.read_factory_settings(use_empty=False)\n"
    "scene = bpy.context.scene\n"
    "scene.render.engine = sys.argv[1]\n"
    "scene.render.resolution_x = scene.render.resolution_y = 16\n"
    "scene.render.resolution_percentage = 100\n"
    "scene.render.filepath = sys.argv[2]\n"
    "bpy.ops.render.render(write_still=True)\n"
)
_engine_works: dict = {}


def blender_argv(script, args):
    """``sys.argv`` as a script sees it under ``blender -b --factory-startup -noaudio --python script -- args``."""
    return ["blender", "-b", "--factory-startup", "-noaudio", "--python", str(script), "--", *[str(a) for a in args]]


def split_command(argv):
    """``[script, "--", *args]`` (the ``--`` may be left out) -> ``(script, args)``."""
    if not argv:
        raise ValueError("usage: blender_module_runner.py script.py -- [arguments for the script]")
    rest = list(argv[1:])
    return str(argv[0]), rest[1:] if rest[:1] == ["--"] else rest


def engine_works(engine):
    """Can this GPU engine render here? Asked of a separate process, because a missing graphics context aborts Blender."""
    if engine not in _engine_works:
        with tempfile.TemporaryDirectory(prefix="neyvia-bpy-probe-") as folder:
            frame = os.path.join(folder, "probe.png")
            try:
                done = subprocess.run([sys.executable, "-P", "-c", _PROBE, engine, frame], capture_output=True, timeout=PROBE_SECONDS,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                _engine_works[engine] = done.returncode == 0 and os.path.isfile(frame) and os.path.getsize(frame) > 0
            except (OSError, subprocess.TimeoutExpired):
                _engine_works[engine] = False
    return _engine_works[engine]


def _render_on_cpu(bpy, scene, render, args, kwargs):
    """One render of ``scene`` with Cycles on the CPU in place of its GPU engine; the scene is put back afterwards."""
    engine = scene.render.engine
    world, added = scene.world, []
    scene.render.engine = "CYCLES"
    cycles = scene.cycles
    before = (cycles.device, cycles.samples, cycles.use_denoising)
    cycles.device, cycles.samples, cycles.use_denoising = "CPU", CYCLES_SAMPLES, False
    try:
        if engine == "BLENDER_WORKBENCH":
            # Workbench lights with its own studio light, whatever is in the scene. Cycles lights only with what is
            # there, so stand in a soft even sky and one sun over the camera's shoulder for this render.
            sky = bpy.data.worlds.new("Neyvia preview sky")
            if sky.node_tree is None:   # Blender 4: a new world has nodes only on request; from 5 it always has them
                sky.use_nodes = True
            background = sky.node_tree.nodes.get("Background")
            if background is not None:
                background.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
                background.inputs["Strength"].default_value = 0.55
            scene.world = sky
            added.append(sky)
            lamp = bpy.data.lights.new("Neyvia preview sun", "SUN")
            lamp.energy, lamp.angle = 2.6, math.radians(12)
            sun = bpy.data.objects.new("Neyvia preview sun", lamp)
            scene.collection.objects.link(sun)
            added += [sun, lamp]
            if scene.camera is not None:
                import mathutils
                bpy.context.view_layer.update()   # the script may have just moved the camera
                sun.rotation_euler = (scene.camera.matrix_world.to_quaternion() @ mathutils.Euler((math.radians(-38), math.radians(-32), 0.0)).to_quaternion()).to_euler()
            else:
                sun.rotation_euler = (math.radians(50), 0.0, math.radians(30))
        return render(*args, **kwargs)
    finally:
        scene.world = world
        for block in added:
            kind = type(block).__name__
            (bpy.data.objects if kind == "Object" else bpy.data.worlds if kind == "World" else bpy.data.lights).remove(block)
        cycles.device, cycles.samples, cycles.use_denoising = before
        scene.render.engine = engine


def install_render_fallback(bpy):
    """Put the engine check in front of ``bpy.ops.render.render``; every other operator is the real one."""
    real = bpy.ops.render
    told = set()

    def render(*args, **kwargs):
        scene = bpy.context.scene
        engine = scene.render.engine
        if engine not in GPU_ENGINES or engine_works(engine):
            return real.render(*args, **kwargs)
        if engine not in told:
            told.add(engine)
            print(RENDER_MARK, json.dumps({"asked": engine, "used": "CYCLES", "device": "CPU", "samples": CYCLES_SAMPLES,
                                           "reason": engine + " cannot render here (no graphics context for Blender)"}), flush=True)
        return _render_on_cpu(bpy, scene, real.render, args, kwargs)

    class RenderOps:
        def __getattr__(self, name):
            return render if name == "render" else getattr(real, name)

        def __dir__(self):
            return dir(real)

    # bpy.ops answers names through __getattr__; a plain attribute of the same name is found first.
    bpy.ops.render = RenderOps()


def main(argv=None):
    try:
        script, args = split_command(list(sys.argv[1:] if argv is None else argv))
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    script = os.path.abspath(script)
    if not os.path.isfile(script):
        print("Blender script not found: " + script, file=sys.stderr)
        return 2
    try:
        import bpy
    except ImportError as error:
        print(f"Blender's Python module (bpy) cannot be imported by {sys.executable}: {error}", file=sys.stderr)
        return 3
    bpy.ops.wm.read_factory_settings(use_empty=False)   # --factory-startup: the default scene, no user preferences
    install_render_fallback(bpy)
    print(f"Blender {bpy.app.version_string} as a Python module ({sys.executable})", flush=True)
    sys.argv = blender_argv(script, args)
    with open(script, "rb") as handle:
        code = compile(handle.read(), script, "exec")
    # As under blender --python: the script is __main__ and knows its file (runpy would also put it in sys.argv[0]).
    module = types.ModuleType("__main__")
    module.__file__ = script
    sys.modules["__main__"] = module
    exec(code, module.__dict__)
    return 0


if __name__ == "__main__":
    sys.exit(main())
