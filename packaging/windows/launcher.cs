using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;

[assembly: AssemblyTitle("Livestream Workbench")]
[assembly: AssemblyDescription("直播运营工作台")]
[assembly: AssemblyProduct("Livestream Workbench")]
[assembly: AssemblyVersion("1.0.0.0")]

internal static class Launcher
{
    private static int Main(string[] args)
    {
        bool headless = args.Length == 1 && args[0] == "--no-browser";
        if (args.Length > 0 && !headless)
        {
            Console.Error.WriteLine("Livestream-Workbench.exe [--no-browser]");
            return 2;
        }

        string runtime = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "runtime");
        string python = Path.Combine(runtime, "python.exe");
        // The child shares our console and handles Ctrl+C in its server loop.
        Console.CancelKeyPress += delegate(object sender, ConsoleCancelEventArgs e) { e.Cancel = true; };
        int result = 1;
        try
        {
            if (!File.Exists(Path.Combine(runtime, "workbench", "__main__.py")) || !File.Exists(python))
                throw new FileNotFoundException("请先把整个 ZIP 解压到同一个文件夹。");
            using (Process process = Process.Start(new ProcessStartInfo
            {
                FileName = python,
                WorkingDirectory = runtime,
                UseShellExecute = false,
                Arguments = "-I -B -X utf8 -m workbench" + (headless ? " --no-browser" : "")
            }))
            {
                process.WaitForExit();
                result = process.ExitCode;
            }
        }
        catch (Exception error)
        {
            Console.Error.WriteLine(error.Message);
        }
        if (result != 0 && !headless && !Console.IsInputRedirected)
        {
            Console.Error.WriteLine("启动失败。请查看上方提示，按回车键退出。");
            Console.ReadLine();
        }
        return result;
    }
}
