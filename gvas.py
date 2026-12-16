"""GVAS (Unreal Engine 5 SaveGame) reader/writer.

Supports the UE5.4+ property tag format (complete type name trees).
Anything that cannot be decoded is kept as raw bytes, so a load/save
round trip without edits reproduces the original file byte for byte.
"""
import struct
import uuid

PT_HAS_ARRAY_INDEX = 0x01
PT_HAS_GUID = 0x02
PT_HAS_EXTENSIONS = 0x04
PT_BINARY = 0x08
PT_BOOL_TRUE = 0x10


class ParseError(Exception):
    pass


class TypeName:
    __slots__ = ("name", "params")

    def __init__(self, name, params=None):
        self.name = name
        self.params = params or []

    def param(self, i=0):
        return self.params[i] if i < len(self.params) else None

    def __repr__(self):
        if not self.params:
            return self.name
        return f"{self.name}({', '.join(map(repr, self.params))})"


class Raw:
    """Undecoded bytes, written back unchanged."""
    __slots__ = ("data",)

    def __init__(self, data):
        self.data = bytes(data)

    def __repr__(self):
        return f"Raw({len(self.data)} bytes)"


class Property:
    __slots__ = ("name", "type", "flags", "array_index", "guid", "extensions", "value")

    def __init__(self, name, type_, flags=0, value=None, array_index=0, guid=None, extensions=b""):
        self.name = name
        self.type = type_
        self.flags = flags
        self.array_index = array_index
        self.guid = guid
        self.extensions = extensions
        self.value = value

    def __repr__(self):
        return f"<{self.name}: {self.type!r} = {self.value!r}>"


class Struct:
    """Tagged-property struct: ordered list of Property."""
    __slots__ = ("props",)

    def __init__(self, props=None):
        self.props = props if props is not None else []

    def get(self, name, default=None):
        for p in self.props:
            if p.name == name:
                return p
        return default

    def __getitem__(self, name):
        p = self.get(name)
        if p is None:
            raise KeyError(name)
        return p.value

    def __setitem__(self, name, value):
        p = self.get(name)
        if p is None:
            raise KeyError(name)
        p.value = value

    def __contains__(self, name):
        return self.get(name) is not None

    def __repr__(self):
        return f"Struct({[p.name for p in self.props]})"


class SaveGameData:
    """GrimSave.SaveGameData: name + class path + nested UObject."""
    __slots__ = ("name", "class_path", "control", "obj", "trailer")

    def __init__(self, name, class_path, control, obj, trailer=b""):
        self.name = name
        self.class_path = class_path
        self.control = control
        self.obj = obj
        self.trailer = trailer


class ItemHandle:
    """GrimVentory.GrimItemInstanceHandle (native).

    Archetype path + asset name + sub path, optional per-instance UObject
    (level, rarity, affixes, ...) and a short tail we keep verbatim.
    """
    __slots__ = ("path", "asset", "sub_path", "control", "data", "tail")

    def __init__(self, path, asset, sub_path, control, data, tail):
        self.path = path
        self.asset = asset
        self.sub_path = sub_path
        self.control = control
        self.data = data      # Struct or None
        self.tail = tail


def read_item_handle(r):
    path, asset, sub_path = r.fstring(), r.fstring(), r.fstring()
    has_data = r.i32()
    if has_data not in (0, 1):
        raise ParseError(f"bad item data flag {has_data}")
    control, data = None, None
    if has_data:
        control = r.u8()
        data = Struct(read_props(r))
    return ItemHandle(path, asset, sub_path, control, data, r.take(r.remaining()))


def write_item_handle(v, w):
    w.fstring(v.path)
    w.fstring(v.asset)
    w.fstring(v.sub_path)
    w.i32(1 if v.data is not None else 0)
    if v.data is not None:
        w.u8(v.control)
        write_props(v.data.props, w)
    w.raw(v.tail)


class Container:
    """Array/Set/Map payload. For Set/Map, `removed` holds the removal list."""
    __slots__ = ("items", "removed")

    def __init__(self, items, removed=None):
        self.items = items
        self.removed = removed if removed is not None else []


class FStr(str):
    """String that remembers whether it was stored as UTF-16."""
    wide = False


# ---------------------------------------------------------------- reader

