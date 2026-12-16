"""Titan Quest II save model on top of gvas: characters, containers, items."""
import copy
import glob
import json
import os
import re
import shutil
import time
import uuid
import zlib

import gvas
from gvas import Container, ItemHandle, SaveFile, Struct
import loc
from loc import LOC

SAVE_DIR = os.path.expandvars(r"%LOCALAPPDATA%\TQ2\Saved\SaveGames")
CROSS_FILE = "PublicCrossCharacterSaveData.sav"
# JSON marker with a CRC32 per save file; a mismatching .sav is treated as
# corrupted and the game silently loads the .bak instead.
MARKER_FILE = "Saving.sav"

RARITIES = ["Common", "Infrequent", "Magic", "Rare", "Epic", "Legendary"]
RARITY_ENUM = "EGrimItemRarity::"
RARITY_TAG = "GrimVentory.ItemRarity."

GRID_WIDTH = 16

INVENTORY_LABELS = {
    0: "Инвентарь",
    2: "Валюта",
    4: "Талисманы и реликвии",
    5: "Питомец",
}


def list_characters(save_dir=SAVE_DIR):
    out = []
    for p in sorted(glob.glob(os.path.join(save_dir, "*_Data_Player.sav"))):
        base = os.path.basename(p)[:-len("_Data_Player.sav")]
        out.append(base)
    return out


def character_display(base):
    name, _, stamp = base.partition("_")
    return f"{name}  ({stamp})" if stamp else name


def pretty_asset(asset):
    s = asset or "?"
    for pre in ("da_", "bp_ge_affix_1_", "bp_ge_"):
        if s.startswith(pre):
            s = s[len(pre):]
    return s


def pretty_affix(path):
    """'/Game/.../Prefixes/da_prefix_1_StrikeDmg.da_prefix_1_StrikeDmg' -> 'prefix: StrikeDmg'."""
    if not path or path == "None":
        return "?"
    name = path.rsplit(".", 1)[-1]
    for kind in ("prefix", "suffix"):
        tag = f"da_{kind}_"
        if name.startswith(tag):
            rest = name[len(tag):]
            rest = rest.split("_", 1)[1] if rest[:1].isdigit() and "_" in rest else rest
            return f"{kind}: {rest}"
    return pretty_asset(name)


def pretty_effect(soft):
    if not soft or not soft[1]:
        return "?"
    n = soft[1]
    if n.endswith("_C"):
        n = n[:-2]
    return pretty_asset(n)


def item_name(asset):
    return LOC.item_name(asset) or pretty_asset(asset)


def rarity_ru(rarity):
    return LOC.rarity(rarity) or rarity or ""


def effect_templates(affix):
    effs = affix["AffixEffectInstances"].items
    return LOC.effect_texts_for(affix["pAffix"], len(effs),
                                [e["pSoftGameplayEffect"][1] if e["pSoftGameplayEffect"] else None for e in effs])


def effect_kinds(affix):
    """Per effect: how Scale maps to the in-game number ('perc0', 'perc1', ... or None)."""
    return [loc.value_kind(t) for t in effect_templates(affix)]


def effect_labels(affix):
    """Russian text per effect of an affix instance (falls back to the effect id)."""
    effs = affix["AffixEffectInstances"].items
    return [LOC.render(t, e["Scale"]) if t else pretty_effect(e["pSoftGameplayEffect"])
            for e, t in zip(effs, effect_templates(affix))]


def affix_label(affix):
    labels = effect_labels(affix)
    text = "; ".join(labels) if labels else pretty_affix(affix["pAffix"])
    return text


# ---------------------------------------------------------------- model

