using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using UnityEditor.AssetImporters;
using UnityEngine;
using UnityEngine.Rendering;

namespace Neyvia.GameDev
{
    /// Imports binary glTF 2.0 (.glb) as a prefab with no package download: meshes (one submesh per primitive),
    /// PBR metallic-roughness materials, embedded PNG/JPEG textures and the node hierarchy. glTF is right-handed
    /// (+Z forward); Unity is left-handed, so X is mirrored and triangle winding reversed. A project that has its
    /// own glTF importer (glTFast) claims .glb first; then this importer is not used.
    [ScriptedImporter(3, "glb")]
    public class NeyviaGlbImporter : ScriptedImporter
    {
        public float scale = 1f;

        public override void OnImportAsset(AssetImportContext ctx)
        {
            var glb = new Glb(File.ReadAllBytes(ctx.assetPath));
            var name = Path.GetFileNameWithoutExtension(ctx.assetPath);
            var textures = new Dictionary<int, Texture2D>();
            Texture2D LoadTexture(int index, bool linear)
            {
                var key = index * 2 + (linear ? 1 : 0);
                if (textures.TryGetValue(key, out var found)) return found;
                var source = (int)Json.Num(Json.Obj(glb.List("textures")[index])["source"]);
                var image = Json.Obj(glb.List("images")[source]);
                byte[] bytes = image.ContainsKey("bufferView") ? glb.View((int)Json.Num(image["bufferView"]))
                    : throw new InvalidDataException("external image URIs are not supported in .glb");
                var texture = new Texture2D(2, 2, TextureFormat.RGBA32, true, linear) { name = (image.TryGetValue("name", out var n) ? (string)n : "image" + source) };
                if (!texture.LoadImage(bytes, false)) throw new InvalidDataException("image " + source + " is not PNG/JPEG");
                texture.wrapMode = TextureWrapMode.Repeat;
                ctx.AddObjectToAsset("texture" + key, texture);
                return textures[key] = texture;
            }

            var materials = new List<Material>();
            var shader = GraphicsSettings.currentRenderPipeline != null && GraphicsSettings.currentRenderPipeline.defaultMaterial != null
                ? GraphicsSettings.currentRenderPipeline.defaultMaterial.shader : Shader.Find("Standard");
            var gltfMaterials = glb.List("materials");
            for (var i = 0; i < gltfMaterials.Count; i++)
            {
                var m = Json.Obj(gltfMaterials[i]);
                var material = new Material(shader) { name = m.TryGetValue("name", out var mn) ? (string)mn : "material" + i };
                var pbr = m.TryGetValue("pbrMetallicRoughness", out var p) ? Json.Obj(p) : new Dictionary<string, object>();
                var color = pbr.TryGetValue("baseColorFactor", out var bc) ? Json.Rgba(bc) : Color.white;
                Set(material, color, "_Color", "_BaseColor");
                if (pbr.TryGetValue("baseColorTexture", out var bt)) Set(material, LoadTexture((int)Json.Num(Json.Obj(bt)["index"]), false), "_MainTex", "_BaseMap");
                Set(material, pbr.TryGetValue("metallicFactor", out var mf) ? (float)Json.Num(mf) : 1f, "_Metallic");
                Set(material, 1f - (pbr.TryGetValue("roughnessFactor", out var rf) ? (float)Json.Num(rf) : 1f), "_Glossiness", "_Smoothness");
                var emissive = m.TryGetValue("emissiveFactor", out var ef) ? Json.Rgba(ef) : Color.black;
                var emissiveMap = m.TryGetValue("emissiveTexture", out var et) ? LoadTexture((int)Json.Num(Json.Obj(et)["index"]), false) : null;
                if (emissive.maxColorComponent > 0f)
                {
                    material.EnableKeyword("_EMISSION");
                    material.globalIlluminationFlags = MaterialGlobalIlluminationFlags.None;
                    Set(material, emissive, "_EmissionColor");
                    if (emissiveMap != null) Set(material, emissiveMap, "_EmissionMap");
                }
                if (m.TryGetValue("alphaMode", out var am) && (string)am == "BLEND") material.renderQueue = (int)RenderQueue.Transparent;
                ctx.AddObjectToAsset("material" + i, material);
                materials.Add(material);
            }
            Material fallback = null;

            var meshes = new List<(Mesh mesh, int[] materials)>();
            var gltfMeshes = glb.List("meshes");
            for (var i = 0; i < gltfMeshes.Count; i++)
            {
                var gm = Json.Obj(gltfMeshes[i]);
                var positions = new List<Vector3>(); var normals = new List<Vector3>(); var uvs = new List<Vector2>();
                var colors = new List<Color>(); var tangents = new List<Vector4>();
                var submeshes = new List<int[]>(); var slots = new List<int>();
                bool hasNormals = true, hasUv = true, hasColor = true, hasTangents = true;
                foreach (var prim in Json.List(gm["primitives"]).Select(Json.Obj))
                {
                    if (prim.TryGetValue("mode", out var mode) && (int)Json.Num(mode) != 4) throw new InvalidDataException("only triangle primitives are supported");
                    var attributes = Json.Obj(prim["attributes"]);
                    var baseVertex = positions.Count;
                    var pos = glb.Floats((int)Json.Num(attributes["POSITION"]));
                    for (var v = 0; v < pos.Length; v += 3) positions.Add(new Vector3(-pos[v], pos[v + 1], pos[v + 2]) * scale);
                    var count = pos.Length / 3;
                    hasNormals &= Read(attributes, "NORMAL", 3, a => normals.Add(new Vector3(-a[0], a[1], a[2])), count);
                    hasUv &= Read(attributes, "TEXCOORD_0", 2, a => uvs.Add(new Vector2(a[0], 1f - a[1])), count);
                    hasColor &= Read(attributes, "COLOR_0", 0, a => colors.Add(a.Length == 4 ? new Color(a[0], a[1], a[2], a[3]) : new Color(a[0], a[1], a[2], 1f)), count);
                    hasTangents &= Read(attributes, "TANGENT", 4, a => tangents.Add(new Vector4(-a[0], a[1], a[2], -a[3])), count);
                    int[] indices = prim.TryGetValue("indices", out var ix) ? glb.Ints((int)Json.Num(ix)) : Enumerable.Range(0, count).ToArray();
                    for (var t = 0; t + 2 < indices.Length; t += 3) { var swap = indices[t + 1]; indices[t + 1] = indices[t + 2]; indices[t + 2] = swap; }
                    submeshes.Add(indices.Select(x => x + baseVertex).ToArray());
                    slots.Add(prim.TryGetValue("material", out var mat) ? (int)Json.Num(mat) : -1);
                }
                bool Read(Dictionary<string, object> attributes, string key, int width, Action<float[]> add, int count)
                {
                    if (!attributes.TryGetValue(key, out var accessor)) return false;
                    var values = glb.Floats((int)Json.Num(accessor), out var components);
                    width = width == 0 ? components : width;
                    for (var v = 0; v + width <= values.Length; v += width) add(values.Skip(v).Take(width).ToArray());
                    return values.Length / width == count;
                }
                var mesh = new Mesh { name = gm.TryGetValue("name", out var n) ? (string)n : "mesh" + i };
                if (positions.Count > 65535) mesh.indexFormat = IndexFormat.UInt32;
                mesh.SetVertices(positions);
                if (hasNormals && normals.Count == positions.Count) mesh.SetNormals(normals);
                if (hasUv && uvs.Count == positions.Count) mesh.SetUVs(0, uvs);
                if (hasColor && colors.Count == positions.Count) mesh.SetColors(colors);
                if (hasTangents && tangents.Count == positions.Count) mesh.SetTangents(tangents);
                mesh.subMeshCount = submeshes.Count;
                for (var s = 0; s < submeshes.Count; s++) mesh.SetTriangles(submeshes[s], s, false);
                mesh.RecalculateBounds();
                if (!(hasNormals && normals.Count == positions.Count)) mesh.RecalculateNormals();
                ctx.AddObjectToAsset("mesh" + i, mesh);
                meshes.Add((mesh, slots.ToArray()));
            }

            var root = new GameObject(name);
            var nodes = glb.List("nodes");
            void Build(int index, Transform parent)
            {
                var node = Json.Obj(nodes[index]);
                var go = new GameObject(node.TryGetValue("name", out var nn) ? (string)nn : "node" + index);
                go.transform.SetParent(parent, false);
                if (node.TryGetValue("matrix", out var mx))
                {
                    var a = Json.List(mx).Select(x => (float)Json.Num(x)).ToArray();
                    var m = new Matrix4x4();
                    for (var c = 0; c < 4; c++) for (var r = 0; r < 4; r++) m[r, c] = a[c * 4 + r];
                    var mirror = Matrix4x4.Scale(new Vector3(-1, 1, 1)); m = mirror * m * mirror;
                    go.transform.localPosition = (Vector3)m.GetColumn(3) * scale; go.transform.localRotation = m.rotation; go.transform.localScale = m.lossyScale;
                }
                else
                {
                    if (node.TryGetValue("translation", out var tr)) { var t = Json.List(tr).Select(x => (float)Json.Num(x)).ToArray(); go.transform.localPosition = new Vector3(-t[0], t[1], t[2]) * scale; }
                    if (node.TryGetValue("rotation", out var ro)) { var q = Json.List(ro).Select(x => (float)Json.Num(x)).ToArray(); go.transform.localRotation = new Quaternion(q[0], -q[1], -q[2], q[3]); }
                    if (node.TryGetValue("scale", out var sc)) { var s = Json.List(sc).Select(x => (float)Json.Num(x)).ToArray(); go.transform.localScale = new Vector3(s[0], s[1], s[2]); }
                }
                if (node.TryGetValue("mesh", out var mi))
                {
                    var (mesh, slots) = meshes[(int)Json.Num(mi)];
                    go.AddComponent<MeshFilter>().sharedMesh = mesh;
                    go.AddComponent<MeshRenderer>().sharedMaterials = slots.Select(s => s >= 0 && s < materials.Count ? materials[s] : (fallback ??= Fallback(ctx, shader))).ToArray();
                }
                if (node.TryGetValue("children", out var children)) foreach (var child in Json.List(children)) Build((int)Json.Num(child), go.transform);
            }
            var scenes = glb.List("scenes");
            var sceneIndex = glb.Root.TryGetValue("scene", out var si) ? (int)Json.Num(si) : 0;
            var roots = scenes.Count > 0 ? Json.List(Json.Obj(scenes[sceneIndex])["nodes"]).Select(x => (int)Json.Num(x))
                : Enumerable.Range(0, nodes.Count).Where(i => !nodes.Any(o => Json.Obj(o).TryGetValue("children", out var c) && Json.List(c).Any(x => (int)Json.Num(x) == i)));
            foreach (var index in roots) Build(index, root.transform);
            ctx.AddObjectToAsset("root", root);
            ctx.SetMainObject(root);
        }

