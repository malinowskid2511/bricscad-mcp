using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using Bricscad.ApplicationServices;
using Bricscad.EditorInput;
using Teigha.Colors;
using Teigha.DatabaseServices;
using Teigha.Geometry;
using App = Bricscad.ApplicationServices.Application;

namespace BricsCadMcp
{
    internal enum ToolKind
    {
        /// <summary>Reads the drawing; runs on the main thread.</summary>
        Read,
        /// <summary>Changes the view or queues command-line input; runs on the main thread.</summary>
        Ui,
        /// <summary>Changes the drawing; runs inside the MCPEXEC command (one undo step).</summary>
        Write,
    }

    internal sealed class ToolDef
    {
        public ToolKind Kind;
        public Func<Ctx, Args, object> Run;
        /// <summary>
        /// Lock the document when run outside a command. Only for tools that change something:
        /// in BricsCAD every lock taken outside a command becomes its own (empty) step in the undo history.
        /// </summary>
        public bool LockOutsideCommand;
    }

    internal sealed class Ctx
    {
        public Document Doc;
        public Database Db;
        public Editor Ed;
        public Transaction Tr;
    }

    internal static class Tools
    {
        static ToolDef R(Func<Ctx, Args, object> f) => new() { Kind = ToolKind.Read, Run = f };
        static ToolDef U(Func<Ctx, Args, object> f, bool lockDoc = false) => new() { Kind = ToolKind.Ui, Run = f, LockOutsideCommand = lockDoc };
        static ToolDef W(Func<Ctx, Args, object> f) => new() { Kind = ToolKind.Write, Run = f, LockOutsideCommand = true };

        public static readonly Dictionary<string, ToolDef> All = new(StringComparer.OrdinalIgnoreCase)
        {
            // understand
            ["drawing_info"] = R(DrawingInfo),
            ["list_layers"] = R(ListLayers),
            ["list_blocks"] = R(ListBlocks),
            ["list_entities"] = R(ListEntities),
            ["get_entities"] = R(GetEntities),
            ["get_selection"] = R(GetSelection),
            // see
            ["screenshot"] = U(Screen.Capture),
            ["zoom"] = U(Zoom, lockDoc: true),
            ["message"] = U(Message),
            // change
            ["create_or_update_layer"] = W(CreateOrUpdateLayer),
            ["draw_line"] = W(DrawLine),
            ["draw_polyline"] = W(DrawPolyline),
            ["draw_circle"] = W(DrawCircle),
            ["draw_arc"] = W(DrawArc),
            ["add_text"] = W(AddText),
            ["add_dimension"] = W(AddDimension),
            ["insert_block"] = W(InsertBlock),
            ["set_properties"] = W(SetProperties),
            ["transform_entities"] = W(TransformEntities),
            ["erase_entities"] = W(EraseEntities),
            // any BricsCAD command or LISP
            ["run_command"] = U(RunCommand),
            ["run_lisp"] = U(RunLisp),
        };

        /// <summary>
        /// Runs a tool on the main thread with a transaction open. insideCommand: called from MCPEXEC,
        /// where BricsCAD has already locked the document and records the command as one undo step.
        /// </summary>
        public static object Execute(ToolDef tool, Args a, bool insideCommand = false)
        {
            var doc = App.DocumentManager.MdiActiveDocument
                      ?? throw new InvalidOperationException("No drawing is open in BricsCAD.");
            object result;
            using (!insideCommand && tool.LockOutsideCommand ? doc.LockDocument() : null)
            using (var tr = doc.Database.TransactionManager.StartTransaction())
            {
                var ctx = new Ctx { Doc = doc, Db = doc.Database, Ed = doc.Editor, Tr = tr };
                result = tool.Run(ctx, a);
                if (tool.Kind == ToolKind.Read) tr.Abort(); else tr.Commit();
            }
            // Paint every change right away, so the user watches the drawing being built step by step.
            if (tool.Kind == ToolKind.Write)
            {
                try { doc.Editor.UpdateScreen(); } catch { }
            }
            return result;
        }

        static object Message(Ctx c, Args a)
        {
            c.Ed.WriteMessage("\n[Claude] " + a.Str("text") + "\n");
            try { c.Ed.UpdateScreen(); } catch { }
            return new { shown = true };
        }

        public static void EnsureNotBusy()
        {
            if (Convert.ToInt32(App.GetSystemVariable("CMDACTIVE")) != 0)
                throw new InvalidOperationException(
                    "BricsCAD is in the middle of a command. Finish it or press Esc in BricsCAD, then try again.");
        }

        // =================================================================== understand

        static readonly Dictionary<int, string> InsUnits = new()
        {
            [0] = "unitless", [1] = "inches", [2] = "feet", [3] = "miles", [4] = "millimeters",
            [5] = "centimeters", [6] = "meters", [7] = "kilometers", [8] = "microinches", [9] = "mils",
            [10] = "yards", [14] = "decimeters",
        };

        static object DrawingInfo(Ctx c, Args a)
        {
            var db = c.Db;
            bool modelSpace = Convert.ToInt32(App.GetSystemVariable("TILEMODE")) == 1;
            var space = (BlockTableRecord)c.Tr.GetObject(db.CurrentSpaceId, OpenMode.ForRead);

