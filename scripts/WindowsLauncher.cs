// SPDX-License-Identifier: Apache-2.0
using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class WindowsLauncher
{
    [STAThread]
    private static int Main(string[] args)
    {
        try
        {
            string root = AppDomain.CurrentDomain.BaseDirectory;
            if (args.Length == 1 && args[0] == "--run-installed") return RunInterface(root);
            string store = Path.Combine(root, ".launcher-updates");
            string marker = Path.Combine(store, "current");
            int result;
            do
            {
                string slot = File.Exists(marker) ? File.ReadAllText(marker).Trim() : "";
                if (slot == "") result = RunInterface(root);
                else
                {
                    if (slot != "A" && slot != "B") throw new IOException("Invalid update selection.");
                    try
                    {
                        var start = new ProcessStartInfo(Path.Combine(store, slot, "Launcher.exe"),
                            "--run-installed") { UseShellExecute = false, WorkingDirectory = root };
                        using (Process child = Process.Start(start))
                        {
                            child.WaitForExit();
                            result = child.ExitCode;
                        }
                        if (result != 0 && result != 42) throw new IOException("The new launcher could not start.");
                    }
                    catch (Exception error)
                    {
                        if (File.ReadAllText(marker).Trim() != slot) throw;
                        File.Delete(marker);
                        MessageBox.Show(error.Message + "\nOpening the original installation.", "Guardian Tales local launcher");
                        result = 42;
                    }
                }
            } while (result == 42);
            return result;
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, "Guardian Tales local launcher");
            return 1;
        }
    }

    private static int RunInterface(string root)
    {
        string runtime = Path.Combine(root, "Application");
        var start = new ProcessStartInfo(Path.Combine(runtime, "pythonw.exe"),
            "-I -B -m guardian_tales.launcher.ui");
        start.WorkingDirectory = root;
        start.UseShellExecute = false;
        start.EnvironmentVariables["PATH"] = Path.Combine(runtime, "openssl") +
            Path.PathSeparator + start.EnvironmentVariables["PATH"];
        start.EnvironmentVariables["OPENSSL_CONF"] = Path.Combine(runtime, "openssl", "openssl.cnf");
        start.EnvironmentVariables["TCL_LIBRARY"] = Path.Combine(runtime, "tcl", "tcl8.6");
        start.EnvironmentVariables["TK_LIBRARY"] = Path.Combine(runtime, "tcl", "tk8.6");
        using (Process child = Process.Start(start))
        {
            child.WaitForExit();
            return child.ExitCode;
        }
    }
}
