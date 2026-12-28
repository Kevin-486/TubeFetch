using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;

[assembly: AssemblyTitle("TubeFetch")]
[assembly: AssemblyDescription("TubeFetch 视频下载器")]
[assembly: AssemblyProduct("TubeFetch")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: AssemblyFileVersion("1.0.0.0")]

namespace TubeFetch
{
    internal static class Program
    {
        [STAThread]
        private static int Main(string[] args)
        {
            string baseDir = AppDomain.CurrentDomain.BaseDirectory;
            string pythonw = Path.Combine(baseDir, @"runtime\python\pythonw.exe");
            string app = Path.Combine(baseDir, "app.py");

            if (!File.Exists(pythonw) || !File.Exists(app))
            {
                MessageBox.Show(
                    "TubeFetch 运行时文件不完整。\r\n\r\n请确认以下文件存在：\r\n" +
                    pythonw + "\r\n" + app + "\r\n\r\n请将整个 TubeFetch 文件夹完整解压或复制后再运行。",
                    "TubeFetch", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }

            try
            {
                ProcessStartInfo psi = new ProcessStartInfo();
                psi.FileName = pythonw;
                psi.Arguments = "\"" + app + "\"";
                psi.WorkingDirectory = baseDir;
                psi.UseShellExecute = false;
                psi.CreateNoWindow = true;
                Process.Start(psi);
                return 0;
            }
            catch (Exception ex)
            {
                MessageBox.Show(
                    "无法启动 TubeFetch：\r\n" + ex.Message + "\r\n\r\n可尝试运行 TubeFetch-debug.cmd 查看具体错误。",
                    "TubeFetch", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }
        }
    }
}