class Item:
    """One occupied slot: container + slot key + GrimItemSlot struct."""

    def __init__(self, container, entry):
        self.container = container
        self.entry = entry  # [slot, Struct(ItemHandle, Num)]

    @property
    def slot(self):
        return self.entry[0]

    @property
    def slot_struct(self):
        return self.entry[1]

    @property
    def handle(self) -> ItemHandle:
        return self.slot_struct["ItemHandle"]

    @property
    def data(self):
        return self.handle.data

    @property
    def name(self):
        return item_name(self.handle.asset)

    def field(self, name, default=None):
        if self.data is None or name not in self.data:
            return default
        return self.data[name]

    def set_field(self, name, value):
        self.data[name] = value
        self.container.owner.dirty = True

    @property
    def count(self):
        return self.slot_struct["Num"]

    @count.setter
    def count(self, v):
        self.slot_struct["Num"] = int(v)
        self.container.owner.dirty = True

    @property
    def rarity(self):
        r = self.field("m_Rarity")
        return r[len(RARITY_ENUM):] if r and r.startswith(RARITY_ENUM) else r

    @rarity.setter
    def rarity(self, value):
        old = self.rarity
        self.set_field("m_Rarity", RARITY_ENUM + value)
        for tags_name in ("m_CombinedTags", "m_GenerationTags"):
            tags = self.field(tags_name)
            if isinstance(tags, list):
                for i, t in enumerate(tags):
                    if t == RARITY_TAG + str(old):
                        tags[i] = gvas.FStr(RARITY_TAG + value)

    @property
    def affixes(self):
        a = self.field("m_Affixes")
        return a.items if isinstance(a, Container) else None

    def numeric_fields(self):
        """Editable scalar fields of the item instance (besides the dedicated ones)."""
        out = []
        if self.data is None:
            return out
        for p in self.data.props:
            if p.type.name in gvas.SIMPLE and not isinstance(p.value, gvas.Raw):
                out.append(p)
        return out


class ItemContainer:
    def __init__(self, owner, prop, label):
        self.owner = owner      # LoadedFile
        self.prop = prop        # Property holding GrimItemContainerSaveData
        self.label = label

    @property
    def struct(self) -> Struct:
        return self.prop.value

    @property
    def num_slots(self):
        return self.struct["NumSlots"] if "NumSlots" in self.struct else 0

    @property
    def map(self):
        p = self.struct.get("ItemsBySlot")
        return p.value if p is not None else None

    def items(self):
        m = self.map
        return [Item(self, e) for e in m.items] if m is not None else []

    def _footprint(self, item_asset):
        if self.num_slots < GRID_WIDTH * 2 or self.num_slots % GRID_WIDTH:
            return 1, 1
        # Real sizes live in game data; assume the biggest common footprint
        # unless it is a socketable (observed 2x2) so copies never overlap.
        if item_asset and "socket" in item_asset:
            return 2, 2
        return 2, 4

    def free_slot(self, asset):
        n = self.num_slots
        used = {e[0] for e in (self.map.items if self.map is not None else [])}
        fw, fh = self._footprint(asset)
        if (fw, fh) == (1, 1) and (n < GRID_WIDTH * 2 or n % GRID_WIDTH):
            for s in range(n):
                if s not in used:
                    return s
            return None
        rows = n // GRID_WIDTH
        occ = set()
        for e in self.map.items if self.map is not None else []:
            w, h = self._footprint(e[1]["ItemHandle"].asset)
            r0, c0 = divmod(e[0], GRID_WIDTH)
            for r in range(r0, r0 + h):
                for c in range(c0, c0 + w):
                    occ.add((r, c))
        for r0 in range(rows - fh + 1):
            for c0 in range(GRID_WIDTH - fw + 1):
                if all((r, c) not in occ for r in range(r0, r0 + fh) for c in range(c0, c0 + fw)):
                    return r0 * GRID_WIDTH + c0
        return None

    def ensure_map(self, template_item):
        """Empty containers have no ItemsBySlot property; create it from a template."""
        if self.map is not None:
            return self.map
        src = template_item.container.struct.get("ItemsBySlot")
        prop = copy.deepcopy(src)
        prop.value = Container([], [])
        self.struct.props.insert(0, prop)
        return prop.value

    def add_copy(self, item, slot=None):
        if slot is None:
            slot = self.free_slot(item.handle.asset)
        if slot is None:
            raise ValueError(f"В «{self.label}» нет свободного места")
        m = self.ensure_map(item)
        new_slot = copy.deepcopy(item.slot_struct)
        h = new_slot["ItemHandle"]
        if h.data is not None and "m_InstanceGuid" in h.data:
            h.data["m_InstanceGuid"] = uuid.uuid4()
        entry = [slot, new_slot]
        m.items.append(entry)
        m.items.sort(key=lambda e: e[0])
        self.owner.dirty = True
        return Item(self, entry)

    def remove(self, item):
        self.map.items.remove(item.entry)
        self.owner.dirty = True