            var counts = new SortedDictionary<string, int>();
            int total = 0;
            foreach (ObjectId id in space)
            {
                var name = TypeName(id);
                counts[name] = counts.TryGetValue(name, out var n) ? n + 1 : 1;
                total++;
            }

            int insunits = Convert.ToInt32(App.GetSystemVariable("INSUNITS"));
            var clayer = (LayerTableRecord)c.Tr.GetObject(db.Clayer, OpenMode.ForRead);
            var docs = new List<string>();
            foreach (Document d in App.DocumentManager) docs.Add(d.Name);

            return new Dictionary<string, object>
            {
                ["document"] = c.Doc.Name,
                ["file"] = db.Filename,
                ["unsaved_changes"] = Convert.ToInt32(App.GetSystemVariable("DBMOD")) != 0,
                ["units"] = InsUnits.TryGetValue(insunits, out var u) ? u : $"code {insunits}",
                ["linear_units_LUNITS"] = Convert.ToInt32(App.GetSystemVariable("LUNITS")),
                ["current_space"] = modelSpace ? "model" : "paper",
                ["current_layer"] = clayer.Name,
                ["extents"] = SpaceExtents(c) is Extents3d ext ? new { min = P(ext.MinPoint), max = P(ext.MaxPoint) } : null,
                ["entity_count"] = total,
                ["entities_by_type"] = counts,
                ["view"] = ViewInfo(c),
                ["command_active"] = Convert.ToInt32(App.GetSystemVariable("CMDACTIVE")) != 0,
                ["open_documents"] = docs,
            };
        }

        static object ListLayers(Ctx c, Args a)
        {
            var lt = (LayerTable)c.Tr.GetObject(c.Db.LayerTableId, OpenMode.ForRead);
            var list = new List<object>();
            foreach (ObjectId id in lt)
            {
                var l = (LayerTableRecord)c.Tr.GetObject(id, OpenMode.ForRead);
                string linetype = "";
                try { linetype = ((LinetypeTableRecord)c.Tr.GetObject(l.LinetypeObjectId, OpenMode.ForRead)).Name; } catch { }
                list.Add(new Dictionary<string, object>
                {
                    ["name"] = l.Name,
                    ["current"] = id == c.Db.Clayer,
                    ["on"] = !l.IsOff,
                    ["frozen"] = l.IsFrozen,
                    ["locked"] = l.IsLocked,
                    ["color"] = ColorStr(l.Color),
                    ["linetype"] = linetype,
                    ["description"] = string.IsNullOrEmpty(l.Description) ? null : l.Description,
                });
            }
            return new { count = list.Count, layers = list };
        }

        static object ListBlocks(Ctx c, Args a)
        {
            var bt = (BlockTable)c.Tr.GetObject(c.Db.BlockTableId, OpenMode.ForRead);
            var list = new List<object>();
            foreach (ObjectId id in bt)
            {
                var b = (BlockTableRecord)c.Tr.GetObject(id, OpenMode.ForRead);
                if (b.IsLayout || b.IsAnonymous || b.IsFromExternalReference) continue;
                var attrs = new List<string>();
                foreach (ObjectId eid in b)
                    if (c.Tr.GetObject(eid, OpenMode.ForRead) is AttributeDefinition ad && !ad.Constant) attrs.Add(ad.Tag);
                int refs = 0;
                try { refs = b.GetBlockReferenceIds(true, false).Count; } catch { }
                list.Add(new Dictionary<string, object>
                {
                    ["name"] = b.Name,
                    ["references"] = refs,
                    ["attributes"] = attrs,
                    ["origin"] = P(b.Origin),
                    ["description"] = string.IsNullOrEmpty(b.Comments) ? null : b.Comments,
                });
            }
            return new { count = list.Count, blocks = list };
        }

        static object ListEntities(Ctx c, Args a)
        {
            var types = a.Strs("types").Select(s => s.ToUpperInvariant()).ToHashSet();
            var layers = a.Strs("layers").ToHashSet(StringComparer.OrdinalIgnoreCase);
            bool inView = a.BoolOr("in_view", false);
            bool detail = a.BoolOr("detail", false);
            int limit = Math.Clamp(a.IntOr("limit", 200), 1, 2000);
            int offset = Math.Max(0, a.IntOr("offset", 0));

            Extents3d? viewBox = inView ? ViewBoxDcs(c) : null;
            Matrix3d toDcs = WcsToDcs(c);

            var space = (BlockTableRecord)c.Tr.GetObject(c.Db.CurrentSpaceId, OpenMode.ForRead);
            var result = new List<object>();
            int matched = 0;
            foreach (ObjectId id in space)
            {
                var e = c.Tr.GetObject(id, OpenMode.ForRead) as Entity;
                if (e == null) continue;
                if (types.Count > 0 && !types.Contains(TypeName(e)) && !types.Contains(e.GetType().Name.ToUpperInvariant())) continue;
                if (layers.Count > 0 && !layers.Contains(e.Layer)) continue;
                if (viewBox.HasValue && !Overlaps(e, toDcs, viewBox.Value)) continue;
                if (matched++ < offset) continue;
                if (result.Count < limit) result.Add(Describe(c, e, detail));
            }
            return new
            {
                matched,
                returned = result.Count,
                offset,
                more = offset + result.Count < matched,
                entities = result,
            };
        }

