class AddNoteRequest:
    def __init__(self, note=None, deck_id=None):
        self.note, self.deck_id = note, deck_id