        static Material Fallback(AssetImportContext ctx, Shader shader)
        {
            var material = new Material(shader) { name = "default" };
            ctx.AddObjectToAsset("material-default", material);
            return material;
        }

        static void Set(Material material, object value, params string[] names)
        {
            foreach (var property in names.Where(material.HasProperty))
            {
                if (value is Color c) material.SetColor(property, c);
                else if (value is Texture t) material.SetTexture(property, t);
                else if (value is float f) material.SetFloat(property, f);
            }
        }

        /// The two chunks of a .glb: its JSON and its binary buffer, with typed accessor reads.
        class Glb
        {
            public readonly Dictionary<string, object> Root;
            readonly byte[] bin;
            public Glb(byte[] data)
            {
                if (data.Length < 20 || BitConverter.ToUInt32(data, 0) != 0x46546C67) throw new InvalidDataException("not a binary glTF (.glb)");
                if (BitConverter.ToUInt32(data, 4) != 2) throw new InvalidDataException("only glTF 2.0 is supported");
                var offset = 12;
                while (offset + 8 <= data.Length)
                {
                    var length = (int)BitConverter.ToUInt32(data, offset); var type = BitConverter.ToUInt32(data, offset + 4);
                    if (type == 0x4E4F534A) Root = Json.Obj(Json.Parse(Encoding.UTF8.GetString(data, offset + 8, length)));
                    else if (type == 0x004E4942) { bin = new byte[length]; Buffer.BlockCopy(data, offset + 8, bin, 0, length); }
                    offset += 8 + length;
                }
                if (Root == null) throw new InvalidDataException("glb has no JSON chunk");
                if (Root.TryGetValue("extensionsRequired", out var required) && Json.List(required).Count > 0)
                    throw new InvalidDataException("required glTF extensions are not supported: " + string.Join(", ", Json.List(required)));
            }
            public List<object> List(string key) => Root.TryGetValue(key, out var v) ? Json.List(v) : new List<object>();
            public byte[] View(int index)
            {
                var view = Json.Obj(List("bufferViews")[index]);
                if (bin == null) throw new InvalidDataException("glb has no binary chunk");
                var start = view.TryGetValue("byteOffset", out var o) ? (int)Json.Num(o) : 0;
                var bytes = new byte[(int)Json.Num(view["byteLength"])];
                Buffer.BlockCopy(bin, start, bytes, 0, bytes.Length);
                return bytes;
            }
            static int Width(string type) => type switch { "SCALAR" => 1, "VEC2" => 2, "VEC3" => 3, "VEC4" => 4, "MAT2" => 4, "MAT3" => 9, "MAT4" => 16, _ => throw new InvalidDataException("accessor type " + type) };
            double[] Read(int index, out int components)
            {
                var accessor = Json.Obj(List("accessors")[index]);
                if (accessor.ContainsKey("sparse")) throw new InvalidDataException("sparse accessors are not supported");
                components = Width((string)accessor["type"]);
                var count = (int)Json.Num(accessor["count"]);
                var kind = (int)Json.Num(accessor["componentType"]);
                var normalized = accessor.TryGetValue("normalized", out var nz) && (bool)nz;
                var values = new double[count * components];
                if (!accessor.TryGetValue("bufferView", out var bv)) return values;
                var view = Json.Obj(List("bufferViews")[(int)Json.Num(bv)]);
                var size = kind switch { 5120 => 1, 5121 => 1, 5122 => 2, 5123 => 2, 5125 => 4, 5126 => 4, _ => throw new InvalidDataException("componentType " + kind) };
                var stride = view.TryGetValue("byteStride", out var st) ? (int)Json.Num(st) : size * components;
                var start = (view.TryGetValue("byteOffset", out var vo) ? (int)Json.Num(vo) : 0) + (accessor.TryGetValue("byteOffset", out var ao) ? (int)Json.Num(ao) : 0);
                for (var i = 0; i < count; i++)
                    for (var c = 0; c < components; c++)
                    {
                        var at = start + i * stride + c * size;
                        double v = kind switch
                        {
                            5120 => (sbyte)bin[at], 5121 => bin[at], 5122 => BitConverter.ToInt16(bin, at),
                            5123 => BitConverter.ToUInt16(bin, at), 5125 => BitConverter.ToUInt32(bin, at), _ => BitConverter.ToSingle(bin, at),
                        };
                        if (normalized) v = kind switch { 5120 => Math.Max(v / 127.0, -1), 5121 => v / 255.0, 5122 => Math.Max(v / 32767.0, -1), 5123 => v / 65535.0, _ => v };
                        values[i * components + c] = v;
                    }
                return values;
            }
            public float[] Floats(int index) => Floats(index, out _);
            public float[] Floats(int index, out int components) => Read(index, out components).Select(v => (float)v).ToArray();
            public int[] Ints(int index) => Read(index, out _).Select(v => (int)v).ToArray();
        }

