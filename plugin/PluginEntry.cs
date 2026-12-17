using Teigha.Runtime;
using App = Bricscad.ApplicationServices.Application;

[assembly: ExtensionApplication(typeof(BricsCadMcp.PluginEntry))]
[assembly: CommandClass(typeof(BricsCadMcp.Commands))]

namespace BricsCadMcp
{
    /// <summary>Runs when BricsCAD loads the DLL (NETLOAD or startup suite): starts the bridge.</summary>
    public class PluginEntry : IExtensionApplication
    {
        public void Initialize()
        {
            try
            {
                Bridge.Start();
                Log($"bridge started on pipe '{Bridge.PipeName}'. Commands: MCPSTATUS, MCPSTOP, MCPSTART.");
            }
            catch (System.Exception ex)
            {
                Log("could not start the bridge: " + ex.Message);
            }
        }

        public void Terminate() => Bridge.Stop();

        internal static void Log(string message)
        {
            try { App.DocumentManager.MdiActiveDocument?.Editor.WriteMessage("\n[MCP] " + message + "\n"); }
            catch { /* no document open yet */ }
        }
    }

    public class Commands
    {
        [CommandMethod("MCPSTART")]
        public void Start()
        {
            Bridge.Start();
            PluginEntry.Log(Bridge.Status());
        }

        [CommandMethod("MCPSTOP")]
        public void Stop()
        {
            Bridge.Stop();
            PluginEntry.Log("bridge stopped.");
        }

        [CommandMethod("MCPSTATUS")]
        public void Status() => PluginEntry.Log(Bridge.Status());

        /// <summary>
        /// Internal: the bridge queues drawing changes and calls this command to apply them,
        /// so each change Claude makes is one entry in BricsCAD's undo history.
        /// </summary>
        [CommandMethod("MCPEXEC", CommandFlags.Modal)]
        public void Exec() => Bridge.RunPendingWrites();
    }
}
