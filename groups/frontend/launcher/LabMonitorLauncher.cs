// Lightweight Windows launcher for the local LabMonitor frontend gateway.
// Compiled by scripts/build_exe.ps1 with the .NET Framework C# compiler.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Text;
using System.Threading;
using System.Windows.Forms;

namespace LabMonitor
{
    internal static class Program
    {
        private const string DefaultPort = "8770";

        [STAThread]
        private static int Main(string[] args)
        {
            bool noBrowser = Environment.GetEnvironmentVariable("LAB_MONITOR_NO_BROWSER") == "1";
            foreach (string arg in args)
            {
                if (String.Equals(arg, "--no-browser", StringComparison.OrdinalIgnoreCase)) noBrowser = true;
            }

            try
            {
                string root = FindProjectRoot();
                if (root == null)
                {
                    Fail("找不到前端源码目录。\n\n请将 LabMonitor.exe 放在项目文件夹根目录，并保留 groups\\frontend 目录。");
                    return 2;
                }
                string port = Environment.GetEnvironmentVariable("LAB_MONITOR_PORT");
                if (String.IsNullOrWhiteSpace(port)) port = DefaultPort;
                string url = "http://127.0.0.1:" + port;

                if (IsGatewayHealthy(url))
                {
                    OpenBrowser(url, noBrowser);
                    return 0;
                }

                string python = FindCompatiblePython(root);
                if (python == null)
                {
                    Fail("未找到兼容的 Python 运行环境。\n\n需要 Python 3.11+、scikit-learn 1.9.1、numpy 与 joblib。\n"
                        + "可使用现有 conda 环境（含 scikit-learn 1.9.1），或通过环境变量 LAB_MONITOR_PYTHON 指定 python.exe。");
                    return 2;
                }

                string dataDir = ResolveDataDir();
                Directory.CreateDirectory(dataDir);
                string bootLog = Path.Combine(dataDir, "gateway_boot.log");
                StartGatewayHidden(root, python, port, dataDir, bootLog);

                if (!WaitForGateway(url, 45))
                {
                    string tail = ReadTail(bootLog, 2200);
                    Fail("未能启动本机监测服务。\n\n请检查端口 " + port + " 是否被其他程序占用，以及 Python 环境是否包含 scikit-learn 1.9.1。\n\n启动日志尾部：\n" + tail);
                    return 2;
                }
                OpenBrowser(url, noBrowser);
                return 0;
            }
            catch (Exception ex)
            {
                Fail("启动 LabMonitor 时出现错误：\n" + ex.Message);
                return 2;
            }
        }

        private static string FindProjectRoot()
        {
            List<string> candidates = new List<string>();
            string envRoot = Environment.GetEnvironmentVariable("LAB_MONITOR_ROOT");
            if (!String.IsNullOrWhiteSpace(envRoot)) candidates.Add(envRoot);
            string baseDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
            candidates.Add(baseDir);
            try
            {
                DirectoryInfo parent = Directory.GetParent(baseDir);
                if (parent != null) candidates.Add(parent.FullName);
            }
            catch { }

            foreach (string candidate in candidates)
            {
                try
                {
                    string main = Path.Combine(candidate, "groups", "frontend", "src", "frontend", "__main__.py");
                    if (File.Exists(main)) return Path.GetFullPath(candidate);
                }
                catch { }
            }
            return null;
        }

        private static string FindCompatiblePython(string root)
        {
            List<string> candidates = new List<string>();
            HashSet<string> seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            AddCandidate(candidates, seen, Environment.GetEnvironmentVariable("LAB_MONITOR_PYTHON"));
            AddCandidate(candidates, seen, Path.Combine(root, "runtime", "python.exe"));
            AddCandidate(candidates, seen, Path.Combine(root, "python", "python.exe"));
            AddCandidate(candidates, seen, Path.Combine(root, "groups", "frontend", "runtime", "python.exe"));

            string condaPrefix = Environment.GetEnvironmentVariable("CONDA_PREFIX");
            if (!String.IsNullOrWhiteSpace(condaPrefix))
            {
                AddCandidate(candidates, seen, Path.Combine(condaPrefix, "python.exe"));
            }
            string userProfile = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            string programData = Environment.GetEnvironmentVariable("ProgramData");
            string[] homes = new string[] { userProfile, localAppData, programData };
            foreach (string home in homes)
            {
                if (String.IsNullOrWhiteSpace(home)) continue;
                AddCandidate(candidates, seen, Path.Combine(home, "miniconda3", "python.exe"));
                AddCandidate(candidates, seen, Path.Combine(home, "anaconda3", "python.exe"));
                AddCandidate(candidates, seen, Path.Combine(home, "Miniconda3", "python.exe"));
                AddCandidate(candidates, seen, Path.Combine(home, "Anaconda3", "python.exe"));
            }

            string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? "";
            foreach (string directory in pathEnv.Split(';'))
            {
                if (String.IsNullOrWhiteSpace(directory)) continue;
                try
                {
                    AddCandidate(candidates, seen, Path.Combine(directory.Trim(), "python.exe"));
                    AddCandidate(candidates, seen, Path.Combine(directory.Trim(), "python3.exe"));
                }
                catch { }
            }
            try
            {
                string wherePath = Path.Combine(root, "groups", "frontend", "launcher", "python_path.txt");
                if (File.Exists(wherePath))
                {
                    AddCandidate(candidates, seen, File.ReadAllText(wherePath, Encoding.UTF8).Trim());
                }
            }
            catch { }

            foreach (string candidate in candidates)
            {
                if (ProbePython(candidate)) return candidate;
            }
            return null;
        }

