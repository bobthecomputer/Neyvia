"""Serialize the scene subset to Unity text assets and check scripts with Unity's Roslyn."""

import math
import hashlib
import json
import os
import sys
from functools import lru_cache
import tempfile
from pathlib import Path
import subprocess

from . import neyvia_unity as unity


def check_scripts(scripts):
    if not scripts:
        return {"ok": True, "scripts": 0}
    exe = unity.editor()
    if not exe:
        return {"ok": False, "error": "Unity's Roslyn compiler is unavailable"}
    sources = tuple(
        sorted((name, script["source"]) for name, script in scripts.items())
    )
    return dict(_compile(str(exe), Path(exe).stat().st_mtime_ns, sources))


@lru_cache(maxsize=32)
def _compile(exe, editor_version, sources):
    with tempfile.TemporaryDirectory() as tmp:
        return _compile_in(Path(tmp), exe, sources)


def _compiler(exe):
    """(dotnet, csc.dll, the folder with Unity's libraries) of this editor, or None. Windows keeps them in Data beside
    Unity.exe, a Mac inside Unity.app/Contents; older editors have the compiler and its runtime in folders of their own."""
    mac = sys.platform == "darwin"
    contents = Path(exe).parent.parent if mac else Path(exe).parent / "Data"
    program = "dotnet" if mac else "dotnet.exe"
    for data in (contents, contents / "Resources" / "Scripting"):
        for runtime, pattern in (("DotNetSdk", "DotNetSdk/sdk/*/Roslyn/bincore/csc.dll"), ("NetCoreRuntime", "DotNetSdkRoslyn/csc.dll")):
            compilers = sorted(data.glob(pattern))
            if compilers and (data / runtime / program).is_file() and (data / "Managed" / "UnityEngine").is_dir():
                return data / runtime / program, compilers[-1], data
    return None


def _compile_in(folder, exe, sources):
    found = _compiler(exe)
    if not found:
        return {"ok": False, "error": "This Unity editor has no script compiler Neyvia can use on its own. "
                "gamedev.unity_change checks scripts inside the editor instead."}
    dotnet, compiler, data = found
    refs = [data / "NetStandard/ref/2.1.0/netstandard.dll"]
    refs.extend(sorted((data / "Managed/UnityEngine").glob("*.dll")))
    args = [
        "-nologo",
        "-nostdlib+",
        "-target:library",
        "-out:candidate.dll",
        "-langversion:9",
    ]
    args.extend(f'-reference:"{r}"' for r in refs)
    for name, source in sources:
        path = folder / (name + ".cs")
        path.write_text(source, encoding="utf-8")
        args.append(path.name)
    # Attachments must resolve to concrete components with the declared class name.
    binder = "static class __NeyviaBindings { static void Component<T>() where T:UnityEngine.MonoBehaviour,new() {} static void Check() {"
    binder += "".join("Component<" + name + ">();" for name, _ in sources) + "} }"
    (folder / "__NeyviaBindings.cs").write_text(binder, encoding="utf-8")
    args.append("__NeyviaBindings.cs")
    (folder / "compile.rsp").write_text("\n".join(args), encoding="utf-8")
    result = subprocess.run(
        [
            str(dotnet),
            str(compiler),
            "-shared",
            "-keepalive:10",
            "@compile.rsp",
        ],
        env={
            **os.environ,
            "DOTNET_ROOT": str(dotnet.parent),
            "PATH": str(dotnet.parent) + os.pathsep + os.environ.get("PATH", ""),
        },
        cwd=folder,
        capture_output=True,
        timeout=30,
        **unity._quiet(),
    )
    return {
        "ok": result.returncode == 0,
        "tool": "Unity Roslyn",
        "exit": result.returncode,
        "scripts": len(sources),
        "diagnostics": (result.stdout + result.stderr)
        .decode(errors="replace")
        .strip()[-4000:],
    }


HEADER = "%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n"


def guid(path):
    return hashlib.sha256(("neyvia:scene:" + path).encode()).hexdigest()[:32]


def asset(root, path, text, importer):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    target.with_name(target.name + ".meta").write_text(
        f"fileFormatVersion: 2\nguid: {guid(path)}\n{importer}\n", encoding="utf-8"
    )


def ref(i):
    return "{fileID: " + str(i) + "}"


def external(i, identity, kind=3):
    return f"{{fileID: {i}, guid: {identity}, type: {kind}}}"


def vec(seq, keys="xyz"):
    return (
        "{" + ", ".join(f"{key}: {value:.10g}" for key, value in zip(keys, seq)) + "}"
    )


def document(cls, index, name, fields):
    return f"--- !u!{cls} &{index}\n{name}:\n" + "".join(
        "  " + line + "\n" for line in fields
    )


def material(root, colour):
    path = f"Assets/Materials/Colour_{colour}.mat"
    rgb = [n / 255 for n in bytes.fromhex(colour)]
    fields = [
        "serializedVersion: 8",
        "m_Name: Colour_" + colour,
        "m_Shader: " + external(46, "0000000000000000f000000000000000", 0),
        "m_SavedProperties:",
        "  serializedVersion: 3",
        "  m_TexEnvs: []",
        "  m_Ints: []",
        "  m_Floats: []",
        "  m_Colors:",
        "  - _Color: " + vec(rgb + [1], "rgba"),
    ]
    asset(
        root,
        path,
        HEADER + document(21, 2100000, "Material", fields),
        "NativeFormatImporter:\n  mainObjectFileID: 2100000",
    )
    return external(2100000, guid(path), 2)