class Reader:
    def __init__(self, data, pos=0, end=None):
        self.data = data
        self.pos = pos
        self.end = len(data) if end is None else end

    def take(self, n):
        if n < 0 or self.pos + n > self.end:
            raise ParseError(f"read past end at {self.pos:#x} (+{n})")
        b = self.data[self.pos:self.pos + n]
        self.pos += n
        return b

    def unpack(self, fmt):
        size = struct.calcsize(fmt)
        return struct.unpack("<" + fmt, self.take(size))[0]

    def i32(self): return self.unpack("i")
    def u32(self): return self.unpack("I")
    def u8(self): return self.unpack("B")

    def fstring(self):
        n = self.i32()
        if n == 0:
            return None
        if n > 0:
            if n > 1 << 20:
                raise ParseError(f"bad string length {n} at {self.pos:#x}")
            b = self.take(n)
            if b[-1] != 0:
                raise ParseError(f"unterminated string at {self.pos:#x}")
            return FStr(b[:-1].decode("latin-1"))
        n = -n
        if n > 1 << 20:
            raise ParseError(f"bad wide string length {n}")
        b = self.take(n * 2)
        s = FStr(b[:-2].decode("utf-16-le"))
        s.wide = True
        return s

    def remaining(self):
        return self.end - self.pos