        static object GetEntities(Ctx c, Args a)
        {
            var list = a.Strs("handles").Select(h => Describe(c, Open(c, h, OpenMode.ForRead), true)).ToList();
            return new { entities = list };
        }

        static object GetSelection(Ctx c, Args a)
        {
            var r = c.Ed.SelectImplied();
            if (r.Status != PromptStatus.OK || r.Value == null)
                return new { count = 0, entities = new List<object>(), note = "Nothing is selected in BricsCAD." };
            var list = r.Value.GetObjectIds()
                .Select(id => c.Tr.GetObject(id, OpenMode.ForRead) as Entity)
                .Where(e => e != null)
                .Select(e => Describe(c, e, a.BoolOr("detail", true)))
                .ToList();
            return new { count = list.Count, entities = list };
        }

        // =================================================================== see

        static object Zoom(Ctx c, Args a)
        {
            string mode = a.StrOr("mode", "extents").ToLowerInvariant();
            double pad = 1 + Math.Max(0, a.DblOr("padding", 0.05)) * 2;
            var pts = new List<Point3d>();
            switch (mode)
            {
                case "extents":
                    if (SpaceExtents(c) is not Extents3d all) return new { zoomed = false, note = "The drawing is empty." };
                    pts.AddRange(Corners(all.MinPoint, all.MaxPoint));
                    break;
                case "window":
                    pts.AddRange(Corners(a.Pt("corner1"), a.Pt("corner2")));
                    break;
                case "entities":
                    foreach (var h in a.Strs("handles"))
                    {
                        var ext = Open(c, h, OpenMode.ForRead).GeometricExtents;
                        pts.AddRange(Corners(ext.MinPoint, ext.MaxPoint));
                    }
                    if (pts.Count == 0) throw new ArgumentException("Give 'handles' for mode 'entities'.");
                    break;
                case "center":
                    var ctr = a.Pt("center");
                    double hh = a.Dbl("height") / 2;
                    pts.Add(new Point3d(ctr.X - hh, ctr.Y - hh, ctr.Z));
                    pts.Add(new Point3d(ctr.X + hh, ctr.Y + hh, ctr.Z));
                    pad = 1;
                    break;
                default:
                    throw new ArgumentException("mode must be extents, window, entities or center.");
            }

            using (var view = c.Ed.GetCurrentView())
            {
                var toDcs = WcsToDcs(view);
                var d = pts.Select(p => p.TransformBy(toDcs)).ToList();
                double minX = d.Min(p => p.X), maxX = d.Max(p => p.X), minY = d.Min(p => p.Y), maxY = d.Max(p => p.Y);
                double w = Math.Max(maxX - minX, 1e-6) * pad, h = Math.Max(maxY - minY, 1e-6) * pad;
                double ratio = view.Width / view.Height;
                if (w / h > ratio) h = w / ratio; else w = h * ratio;
                view.CenterPoint = new Point2d((minX + maxX) / 2, (minY + maxY) / 2);
                view.Width = w;
                view.Height = h;
                c.Ed.SetCurrentView(view);
            }
            return new { zoomed = true, view = ViewInfo(c) };
        }

        // =================================================================== change

        static object CreateOrUpdateLayer(Ctx c, Args a)
        {
            string name = a.Str("name");
            var lt = (LayerTable)c.Tr.GetObject(c.Db.LayerTableId, OpenMode.ForRead);
            bool created = false;
            LayerTableRecord l;
            if (lt.Has(name))
                l = (LayerTableRecord)c.Tr.GetObject(lt[name], OpenMode.ForWrite);
            else
            {
                l = new LayerTableRecord { Name = name };
                lt.UpgradeOpen();
                lt.Add(l);
                c.Tr.AddNewlyCreatedDBObject(l, true);
                created = true;
            }
            if (a.Has("color")) l.Color = ParseColor(a.Str("color"));
            if (a.Has("linetype")) l.LinetypeObjectId = LinetypeId(c, a.Str("linetype"));
            if (a.Has("description")) l.Description = a.Str("description");
            if (a.Has("on")) l.IsOff = !a.BoolOr("on", true);
            if (a.Has("locked")) l.IsLocked = a.BoolOr("locked", false);
            bool makeCurrent = a.BoolOr("make_current", false);
            if (makeCurrent) c.Db.Clayer = l.ObjectId;
            if (a.Has("frozen"))
            {
                bool frozen = a.BoolOr("frozen", false);
                if (frozen && l.ObjectId == c.Db.Clayer) throw new InvalidOperationException("The current layer cannot be frozen.");
                l.IsFrozen = frozen;
            }
            return new { layer = name, created, current = l.ObjectId == c.Db.Clayer };
        }

        static object DrawLine(Ctx c, Args a) =>
            Add(c, a, new Line(a.Pt("start"), a.Pt("end")));

