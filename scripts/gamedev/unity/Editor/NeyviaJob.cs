using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Compilation;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace Neyvia.GameDev
{
    /// One whole change in a hidden batch-mode editor, from a JSON job:
    ///   Unity -batchmode -projectPath P -executeMethod Neyvia.GameDev.NeyviaJob.Run -neyviaJob job.json -logFile L
    /// Stages: write scripts and copy assets in, compile (resumes after the domain reload), open or create the scene,
    /// apply ops, save, capture the edit frame, play for playSeconds while sampling tracked transforms and capturing
    /// frames, then write the receipt and exit (0 green, 1 red). Every stage is written to the receipt as it ends, so a
    /// killed run still says how far it got. The same ops run through the live bridge ("apply").
    [InitializeOnLoad]
    public static class NeyviaJob
    {
        [Serializable] public class Field { public string name, value; public float[] vector; }
        [Serializable] public class Op { public string op, name, parent, primitive, target, type, component, source, dest; public float[] position, rotation, scale, lookAt, color; public Field[] fields; }
        [Serializable] public class Script { public string path, source; }
        [Serializable] public class Job { public string intent, scene, receipt, frames; public Script[] scripts; public Op[] ops; public float playSeconds; public string[] track; public int width = 960, height = 540, playFrames = 3; }
        [Serializable] public class Stage { public string name, detail; public bool ok; public double ms; }
        [Serializable] public class ObjectState { public string path; public bool active; public string[] components; public float[] position, rotation, scale; public int vertices, triangles; }
        [Serializable] public class Sample { public string path; public float t; public float[] position, rotation; }
        [Serializable] public class Receipt
        {
            public string schema = "neyvia.unity.receipt/1", intent, project, scene, engineVersion, error, startedAt, finishedAt;
            public bool ok;
            public float playedSeconds;
            public int playErrors;
            public List<Stage> stages = new List<Stage>();
            public List<string> changes = new List<string>(), compileErrors = new List<string>(), console = new List<string>(), frames = new List<string>();
            public List<ObjectState> objects = new List<ObjectState>();
            public List<Sample> samples = new List<Sample>();
        }

        const string PathKey = "Neyvia.Job.Path", PhaseKey = "Neyvia.Job.Phase", T0Key = "Neyvia.Job.T0", PlayKey = "Neyvia.Job.PlayStart", ServeKey = "Neyvia.Serve.Until";
        static Job job;
        static Receipt receipt;
        static readonly List<string> logs = new List<string>();
        static readonly List<string> compileErrors = new List<string>();
        static double nextSample, nextFrame;
        static int frameIndex;

        static NeyviaJob()
        {
            Application.logMessageReceived += (message, stack, kind) =>
            {
                if (kind == LogType.Log && message.StartsWith("[Licensing", StringComparison.Ordinal)) return;
                logs.Add(kind + ": " + message + (kind == LogType.Exception || kind == LogType.Error ? " | " + stack.Split('\n').FirstOrDefault() : ""));
                if (logs.Count > 400) logs.RemoveAt(0);
            };
            CompilationPipeline.assemblyCompilationFinished += (assembly, messages) =>
                compileErrors.AddRange(messages.Where(m => m.type == CompilerMessageType.Error).Select(m => m.message));
            if (!string.IsNullOrEmpty(SessionState.GetString(PathKey, ""))) EditorApplication.update += Step;
            if (SessionState.GetFloat(ServeKey, 0) > 0) EditorApplication.update += ServeTick;
        }

        // ---- entry points -------------------------------------------------------------------------------------

        public static void Run()
        {
            var args = Environment.GetCommandLineArgs();
            var at = Array.IndexOf(args, "-neyviaJob");
            if (at < 0 || at + 1 >= args.Length) { Debug.LogError("NeyviaJob: -neyviaJob <job.json> is required"); EditorApplication.Exit(2); return; }
            try
            {
                SessionState.SetString(PathKey, System.IO.Path.GetFullPath(args[at + 1]));
                Load();
            }
            catch (Exception e) { Debug.LogError("NeyviaJob: unreadable job: " + e.Message); SessionState.EraseString(PathKey); EditorApplication.Exit(2); return; }
            receipt = new Receipt { intent = job.intent, project = ProjectRoot, engineVersion = Application.unityVersion, startedAt = Now };
            var watch = System.Diagnostics.Stopwatch.StartNew();
            try
            {
                var wrote = false;
                foreach (var script in job.scripts ?? new Script[0])
                {
                    var path = AssetPath(script.path, ".cs");
                    var full = System.IO.Path.Combine(ProjectRoot, path);
                    Directory.CreateDirectory(System.IO.Path.GetDirectoryName(full));
                    var same = File.Exists(full) && File.ReadAllText(full) == script.source;
                    if (!same) { File.WriteAllText(full, script.source, new System.Text.UTF8Encoding(false)); wrote = true; }
                    receipt.changes.Add((same ? "script unchanged " : "script written ") + path);
                }
                foreach (var op in (job.ops ?? new Op[0]).Where(o => o.op == "import"))
                {
                    var dest = AssetPath(op.dest, null);
                    var full = System.IO.Path.Combine(ProjectRoot, dest);
                    if (string.IsNullOrEmpty(op.source) || !File.Exists(op.source)) throw new FileNotFoundException("import source missing: " + op.source);
                    Directory.CreateDirectory(System.IO.Path.GetDirectoryName(full));
                    if (!File.Exists(full) || !File.ReadAllBytes(full).SequenceEqual(File.ReadAllBytes(op.source))) { File.Copy(op.source, full, true); wrote = true; }
                    receipt.changes.Add("asset copied " + System.IO.Path.GetFileName(op.source) + " -> " + dest);
                }
                AddStage("write", true, watch, receipt.changes.Count + " files");
                compileErrors.Clear();
                SessionState.SetString(PhaseKey, "compile");
                SessionState.SetFloat(T0Key, (float)EditorApplication.timeSinceStartup);
                Save();
                if (wrote) AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
                EditorApplication.update -= Step;
                EditorApplication.update += Step;
            }
            catch (Exception e) { Finish(false, "write: " + e.Message); }
        }

        /// Keeps a hidden batch-mode editor alive for its live bridge session until a stop file or the deadline.
        public static void Serve()
        {
            var args = Environment.GetCommandLineArgs();
            var at = Array.IndexOf(args, "-neyviaServeSeconds");
            var seconds = at >= 0 && at + 1 < args.Length ? float.Parse(args[at + 1], CultureInfo.InvariantCulture) : 1800f;
            SessionState.SetFloat(ServeKey, (float)EditorApplication.timeSinceStartup + seconds);
            EditorApplication.update -= ServeTick;
            EditorApplication.update += ServeTick;
            // A batch-mode editor starts on an empty untitled scene; open the one the project works in.
            at = Array.IndexOf(args, "-neyviaScene");
            var scene = at >= 0 && at + 1 < args.Length ? args[at + 1] : null;
            if (string.IsNullOrEmpty(scene)) scene = EditorBuildSettings.scenes.Where(s => s.enabled).Select(s => s.path).FirstOrDefault();
            if (string.IsNullOrEmpty(scene) && File.Exists(System.IO.Path.Combine(ProjectRoot, "Assets/Scenes/Main.unity"))) scene = "Assets/Scenes/Main.unity";
            if (!string.IsNullOrEmpty(scene) && File.Exists(System.IO.Path.Combine(ProjectRoot, scene))) EditorSceneManager.OpenScene(scene, OpenSceneMode.Single);
            Debug.Log("NeyviaJob: serving the live bridge for " + seconds + " s on " + (SceneManager.GetActiveScene().path is var open && open.Length > 0 ? open : "a new scene"));
        }

        static void ServeTick()
        {
            var stop = System.IO.Path.Combine(ProjectRoot, ".neyvia", "unity-editor.stop");
            if (EditorApplication.timeSinceStartup > SessionState.GetFloat(ServeKey, 0) || File.Exists(stop))
            {
                if (File.Exists(stop)) File.Delete(stop);
                SessionState.EraseFloat(ServeKey);
                EditorApplication.update -= ServeTick;
                if (EditorApplication.isPlaying) EditorApplication.isPlaying = false;
                EditorApplication.Exit(0);
            }
        }

        // ---- the stage machine (survives domain reloads through SessionState and the receipt on disk) ---------

        static void Step()
        {
            if (job == null) { Load(); receipt = File.Exists(job.receipt) ? JsonUtility.FromJson<Receipt>(File.ReadAllText(job.receipt)) : new Receipt(); }
            var phase = SessionState.GetString(PhaseKey, "");
            var elapsed = EditorApplication.timeSinceStartup - SessionState.GetFloat(T0Key, 0);
            try
            {
                if (phase == "compile")
                {
                    if (EditorApplication.isCompiling || EditorApplication.isUpdating) return;
                    if (compileErrors.Count > 0 || EditorUtility.scriptCompilationFailed)
                    {
                        receipt.compileErrors.AddRange(compileErrors.Distinct().Take(40));
                        if (receipt.compileErrors.Count == 0) receipt.compileErrors.Add("the project has script compile errors (see the editor log)");
                        AddStage("compile", false, elapsed, receipt.compileErrors[0]);
                        Finish(false, "compile: " + receipt.compileErrors[0]); return;
                    }
                    var missing = (job.scripts ?? new Script[0]).Select(s => System.IO.Path.GetFileNameWithoutExtension(s.path)).Where(n => FindType(n) == null && !n.EndsWith("Editor", StringComparison.Ordinal)).ToArray();
                    if (missing.Length > 0)
                    {
                        if (elapsed < 120) return;  // the domain reload has not landed yet
                        AddStage("compile", false, elapsed, "no component type named " + string.Join(", ", missing)); Finish(false, "compile: script class names must match their file names (" + string.Join(", ", missing) + ")"); return;
                    }
                    AddStage("compile", true, elapsed, (job.scripts ?? new Script[0]).Length + " scripts, 0 errors");
                    Advance("apply");
                    return;
                }
                if (phase == "apply")
                {
                    var watch = System.Diagnostics.Stopwatch.StartNew();
                    OpenScene();
                    foreach (var op in job.ops ?? new Op[0]) receipt.changes.Add(Apply(op));
                    if (!EditorSceneManager.SaveScene(SceneManager.GetActiveScene(), job.scene)) throw new IOException("could not save " + job.scene);
                    receipt.scene = job.scene;
                    receipt.changes.Add("scene saved " + job.scene);
                    AddStage("apply", true, watch, (job.ops ?? new Op[0]).Length + " ops");
                    Snapshot();
                    watch.Restart();
                    receipt.frames.Add(Capture(System.IO.Path.Combine(job.frames, "edit.png"), job.width, job.height));
                    AddStage("capture", true, watch, "edit.png");
                    if (job.playSeconds <= 0) { Finish(true, null); return; }
                    logs.Clear();
                    Advance("play");
                    SessionState.SetFloat(PlayKey, -1);
                    Save();
                    EditorApplication.isPlaying = true;
                    return;
                }
                if (phase == "play")
                {
                    if (!EditorApplication.isPlaying)
                    {
                        if (elapsed > 60) { AddStage("play", false, elapsed, "the editor did not enter play mode"); Finish(false, "play: the editor did not enter play mode"); }
                        return;
                    }
                    var now = EditorApplication.timeSinceStartup;
                    var start = SessionState.GetFloat(PlayKey, -1);
                    if (start < 0) { SessionState.SetFloat(PlayKey, (float)now); start = (float)now; nextSample = now; nextFrame = now + job.playSeconds / Math.Max(1, job.playFrames); frameIndex = 0; }
                    var t = (float)(now - start);
                    if (now >= nextSample) { TakeSample(t); nextSample = now + 0.25; }
                    if (now >= nextFrame && frameIndex < job.playFrames)
                    {
                        frameIndex++;
                        receipt.frames.Add(Capture(System.IO.Path.Combine(job.frames, "play-" + frameIndex + ".png"), job.width, job.height));
                        nextFrame = now + job.playSeconds / Math.Max(1, job.playFrames);
                    }
                    if (t < job.playSeconds) return;
                    TakeSample(t);
                    if (frameIndex < job.playFrames)
                    {
                        frameIndex++;
                        receipt.frames.Add(Capture(System.IO.Path.Combine(job.frames, "play-" + frameIndex + ".png"), job.width, job.height));
                    }
                    receipt.playedSeconds = t;
                    receipt.console.AddRange(logs.Take(200));
                    receipt.playErrors = logs.Count(l => l.StartsWith("Exception", StringComparison.Ordinal) || l.StartsWith("Error", StringComparison.Ordinal));
                    var first = logs.FirstOrDefault(l => l.StartsWith("Exception", StringComparison.Ordinal) || l.StartsWith("Error", StringComparison.Ordinal));
                    AddStage("play", receipt.playErrors == 0, t * 1000, receipt.playErrors == 0 ? "played " + t.ToString("0.0", CultureInfo.InvariantCulture) + " s, " + frameIndex + " frames, 0 errors" : receipt.playErrors + " errors: " + first);
                    Advance("stopping");
                    Save();
                    EditorApplication.isPlaying = false;
                    return;
                }
                if (phase == "stopping")
                {
                    if (EditorApplication.isPlaying || EditorApplication.isPlayingOrWillChangePlaymode) return;
                    var played = receipt.stages.LastOrDefault(s => s.name == "play");
                    Finish(played != null && played.ok, played != null && !played.ok ? "play: " + played.detail : null);
                }
            }
            catch (Exception e) { AddStage(phase, false, elapsed, e.Message); Finish(false, phase + ": " + e.Message); }
        }

        // ---- ops (shared with the live bridge) ---------------------------------------------------------------

        public static List<string> ApplyAll(Op[] ops)
        {
            var changes = (ops ?? new Op[0]).Select(Apply).ToList();
            EditorSceneManager.MarkSceneDirty(SceneManager.GetActiveScene());
            return changes;
        }

        public static string Apply(Op op)
        {
            switch (op.op)
            {
                case "create":
                {
                    if (string.IsNullOrEmpty(op.name)) throw new ArgumentException("create needs a name");
                    // Re-applying a change updates the object it made last time instead of adding a duplicate.
                    var same = Existing(op.name, op.parent);
                    if (same != null)
                    {
                        Undo.RecordObject(same.transform, "Neyvia create");
                        Place(same.transform, op);
                        if (op.color != null) Paint(same, op.color);
                        return "updated " + PathOf(same.transform) + " (already there)";
                    }
                    GameObject go;
                    if (string.IsNullOrEmpty(op.primitive)) go = new GameObject(op.name);
                    else go = GameObject.CreatePrimitive((PrimitiveType)Enum.Parse(typeof(PrimitiveType), op.primitive, true));
                    go.name = op.name;
                    if (!string.IsNullOrEmpty(op.parent)) go.transform.SetParent(Find(op.parent).transform, false);
                    Place(go.transform, op);
                    Undo.RegisterCreatedObjectUndo(go, "Neyvia create");
                    if (op.color != null) Paint(go, op.color);
                    return "created " + PathOf(go.transform) + (string.IsNullOrEmpty(op.primitive) ? "" : " (" + op.primitive + ")");
                }
                case "add_component":
                {
                    var go = Find(op.target);
                    var type = FindType(op.type) ?? throw new ArgumentException("no component type named " + op.type + " (did its script compile?)");
                    var component = go.GetComponent(type);  // Unity's missing objects are "fake null": compare, never ??
                    if (component == null) component = Undo.AddComponent(go, type);
                    SetFields(component, op.fields);
                    return "added " + type.Name + " to " + PathOf(go.transform) + Fields(op.fields);
                }
                case "set":
                {
                    var go = Find(op.target);
                    if (string.IsNullOrEmpty(op.component) || op.component == "Transform") { Undo.RecordObject(go.transform, "Neyvia set"); Place(go.transform, op); }
                    if (op.color != null) Paint(go, op.color);
                    if (!string.IsNullOrEmpty(op.component) && op.component != "Transform")
                    {
                        var type = FindType(op.component) ?? throw new ArgumentException("no component type named " + op.component);
                        var component = go.GetComponent(type) ?? throw new ArgumentException(PathOf(go.transform) + " has no " + op.component);
                        SetFields(component, op.fields);
                    }
                    return "set " + PathOf(go.transform) + (op.component != null ? "." + op.component : "") + Fields(op.fields) + Vec(" position", op.position) + Vec(" rotation", op.rotation) + Vec(" scale", op.scale) + Vec(" color", op.color);
                }
                case "delete":
                {
                    var go = Find(op.target); var path = PathOf(go.transform);
                    Undo.DestroyObjectImmediate(go);
                    return "deleted " + path;
                }
                case "import":
                {
                    var dest = AssetPath(op.dest, null);
                    AssetDatabase.ImportAsset(dest, ImportAssetOptions.ForceSynchronousImport);
                    var asset = AssetDatabase.LoadAssetAtPath<GameObject>(dest) ?? throw new ArgumentException(dest + " did not import as a model (no GameObject)");
                    var previous = Existing(string.IsNullOrEmpty(op.name) ? asset.name : op.name, op.parent);
                    if (previous != null) Undo.DestroyObjectImmediate(previous);
                    var instance = (GameObject)PrefabUtility.InstantiatePrefab(asset);
                    if (!string.IsNullOrEmpty(op.name)) instance.name = op.name;
                    if (!string.IsNullOrEmpty(op.parent)) instance.transform.SetParent(Find(op.parent).transform, false);
                    Place(instance.transform, op);
                    Undo.RegisterCreatedObjectUndo(instance, "Neyvia import");
                    var meshes = instance.GetComponentsInChildren<MeshFilter>().Where(m => m.sharedMesh != null).ToArray();
                    return (previous != null ? "re-imported " : "imported ") + dest + " as " + PathOf(instance.transform) + " (" + meshes.Sum(m => m.sharedMesh.vertexCount) + " vertices, " + meshes.Length + " meshes)";
                }
                case "camera":
                {
                    var camera = Camera.main;
                    if (camera == null) { var go = new GameObject("Main Camera") { tag = "MainCamera" }; camera = go.AddComponent<Camera>(); Undo.RegisterCreatedObjectUndo(go, "Neyvia camera"); }
                    Undo.RecordObject(camera.transform, "Neyvia camera");
                    Place(camera.transform, op);
                    if (op.lookAt != null) camera.transform.LookAt(V3(op.lookAt));
                    return "camera at" + Vec("", op.position) + Vec(" looking at", op.lookAt);
                }
                case "light":
                {
                    var go = Existing(string.IsNullOrEmpty(op.name) ? "Light" : op.name, op.parent);
                    if (go == null) { go = new GameObject(string.IsNullOrEmpty(op.name) ? "Light" : op.name); Undo.RegisterCreatedObjectUndo(go, "Neyvia light"); }
                    else Undo.RecordObject(go.transform, "Neyvia light");
                    var light = go.GetComponent<Light>();
                    if (light == null) light = Undo.AddComponent<Light>(go);
                    light.type = string.IsNullOrEmpty(op.type) ? LightType.Directional : (LightType)Enum.Parse(typeof(LightType), op.type, true);
                    if (op.color != null) light.color = new Color(op.color[0], op.color[1], op.color[2]);
                    SetFields(light, op.fields);  // intensity, range, spotAngle, ...
                    Place(go.transform, op);
                    return "light " + light.type + " " + go.name;
                }
                default: throw new ArgumentException("unknown op " + op.op + " (create, add_component, set, delete, import, camera, light)");
            }
        }

        static void Place(Transform t, Op op)
        {
            if (op.position != null) t.localPosition = V3(op.position);
            if (op.rotation != null) t.localEulerAngles = V3(op.rotation);
            if (op.scale != null) t.localScale = V3(op.scale);
        }

        static void Paint(GameObject go, float[] rgb)
        {
            var renderer = go.GetComponent<Renderer>() ?? throw new ArgumentException(go.name + " has no renderer to colour");
            var folder = "Assets/Neyvia/Materials";
            Directory.CreateDirectory(System.IO.Path.Combine(ProjectRoot, folder));
            // One material for each object: two called "Cube", under other parents or in other scenes, keep their own colours.
            var scene = !string.IsNullOrEmpty(go.scene.path) ? go.scene.path : job != null ? job.scene : "";
            var label = new string(go.name.Take(40).Select(c => char.IsLetterOrDigit(c) || c == '_' || c == '-' ? c : '-').ToArray());
            var path = folder + "/" + label + "-" + Hash128.Compute(scene + "|" + PathOf(go.transform)).ToString().Substring(0, 12) + ".mat";
            var material = AssetDatabase.LoadAssetAtPath<Material>(path);
            if (material == null) { material = new Material(renderer.sharedMaterial != null ? renderer.sharedMaterial.shader : Shader.Find("Standard")); AssetDatabase.CreateAsset(material, path); }
            material.color = new Color(rgb[0], rgb[1], rgb[2], rgb.Length > 3 ? rgb[3] : 1f);
            EditorUtility.SetDirty(material);
            renderer.sharedMaterial = material;
        }

        static void SetFields(Component component, Field[] fields)
        {
            if (fields == null || fields.Length == 0) return;
            var so = new SerializedObject(component);
            foreach (var f in fields)
            {
                // Built-in components serialize as m_Name; accept the plain name too (intensity -> m_Intensity, mass -> m_Mass).
                var p = so.FindProperty(f.name) ?? (f.name.Length > 0 ? so.FindProperty("m_" + char.ToUpperInvariant(f.name[0]) + f.name.Substring(1)) : null)
                    ?? throw new ArgumentException(component.GetType().Name + " has no serialized field " + f.name);
                switch (p.propertyType)
                {
                    case SerializedPropertyType.Float: p.floatValue = float.Parse(f.value, CultureInfo.InvariantCulture); break;
                    case SerializedPropertyType.Integer: p.intValue = int.Parse(f.value, CultureInfo.InvariantCulture); break;
                    case SerializedPropertyType.Boolean: p.boolValue = bool.Parse(f.value); break;
                    case SerializedPropertyType.String: p.stringValue = f.value; break;
                    case SerializedPropertyType.Enum:
                        var index = Array.IndexOf(p.enumNames, f.value);
                        p.enumValueIndex = index >= 0 ? index : int.Parse(f.value, CultureInfo.InvariantCulture); break;
                    case SerializedPropertyType.Vector2: p.vector2Value = new Vector2(f.vector[0], f.vector[1]); break;
                    case SerializedPropertyType.Vector3: p.vector3Value = V3(f.vector); break;
                    case SerializedPropertyType.Color: p.colorValue = new Color(f.vector[0], f.vector[1], f.vector[2], f.vector.Length > 3 ? f.vector[3] : 1f); break;
                    case SerializedPropertyType.ObjectReference:
                        UnityEngine.Object target = f.value != null && f.value.StartsWith("Assets/", StringComparison.Ordinal) ? AssetDatabase.LoadMainAssetAtPath(f.value) : Find(f.value);
                        p.objectReferenceValue = target;
                        if (p.objectReferenceValue == null && target is GameObject g) p.objectReferenceValue = g.transform;
                        if (p.objectReferenceValue == null) throw new ArgumentException("field " + f.name + " cannot hold " + f.value);
                        break;
                    default: throw new ArgumentException("field " + f.name + " has unsupported type " + p.propertyType);
                }
            }
            so.ApplyModifiedProperties();
        }

        // ---- observation --------------------------------------------------------------------------------------

        public static string Capture(string file, int width, int height)
        {
            var camera = Camera.main;
            if (camera == null) camera = UnityEngine.Object.FindObjectsByType<Camera>(FindObjectsSortMode.None).FirstOrDefault(c => c.enabled);
            if (camera == null) throw new InvalidOperationException("no camera in the scene to capture from");
            Directory.CreateDirectory(System.IO.Path.GetDirectoryName(file));
            var rt = RenderTexture.GetTemporary(width, height, 24, RenderTextureFormat.ARGB32);
            var previous = camera.targetTexture; var active = RenderTexture.active;
            try
            {
                camera.targetTexture = rt; camera.Render();
                RenderTexture.active = rt;
                var image = new Texture2D(width, height, TextureFormat.RGB24, false);
                image.ReadPixels(new Rect(0, 0, width, height), 0, 0); image.Apply();
                File.WriteAllBytes(file, image.EncodeToPNG());
                UnityEngine.Object.DestroyImmediate(image);
            }
            finally { camera.targetTexture = previous; RenderTexture.active = active; RenderTexture.ReleaseTemporary(rt); }
            return file;
        }

        /// <summary>Where a made object is, as Find takes it: a child as Parent/Child.</summary>
        static string WholePath(Op op) => string.IsNullOrEmpty(op.parent) || string.IsNullOrEmpty(op.name) ? op.name : op.parent + "/" + op.name;

        static void Snapshot()
        {
            var names = new HashSet<string>((job.ops ?? new Op[0]).Select(o => o.op == "create" || o.op == "import" || o.op == "light" ? WholePath(o) : o.target).Concat(job.track ?? new string[0]).Where(n => !string.IsNullOrEmpty(n)));
            foreach (var name in names)
            {
                GameObject go;
                try { go = Find(name); } catch { continue; }
                var meshes = go.GetComponentsInChildren<MeshFilter>().Where(m => m.sharedMesh != null).ToArray();
                receipt.objects.Add(new ObjectState
                {
                    path = PathOf(go.transform), active = go.activeInHierarchy,
                    components = go.GetComponents<Component>().Where(c => c != null).Select(c => c.GetType().Name).ToArray(),
                    position = A(go.transform.position), rotation = A(go.transform.eulerAngles), scale = A(go.transform.localScale),
                    vertices = meshes.Sum(m => m.sharedMesh.vertexCount),
                    triangles = meshes.Sum(m => Enumerable.Range(0, m.sharedMesh.subMeshCount).Sum(i => (int)m.sharedMesh.GetIndexCount(i) / 3)),
                });
            }
        }

        static void TakeSample(float t)
        {
            foreach (var name in job.track ?? new string[0])
            {
                GameObject go;
                try { go = Find(name); } catch { continue; }
                receipt.samples.Add(new Sample { path = name, t = t, position = A(go.transform.position), rotation = A(go.transform.eulerAngles) });
            }
        }

        // ---- helpers ------------------------------------------------------------------------------------------

        static string ProjectRoot => System.IO.Path.GetFullPath(System.IO.Path.Combine(Application.dataPath, ".."));
        static string Now => DateTime.UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ", CultureInfo.InvariantCulture);

        static void Load()
        {
            job = JsonUtility.FromJson<Job>(File.ReadAllText(SessionState.GetString(PathKey, "")));
            if (string.IsNullOrEmpty(job.scene)) job.scene = "Assets/Scenes/Main.unity";
            AssetPath(job.scene, ".unity");
            if (string.IsNullOrEmpty(job.receipt) || string.IsNullOrEmpty(job.frames)) throw new ArgumentException("job needs receipt and frames paths");
        }

        static void OpenScene()
        {
            var full = System.IO.Path.Combine(ProjectRoot, job.scene);
            if (File.Exists(full)) { EditorSceneManager.OpenScene(job.scene, OpenSceneMode.Single); receipt.changes.Add("scene opened " + job.scene); return; }
            Directory.CreateDirectory(System.IO.Path.GetDirectoryName(full));
            EditorSceneManager.NewScene(NewSceneSetup.DefaultGameObjects, NewSceneMode.Single);
            receipt.changes.Add("scene created " + job.scene + " (camera and light)");
        }

        static void Advance(string phase)
        {
            SessionState.SetString(PhaseKey, phase);
            SessionState.SetFloat(T0Key, (float)EditorApplication.timeSinceStartup);
            Save();
        }

        static void AddStage(string name, bool ok, System.Diagnostics.Stopwatch watch, string detail) => AddStage(name, ok, watch.Elapsed.TotalMilliseconds, detail);
        static void AddStage(string name, bool ok, double ms, string detail)
        {
            receipt.stages.Add(new Stage { name = name, ok = ok, ms = Math.Round(ms, 1), detail = detail });
            Save();
        }

        static void Save()
        {
            Directory.CreateDirectory(System.IO.Path.GetDirectoryName(job.receipt));
            File.WriteAllText(job.receipt, JsonUtility.ToJson(receipt, true));
        }

        static void Finish(bool ok, string error)
        {
            if (receipt == null) receipt = new Receipt();
            receipt.ok = ok && error == null;
            receipt.error = error;
            receipt.finishedAt = Now;
            if (receipt.console.Count == 0) receipt.console.AddRange(logs.Where(l => !l.StartsWith("Log", StringComparison.Ordinal)).Take(100));
            Save();
            SessionState.EraseString(PathKey); SessionState.EraseString(PhaseKey);
            EditorApplication.update -= Step;
            EditorApplication.Exit(receipt.ok ? 0 : 1);
        }

        public static string AssetPath(string path, string extension)
        {
            var p = (path ?? "").Replace('\\', '/');
            if (!p.StartsWith("Assets/", StringComparison.Ordinal) || p.Contains("/../") || p.EndsWith("/..", StringComparison.Ordinal))
                throw new ArgumentException("paths must be project-relative Assets/...: " + path);
            if (extension != null && !p.EndsWith(extension, StringComparison.OrdinalIgnoreCase)) throw new ArgumentException(path + " must end with " + extension);
            return p;
        }

        public static Type FindType(string name) => string.IsNullOrEmpty(name) ? null
            : TypeCache.GetTypesDerivedFrom<Component>().Where(t => t.FullName == name || t.Name == name).OrderBy(t => t.Assembly.GetName().Name.StartsWith("UnityEngine", StringComparison.Ordinal) ? 1 : 0).FirstOrDefault();

        /// <summary>The single object with this name under parent (or at the scene root), or null when there is none.</summary>
        static GameObject Existing(string name, string parent)
        {
            var pool = string.IsNullOrEmpty(parent)
                ? SceneManager.GetActiveScene().GetRootGameObjects().Select(o => o.transform)
                : Find(parent).transform.Cast<Transform>();
            var hits = pool.Where(t => t.name == name).ToArray();
            if (hits.Length > 1) throw new ArgumentException(name + " is ambiguous (" + hits.Length + " objects); rename or delete one first");
            return hits.Length == 1 ? hits[0].gameObject : null;
        }

        public static GameObject Find(string path)
        {
            if (string.IsNullOrEmpty(path)) throw new ArgumentException("an object path is required");
            var pieces = path.Split('/');
            var roots = SceneManager.GetActiveScene().GetRootGameObjects().Where(o => o.name == pieces[0]).ToArray();
            if (roots.Length != 1) throw new ArgumentException(roots.Length == 0 ? "no object named " + pieces[0] : pieces[0] + " is ambiguous (" + roots.Length + " roots)");
            var current = roots[0].transform;
            foreach (var part in pieces.Skip(1))
            {
                var children = current.Cast<Transform>().Where(t => t.name == part).ToArray();
                if (children.Length != 1) throw new ArgumentException("child " + part + " of " + PathOf(current) + (children.Length == 0 ? " is missing" : " is ambiguous"));
                current = children[0];
            }
            return current.gameObject;
        }

        static string PathOf(Transform t) => t.parent == null ? t.name : PathOf(t.parent) + "/" + t.name;
        static Vector3 V3(float[] a) => a != null && a.Length == 3 ? new Vector3(a[0], a[1], a[2]) : throw new ArgumentException("vectors need three numbers");
        static float[] A(Vector3 v) => new[] { (float)Math.Round(v.x, 4), (float)Math.Round(v.y, 4), (float)Math.Round(v.z, 4) };
        static string Vec(string label, float[] v) => v == null ? "" : label + " (" + string.Join(", ", v.Select(x => x.ToString("0.##", CultureInfo.InvariantCulture))) + ")";
        static string Fields(Field[] fields) => fields == null || fields.Length == 0 ? "" : " {" + string.Join(", ", fields.Select(f => f.name + "=" + (f.vector != null ? Vec("", f.vector).Trim() : f.value))) + "}";
    }
}
