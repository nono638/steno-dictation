"""Qt 6 (PySide6, LGPL) desktop GUI: dockable panes over the job service.

``state.AppState`` holds the job and run; ``panes/`` holds the panes (each registers itself);
``app.MainWindow`` lays them out. Long work runs in a separate process via
``steno_dictation.service.JobService``, so the window stays responsive and Stop is instant.
"""