def mesh_asset(root, key, loop):
    path = "Assets/Meshes/" + key + ".obj"
    # OBJ's right-handed coordinates become Unity coordinates after the importer's X flip.
    lines = ["o " + key] + [f"v {-x} {y} {z}" for y in (-0.5, 0.5) for x, z in loop]
    n = len(loop)
    faces = [list(range(n, 0, -1)), list(range(n + 1, 2 * n + 1))]
    for i in range(n):
        j = (i + 1) % n
        faces.append([i + 1, j + 1, j + n + 1, i + n + 1])
    lines.extend("f " + " ".join(map(str, f)) for f in faces)
    importer = (
        "ModelImporter:\n  serializedVersion: 22200\n  internalIDToNameTable:\n  - first:\n"
        "      43: 4300000\n    second: "
        + key
        + "\n  meshes:\n    globalScale: 1\n    useFileScale: 0"
    )
    asset(root, path, "\n".join(lines) + "\n", importer)
    return external(4300000, guid(path))


def object_docs(key, i, position, size, parent, children, components, yaw=0):
    fields = ["serializedVersion: 6", "m_Component:"]
    fields.extend("- component: " + ref(cid) for cid in [i + 1] + components)
    fields += [
        "m_Layer: 0",
        "m_Name: " + json.dumps(key),
        "m_TagString: Untagged",
        "m_IsActive: 1",
    ]
    transform = [
        "m_GameObject: " + ref(i),
        "serializedVersion: 2",
        "m_LocalRotation: "
        + vec(
            [0, math.sin(math.radians(yaw) / 2), 0, math.cos(math.radians(yaw) / 2)],
            "xyzw",
        ),
        "m_LocalPosition: " + vec(position),
        "m_LocalScale: " + vec(size),
        "m_Children:" + ("" if children else " []"),
    ]
    transform.extend("- " + ref(child) for child in children)
    transform.append("m_Father: " + ref(parent))
    return document(1, i, "GameObject", fields) + document(
        4, i + 1, "Transform", transform
    )


def write(scene, root):
    unity.create(root, "empty")
    version = unity.version_of(unity.editor())
    if version:
        if version[:1].isdigit():
            settings = root / "ProjectSettings"
            settings.mkdir()
            (settings / "ProjectVersion.txt").write_text(
                "m_EditorVersion: " + version + "\n", encoding="utf-8"
            )
    parts = scene["parts"]
    ids = {key: int(guid("node/" + key)[:12], 16) * 256 + 256 for key in parts}
    materials = {
        c: material(root, c) for c in sorted({p["colour"] for p in parts.values()})
    }
    scripts = {key: [] for key in parts}
    for name, s in scene["scripts"].items():
        path = "Assets/Scripts/" + name + ".cs"
        asset(
            root,
            path,
            s["source"],
            "MonoImporter:\n  serializedVersion: 2\n  defaultReferences: []\n  executionOrder: 0",
        )
        scripts[s["target"]].append(guid(path))
    docs = [
        object_docs("Level", 1, [0] * 3, [1] * 3, 0, [i + 1 for i in ids.values()], [])
    ]
    for key, p in parts.items():
        i = ids[key]
        owner = "m_GameObject: " + ref(i)
        mesh = (
            mesh_asset(root, key, p["loop"])
            if p["kind"] == "mesh"
            else external(
                10202 if p["kind"] == "box" else 10207,
                "0000000000000000e000000000000000",
                0,
            )
        )
        component_ids = [i + 2, i + 3]
        components = [
            document(33, i + 2, "MeshFilter", [owner, "m_Mesh: " + mesh]),
            document(
                23,
                i + 3,
                "MeshRenderer",
                [
                    owner,
                    "m_Enabled: 1",
                    "m_CastShadows: 1",
                    "m_ReceiveShadows: 1",
                    "m_Materials:",
                    "- " + materials[p["colour"]],
                ],
            ),
        ]
        if p["collide"]:
            component_ids.append(i + 4)
            if p["kind"] == "box":
                cls, typ, shape = 65, "BoxCollider", ["m_Size: {x: 1, y: 1, z: 1}"]
            else:
                cls, typ, shape = 64, "MeshCollider", ["m_Convex: 0", "m_Mesh: " + mesh]
            components.append(
                document(
                    cls, i + 4, typ, [owner, "m_Enabled: 1", "m_IsTrigger: 0", *shape]
                )
            )
        for offset, identity in enumerate(scripts[key], 5):
            component_ids.append(i + offset)
            components.append(
                document(
                    114,
                    i + offset,
                    "MonoBehaviour",
                    [
                        owner,
                        "m_Enabled: 1",
                        "m_Script: " + external(11500000, identity),
                    ],
                )
            )
        docs.append(
            object_docs(
                key, i, p["position"], p["size"], 2, [], component_ids, p.get("yaw", 0)
            )
        )
        docs.extend(components)
    serial = HEADER + "".join(docs)
    asset(root, "Assets/Level.prefab", serial, "PrefabImporter: {}")
    asset(
        root,
        "Assets/Scenes/Main.unity",
        serial
        + document(
            1660057539, 9223372036854775807, "SceneRoots", ["m_Roots:", "- " + ref(2)]
        ),
        "DefaultImporter: {}",
    )
