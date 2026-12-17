using System;
using System.Collections.Concurrent;
using System.IO;
using System.IO.Pipes;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using App = Bricscad.ApplicationServices.Application;

namespace BricsCadMcp
{
    /// <summary>
    /// Local bridge between the MCP server (a separate process) and BricsCAD.
    ///
    /// Protocol: the MCP server connects to the named pipe \\.\pipe\bricscad-mcp, writes one line of JSON
    /// {"tool": "...", "args": {...}} and reads one line back: {"ok": true, "result": ...} or {"ok": false, "error": "..."}.
    ///
    /// BricsCAD's API may only be used from its main thread, so the pipe thread hands every request over:
    ///  - reads and view changes run on the main thread through a hidden WinForms control (BeginInvoke);
    ///  - drawing changes are queued and run inside the MCPEXEC command, so each one is a single undo step.
    /// A named pipe (not a TCP port) keeps the bridge off the network and out of reach of web pages.
    /// </summary>
    internal static class Bridge
    {
        public const string PipeName = "bricscad-mcp";
        static readonly TimeSpan CallTimeout = TimeSpan.FromSeconds(60);

        static Control _ui;
        static Thread _thread;
        static CancellationTokenSource _cts;
        static int _calls;
        static string _lastError;

        static readonly ConcurrentQueue<WorkItem> _pending = new();

        /// <summary>"command" (default): changes run inside MCPEXEC. "direct": changes run in application context.</summary>
        static readonly string WriteMode =
            string.Equals(Environment.GetEnvironmentVariable("BRICSCAD_MCP_WRITE_MODE"), "direct", StringComparison.OrdinalIgnoreCase)
                ? "direct" : "command";

        internal static readonly JsonSerializerOptions Json = new()
        {
            NumberHandling = JsonNumberHandling.AllowNamedFloatingPointLiterals,
            DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull,
        };

        public static bool Running => _thread != null && _thread.IsAlive;

        /// <summary>Must be called on BricsCAD's main thread (Initialize or a command).</summary>
        public static void Start()
        {
            if (Running) return;
            if (_ui == null)
            {
                _ui = new Control();
                _ = _ui.Handle; // creates the window handle on this (main) thread
            }
            _cts = new CancellationTokenSource();
            _thread = new Thread(() => Loop(_cts.Token)) { IsBackground = true, Name = "bricscad-mcp bridge" };
            _thread.Start();
        }

        public static void Stop()
        {
            _cts?.Cancel();
            _thread = null;
        }

        public static string Status() =>
            Running
                ? $"bridge running on pipe '{PipeName}', {_calls} call(s) served, write mode '{WriteMode}'."
                  + (_lastError != null ? " Last error: " + _lastError : "")
                : "bridge stopped. Type MCPSTART to start it.";

        // ---------------------------------------------------------------- pipe loop (background thread)

        static void Loop(CancellationToken stop)
        {
            while (!stop.IsCancellationRequested)
            {
                try
                {
                    using var pipe = new NamedPipeServerStream(PipeName, PipeDirection.InOut, 1,
                        PipeTransmissionMode.Byte, PipeOptions.Asynchronous);
                    pipe.WaitForConnectionAsync(stop).GetAwaiter().GetResult();

                    var utf8 = new UTF8Encoding(false);
                    using var reader = new StreamReader(pipe, utf8, false, 1 << 16, leaveOpen: true);
                    using var writer = new StreamWriter(pipe, utf8, 1 << 16, leaveOpen: true) { AutoFlush = true };

                    string line = reader.ReadLine();
                    if (line == null) continue;
                    writer.Write(HandleRequest(line));
                    writer.Write('\n');
                    pipe.WaitForPipeDrain();
                }
                catch (OperationCanceledException) { break; }
                catch (Exception ex)
                {
                    _lastError = ex.Message;
                    Thread.Sleep(200); // e.g. pipe name taken by another BricsCAD instance
                }
            }
        }

        static string HandleRequest(string line)
        {
            Interlocked.Increment(ref _calls);
            try
            {
                using var doc = JsonDocument.Parse(line);
                var root = doc.RootElement;
                string name = root.GetProperty("tool").GetString();
                var args = new Args(root.TryGetProperty("args", out var a) ? a.Clone() : default);

                object result;
                if (name == "ping")
                    result = new { pong = true, plugin_version = typeof(Bridge).Assembly.GetName().Version?.ToString() };
                else if (!Tools.All.TryGetValue(name, out var tool))
                    throw new ArgumentException($"Unknown tool '{name}'.");
                else if (tool.Kind == ToolKind.Write && WriteMode == "command")
                    result = RunAsCommand(tool, args);
                else
                    result = OnMain(() => Tools.Execute(tool, args));

                return JsonSerializer.Serialize(new { ok = true, result }, Json);
            }
            catch (Exception ex)
            {
                ex = Unwrap(ex);
                _lastError = ex.Message;
                return JsonSerializer.Serialize(new { ok = false, error = ex.Message, error_type = ex.GetType().Name }, Json);
            }
        }

        static Exception Unwrap(Exception ex)
        {
            while ((ex is AggregateException || ex is System.Reflection.TargetInvocationException) && ex.InnerException != null)
                ex = ex.InnerException;
            return ex;
        }

        // ---------------------------------------------------------------- main-thread dispatch

        static T OnMain<T>(Func<T> f)
        {
            if (!_ui.InvokeRequired) return f();
            var tcs = new TaskCompletionSource<T>(TaskCreationOptions.RunContinuationsAsynchronously);
            _ui.BeginInvoke((Action)(() =>
            {
                try { tcs.SetResult(f()); }
                catch (Exception ex) { tcs.SetException(ex); }
            }));
            if (!tcs.Task.Wait(CallTimeout))
                throw new TimeoutException("BricsCAD did not respond in time. Is a dialog box open?");
            return tcs.Task.Result;
        }

        sealed class WorkItem
        {
            public ToolDef Tool;
            public Args Args;
            public volatile bool Abandoned;
            public readonly TaskCompletionSource<object> Done = new(TaskCreationOptions.RunContinuationsAsynchronously);
        }

        static object RunAsCommand(ToolDef tool, Args args)
        {
            var item = new WorkItem { Tool = tool, Args = args };
            OnMain(() =>
            {
                var doc = App.DocumentManager.MdiActiveDocument
                          ?? throw new InvalidOperationException("No drawing is open in BricsCAD.");
                Tools.EnsureNotBusy();
                _pending.Enqueue(item);
                doc.SendStringToExecute("_MCPEXEC ", true, false, false);
                return 0;
            });
            if (!item.Done.Task.Wait(CallTimeout))
            {
                item.Abandoned = true;
                throw new TimeoutException(
                    "BricsCAD did not run the change in time. Click into the BricsCAD window, or set BRICSCAD_MCP_WRITE_MODE=direct.");
            }
            return item.Done.Task.Result;
        }

        /// <summary>Called by the MCPEXEC command, on the main thread, inside a command (one undo step).</summary>
        internal static void RunPendingWrites()
        {
            while (_pending.TryDequeue(out var item))
            {
                if (item.Abandoned) continue;
                try { item.Done.SetResult(Tools.Execute(item.Tool, item.Args, insideCommand: true)); }
                catch (Exception ex) { item.Done.SetException(Unwrap(ex)); }
            }
        }
    }
}