class LoadedFile:
    def __init__(self, path):
        self.path = path
        with open(path, "rb") as f:
            self.original = f.read()
        self.save = SaveFile.parse(self.original)
        if self.save.serialize() != self.original:
            raise gvas.ParseError(f"{os.path.basename(path)}: round trip mismatch, refusing to edit")
        self.dirty = False

    def data_objects(self):
        p = self.save.root.get("m_SerializedSaveGameData")
        if p is None:
            return []
        return [(e.name, e.obj) for e in p.value["DataArray"].items if isinstance(e.obj, Struct)]

    def write(self, backup_dir):
        os.makedirs(backup_dir, exist_ok=True)
        shutil.copy2(self.path, os.path.join(backup_dir, os.path.basename(self.path)))
        data = self.save.serialize()
        SaveFile.parse(data)  # sanity check before touching the real file
        tmp = self.path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, self.path)
        self.original = data
        self.dirty = False
        return zlib.crc32(data)


def _crc_table_deprecated():
    """FCrc::CRCTable_DEPRECATED: MSB-first table for polynomial 0x04C11DB7."""
    table = []
    for i in range(256):
        c = i << 24
        for _ in range(8):
            c = ((c << 1) ^ 0x04C11DB7) if c & 0x80000000 else (c << 1)
        table.append(c & 0xFFFFFFFF)
    return table


_STRIHASH_TABLE = _crc_table_deprecated()
_M32 = 0xFFFFFFFF


def strihash(s):
    """FCrc::Strihash_DEPRECATED, i.e. GetTypeHash(FString) (ASCII upper-cased)."""
    h = 0
    for ch in s:
        c = ord(ch)
        if 0x61 <= c <= 0x7A:
            c -= 0x20
        h = (h >> 8) ^ _STRIHASH_TABLE[(h ^ (c & 0xFF)) & 0xFF]
        h = (h >> 8) ^ _STRIHASH_TABLE[(h ^ (c >> 8)) & 0xFF]
    return h & _M32


def hash_combine(a, c):
    """Unreal HashCombine (Bob Jenkins mix)."""
    b = 0x9E3779B9
    a = (a - c) & _M32; a ^= c >> 13
    b = (b - c - a) & _M32; b ^= (a << 8) & _M32
    c = (c - a - b) & _M32; c ^= b >> 13
    a = (a - b - c) & _M32; a ^= c >> 12
    b = (b - c - a) & _M32; b ^= (a << 16) & _M32
    c = (c - a - b) & _M32; c ^= b >> 5
    a = (a - b - c) & _M32; a ^= c >> 3
    b = (b - c - a) & _M32; b ^= (a << 10) & _M32
    c = (c - a - b) & _M32; c ^= b >> 15
    return c


def marker_checksum(marker):
    """Self-checksum of Saving.sav (reversed from TQ2-Win64-Shipping.exe)."""
    h = marker["Version"]
    for name, e in marker["SavedFiles"].items():
        h = hash_combine(h, strihash(name))
        h = hash_combine(h, e["BackupFileChecksum"])
        h = hash_combine(h, e["NewFileChecksum"])
        if marker["Version"] >= 2:
            h = hash_combine(h, int(e["HasBackup"]))
            h = hash_combine(h, int(e["HasNewFile"]))
    return h


def update_marker_checksum(save_dir, file_base, crc):
    """Set NewFileChecksum for one save file in Saving.sav and re-sign the marker,
    keeping the rest of the text verbatim."""
    path = os.path.join(save_dir, MARKER_FILE)
    with open(path, "rb") as f:
        text = f.read().decode("utf-8")
    pattern = re.compile(r'("' + re.escape(file_base) + r'"\s*:\s*\{[^}]*?"NewFileChecksum"\s*:\s*)(\d+)')
    text, n = pattern.subn(lambda m: m.group(1) + str(crc), text, count=1)
    if n != 1:
        raise ValueError(f"В {MARKER_FILE} нет записи для {file_base}")
    marker = json.loads(text[text.index("{"):])
    text, n = re.subn(r'("Checksum"\s*:\s*)(\d+)(\s*\}\s*)$', lambda m: m.group(1) + str(marker_checksum(marker)) + m.group(3),
                      text, count=1)
    if n != 1:
        raise ValueError(f"В {MARKER_FILE} нет поля Checksum")
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(text.encode("utf-8"))
    os.replace(tmp, path)


