"""Small collaborators for controller tests; no desktop imports."""


class Artwork:
    def __init__(self):
        self.generation = 0

    def request(self, uri, callback, *, reject_digest=None):
        self.generation += 1
        if uri:
            self._start(self.generation, uri, callback)
        return self.generation

    def _start(self, generation, uri, callback):
        pass

    def _deliver(self, generation, result, callback):
        # Intentionally forward obsolete results to exercise the controller.
        callback(generation, result)

    def shutdown(self):
        pass


class Media:
    def __init__(self, **callbacks):
        self.callbacks = callbacks

    def start(self):
        pass

    def shutdown(self):
        pass
