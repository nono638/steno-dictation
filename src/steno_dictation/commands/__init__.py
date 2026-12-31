"""The ``steno`` commands, by what they're for. Each module has ``add(sub)``, which adds its
commands to the parser; ``cli.main`` calls them all.

- ``pipeline``: the whole thing in one command, from options (``make``) or a job file
  (``batch``), and every ``settings``
- ``steps``: one step at a time, on a script file (``take``) or finished recordings (``check``,
  ``pictures``, ``video``, ``mp3``, ``youtube``)
- ``practice``: ``grade`` and ``progress``
- ``library``: what's been made (``list``), and ``ideas``
- ``setup``: what's installed, and installing it

Modules import what they need inside each command, so ``steno --help`` stays quick.
"""
