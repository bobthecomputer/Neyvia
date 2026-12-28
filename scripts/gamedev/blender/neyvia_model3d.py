"""Build a Neyvia shape program into a game-ready asset, headless.

    blender -b --factory-startup -noaudio --python neyvia_model3d.py -- program.json out_dir

The program is the bounded vocabulary neyvia_image_studio emits (primitives with
size/location/rotation/colour, bevel, smooth, mirror, boolean cut, and
``extrude`` loops with an optional projected texture). Writes <out>/<name>.glb,
<name>.obj, preview.png (three-quarter view, transparent), turntable.png (four
views) and receipt.json with mesh statistics. No window, no network.
"""
import json
import math
import sys
from pathlib import Path

import bpy
import bmesh

argv = sys.argv[sys.argv.index("--") + 1:]
program_path, out_dir = Path(argv[0]).resolve(), Path(argv[1]).resolve()
out_dir.mkdir(parents=True, exist_ok=True)
program = json.loads(program_path.read_text(encoding="utf-8"))
NAME = "".join(c if c.isalnum() or c in "-_" else "-" for c in str(program.get("name") or "asset"))[:64] or "asset"
STYLE = str(program.get("style") or "smooth")


def linear(rgb):
    out = []
    for c in rgb:
        c = min(1.0, max(0.0, float(c)))
        out.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return out


def material(name, rgb, texture=None):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = (*linear(rgb), 1.0)
        bsdf.inputs["Roughness"].default_value = 0.55
        if texture is not None:
            tex = mat.node_tree.nodes.new("ShaderNodeTexImage")
            tex.image = texture
            tex.interpolation = "Closest" if STYLE == "lowpoly" else "Linear"
            mat.node_tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    mat.diffuse_color = (*linear(rgb), 1.0)
    return mat


