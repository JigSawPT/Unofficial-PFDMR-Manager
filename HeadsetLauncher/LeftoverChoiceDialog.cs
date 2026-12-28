// The last session ended before it could put the headset back (Windows shut down,
// the Manager closed by force). When the Manager opens it asks how to put the headset back: as it was before that
// session, without waking it, or the way Take back headset control does. Closing the box keeps the warning in the
// main window, where Take back headset control still works.
// The same box is shown when the person starts a session while the warning is still
// on, with a third choice, Start anyway, that goes on as before. Closing the box starts nothing.
using System;
using System.Drawing;
using System.Windows.Forms;

namespace PFDMHeadset
{
    internal sealed class LeftoverChoiceDialog : PFDMHeadset.Shown.Form
    {
        internal const string Title = "The last session did not finish";
        internal const string Body = "The last session ended before it could put the headset back, for example because Windows was shut down. " +
            "Some of its settings may still be on the headset, such as hand tracking switched off.\r\n\r\n" +
            "Keep the headset connected and choose how to put it back.";
        internal const string BodyStarting = "The last session ended before it could put the headset back, for example because Windows was shut down. " +
            "Some of its settings may still be on the headset, such as hand tracking switched off.\r\n\r\n" +
            "Keep the headset connected and choose how to put it back, or start anyway.";

        // starting: the box was opened by a start the person asked for; it then has Start anyway as a third choice.
        internal LeftoverChoiceDialog(bool starting = false)
        {
            Text = Title;
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(starting ? 700 : 620, 250);
            FormBorderStyle = FormBorderStyle.FixedDialog;
            StartPosition = FormStartPosition.CenterParent;
            MinimizeBox = false; MaximizeBox = false; ShowInTaskbar = false;
            Theme.Window(this);
            TableLayoutPanel table = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 2, Padding = new Padding(20, 16, 20, 14) };
            table.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            table.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            // The third action wraps below the other two at large text sizes.
            table.RowStyles.Add(new RowStyle(SizeType.Absolute, starting ? 94 : 48));
            Controls.Add(table);
            table.Controls.Add(new Label { Name = "leftoverText", Dock = DockStyle.Fill, Text = starting ? BodyStarting : Body }, 0, 0);
            Button quiet = new Button { Name = "leftoverQuiet", Text = "Put back as it was", DialogResult = DialogResult.Yes, Size = new Size(230, 38), Margin = new Padding(8, 4, 0, 0) };
            Button takeBack = new Button { Name = "leftoverTakeBack", Text = "Take back headset control", DialogResult = DialogResult.No, Size = new Size(250, 38), Margin = new Padding(8, 4, 0, 0) };
            // The box is shown without ShowDialog (the main window stays usable), and a button's DialogResult closes only a
            // modal form: each button closes it itself (otherwise the box stayed open).
            quiet.Click += delegate { DialogResult = DialogResult.Yes; Close(); };
            takeBack.Click += delegate { DialogResult = DialogResult.No; Close(); };
            FlowLayoutPanel buttons = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.RightToLeft, Margin = new Padding(0) };
            buttons.Controls.Add(takeBack); buttons.Controls.Add(quiet);
            if (starting)
            {
                Button anyway = new Button { Name = "leftoverStartAnyway", Text = "Start anyway", DialogResult = DialogResult.Ignore, Size = new Size(150, 38), Margin = new Padding(8, 4, 0, 0) };
                anyway.Click += delegate { DialogResult = DialogResult.Ignore; Close(); };
                buttons.Controls.Add(anyway);
            }
            table.Controls.Add(buttons, 0, 1);
            Theme.Apply(this, quiet);
            HoverHelp.Apply(this);
        }
    }
}
