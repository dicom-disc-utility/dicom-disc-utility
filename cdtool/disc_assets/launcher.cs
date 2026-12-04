// "START - View images.exe" - the one thing a person double-clicks on a patient disc.
// It starts the viewer carried in the VIEWER folder and hands it the patient folders on the disc.
// Built with the C# compiler that ships with Windows (.NET Framework 4):
//   csc /nologo /target:winexe /optimize+ /win32icon:view.ico /out:launcher.exe
//       /r:System.Windows.Forms.dll /r:System.Drawing.dll launcher.cs
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Text;
using System.Windows.Forms;

static class Launcher
{
    [STAThread]
    static void Main()
    {
        Application.EnableVisualStyles();
        string here = AppDomain.CurrentDomain.BaseDirectory;
        string viewer = Path.Combine(here, "VIEWER", "Weasis.exe");
        if (!File.Exists(viewer))
        {
            MessageBox.Show("The viewer is not on this disc.\n\nOpen the file DICOMDIR with any DICOM viewer.",
                            "View images", MessageBoxButtons.OK, MessageBoxIcon.Information);
            return;
        }
        var args = new StringBuilder("$dicom:get");
        foreach (string dir in Directory.GetDirectories(here, "PT*"))
            args.Append(" -l ").Append(dir.Replace('\\', '/'));

        Process started;
        try
        {
            started = Process.Start(new ProcessStartInfo(viewer, "\"" + args + "\"") { UseShellExecute = false, WorkingDirectory = here });
        }
        catch (Exception e)
        {
            MessageBox.Show("The viewer could not be started.\n\n" + e.Message, "View images", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return;
        }

        // Starting from a disc is slow: say so until the viewer's own window appears.
        var box = new Form
        {
            Text = "View images", FormBorderStyle = FormBorderStyle.FixedDialog, StartPosition = FormStartPosition.CenterScreen,
            ClientSize = new Size(440, 120), MaximizeBox = false, MinimizeBox = false, TopMost = true, ShowInTaskbar = true,
            Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath)
        };
        box.Controls.Add(new Label
        {
            Text = "Starting the image viewer...\n\nFrom a disc this can take a minute. Please wait.",
            Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleCenter, Font = new Font("Segoe UI", 11f)
        });
        DateTime begun = DateTime.Now;
        var tick = new Timer { Interval = 700 };
        tick.Tick += delegate
        {
            bool up = false;
            foreach (Process p in Process.GetProcessesByName("Weasis"))
                if (p.MainWindowHandle != IntPtr.Zero && p.MainWindowTitle.Length > 0) up = true;
            if (up || (DateTime.Now - begun).TotalSeconds > 150) box.Close();
        };
        tick.Start();
        Application.Run(box);
    }
}
