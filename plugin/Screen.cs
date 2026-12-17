using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;

namespace BricsCadMcp
{
    /// <summary>Takes a picture of the BricsCAD window so Claude can see what the user sees.</summary>
    internal static class Screen
    {
        [StructLayout(LayoutKind.Sequential)]
        struct RECT { public int Left, Top, Right, Bottom; }

        [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr hWnd, out RECT rect);
        [DllImport("user32.dll")] static extern bool PrintWindow(IntPtr hWnd, IntPtr hdc, uint flags);
        [DllImport("user32.dll")] static extern bool IsIconic(IntPtr hWnd);
        const uint PW_RENDERFULLCONTENT = 2;

        /// <summary>
        /// args: area = "drawing" (the drawing window only, default) or "window" (all of BricsCAD);
        ///       max_width = longest side in pixels (default 1600).
        /// </summary>
        public static object Capture(Ctx c, Args a)
        {
            try { c.Ed.UpdateScreen(); } catch { }

            string area = a.StrOr("area", "drawing").ToLowerInvariant();
            int maxSide = Math.Clamp(a.IntOr("max_width", 1600), 200, 4000);

            IntPtr main = Process.GetCurrentProcess().MainWindowHandle;
            IntPtr hwnd = area == "drawing" ? (DocumentWindowHandle(c) ?? main) : main;
            if (hwnd == IntPtr.Zero) throw new InvalidOperationException("Could not find the BricsCAD window.");
            if (IsIconic(main)) throw new InvalidOperationException("BricsCAD is minimized. Restore its window and try again.");

            GetWindowRect(hwnd, out var r);
            int w = r.Right - r.Left, h = r.Bottom - r.Top;
            if (w <= 0 || h <= 0) throw new InvalidOperationException("The BricsCAD window has no visible area.");

            using var bmp = new Bitmap(w, h, PixelFormat.Format32bppArgb);
            string method = "PrintWindow";
            using (var g = Graphics.FromImage(bmp))
            {
                IntPtr hdc = g.GetHdc();
                bool ok = PrintWindow(hwnd, hdc, PW_RENDERFULLCONTENT);
                g.ReleaseHdc(hdc);
                // PrintWindow can return an all-black image for hardware-accelerated views; fall back to the screen.
                if (!ok || AllBlack(bmp))
                {
                    g.CopyFromScreen(r.Left, r.Top, 0, 0, new Size(w, h));
                    method = "screen copy (keep BricsCAD uncovered)";
                }
            }

            double scale = Math.Min(1.0, (double)maxSide / Math.Max(w, h));
            int ow = Math.Max(1, (int)(w * scale)), oh = Math.Max(1, (int)(h * scale));
            using var outBmp = new Bitmap(ow, oh, PixelFormat.Format24bppRgb);
            using (var g = Graphics.FromImage(outBmp))
            {
                g.InterpolationMode = InterpolationMode.HighQualityBicubic;
                g.DrawImage(bmp, 0, 0, ow, oh);
            }
            using var ms = new MemoryStream();
            outBmp.Save(ms, ImageFormat.Png);

            return new
            {
                png_base64 = Convert.ToBase64String(ms.ToArray()),
                width = ow,
                height = oh,
                area = hwnd == main ? "window" : "drawing",
                method,
            };
        }

        /// <summary>Handle of the active drawing's MDI window, read by reflection so the plug-in builds even if the API differs.</summary>
        static IntPtr? DocumentWindowHandle(Ctx c)
        {
            try
            {
                var win = c.Doc.GetType().GetProperty("Window")?.GetValue(c.Doc);
                var h = win?.GetType().GetProperty("Handle")?.GetValue(win);
                if (h is IntPtr p && p != IntPtr.Zero) return p;
            }
            catch { }
            return null;
        }

        static bool AllBlack(Bitmap b)
        {
            for (int i = 1; i < 10; i++)
                for (int j = 1; j < 10; j++)
                {
                    var px = b.GetPixel(b.Width * i / 10, b.Height * j / 10);
                    if (px.R > 2 || px.G > 2 || px.B > 2) return false;
                }
            return true;
        }
    }
}
