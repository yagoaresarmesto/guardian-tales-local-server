// SPDX-License-Identifier: Apache-2.0
using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class WindowsLauncher
{
    [STAThread]
    private static void Main()
    {
        try
        {
            string root = AppDomain.CurrentDomain.BaseDirectory;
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
                if (child.ExitCode != 0)
                    MessageBox.Show("The launcher could not start. Extract the complete Windows ZIP into a writable folder.",
                        "Guardian Tales local launcher");
            }
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, "Guardian Tales local launcher");
        }
    }
}
