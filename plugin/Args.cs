using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text.Json;
using Teigha.Geometry;

namespace BricsCadMcp
{
    /// <summary>Typed access to the JSON arguments of a tool call.</summary>
    internal sealed class Args
    {
        readonly JsonElement _e;
        public Args(JsonElement e) { _e = e; }

        bool TryGet(string name, out JsonElement v)
        {
            v = default;
            return _e.ValueKind == JsonValueKind.Object
                   && _e.TryGetProperty(name, out v)
                   && v.ValueKind != JsonValueKind.Null;
        }

        static ArgumentException Missing(string name) => new($"Missing required argument '{name}'.");

        public bool Has(string name) => TryGet(name, out _);

        public string Str(string name) => StrOr(name, null) ?? throw Missing(name);

        public string StrOr(string name, string def) =>
            TryGet(name, out var v) ? (v.ValueKind == JsonValueKind.String ? v.GetString() : v.GetRawText()) : def;

        public double Dbl(string name) => Has(name) ? DblOr(name, 0) : throw Missing(name);

        public double DblOr(string name, double def)
        {
            if (!TryGet(name, out var v)) return def;
            if (v.ValueKind == JsonValueKind.Number) return v.GetDouble();
            if (v.ValueKind == JsonValueKind.String &&
                double.TryParse(v.GetString(), NumberStyles.Float, CultureInfo.InvariantCulture, out var d)) return d;
            throw new ArgumentException($"Argument '{name}' must be a number.");
        }

        public int IntOr(string name, int def) => (int)Math.Round(DblOr(name, def));

        public bool BoolOr(string name, bool def)
        {
            if (!TryGet(name, out var v)) return def;
            return v.ValueKind switch
            {
                JsonValueKind.True => true,
                JsonValueKind.False => false,
                JsonValueKind.String => bool.TryParse(v.GetString(), out var b) ? b : def,
                _ => def,
            };
        }

        public Point3d Pt(string name) => TryGet(name, out var v) ? ToPoint(v, name) : throw Missing(name);

        public Point3d PtOr(string name, Point3d def) => TryGet(name, out var v) ? ToPoint(v, name) : def;

        public List<Point3d> Pts(string name)
        {
            if (!TryGet(name, out var v) || v.ValueKind != JsonValueKind.Array) throw Missing(name);
            return v.EnumerateArray().Select(p => ToPoint(p, name)).ToList();
        }

        public List<double> Dbls(string name)
        {
            if (!TryGet(name, out var v) || v.ValueKind != JsonValueKind.Array) return new List<double>();
            return v.EnumerateArray().Select(x => x.GetDouble()).ToList();
        }

        public List<string> Strs(string name)
        {
            if (!TryGet(name, out var v)) return new List<string>();
            if (v.ValueKind == JsonValueKind.String) return v.GetString().Split(',').Select(s => s.Trim()).Where(s => s != "").ToList();
            if (v.ValueKind != JsonValueKind.Array) throw new ArgumentException($"Argument '{name}' must be a list.");
            return v.EnumerateArray().Select(x => x.ValueKind == JsonValueKind.String ? x.GetString() : x.GetRawText()).ToList();
        }

        public Dictionary<string, string> Map(string name)
        {
            var d = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            if (!TryGet(name, out var v) || v.ValueKind != JsonValueKind.Object) return d;
            foreach (var p in v.EnumerateObject())
                d[p.Name] = p.Value.ValueKind == JsonValueKind.String ? p.Value.GetString() : p.Value.GetRawText();
            return d;
        }

        static Point3d ToPoint(JsonElement v, string name)
        {
            if (v.ValueKind == JsonValueKind.Array)
            {
                var c = v.EnumerateArray().Select(x => x.GetDouble()).ToArray();
                if (c.Length == 2) return new Point3d(c[0], c[1], 0);
                if (c.Length == 3) return new Point3d(c[0], c[1], c[2]);
            }
            else if (v.ValueKind == JsonValueKind.Object)
            {
                double Get(string k) => v.TryGetProperty(k, out var x) ? x.GetDouble() : 0;
                return new Point3d(Get("x"), Get("y"), Get("z"));
            }
            throw new ArgumentException($"Argument '{name}' must be a point: [x, y] or [x, y, z].");
        }
    }
}
