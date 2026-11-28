"""Objects that imitate the PowerFactory API, for tests without a licence."""


class Obj:
    """PF object: loc_name + GetAttribute/SetAttribute (+ GetClassName if
    `cls` is given)."""

    def __init__(self, name, cls=None, **attrs):
        self.loc_name = name
        self._cls = cls
        self._attrs = attrs

    def GetClassName(self):
        return self._cls

    def GetAttribute(self, name):
        if name not in self._attrs:
            raise AttributeError(name)
        return self._attrs[name]

    def SetAttribute(self, name, value):
        self._attrs[name] = value


def cub(terminal):
    """Cubicle connected to `terminal`."""
    return Obj("cub", cterm=terminal)


class App:
    """PF application with objects grouped by class (ElmTerm=[...], ...)."""

    def __init__(self, **by_class):
        self._objs = by_class
        self.ldf = Obj("ldf")
        self.ldf.Execute = lambda: 0

    def GetCalcRelevantObjects(self, pattern):
        return self._objs.get(pattern.split(".")[1], [])

    def GetFromStudyCase(self, cls):
        return self.ldf