class Writer:
    def __init__(self):
        self.parts = []

    def raw(self, b): self.parts.append(bytes(b))
    def pack(self, fmt, v): self.parts.append(struct.pack("<" + fmt, v))
    def i32(self, v): self.pack("i", v)
    def u8(self, v): self.pack("B", v)

    def fstring(self, s):
        if s is None:
            self.i32(0)
            return
        wide = getattr(s, "wide", False) or any(ord(c) > 127 for c in s)
        if wide:
            b = s.encode("utf-16-le") + b"\0\0"
            self.i32(-(len(b) // 2))
        else:
            b = s.encode("latin-1") + b"\0"
            self.i32(len(b))
        self.raw(b)

    def getvalue(self):
        return b"".join(self.parts)


# ---------------------------------------------------------------- natives

SIMPLE = {
    "IntProperty": "i", "Int8Property": "b", "Int16Property": "h", "Int64Property": "q",
    "UInt16Property": "H", "UInt32Property": "I", "UInt64Property": "Q",
    "FloatProperty": "f", "DoubleProperty": "d",
}

# Native-serialized structs with a fixed binary layout.
NATIVE_FIXED = {
    "Vector": "3d", "Vector2D": "2d", "Vector4": "4d", "Rotator": "3d", "Quat": "4d",
    "LinearColor": "4f", "Color": "4B", "IntPoint": "2i", "IntVector": "3i",
    "DateTime": "q", "Timespan": "q", "Box": "6dB", "Box2D": "4dB",
}


def read_native_struct(name, r):
    if name == "Guid":
        return uuid.UUID(bytes_le=r.take(16))
    if name in NATIVE_FIXED:
        fmt = "<" + NATIVE_FIXED[name]
        return list(struct.unpack(fmt, r.take(struct.calcsize(fmt))))
    if name == "GameplayTagContainer":
        return [r.fstring() for _ in range(r.i32())]
    if name in ("SoftObjectPath", "SoftClassPath"):
        return [r.fstring(), r.fstring(), r.fstring()]
    return None


NATIVE_NAMES = set(NATIVE_FIXED) | {"Guid", "GameplayTagContainer", "SoftObjectPath", "SoftClassPath"}


def write_native_struct(name, v, w):
    if name == "Guid":
        w.raw(v.bytes_le)
    elif name in NATIVE_FIXED:
        w.raw(struct.pack("<" + NATIVE_FIXED[name], *v))
    elif name == "GameplayTagContainer":
        w.i32(len(v))
        for t in v:
            w.fstring(t)
    elif name in ("SoftObjectPath", "SoftClassPath"):
        for s in v:
            w.fstring(s)
    else:
        raise ParseError(f"no native writer for {name}")


# ---------------------------------------------------------------- values

def read_typename(r):
    name = r.fstring()
    n = r.i32()
    if n < 0 or n > 16:
        raise ParseError(f"bad type param count {n}")
    return TypeName(name, [read_typename(r) for _ in range(n)])


def write_typename(t, w):
    w.fstring(t.name)
    w.i32(len(t.params))
    for p in t.params:
        write_typename(p, w)


def struct_name(t):
    p = t.param(0)
    return p.name if p else None


def read_props(r):
    props = []
    while True:
        name = r.fstring()
        if name == "None":
            return props
        if name is None:
            raise ParseError(f"null property name at {r.pos:#x}")
        t = read_typename(r)
        size = r.i32()
        flags = r.u8()
        array_index = r.i32() if flags & PT_HAS_ARRAY_INDEX else 0
        guid = r.take(16) if flags & PT_HAS_GUID else None
        ext = b""
        if flags & PT_HAS_EXTENSIONS:
            ef = r.u8()
            ext = bytes([ef])
            if ef & 0x02:  # overridable serialization info
                ext += r.take(2)
            if ef & ~0x02:
                raise ParseError(f"unknown property extension {ef:#x}")
        start = r.pos
        r.take(size)
        sub = Reader(r.data, start, start + size)
        try:
            value = read_tag_value(t, flags, size, sub)
            if sub.remaining() != 0:
                raise ParseError("value not fully consumed")
        except ParseError:
            value = Raw(r.data[start:start + size])
        props.append(Property(name, t, flags, value, array_index, guid, ext))


def write_props(props, w):
    for p in props:
        w.fstring(p.name)
        write_typename(p.type, w)
        vw = Writer()
        if p.type.name != "BoolProperty":
            write_tag_value(p, vw)
        body = vw.getvalue()
        w.i32(len(body))
        w.u8(p.flags)
        if p.flags & PT_HAS_ARRAY_INDEX:
            w.i32(p.array_index)
        if p.flags & PT_HAS_GUID:
            w.raw(p.guid)
        if p.flags & PT_HAS_EXTENSIONS:
            w.raw(p.extensions)
        w.raw(body)
    w.fstring("None")


def read_tag_value(t, flags, size, r):
    n = t.name
    if n == "BoolProperty":
        return bool(flags & PT_BOOL_TRUE)
    if n == "ByteProperty" and size == 1:
        return r.u8()
    if n == "StructProperty":
        sname = struct_name(t)
        if flags & PT_BINARY:
            if sname == "SaveGameData":
                return read_savegamedata(r)
            if sname == "GrimItemInstanceHandle":
                return read_item_handle(r)
            v = read_native_struct(sname, r)
            if v is None:
                raise ParseError(f"unknown native struct {sname}")
            return v
        return Struct(read_props(r))
    return read_value(t, r)


def write_tag_value(p, w):
    t, v = p.type, p.value
    if isinstance(v, Raw):
        w.raw(v.data)
        return
    if t.name == "ByteProperty" and isinstance(v, int):
        w.u8(v)
        return
    if t.name == "StructProperty" and p.flags & PT_BINARY:
        if isinstance(v, SaveGameData):
            write_savegamedata(v, w)
        elif isinstance(v, ItemHandle):
            write_item_handle(v, w)
        else:
            write_native_struct(struct_name(t), v, w)
        return
    write_value(t, v, w)


def read_value(t, r):
    """Value inside a container or a non-binary tag."""
    n = t.name
    if n in SIMPLE:
        return r.unpack(SIMPLE[n])
    if n == "BoolProperty":
        return bool(r.u8())
    if n in ("StrProperty", "NameProperty", "EnumProperty", "ObjectProperty",
             "ClassProperty", "InterfaceProperty"):
        return r.fstring()
    if n == "ByteProperty":
        enum = t.param(0)
        if enum is None or enum.name == "None":
            return r.u8()
        return r.fstring()
    if n in ("SoftObjectProperty", "SoftClassProperty"):
        return [r.fstring(), r.fstring(), r.fstring()]
    if n == "StructProperty":
        sname = struct_name(t)
        if sname == "SaveGameData":
            return read_savegamedata(r)
        if sname in NATIVE_NAMES:
            return read_native_struct(sname, r)
        return Struct(read_props(r))
    if n == "ArrayProperty":
        inner = t.param(0)
        count = r.i32()
        if count < 0:
            raise ParseError("negative array count")
        if inner.name == "ByteProperty" and (inner.param(0) is None or inner.param(0).name == "None"):
            return Container(list(r.take(count)))
        return Container([read_value(inner, r) for _ in range(count)])
    if n == "SetProperty":
        inner = t.param(0)
        removed = [read_value(inner, r) for _ in range(r.i32())]
        items = [read_value(inner, r) for _ in range(r.i32())]
        return Container(items, removed)
    if n == "MapProperty":
        kt, vt = t.param(0), t.param(1)
        removed = [read_value(kt, r) for _ in range(r.i32())]
        count = r.i32()
        items = []
        for _ in range(count):
            k = read_value(kt, r)
            items.append([k, read_value(vt, r)])
        return Container(items, removed)
    raise ParseError(f"unsupported type {n}")


def write_value(t, v, w):
    if isinstance(v, Raw):
        w.raw(v.data)
        return
    n = t.name
    if n in SIMPLE:
        w.pack(SIMPLE[n], v)
    elif n == "BoolProperty":
        w.u8(1 if v else 0)
    elif n in ("StrProperty", "NameProperty", "EnumProperty", "ObjectProperty",
               "ClassProperty", "InterfaceProperty"):
        w.fstring(v)
    elif n == "ByteProperty":
        if isinstance(v, int):
            w.u8(v)
        else:
            w.fstring(v)
    elif n in ("SoftObjectProperty", "SoftClassProperty"):
        for s in v:
            w.fstring(s)
    elif n == "StructProperty":
        sname = struct_name(t)
        if isinstance(v, SaveGameData):
            write_savegamedata(v, w)
        elif isinstance(v, Struct):
            write_props(v.props, w)
        else:
            write_native_struct(sname, v, w)
    elif n == "ArrayProperty":
        inner = t.param(0)
        w.i32(len(v.items))
        if inner.name == "ByteProperty" and all(isinstance(x, int) for x in v.items) \
                and (inner.param(0) is None or inner.param(0).name == "None"):
            w.raw(bytes(v.items))
        else:
            for x in v.items:
                write_value(inner, x, w)
    elif n == "SetProperty":
        inner = t.param(0)
        w.i32(len(v.removed))
        for x in v.removed:
            write_value(inner, x, w)
        w.i32(len(v.items))
        for x in v.items:
            write_value(inner, x, w)
    elif n == "MapProperty":
        kt, vt = t.param(0), t.param(1)
        w.i32(len(v.removed))
        for x in v.removed:
            write_value(kt, x, w)
        w.i32(len(v.items))
        for k, x in v.items:
            write_value(kt, k, w)
            write_value(vt, x, w)
    else:
        raise ParseError(f"cannot write {n}")


def read_savegamedata(r):
    name = r.fstring()
    class_path = r.fstring()
    size = r.i32()
    start = r.pos
    r.take(size)
    sub = Reader(r.data, start, start + size)
    try:
        control = sub.u8()
        obj = Struct(read_props(sub))
        trailer = sub.take(sub.remaining())
    except ParseError:
        return SaveGameData(name, class_path, None, Raw(r.data[start:start + size]))
    return SaveGameData(name, class_path, control, obj, trailer)


def write_savegamedata(v, w):
    w.fstring(v.name)
    w.fstring(v.class_path)
    bw = Writer()
    if isinstance(v.obj, Raw):
        bw.raw(v.obj.data)
    else:
        bw.u8(v.control)
        write_props(v.obj.props, bw)
        bw.raw(v.trailer)
    body = bw.getvalue()
    w.i32(len(body))
    w.raw(body)


# ---------------------------------------------------------------- file

class SaveFile:
    def __init__(self, header, class_name, control, root, trailer):
        self.header = header          # raw header bytes up to the class name
        self.class_name = class_name
        self.control = control
        self.root = root              # Struct
        self.trailer = trailer

    @classmethod
    def parse(cls, data):
        r = Reader(data)
        if r.take(4) != b"GVAS":
            raise ParseError("not a GVAS file")
        save_ver = r.i32()
        r.i32()  # UE4 package version
        ue5 = r.i32() if save_ver >= 3 else 0
        r.take(10)  # engine version major/minor/patch/changelist
        r.fstring()  # branch
        r.i32()  # custom version format
        r.take(r.i32() * 20)
        header = data[:r.pos]
        class_name = r.fstring()
        control = r.u8() if ue5 >= 1011 else None
        root = Struct(read_props(r))
        return cls(header, class_name, control, root, data[r.pos:])

    def serialize(self):
        w = Writer()
        w.raw(self.header)
        w.fstring(self.class_name)
        if self.control is not None:
            w.u8(self.control)
        write_props(self.root.props, w)
        w.raw(self.trailer)
        return w.getvalue()

    @classmethod
    def load(cls, path):
        with open(path, "rb") as f:
            return cls.parse(f.read())


def iter_raw(node, path="root"):
    """Yield (path, Raw) for every undecoded value — used to check coverage."""
    if isinstance(node, Raw):
        yield path, node
    elif isinstance(node, Struct):
        for p in node.props:
            yield from iter_raw(p.value, f"{path}.{p.name}")
    elif isinstance(node, SaveGameData):
        yield from iter_raw(node.obj, f"{path}<{node.name}>")
    elif isinstance(node, ItemHandle):
        if node.data is not None:
            yield from iter_raw(node.data, f"{path}<{node.asset}>")
    elif isinstance(node, Container):
        for i, x in enumerate(node.items):
            yield from iter_raw(x, f"{path}[{i}]")
    elif isinstance(node, list):
        for i, x in enumerate(node):
            yield from iter_raw(x, f"{path}[{i}]")