        static object DrawPolyline(Ctx c, Args a)
        {
            var pts = a.Pts("points");
            if (pts.Count < 2) throw new ArgumentException("A polyline needs at least 2 points.");
            var bulges = a.Dbls("bulges");
            double width = a.DblOr("width", 0);
            var pl = new Polyline();
            for (int i = 0; i < pts.Count; i++)
                pl.AddVertexAt(i, new Point2d(pts[i].X, pts[i].Y), i < bulges.Count ? bulges[i] : 0, width, width);
            pl.Closed = a.BoolOr("closed", false);
            pl.Elevation = pts[0].Z;
            return Add(c, a, pl);
        }

        static object DrawCircle(Ctx c, Args a) =>
            Add(c, a, new Circle(a.Pt("center"), Vector3d.ZAxis, a.Dbl("radius")));

        static object DrawArc(Ctx c, Args a) =>
            Add(c, a, new Arc(a.Pt("center"), a.Dbl("radius"), Rad(a.Dbl("start_angle")), Rad(a.Dbl("end_angle"))));

        static readonly Dictionary<string, AttachmentPoint> Attach = new(StringComparer.OrdinalIgnoreCase)
        {
            ["TL"] = AttachmentPoint.TopLeft, ["TC"] = AttachmentPoint.TopCenter, ["TR"] = AttachmentPoint.TopRight,
            ["ML"] = AttachmentPoint.MiddleLeft, ["MC"] = AttachmentPoint.MiddleCenter, ["MR"] = AttachmentPoint.MiddleRight,
            ["BL"] = AttachmentPoint.BottomLeft, ["BC"] = AttachmentPoint.BottomCenter, ["BR"] = AttachmentPoint.BottomRight,
        };

        static object AddText(Ctx c, Args a)
        {
            var m = new MText();
            m.SetDatabaseDefaults(c.Db);
            m.Location = a.Pt("position");
            m.Contents = a.Str("text");
            if (a.Has("height")) m.TextHeight = a.Dbl("height");
            m.Rotation = Rad(a.DblOr("rotation", 0));
            m.Width = a.DblOr("width", 0);
            string j = a.StrOr("justify", "TL");
            m.Attachment = Attach.TryGetValue(j, out var ap) ? ap : throw new ArgumentException("justify must be TL, TC, TR, ML, MC, MR, BL, BC or BR.");
            if (a.Has("style"))
            {
                var tst = (TextStyleTable)c.Tr.GetObject(c.Db.TextStyleTableId, OpenMode.ForRead);
                m.TextStyleId = tst.Has(a.Str("style")) ? tst[a.Str("style")] : throw new ArgumentException($"Text style '{a.Str("style")}' does not exist.");
            }
            return Add(c, a, m, defaults: false);
        }

        static object AddDimension(Ctx c, Args a)
        {
            string kind = a.StrOr("kind", "aligned").ToLowerInvariant();
            Point3d p1 = a.Pt("point1"), p2 = a.Pt("point2"), dl = a.Pt("dim_line_point");
            string text = a.StrOr("text", "");
            ObjectId style = c.Db.Dimstyle;
            Dimension dim = kind switch
            {
                "aligned" => new AlignedDimension(p1, p2, dl, text, style),
                "horizontal" => new RotatedDimension(0, p1, p2, dl, text, style),
                "vertical" => new RotatedDimension(Math.PI / 2, p1, p2, dl, text, style),
                "rotated" => new RotatedDimension(Rad(a.Dbl("rotation")), p1, p2, dl, text, style),
                _ => throw new ArgumentException("kind must be aligned, horizontal, vertical or rotated."),
            };
            return Add(c, a, dim);
        }

        static object InsertBlock(Ctx c, Args a)
        {
            string name = a.Str("name");
            var bt = (BlockTable)c.Tr.GetObject(c.Db.BlockTableId, OpenMode.ForRead);
            if (!bt.Has(name)) throw new ArgumentException($"Block '{name}' is not defined in this drawing. Use list_blocks.");
            var btr = (BlockTableRecord)c.Tr.GetObject(bt[name], OpenMode.ForRead);
            double s = a.DblOr("scale", 1);
            var br = new BlockReference(a.Pt("position"), btr.ObjectId)
            {
                ScaleFactors = new Scale3d(s),
                Rotation = Rad(a.DblOr("rotation", 0)),
            };
            Add(c, a, br);

            var values = a.Map("attributes");
            foreach (ObjectId id in btr)
            {
                if (c.Tr.GetObject(id, OpenMode.ForRead) is not AttributeDefinition ad || ad.Constant) continue;
                var ar = new AttributeReference();
                ar.SetAttributeFromBlock(ad, br.BlockTransform);
                if (values.TryGetValue(ad.Tag, out var v)) ar.TextString = v;
                br.AttributeCollection.AppendAttribute(ar);
                c.Tr.AddNewlyCreatedDBObject(ar, true);
            }
            return Describe(c, br, true);
        }

