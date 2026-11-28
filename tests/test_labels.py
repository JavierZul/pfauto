"""Labels of single-line diagrams (pfauto.diagram.labels), without PF."""

from pfauto.diagram import labels
from tests.fake_pf import Obj


class Node(Obj):
    """Obj with children (GetContents by 'Name.Class' or '*.Class'), AddCopy and Delete."""

    def __init__(self, name, cls, children=(), **attrs):
        super().__init__(name, cls, **attrs)
        self.children = list(children)
        self.parent = None
        for h in self.children:
            h.parent = self

    def GetContents(self, pattern, recursive=0):
        name, cls = pattern.split(".")
        out = []
        for h in self.children:
            if h.GetClassName() == cls and name in ("*", h.loc_name):
                out.append(h)
            if recursive and isinstance(h, Node):
                out += h.GetContents(pattern, 1)
        return out

    def AddCopy(self, other):
        copy = Node(other.loc_name, other.GetClassName(), **dict(other._attrs))
        copy.parent = self
        self.children.append(copy)
        return copy

    def Delete(self):
        self.parent.children.remove(self)


def label(symbol, chars):
    return Node(f"Label{symbol}", "SetVitxt", chars=chars, rotate=1.57, center_x=-1.3125,
                center_y=0.0)


class FakeApp:
    def __init__(self):
        self.symbols = {"d_lin": Node("d_lin", "IntSym", [label("d_lin", 9), Node(
                            "ResElmLne1d_lin", "SetVitxt", chars=6, center_x=0.0, center_y=0.0)]),
                        "d_load": Node("d_load", "IntSym", [])}

    def GetGlobalLibrary(self):
        return self

    def GetParent(self):          # database root
        return self

    def SearchObject(self, path):
        return self.symbols.get(path.rsplit("\\", 1)[1].split(".")[0])


def diagram():
    line_without = Node("G1", "IntGrf", pDataObj=Obj("OHL132 NorthGen-Central 1"), sSymNam="d_lin")
    line_with = Node("G2", "IntGrf", [label("d_lin", 9)],
                     pDataObj=Obj("CAB132 South-Central"), sSymNam="d_lin")
    short = Node("G3", "IntGrf", pDataObj=Obj("OHL132 A"), sSymNam="d_lin")
    wide = Node("G4", "IntGrf", [label("d_lin", 30)], pDataObj=Obj("OHL132 B-C"), sSymNam="d_lin")
    load = Node("G5", "IntGrf", pDataObj=Obj("LoadInd Center"), sSymNam="d_load")
    return Node("Diagram A1", "IntGrfnet", [line_without, line_with, short, wide, load])


def test_preview_changes_nothing():
    net = diagram()
    rows = labels.fit_diagram(FakeApp(), net, apply=False)
    assert [(f["graphic"], f["chars_before"], f["chars_after"], f["created"]) for f in rows] == [
        ("G1", 9, 25, True), ("G2", 9, 20, False)]
    assert net.GetContents("*.IntGrf")[0].GetContents("*.SetVitxt") == []
    assert net.GetContents("*.IntGrf")[1].GetContents("*.SetVitxt")[0].GetAttribute("chars") == 9


def test_apply_copies_the_default_label_or_widens_the_local_one():
    app, net = FakeApp(), diagram()
    labels.fit_diagram(app, net, apply=True)
    g1, g2, g3, g4, _ = net.GetContents("*.IntGrf")
    new = g1.GetContents("Labeld_lin.SetVitxt")[0]
    assert new.GetAttribute("chars") == 25 and new.GetAttribute("rotate") == 1.57
    assert app.symbols["d_lin"].children[0].GetAttribute("chars") == 9   # the symbol is unchanged
    assert g2.GetContents("Labeld_lin.SetVitxt")[0].GetAttribute("chars") == 20
    assert g3.GetContents("*.SetVitxt") == []                          # it fits: nothing created
    assert g4.GetContents("*.SetVitxt")[0].GetAttribute("chars") == 30  # never shortened


def test_restore_undoes(tmp_path):
    app, net = FakeApp(), diagram()
    rows = labels.fit_diagram(app, net, apply=True)
    path = tmp_path / "labels.csv"
    labels.save(rows, path)
    assert labels.restore({"Diagram A1": net}, path) == 2
    g1, g2 = net.GetContents("*.IntGrf")[:2]
    assert g1.GetContents("*.SetVitxt") == []
    assert g2.GetContents("*.SetVitxt")[0].GetAttribute("chars") == 9


def _grf(name, obj, x, children=(), sym="d_lin"):
    return Node(name, "IntGrf", list(children), pDataObj=Obj(obj), sSymNam=sym,
                rCenterX=x, rCenterY=10.0, iRot=0, rSizeX=1.0)


def _lbl(name, **kw):
    base = dict(chars=9, center_x=-1.3125, center_y=0.0, rotate=1.57, do_rot=3, iKeepPos=1,
                iBoxRefPt=7, iParRefPt=0, iHorAlignPar=1, iVerAlignPar=1, iOrient=1, iLines=1,
                vlpos=0, anr=0)
    base.update(kw)
    return Node(name, "SetVitxt", **base)


def test_copy_labels_between_diagrams(tmp_path):
    app = FakeApp()
    for a in labels.COPY_ATTRS:     # the symbol has every attribute
        app.symbols["d_lin"].children[0]._attrs.setdefault(a, _lbl("x")._attrs[a])
    source = Node("A1", "IntGrfnet", [
        _grf("o1", "L1", 1.0, [_lbl("Labeld_lin", chars=20, center_x=5.0)]),
        _grf("o2", "L2", 2.0),                                   # uses the symbol's
        _grf("o3", "L3", 3.0, [_lbl("Labeld_lin", center_y=2.0)])])
    target = Node("A1 copy", "IntGrfnet", [
        _grf("d1", "L1", 1.0),                                   # created
        _grf("d2", "L2", 2.0, [_lbl("Labeld_lin", center_x=9.0)]),  # back to the symbol's
        _grf("d3", "L3", 99.0)])                                 # other position: untouched
    rows, warnings = labels.copy_labels(app, source, target, apply=True)
    d1, d2, d3 = target.GetContents("*.IntGrf")
    t1 = d1.GetContents("Labeld_lin.SetVitxt")[0]
    assert (t1.GetAttribute("chars"), t1.GetAttribute("center_x")) == (20, 5.0)
    assert d2.GetContents("Labeld_lin.SetVitxt")[0].GetAttribute("center_x") == -1.3125
    assert d3.GetContents("*.SetVitxt") == [] and "L3" in warnings[0]
    path = tmp_path / "copy.csv"
    labels.save(rows, path, labels.COPY_FIELDS)
    assert labels.restore_copy(target, path) == 2
    assert d1.GetContents("*.SetVitxt") == []
    assert d2.GetContents("Labeld_lin.SetVitxt")[0].GetAttribute("center_x") == 9.0
