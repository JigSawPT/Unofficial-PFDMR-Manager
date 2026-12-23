"""Command line (pfdm.ps1 mirror, pfdm.ps1 control): is the warning "The last session did not finish" still on?

Prints one JSON line: {"unfinished": true|false, "message": the sentence to refuse with}.
It only reads the state folder; it changes nothing on this PC or on the headset."""
import json

import reset_control


def main():
    message = reset_control.leftover_warning(reset_control.STATE)
    print(json.dumps({'unfinished': message is not None, 'message': message}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