        static object SetProperties(Ctx c, Args a)
        {
            var changed = new List<object>();
            foreach (var h in a.Strs("handles"))
            {
                var e = Open(c, h, OpenMode.ForWrite);
                ApplyCommon(c, e, a);
                if (a.Has("text"))
                {
                    switch (e)
                    {
                        case MText m: m.Contents = a.Str("text"); break;
                        case DBText t: t.TextString = a.Str("text"); break; // includes AttributeReference
                        case Dimension d: d.DimensionText = a.Str("text"); break;
                        default: throw new ArgumentException($"Entity {h} ({TypeName(e)}) has no text.");
                    }
                }
                if (a.Has("height"))
                {
                    if (e is MText m) m.TextHeight = a.Dbl("height");
                    else if (e is DBText t) t.Height = a.Dbl("height");
                }
                if (a.Has("radius"))
                {
                    if (e is Circle ci) ci.Radius = a.Dbl("radius");
                    else if (e is Arc ar) ar.Radius = a.Dbl("radius");
                    else throw new ArgumentException($"Entity {h} ({TypeName(e)}) has no radius.");
                }
                if (a.Has("attributes") && e is BlockReference br)
                {
                    var values = a.Map("attributes");
                    foreach (ObjectId id in br.AttributeCollection)
                    {
                        var attr = (AttributeReference)c.Tr.GetObject(id, OpenMode.ForWrite);
                        if (values.TryGetValue(attr.Tag, out var v)) attr.TextString = v;
                    }
                }
                changed.Add(Describe(c, e, false));
            }
            return new { changed = changed.Count, entities = changed };
        }

        static object TransformEntities(Ctx c, Args a)
        {
            string op = a.Str("operation").ToLowerInvariant();
            Matrix3d m = op switch
            {
                "move" => Matrix3d.Displacement(a.Has("vector")
                    ? a.Pt("vector") - Point3d.Origin
                    : a.Pt("to_point") - a.Pt("from_point")),
                "rotate" => Matrix3d.Rotation(Rad(a.Dbl("angle")), Vector3d.ZAxis, a.Pt("base_point")),
                "scale" => Matrix3d.Scaling(a.Dbl("factor"), a.Pt("base_point")),
                "mirror" => Matrix3d.Mirroring(new Line3d(a.Pt("point1"), a.Pt("point2"))),
                _ => throw new ArgumentException("operation must be move, rotate, scale or mirror."),
            };

            var ids = a.Strs("handles").Select(h => Open(c, h, OpenMode.ForRead).ObjectId).ToList();
            if (ids.Count == 0) throw new ArgumentException("Give at least one handle.");

            var targets = ids;
            if (a.BoolOr("copy", false))
            {
                var map = new IdMapping();
                var col = new ObjectIdCollection(ids.ToArray());
                c.Db.DeepCloneObjects(col, c.Tr.GetObject(ids[0], OpenMode.ForRead).OwnerId, map, false);
                targets = ids.Select(id => map[id].Value).ToList();
            }

            var result = new List<object>();
            foreach (var id in targets)
            {
                var e = (Entity)c.Tr.GetObject(id, OpenMode.ForWrite);
                e.TransformBy(m);
                result.Add(Describe(c, e, false));
            }
            return new { operation = op, copied = a.BoolOr("copy", false), entities = result };
        }

        static object EraseEntities(Ctx c, Args a)
        {
            var handles = a.Strs("handles");
            foreach (var h in handles) Open(c, h, OpenMode.ForWrite).Erase();
            return new { erased = handles.Count, handles };
        }

        // =================================================================== commands and LISP

        static string RunsDir()
        {
            var dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".bricscad-mcp", "runs");
            Directory.CreateDirectory(dir);
            return dir;
        }

        static string LispPath(string p) => p.Replace('\\', '/').Replace("\"", "\\\"");

        static string DoneMarker(string done) =>
            $"(progn (setq mcp:f (open \"{LispPath(done)}\" \"w\")) (if mcp:f (progn (write-line \"done\" mcp:f) (close mcp:f))) (princ))\n";

        static object RunCommand(Ctx c, Args a)
        {
            EnsureNotBusy();
            string cmd = a.Str("command");
            if (!cmd.EndsWith("\n") && !cmd.EndsWith(" ")) cmd += "\n";
            bool group = a.BoolOr("undo_group", true);
            string id = Guid.NewGuid().ToString("N");
            string done = Path.Combine(RunsDir(), id + ".done");

            var sb = new StringBuilder();
            if (group) sb.Append("_.UNDO _BEGIN\n");
            sb.Append(cmd);
            if (group) sb.Append("_.UNDO _END\n");
            sb.Append(DoneMarker(done));
            c.Doc.SendStringToExecute(sb.ToString(), true, false, false);
            return new { queued = true, done_file = done };
        }

        static object RunLisp(Ctx c, Args a)
        {
            EnsureNotBusy();
            string expr = a.Str("expression").Replace("\r", " ").Replace("\n", " ");
            string id = Guid.NewGuid().ToString("N");
            string dir = RunsDir();
            string outFile = Path.Combine(dir, id + ".txt"), done = Path.Combine(dir, id + ".done");

