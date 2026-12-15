"""Fake main window: progress (with Esc after N updates), task manager, add-on config."""


class _Progress:
    def __init__(self):
        self.cancel_after = None
        self.updates = []

    def want_cancel(self):
        return self.cancel_after is not None and len(self.updates) > self.cancel_after

    def update(self, **kwargs):
        self.updates.append(kwargs)


class _TaskManager:
    def run_on_main(self, func):
        func()


class _AddonManager:
    def __init__(self):
        self.stored = None

    def getConfig(self, module):
        return self.stored

    def writeConfig(self, module, config):
        self.stored = config


class _MainWindow:
    def __init__(self):
        self.progress = _Progress()
        self.taskman = _TaskManager()
        self.addonManager = _AddonManager()
        self.col = None


mw = _MainWindow()
