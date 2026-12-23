"""Deletes the API keys the app saved in Windows Credential Manager. The uninstaller runs it
(installer/steno-dictation.iss, DeleteKeys) when the person says to delete everything:
``python -m steno_dictation.forget_keys``. Prints nothing; exit code 0 = none left, 1 = some may
be, and the uninstaller then says how to remove them by hand."""

import sys

from steno_dictation import credentials


def main() -> int:
    return 0 if credentials.forget_all() else 1


if __name__ == "__main__":
    sys.exit(main())
