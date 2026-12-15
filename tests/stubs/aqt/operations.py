"""Background operations run at once, on the calling thread, against mw.col."""
from aqt import mw


class QueryOp:
    def __init__(self, parent=None, op=None, success=None):
        self.op, self.on_success = op, success

    def with_progress(self, label=None):
        return self

    def run_in_background(self):
        self.on_success(self.op(mw.col))


class CollectionOp:
    def __init__(self, parent=None, op=None):
        self.op, self.on_success = op, (lambda changes: None)

    def success(self, on_success):
        self.on_success = on_success
        return self

    def run_in_background(self):
        self.on_success(self.op(mw.col))