            string lisp =
                "(progn (setq mcp:r (vl-catch-all-apply (function (lambda () " + expr + "))))" +
                $" (setq mcp:f (open \"{LispPath(outFile)}\" \"w\"))" +
                " (if mcp:f (progn (if (vl-catch-all-error-p mcp:r)" +
                " (princ (strcat \"LISP-ERROR: \" (vl-catch-all-error-message mcp:r)) mcp:f)" +
                " (prin1 mcp:r mcp:f)) (close mcp:f))) (princ))\n";

            var sb = new StringBuilder();
            sb.Append("_.UNDO _BEGIN\n").Append(lisp).Append("_.UNDO _END\n").Append(DoneMarker(done));
            c.Doc.SendStringToExecute(sb.ToString(), true, false, false);
            return new { queued = true, result_file = outFile, done_file = done };
        }

        // =================================================================== helpers

        static Dictionary<string, object> Add(Ctx c, Args a, Entity e, bool defaults = true)
        {
            if (defaults) e.SetDatabaseDefaults(c.Db);
            var space = (BlockTableRecord)c.Tr.GetObject(c.Db.CurrentSpaceId, OpenMode.ForWrite);
            space.AppendEntity(e);
            c.Tr.AddNewlyCreatedDBObject(e, true);
            ApplyCommon(c, e, a);
            return Describe(c, e, false);
        }

        /// <summary>Layer, color, linetype and linetype scale, shared by every drawing tool.</summary>
        static void ApplyCommon(Ctx c, Entity e, Args a)
        {
            if (a.Has("layer")) e.LayerId = LayerId(c, a.Str("layer"));
            if (a.Has("color")) e.Color = ParseColor(a.Str("color"));
            if (a.Has("linetype")) e.LinetypeId = LinetypeId(c, a.Str("linetype"));
            if (a.Has("linetype_scale")) e.LinetypeScale = a.Dbl("linetype_scale");
        }

        static ObjectId LayerId(Ctx c, string name)
        {
            var lt = (LayerTable)c.Tr.GetObject(c.Db.LayerTableId, OpenMode.ForRead);
            if (lt.Has(name)) return lt[name];
            var l = new LayerTableRecord { Name = name };
            lt.UpgradeOpen();
            var id = lt.Add(l);
            c.Tr.AddNewlyCreatedDBObject(l, true);
            return id;
        }

        static ObjectId LinetypeId(Ctx c, string name)
        {
            var ltt = (LinetypeTable)c.Tr.GetObject(c.Db.LinetypeTableId, OpenMode.ForRead);
            if (ltt.Has(name)) return ltt[name];
            foreach (var file in new[] { "default.lin", "iso.lin" })
            {
                try { c.Db.LoadLineTypeFile(name, file); } catch { continue; }
                ltt = (LinetypeTable)c.Tr.GetObject(c.Db.LinetypeTableId, OpenMode.ForRead);
                if (ltt.Has(name)) return ltt[name];
            }
            throw new ArgumentException($"Linetype '{name}' is not loaded and was not found in default.lin or iso.lin.");
        }

        static Entity Open(Ctx c, string handle, OpenMode mode)
        {
            ObjectId id;
            try
            {
                long v = long.Parse(handle.Trim(), NumberStyles.HexNumber, CultureInfo.InvariantCulture);
                id = c.Db.GetObjectId(false, new Handle(v), 0);
            }
            catch { throw new ArgumentException($"No object with handle '{handle}' in this drawing."); }
            if (id.IsNull || id.IsErased) throw new ArgumentException($"Object '{handle}' does not exist or was erased.");
            return c.Tr.GetObject(id, mode) as Entity
                   ?? throw new ArgumentException($"Object '{handle}' is not a drawing entity.");
        }

        static readonly Dictionary<string, string> DxfNames = new()
        {
            ["Line"] = "LINE", ["Circle"] = "CIRCLE", ["Arc"] = "ARC", ["Polyline"] = "LWPOLYLINE",
            ["Polyline2d"] = "POLYLINE", ["Polyline3d"] = "3DPOLYLINE", ["DBText"] = "TEXT", ["MText"] = "MTEXT",
            ["BlockReference"] = "INSERT", ["Hatch"] = "HATCH", ["DBPoint"] = "POINT", ["Ellipse"] = "ELLIPSE",
            ["Spline"] = "SPLINE", ["Solid3d"] = "3DSOLID", ["Region"] = "REGION", ["Leader"] = "LEADER",
            ["MLeader"] = "MULTILEADER", ["Table"] = "TABLE", ["Xline"] = "XLINE", ["Ray"] = "RAY",
            ["Solid"] = "SOLID", ["Face"] = "3DFACE", ["Viewport"] = "VIEWPORT", ["RasterImage"] = "IMAGE",
            ["Wipeout"] = "WIPEOUT", ["AttributeReference"] = "ATTRIB", ["AttributeDefinition"] = "ATTDEF",
            ["Surface"] = "SURFACE", ["SubDMesh"] = "MESH",
        };

        static string TypeName(Entity e) =>
            e is Dimension ? "DIMENSION"
            : DxfNames.TryGetValue(e.GetType().Name, out var n) ? n : e.GetType().Name.ToUpperInvariant();

