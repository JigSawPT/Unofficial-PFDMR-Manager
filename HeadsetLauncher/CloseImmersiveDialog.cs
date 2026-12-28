// The headset runs one immersive app at a time: opening a second one makes its Home ask «Quit the app and continue?»
// inside the headset, where nobody may see it and it can stay waiting. The Manager asks on this PC first;
// only a yes closes the open app and opens the new one.
using System.Drawing;
using System.Windows.Forms;

namespace PFDMHeadset
{
    internal sealed class CloseImmersiveDialog : PFDMHeadset.Shown.Form
    {
        internal static string Question(string openApp, string newApp)
        {
            return openApp + " is open in the headset, which runs one immersive app at a time. Close it and open " + newApp + "?";
        }

        internal static string ControllersQuestion(string app)
        {
            return app + " needs controllers. Open it with virtual controllers, worked from this PC's mouse and keyboard, or switch the headset's controllers on first.";
        }

        internal CloseImmersiveDialog(string openApp, string newApp) : this("One immersive app at a time", Question(openApp, newApp), "Close and open") { }

        // No "Open anyway" (the headset then asks for its controllers and the app does not open).
        internal const string VirtualControllers = "Open with virtual controllers", ControllersOn = "My controllers are on";

        internal CloseImmersiveDialog(string title, string text, string yesText) : this(title, text, yesText, null) { }

        // With secondText, a third answer: Yes, No (secondText) or Cancel.
        internal CloseImmersiveDialog(string title, string text, string yesText, string secondText)
        {
            Text = title;
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(secondText == null ? 560 : 700, 170);
            FormBorderStyle = FormBorderStyle.FixedDialog;
            StartPosition = FormStartPosition.CenterParent;
            Theme.Minimizable(this); MaximizeBox = false; ShowInTaskbar = false;
            Theme.Window(this);
            TableLayoutPanel table = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 2, Padding = new Padding(20, 16, 20, 14) };
            table.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            table.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            table.RowStyles.Add(new RowStyle(SizeType.Absolute, 48));
            Controls.Add(table);
            table.Controls.Add(new Label { Name = "closeImmersiveText", Dock = DockStyle.Fill, Text = text, UseMnemonic = false }, 0, 0);
            Button yes = new Button { Name = "closeImmersiveYes", Text = yesText, DialogResult = DialogResult.Yes, Size = new Size(secondText == null ? 190 : 250, 38), Margin = new Padding(8, 4, 0, 0) };
            Button no = new Button { Name = "closeImmersiveNo", Text = "Cancel", DialogResult = DialogResult.Cancel, Size = new Size(130, 38), Margin = new Padding(8, 4, 0, 0) };
            FlowLayoutPanel buttons = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.RightToLeft, Margin = new Padding(0) };
            buttons.Controls.Add(no);
            if (secondText != null)
                buttons.Controls.Add(new Button { Name = "closeImmersiveSecond", Text = secondText, DialogResult = DialogResult.No, Size = new Size(200, 38), Margin = new Padding(8, 4, 0, 0) });
            buttons.Controls.Add(yes);
            table.Controls.Add(buttons, 0, 1);
            AcceptButton = yes; CancelButton = no;
            Theme.Apply(this, yes);
            HoverHelp.Apply(this);
        }
    }
}