def add_primitive(part):
    kind = part["primitive"]
    seg = int(max(3, min(96, part.get("segments") or 32)))
    if kind == "cube":
        bpy.ops.mesh.primitive_cube_add(size=1.0)
    elif kind == "cylinder":
        bpy.ops.mesh.primitive_cylinder_add(vertices=seg, radius=0.5, depth=1.0)
    elif kind == "sphere":
        bpy.ops.mesh.primitive_uv_sphere_add(segments=seg, ring_count=max(3, seg // 2), radius=0.5)
    elif kind == "cone":
        bpy.ops.mesh.primitive_cone_add(vertices=seg, radius1=0.5, radius2=0.0, depth=1.0)
    elif kind == "torus":
        size = part["size"]
        major = max(0.001, float(size[0]) / 2 - float(size[2]) / 2) if len(size) == 3 else 0.5
        bpy.ops.mesh.primitive_torus_add(major_segments=seg, minor_segments=max(3, seg // 2), major_radius=max(0.001, float(size[0]) / 2), minor_radius=max(0.0005, float(size[2]) / 2))
        obj = bpy.context.object
        obj.name = part["id"]
        obj.location = part.get("location", (0, 0, 0))
        obj.rotation_euler = [math.radians(float(a)) for a in part.get("rotation", (0, 0, 0))]
        return obj
    else:
        raise ValueError("Unknown primitive " + kind)
    obj = bpy.context.object
    obj.name = part["id"]
    obj.scale = [max(0.0005, float(s)) for s in part["size"]]
    obj.location = part.get("location", (0, 0, 0))
    obj.rotation_euler = [math.radians(float(a)) for a in part.get("rotation", (0, 0, 0))]
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    return obj


def add_extrude(part):
    curve = bpy.data.curves.new(part["id"], "CURVE")
    curve.dimensions = "2D"
    curve.resolution_u = 1
    curve.fill_mode = "BOTH"
    depth = float(part.get("depth") or 0.1)
    curve.extrude = depth / 2
    for loop in part["loops"]:
        if len(loop) < 3:
            continue
        spline = curve.splines.new("POLY")
        spline.points.add(len(loop) - 1)
        for point, (x, z) in zip(spline.points, loop):
            point.co = (float(x), float(z), 0, 1)
        spline.use_cyclic_u = True
    obj = bpy.data.objects.new(part["id"], curve)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    obj.rotation_euler = (math.pi / 2, 0, 0)  # the outline was drawn in x/z; stand it up facing -Y
    bpy.ops.object.convert(target="MESH")
    obj = bpy.context.object
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
    # The converted curve keeps separate cap and wall vertices; weld them so bevels and exports see one closed shell.
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.0005)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    # Project the source image on the front and back faces (box projection along Y).
    texture = None
    if part.get("texture") and Path(part["texture"]).is_file():
        texture = bpy.data.images.load(str(part["texture"]), check_existing=True)
        texture.colorspace_settings.name = "sRGB"
        texture.alpha_mode = "NONE"  # the outline already carved the shape; transparent pixels must not hide the caps
        mesh = obj.data
        uv = mesh.uv_layers.new(name="Projected")
        width, height = (part.get("size") or [1, 1, 1])[0], (part.get("size") or [1, 1, 1])[2]
        xs = [v.co.x for v in mesh.vertices]
        zs = [v.co.z for v in mesh.vertices]
        x0, x1, z0, z1 = min(xs), max(xs), min(zs), max(zs)
        for poly in mesh.polygons:
            for loop_index in poly.loop_indices:
                co = mesh.vertices[mesh.loops[loop_index].vertex_index].co
                uv.data[loop_index].uv = ((co.x - x0) / max(1e-6, x1 - x0), (co.z - z0) / max(1e-6, z1 - z0))
    return obj, texture


def finish(obj, part):
    mesh = obj.data
    smooth = bool(part.get("smooth")) and STYLE != "lowpoly"
    for face in mesh.polygons:
        face.use_smooth = smooth
    bevel = float(part.get("bevel") or 0)
    if bevel > 0:
        mod = obj.modifiers.new("Bevel", "BEVEL")
        mod.width = bevel
        mod.segments = 1 if STYLE == "lowpoly" else 3
        mod.limit_method = "ANGLE"
    if part.get("mirror") in {"x", "y"}:
        mod = obj.modifiers.new("Mirror", "MIRROR")
        mod.use_axis = (part["mirror"] == "x", part["mirror"] == "y", False)
        empty = bpy.data.objects.new(obj.name + " mirror", None)
        bpy.context.collection.objects.link(empty)
        mod.mirror_object = empty


bpy.ops.object.select_all(action="SELECT")
bpy.ops.object.delete(use_global=False)
for block in list(bpy.data.meshes):
    bpy.data.meshes.remove(block)

built = []
previous = None
cutters = []
if "cl" in program:
    # The existing Blender bridge owns the semantics for operations such as hollow sweeps.
    sys.path.insert(0,str(Path(__file__).parent))
    from neyvia_bridge import shape_program
    def project_path(value):
        path = (program_path.parent / value).resolve()
        path.relative_to(program_path.parent)
        return path
    shape_program.execute(program["cl"],project_path)
    built = list(bpy.data.collections[shape_program.COLLECTION].objects)
for part in program.get("parts",[]):
    texture = None
    if part["primitive"] == "extrude":
        obj, texture = add_extrude(part)
    else:
        obj = add_primitive(part)
    obj.data.materials.append(material(part["id"] + " colour", part.get("color") or [0.7, 0.7, 0.7], texture))
    finish(obj, part)
    if part.get("cut") and previous is not None:
        mod = previous.modifiers.new("Cut " + part["id"], "BOOLEAN")
        mod.operation = "DIFFERENCE"
        mod.object = obj
        mod.solver = "EXACT"
        obj.hide_render = True
        obj.hide_viewport = True
        cutters.append(obj)
        continue
    built.append(obj)
    previous = obj

# Apply modifiers and join into one asset object; remove cutters and mirror empties.
bpy.ops.object.select_all(action="DESELECT")
for obj in built:
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    for mod in list(obj.modifiers):
        try:
            bpy.ops.object.modifier_apply(modifier=mod.name)
        except RuntimeError:
            obj.modifiers.remove(mod)
    obj.select_set(False)
for obj in cutters:
    bpy.data.objects.remove(obj, do_unlink=True)
for obj in list(bpy.data.objects):
    if obj.type == "EMPTY":
        bpy.data.objects.remove(obj, do_unlink=True)
for obj in built:
    obj.select_set(True)
bpy.context.view_layer.objects.active = built[0]
if len(built) > 1:
    bpy.ops.object.join()
asset = bpy.context.object
asset.name = NAME
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
# Rest on the ground and centre on x/y.
xs = [(asset.matrix_world @ v.co) for v in asset.data.vertices]
min_x, max_x = min(v.x for v in xs), max(v.x for v in xs)
min_y, max_y = min(v.y for v in xs), max(v.y for v in xs)
min_z, max_z = min(v.z for v in xs), max(v.z for v in xs)
if 'cl' not in program:
    asset.location = (-(min_x + max_x) / 2, -(min_y + max_y) / 2, -min_z)
bpy.ops.object.transform_apply(location=True)

# Mesh statistics and a quick quality pass (merge doubles, recalc normals).
bm = bmesh.new()
bm.from_mesh(asset.data)
bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.0005)
bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
non_manifold = sum(1 for e in bm.edges if not e.is_manifold)
bm.to_mesh(asset.data)
bm.free()
asset.data.update()
if not asset.data.uv_layers:
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=math.radians(66), island_margin=0.02)
    bpy.ops.object.mode_set(mode="OBJECT")
stats = {"vertices": len(asset.data.vertices), "faces": len(asset.data.polygons), "triangles": sum(len(p.vertices) - 2 for p in asset.data.polygons),
         "nonManifoldEdges": non_manifold, "bounds": {"x": round(max_x - min_x, 4), "y": round(max_y - min_y, 4), "z": round(max_z - min_z, 4)},
         "materials": len(asset.data.materials), "uv": bool(asset.data.uv_layers)}

# Export.
glb = out_dir / (NAME + ".glb")
obj_path = out_dir / (NAME + ".obj")
bpy.ops.object.select_all(action="DESELECT")
asset.select_set(True)
bpy.ops.export_scene.gltf(filepath=str(glb), export_format="GLB", use_selection=True, export_apply=True, export_yup=True)
try:
    bpy.ops.wm.obj_export(filepath=str(obj_path), export_selected_objects=True, export_materials=True)
except Exception as exc:  # noqa: BLE001 - OBJ is a courtesy next to GLB
    obj_path = None
    print("OBJ export skipped:", exc)

if program.get("render") is False:
    receipt = {"schema":"neyvia.model3d.v1","glb":str(glb),"obj":str(obj_path) if obj_path else None,
               "stats":stats,"blenderVersion":bpy.app.version_string}
    (out_dir/"receipt.json").write_text(json.dumps(receipt),encoding="utf-8")
    sys.exit(0)

# Render previews: Workbench (fast, no GPU needed), transparent film, soft studio light.
scene = bpy.context.scene
scene.render.engine = "BLENDER_WORKBENCH"
scene.display.shading.light = "STUDIO"
scene.display.shading.color_type = "TEXTURE" if any(m.node_tree and any(n.type == "TEX_IMAGE" for n in m.node_tree.nodes) for m in asset.data.materials if m) else "MATERIAL"
scene.display.shading.show_shadows = True
scene.display.shading.show_cavity = STYLE != "lowpoly"
scene.render.film_transparent = True
scene.render.image_settings.color_mode = "RGBA"
scene.render.resolution_x = scene.render.resolution_y = 768
scene.render.resolution_percentage = 100
scene.world = bpy.data.worlds.new("World") if scene.world is None else scene.world
cam_data = bpy.data.cameras.new("Camera")
camera = bpy.data.objects.new("Camera", cam_data)
scene.collection.objects.link(camera)
scene.camera = camera
extent = max(max_x - min_x, max_y - min_y, max_z - min_z, 0.05)
centre = (0.0, 0.0, (max_z - min_z) / 2)
cam_data.lens = 50
distance = extent * 2.6


def aim(azimuth_deg, elevation_deg):
    az, el = math.radians(azimuth_deg), math.radians(elevation_deg)
    camera.location = (centre[0] + distance * math.cos(el) * math.sin(az), centre[1] - distance * math.cos(el) * math.cos(az), centre[2] + distance * math.sin(el))
    direction = (centre[0] - camera.location.x, centre[1] - camera.location.y, centre[2] - camera.location.z)
    import mathutils
    camera.rotation_euler = mathutils.Vector(direction).to_track_quat("-Z", "Y").to_euler()


preview = out_dir / "preview.png"
aim(35, 24)
scene.render.filepath = str(preview)
bpy.ops.render.render(write_still=True)
views = []
for index, (az, el) in enumerate(((0, 12), (90, 12), (180, 12), (270, 12))):
    aim(az, el)
    path = out_dir / f"view-{index}.png"
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
    views.append(path)
turntable = out_dir / "turntable.png"
try:
    # Compose the four views side by side with Blender's own image API (no Pillow in Blender's Python).
    tiles = [bpy.data.images.load(str(p)) for p in views]
    w, h = tiles[0].size
    sheet = bpy.data.images.new("turntable", w * 4, h, alpha=True)
    buffer = [0.0] * (w * 4 * h * 4)
    for t, tile in enumerate(tiles):
        pixels = list(tile.pixels)
        for row in range(h):
            src = row * w * 4
            dst = (row * w * 4 + t * w) * 4
            buffer[dst:dst + w * 4] = pixels[src:src + w * 4]
    sheet.pixels = buffer
    sheet.filepath_raw = str(turntable)
    sheet.file_format = "PNG"
    sheet.save()
except Exception as exc:  # noqa: BLE001
    print("turntable skipped:", exc)
    turntable = None

receipt = {"schema": "neyvia.model3d.v1", "name": NAME, "glb": str(glb), "obj": str(obj_path) if obj_path else None, "preview": str(preview),
           "turntable": str(turntable) if turntable else None, "views": [str(p) for p in views], "stats": stats, "style": STYLE,
           "parts": len(program.get("parts",built)), "blenderVersion": bpy.app.version_string, "program": str(program_path)}
(out_dir / "receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
print("NEYVIA_MODEL3D_DONE", json.dumps(stats))