        private static void AddCandidate(List<string> candidates, HashSet<string> seen, string path)
        {
            if (String.IsNullOrWhiteSpace(path)) return;
            try
            {
                string full = Path.GetFullPath(path.Trim().Trim('"'));
                if (!File.Exists(full)) return;
                if (seen.Add(full)) candidates.Add(full);
            }
            catch { }
        }

        private static bool ProbePython(string executable)
        {
            try
            {
                ProcessStartInfo info = new ProcessStartInfo();
                info.FileName = executable;
                info.Arguments = "-X utf8 -c \"import sys; assert sys.version_info >= (3, 11); import sklearn, numpy, joblib; assert sklearn.__version__ == '1.9.1'\"";
                info.UseShellExecute = false;
                info.CreateNoWindow = true;
                info.WindowStyle = ProcessWindowStyle.Hidden;
                info.RedirectStandardOutput = true;
                info.RedirectStandardError = true;
                using (Process probe = Process.Start(info))
                {
                    if (probe == null) return false;
                    // Drain both pipes so the child cannot block on a full buffer.
                    probe.StandardOutput.ReadToEndAsync();
                    probe.StandardError.ReadToEndAsync();
                    if (!probe.WaitForExit(20000))
                    {
                        try { probe.Kill(); } catch { }
                        return false;
                    }
                    return probe.ExitCode == 0;
                }
            }
            catch { return false; }
        }

        private static string ResolveDataDir()
        {
            string overrideDir = Environment.GetEnvironmentVariable("LAB_MONITOR_HOME");
            if (!String.IsNullOrWhiteSpace(overrideDir)) return Path.GetFullPath(overrideDir);
            string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            return Path.Combine(local, "LabMonitorData", "frontend");
        }

        private static string QuoteCmd(string value)
        {
            return "\"" + value.Replace("\"", "\"\"") + "\"";
        }

        private static void StartGatewayHidden(string root, string python, string port, string dataDir, string bootLog)
        {
            string inner = QuoteCmd(python) + " -X utf8 -m frontend --port " + port
                + " > " + QuoteCmd(bootLog) + " 2>&1";
            ProcessStartInfo info = new ProcessStartInfo();
            info.FileName = "cmd.exe";
            info.Arguments = "/d /s /c " + QuoteCmd(inner);
            info.WorkingDirectory = root;
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            info.WindowStyle = ProcessWindowStyle.Hidden;
            string sourceRoot = Path.Combine(root, "groups", "frontend", "src");
            string existing = Environment.GetEnvironmentVariable("PYTHONPATH") ?? "";
            info.EnvironmentVariables["PYTHONPATH"] = sourceRoot + (existing.Length > 0 ? ";" + existing : "");
            info.EnvironmentVariables["PYTHONUTF8"] = "1";
            info.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            Process.Start(info);
        }

        private static bool WaitForGateway(string url, int seconds)
        {
            Stopwatch watch = Stopwatch.StartNew();
            while (watch.Elapsed.TotalSeconds < seconds)
            {
                if (IsGatewayHealthy(url)) return true;
                Thread.Sleep(250);
            }
            return false;
        }

        private static bool IsGatewayHealthy(string baseUrl)
        {
            try
            {
                HttpWebRequest request = (HttpWebRequest)WebRequest.Create(baseUrl + "/api/health");
                request.Method = "GET";
                request.Proxy = null;
                request.Timeout = 900;
                request.ReadWriteTimeout = 900;
                request.KeepAlive = false;
                using (HttpWebResponse response = (HttpWebResponse)request.GetResponse())
                {
                    if ((int)response.StatusCode != 200) return false;
                    using (Stream stream = response.GetResponseStream())
                    using (StreamReader reader = new StreamReader(stream, Encoding.UTF8))
                    {
                        string body = reader.ReadToEnd();
                        return body.IndexOf("lab-monitor-frontend", StringComparison.OrdinalIgnoreCase) >= 0;
                    }
                }
            }
            catch { return false; }
        }

        private static string ReadTail(string path, int limit)
        {
            try
            {
                string text = File.ReadAllText(path, Encoding.UTF8);
                if (text.Length <= limit) return text;
                return text.Substring(text.Length - limit);
            }
            catch { return "(暂无启动日志)"; }
        }

        private static void OpenBrowser(string url, bool noBrowser)
        {
            if (noBrowser) return;
            ProcessStartInfo info = new ProcessStartInfo();
            info.FileName = url;
            info.UseShellExecute = true;
            Process.Start(info);
        }

        private static void Fail(string message)
        {
            MessageBox.Show(message, "衡析 · LabMonitor", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }
}
