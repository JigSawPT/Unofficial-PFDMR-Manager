using System;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace PFDMHeadset {
    // An exception nobody caught (an async void handler, a timer, another thread) used to open the .NET
    // "Unhandled exception" box with a stack trace, or close the Manager without a word. Now it is written to
    // state\crash.log and the person sees one plain sentence, once. Later ones only reach the log.
    internal sealed class CrashGuard {
        internal const string LogName = "crash.log";
        internal const string Message = "Something went wrong inside the Manager. What happened was saved in the Manager's state folder. " +
            "If a headset session was running, press the \"Take back headset control\" button, or close and open the Manager again.";
        readonly string stateFolder;
        readonly Action<string> show;
        int shown;

        internal CrashGuard(string stateFolder, Action<string> show) { this.stateFolder = stateFolder; this.show = show; }

        // Only the interactive Manager installs it; the self-checks, previews and command-line modes never get here.
        // `quiet` (the --test-input runs) keeps the log but shows no box, so a scripted run is never blocked by one.
        internal static void Install(string stateFolder, bool quiet) {
            CrashGuard guard = new CrashGuard(stateFolder, quiet ? (Action<string>)null : delegate(string text) {
                MessageBox.Show(text, "Unofficial PFDMR Manager", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            });
            Application.SetUnhandledExceptionMode(UnhandledExceptionMode.CatchException);
            Application.ThreadException += delegate(object sender, System.Threading.ThreadExceptionEventArgs e) { guard.Handle(e.Exception, "ui thread"); };
            AppDomain.CurrentDomain.UnhandledException += delegate(object sender, UnhandledExceptionEventArgs e) { guard.Handle(e.ExceptionObject as Exception, e.IsTerminating ? "other thread (the Manager closes)" : "other thread"); };
            TaskScheduler.UnobservedTaskException += delegate(object sender, UnobservedTaskExceptionEventArgs e) { e.SetObserved(); guard.Handle(e.Exception, "background task", true); };
        }

        internal void Handle(Exception error, string where) { Handle(error, where, false); }

        internal void Handle(Exception error, string where, bool offThread) {
            try {
                Directory.CreateDirectory(stateFolder);
                string text = DateTime.UtcNow.ToString("o") + " " + where + Environment.NewLine + (error == null ? "(no exception object)" : error.ToString()) + Environment.NewLine + Environment.NewLine;
                File.AppendAllText(Path.Combine(stateFolder, LogName), text, new UTF8Encoding(false));
            } catch (Exception) { }
            if (show == null || System.Threading.Interlocked.Exchange(ref shown, 1) == 1) return;
            if (offThread) {
                System.Threading.Thread t = new System.Threading.Thread(delegate() { try { show(Message); } catch (Exception) { } });
                t.IsBackground = true;
                try { t.SetApartmentState(System.Threading.ApartmentState.STA); } catch (Exception) { }
                t.Start();
                return;
            }
            try { show(Message); } catch (Exception) { }
        }

        internal static bool SelfCheck() {
            string folder = Path.Combine(Path.GetTempPath(), "pfdm-crashguard-" + Guid.NewGuid().ToString("N"));
            try {
                int boxes = 0;
                CrashGuard guard = new CrashGuard(folder, delegate(string text) { if (text == Message) boxes++; });
                guard.Handle(new InvalidOperationException("first"), "ui thread");
                guard.Handle(new FileNotFoundException("second"), "background task");
                CrashGuard quiet = new CrashGuard(folder, null);
                quiet.Handle(null, "other thread");
                string log = File.ReadAllText(Path.Combine(folder, LogName));
                return boxes == 1 && log.Contains("first") && log.Contains("second") && log.Contains("background task") && log.Contains("(no exception object)") && !Message.Contains("Exception");
            } catch (Exception) { return false; }
            finally { try { Directory.Delete(folder, true); } catch (Exception) { } }
        }
    }
}