class Session:
    def __init__(self, base, save_dir=SAVE_DIR):
        self.base = base
        self.save_dir = save_dir
        self.player = LoadedFile(os.path.join(save_dir, base + "_Data_Player.sav"))
        cross = os.path.join(save_dir, CROSS_FILE)
        self.cross = LoadedFile(cross) if os.path.exists(cross) else None
        self.containers = self._collect()

    def _collect(self):
        out = []
        for name, obj in self.player.data_objects():
            if name != "PlayerState":
                continue
            for p in obj.props:
                if p.name == "m_Equipment":
                    out.append(ItemContainer(self.player, p, "Экипировка"))
                elif p.name == "m_Inventories" and isinstance(p.value, Struct):
                    idx = p.array_index
                    label = INVENTORY_LABELS.get(idx, f"Сумка {idx}")
                    out.append(ItemContainer(self.player, p, f"{label} [{idx}]"))
        if self.cross is not None:
            for name, obj in self.cross.data_objects():
                p = obj.get("m_SharedCurrenciesInventory")
                if p is not None and isinstance(p.value, Struct):
                    out.append(ItemContainer(self.cross, p, f"Караван: валюта ({name.split('_')[-1]})"))
        return out

    @property
    def dirty(self):
        return any(f.dirty for f in self.files())

    def files(self):
        return [f for f in (self.player, self.cross) if f is not None]

    def all_items(self):
        for c in self.containers:
            yield from c.items()

    def backup_dir(self):
        return os.path.join(os.path.dirname(self.save_dir), "EditorBackups")

    def affix_library(self, include_backups=True):
        """Every distinct affix found on any item, keyed by display text.

        Editor backups of this character are scanned too, so affixes of items
        that were sold or replaced since stay available.
        """
        lib, seen = {}, set()

        def add(items, suffix=""):
            for it in items:
                for a in it.affixes or []:
                    ident = (a["pAffix"], a["Level"], tuple(e["Scale"] for e in a["AffixEffectInstances"].items))
                    if ident in seen:
                        continue
                    seen.add(ident)
                    lib[f"{affix_label(a)}   [ур. {a['Level']}]  — с предмета «{it.name}»{suffix}"] = a

        add(self.all_items())
        if include_backups:
            name = self.base + "_Data_Player.sav"
            for path in sorted(glob.glob(os.path.join(self.backup_dir(), "*", name)), reverse=True):
                try:
                    old = LoadedFile(path)
                except Exception:
                    continue
                add((Item(ItemContainer(old, p, ""), e)
                     for kind, obj in old.data_objects() if kind == "PlayerState"
                     for p in obj.props
                     if p.name in ("m_Inventories", "m_Equipment") and isinstance(p.value, Struct)
                     and "ItemsBySlot" in p.value
                     for e in p.value["ItemsBySlot"].items),
                    "  (из бэкапа)")
        return dict(sorted(lib.items(), key=lambda kv: kv[0].lower()))

    def save_all(self):
        stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
        # Outside SaveGames so Steam Cloud does not pick the copies up.
        backup_dir = os.path.join(os.path.dirname(self.save_dir), "EditorBackups", stamp)
        marker = os.path.join(self.save_dir, MARKER_FILE)
        os.makedirs(backup_dir, exist_ok=True)
        if os.path.exists(marker):
            shutil.copy2(marker, os.path.join(backup_dir, MARKER_FILE))
        written = []
        for f in self.files():
            if f.dirty:
                crc = f.write(backup_dir)
                if os.path.exists(marker):
                    update_marker_checksum(self.save_dir, os.path.basename(f.path)[:-len(".sav")], crc)
                written.append(os.path.basename(f.path))
        return backup_dir, written