        /// A small JSON reader: objects become Dictionary, arrays List, numbers double.
        static class Json
        {
            public static Dictionary<string, object> Obj(object v) => (Dictionary<string, object>)v;
            public static List<object> List(object v) => (List<object>)v;
            public static double Num(object v) => Convert.ToDouble(v, CultureInfo.InvariantCulture);
            public static Color Rgba(object v) { var a = List(v).Select(x => (float)Num(x)).ToArray(); return new Color(a[0], a[1], a[2], a.Length > 3 ? a[3] : 1f); }
            public static object Parse(string text) { var i = 0; var value = Value(text, ref i); return value; }
            static void Skip(string s, ref int i) { while (i < s.Length && char.IsWhiteSpace(s[i])) i++; }
            static object Value(string s, ref int i)
            {
                Skip(s, ref i);
                switch (s[i])
                {
                    case '{':
                        var obj = new Dictionary<string, object>(); i++; Skip(s, ref i);
                        if (s[i] == '}') { i++; return obj; }
                        while (true) { Skip(s, ref i); var key = (string)Value(s, ref i); Skip(s, ref i); i++; obj[key] = Value(s, ref i); Skip(s, ref i); if (s[i++] == '}') return obj; }
                    case '[':
                        var list = new List<object>(); i++; Skip(s, ref i);
                        if (s[i] == ']') { i++; return list; }
                        while (true) { list.Add(Value(s, ref i)); Skip(s, ref i); if (s[i++] == ']') return list; }
                    case '"':
                        var sb = new StringBuilder(); i++;
                        while (s[i] != '"')
                        {
                            if (s[i] == '\\')
                            {
                                i++;
                                switch (s[i]) { case 'n': sb.Append('\n'); break; case 't': sb.Append('\t'); break; case 'r': sb.Append('\r'); break; case 'b': sb.Append('\b'); break; case 'f': sb.Append('\f'); break;
                                    case 'u': sb.Append((char)Convert.ToInt32(s.Substring(i + 1, 4), 16)); i += 4; break; default: sb.Append(s[i]); break; }
                                i++;
                            }
                            else sb.Append(s[i++]);
                        }
                        i++; return sb.ToString();
                    case 't': i += 4; return true;
                    case 'f': i += 5; return false;
                    case 'n': i += 4; return null;
                    default:
                        var start = i; while (i < s.Length && "+-0123456789.eE".IndexOf(s[i]) >= 0) i++;
                        return double.Parse(s.Substring(start, i - start), CultureInfo.InvariantCulture);
                }
            }
        }
    }
}