        static string TypeName(ObjectId id)
        {
            var cls = id.ObjectClass?.DxfName;
            return string.IsNullOrEmpty(cls) ? "UNKNOWN" : cls;
        }

        static Dictionary<string, object> Describe(Ctx c, Entity e, bool detail)
        {
            var d = new Dictionary<string, object>
            {
                ["handle"] = e.Handle.ToString(),
                ["type"] = TypeName(e),
                ["layer"] = e.Layer,
                ["color"] = ColorStr(e.Color),
                ["linetype"] = e.Linetype,
            };

            switch (e)
            {
                case Line l:
                    d["start"] = P(l.StartPoint); d["end"] = P(l.EndPoint);
                    d["angle_deg"] = Rd(Deg(l.Angle));
                    break;
                case Circle ci:
                    d["center"] = P(ci.Center); d["radius"] = Rd(ci.Radius);
                    break;
                case Arc ar:
                    d["center"] = P(ar.Center); d["radius"] = Rd(ar.Radius);
                    d["start_angle_deg"] = Rd(Deg(ar.StartAngle)); d["end_angle_deg"] = Rd(Deg(ar.EndAngle));
                    break;
                case Polyline pl:
                    d["closed"] = pl.Closed;
                    d["vertex_count"] = pl.NumberOfVertices;
                    int max = detail ? pl.NumberOfVertices : Math.Min(pl.NumberOfVertices, 20);
                    d["vertices"] = Enumerable.Range(0, max).Select(i => P2(pl.GetPoint2dAt(i))).ToList();
                    if (detail) d["bulges"] = Enumerable.Range(0, pl.NumberOfVertices).Select(i => Rd(pl.GetBulgeAt(i))).ToList();
                    if (pl.Closed) d["area"] = Rd(pl.Area);
                    break;
                case MText m:
                    d["text"] = m.Contents; d["position"] = P(m.Location); d["height"] = Rd(m.TextHeight);
                    d["rotation_deg"] = Rd(Deg(m.Rotation));
                    break;
                case DBText t:
                    d["text"] = t.TextString; d["position"] = P(t.Position); d["height"] = Rd(t.Height);
                    d["rotation_deg"] = Rd(Deg(t.Rotation));
                    break;
                case BlockReference br:
                    d["name"] = BlockName(c, br);
                    d["position"] = P(br.Position);
                    d["rotation_deg"] = Rd(Deg(br.Rotation));
                    d["scale"] = new[] { Rd(br.ScaleFactors.X), Rd(br.ScaleFactors.Y), Rd(br.ScaleFactors.Z) };
                    var attrs = new Dictionary<string, string>();
                    foreach (ObjectId id in br.AttributeCollection)
                        if (c.Tr.GetObject(id, OpenMode.ForRead) is AttributeReference at) attrs[at.Tag] = at.TextString;
                    if (attrs.Count > 0) d["attributes"] = attrs;
                    break;
                case Dimension dim:
                    d["dimension_type"] = dim.GetType().Name;
                    try { d["measurement"] = Rd(dim.Measurement); } catch { }
                    if (!string.IsNullOrEmpty(dim.DimensionText)) d["text_override"] = dim.DimensionText;
                    break;
                case Hatch h:
                    d["pattern"] = h.PatternName;
                    try { d["area"] = Rd(h.Area); } catch { }
                    break;
                case DBPoint pt:
                    d["position"] = P(pt.Position);
                    break;
                case Ellipse el:
                    d["center"] = P(el.Center); d["major_axis"] = P(Point3d.Origin + el.MajorAxis); d["radius_ratio"] = Rd(el.RadiusRatio);
                    break;
            }

            if (e is Curve cv && !(e is Xline) && !(e is Ray))
            {
                try { d["length"] = Rd(cv.GetDistanceAtParameter(cv.EndParam) - cv.GetDistanceAtParameter(cv.StartParam)); } catch { }
            }
            try
            {
                var ext = e.GeometricExtents;
                d["extents"] = new[] { P(ext.MinPoint), P(ext.MaxPoint) };
            }
            catch { }
            return d;
        }

        static string BlockName(Ctx c, BlockReference br)
        {
            try
            {
                if (br.IsDynamicBlock)
                    return ((BlockTableRecord)c.Tr.GetObject(br.DynamicBlockTableRecord, OpenMode.ForRead)).Name;
            }
            catch { }
            return br.Name;
        }

        // --- views

        static Matrix3d WcsToDcs(Ctx c)
        {
            using var view = c.Ed.GetCurrentView();
            return WcsToDcs(view);
        }

        static Matrix3d WcsToDcs(AbstractViewTableRecord view) =>
            (Matrix3d.Rotation(-view.ViewTwist, view.ViewDirection, view.Target)
             * Matrix3d.Displacement(view.Target - Point3d.Origin)
             * Matrix3d.PlaneToWorld(view.ViewDirection)).Inverse();

        static Extents3d ViewBoxDcs(Ctx c)
        {
            using var view = c.Ed.GetCurrentView();
            var ctr = view.CenterPoint;
            return new Extents3d(
                new Point3d(ctr.X - view.Width / 2, ctr.Y - view.Height / 2, -1e99),
                new Point3d(ctr.X + view.Width / 2, ctr.Y + view.Height / 2, 1e99));
        }

        static bool Overlaps(Entity e, Matrix3d toDcs, Extents3d box)
        {
            Extents3d ext;
            try { ext = e.GeometricExtents; } catch { return false; }
            var d = Corners(ext.MinPoint, ext.MaxPoint).Select(p => p.TransformBy(toDcs)).ToList();
            return d.Max(p => p.X) >= box.MinPoint.X && d.Min(p => p.X) <= box.MaxPoint.X
                && d.Max(p => p.Y) >= box.MinPoint.Y && d.Min(p => p.Y) <= box.MaxPoint.Y;
        }

        static object ViewInfo(Ctx c)
        {
            using var view = c.Ed.GetCurrentView();
            var toWcs = WcsToDcs(view).Inverse();
            var center = new Point3d(view.CenterPoint.X, view.CenterPoint.Y, 0).TransformBy(toWcs);
            bool plan = view.ViewDirection.IsParallelTo(Vector3d.ZAxis) && view.ViewDirection.Z > 0 && Math.Abs(view.ViewTwist) < 1e-9;
            return new Dictionary<string, object>
            {
                ["center"] = P(center),
                ["width"] = Rd(view.Width),
                ["height"] = Rd(view.Height),
                ["direction"] = new[] { Rd(view.ViewDirection.X), Rd(view.ViewDirection.Y), Rd(view.ViewDirection.Z) },
                ["is_plan_view"] = plan,
            };
        }

        static IEnumerable<Point3d> Corners(Point3d a, Point3d b)
        {
            foreach (var x in new[] { a.X, b.X })
                foreach (var y in new[] { a.Y, b.Y })
                    foreach (var z in new[] { a.Z, b.Z })
                        yield return new Point3d(x, y, z);
        }

        /// <summary>Extents of everything visible in the current space, computed from the entities (read-only, always current).</summary>
        static Extents3d? SpaceExtents(Ctx c)
        {
            var space = (BlockTableRecord)c.Tr.GetObject(c.Db.CurrentSpaceId, OpenMode.ForRead);
            Extents3d? all = null;
            foreach (ObjectId id in space)
            {
                if (c.Tr.GetObject(id, OpenMode.ForRead) is not Entity e || !e.Visible || e is Viewport) continue;
                try
                {
                    var ext = e.GeometricExtents;
                    if (all is Extents3d a) { a.AddExtents(ext); all = a; } else all = ext;
                }
                catch { /* entities without extents, e.g. empty text */ }
            }
            return all;
        }

        // --- colors

        static readonly Dictionary<string, short> ColorNames = new(StringComparer.OrdinalIgnoreCase)
        {
            ["red"] = 1, ["yellow"] = 2, ["green"] = 3, ["cyan"] = 4, ["blue"] = 5, ["magenta"] = 6, ["white"] = 7, ["black"] = 7,
            ["gray"] = 8, ["grey"] = 8, ["lightgray"] = 9, ["lightgrey"] = 9,
        };

        static Color ParseColor(string s)
        {
            s = s.Trim();
            if (s.Equals("bylayer", StringComparison.OrdinalIgnoreCase)) return Color.FromColorIndex(ColorMethod.ByLayer, 256);
            if (s.Equals("byblock", StringComparison.OrdinalIgnoreCase)) return Color.FromColorIndex(ColorMethod.ByBlock, 0);
            if (ColorNames.TryGetValue(s, out var named)) return Color.FromColorIndex(ColorMethod.ByAci, named);
            if (short.TryParse(s, out var aci) && aci >= 1 && aci <= 255) return Color.FromColorIndex(ColorMethod.ByAci, aci);
            var rgb = s.Split(',');
            if (rgb.Length == 3 && rgb.All(p => byte.TryParse(p.Trim(), out _)))
                return Color.FromRgb(byte.Parse(rgb[0].Trim()), byte.Parse(rgb[1].Trim()), byte.Parse(rgb[2].Trim()));
            throw new ArgumentException($"Color '{s}' not understood. Use ByLayer, ByBlock, a name (red...), an index 1-255 or \"r,g,b\".");
        }

        static string ColorStr(Color c)
        {
            if (c.IsByLayer) return "ByLayer";
            if (c.IsByBlock) return "ByBlock";
            if (c.IsByAci) return c.ColorIndex.ToString(CultureInfo.InvariantCulture);
            return $"{c.Red},{c.Green},{c.Blue}";
        }

        // --- numbers

        static double Rad(double deg) => deg * Math.PI / 180.0;
        static double Deg(double rad) => rad * 180.0 / Math.PI;
        static double Rd(double v) => double.IsFinite(v) ? Math.Round(v, 6) : 0;
        static double[] P(Point3d p) => new[] { Rd(p.X), Rd(p.Y), Rd(p.Z) };
        static double[] P2(Point2d p) => new[] { Rd(p.X), Rd(p.Y) };
    }
}
