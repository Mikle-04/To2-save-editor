"""Russian names for items, affixes and fields, taken from the game's own
localization CSV (TQ2/Content/Localization/CSVTranslations/ExportForGame)."""
import csv
import os
import re

GAME_DIRS = [
    r"C:\Games\steam\steamapps\common\Titan Quest II",
    r"C:\Program Files (x86)\Steam\steamapps\common\Titan Quest II",
]
CSV_REL = r"TQ2\Content\Localization\CSVTranslations\ExportForGame\TQ2_ru.csv"

FIELD_LABELS = {
    "count": "Количество",
    "m_Level": "Уровень предмета",
    "rarity": "Редкость",
    "m_GoldValue": "Цена (золото)",
    "m_BaseAttackDamage": "Базовый урон",
    "m_AttackDamageVariance": "Разброс урона (0.1 = ±10%)",
    "m_AttackSpeedFactor": "Скорость атаки (множитель)",
    "m_BaseArmor": "Броня",
    "m_GameplayEffectScale": "Сила эффекта предмета",
    "m_NumSocketableStacks": "Уровень вставки (стаки)",
    "m_Agility": "Ловкость (требование)",
    "m_Might": "Сила (требование)",
    "m_Knowledge": "Знание (требование)",
    "m_Vigor": "Выносливость (требование)",
}

RARITY_KEYS = {
    "Common": "rarity_common", "Infrequent": "rarity_infrequent", "Magic": "rarity_magical",
    "Rare": "rarity_rare", "Epic": "rarity_epic", "Legendary": "rarity_legendary",
}

AFFIX_CATEGORIES = {"Random": "случайный", "Implicit": "встроенный", "Base": "базовый", "Fixed": "фиксированный"}

DAMAGE = {
    "pierce": "колющий", "strike": "дробящий", "slash": "режущий", "fire": "огонь",
    "cold": "холод", "lightning": "молния", "poison": "яд", "bleed": "кровотечение",
    "vitality": "жизненная сила", "aether": "эфир",
}

WEAPON_KINDS = {
    "bow": "Лук", "blunt": "Дробящее оружие", "sword": "Меч", "axe": "Топор",
    "spear": "Копьё", "staff": "Посох", "dagger": "Кинжал", "throwing": "Метательное оружие",
    "shield": "Щит", "scepter": "Скипетр", "club": "Дубина", "mace": "Булава",
}
JEWELRY = {"ring": "Кольцо", "neck": "Амулет"}
ARMOR_SLOTS = {"head": "head", "shoulder": "shoulder", "torso": "torso", "arm": "arms", "leg": "legs"}
ARMOR_SLOT_RU = {"head": "Шлем", "shoulder": "Наплечники", "torso": "Доспех", "arms": "Наручи", "legs": "Поножи"}
FACTION_NS = {
    "ichthian": "Items/st_item_faction_ichthian", "centaur": "Items/st_item_faction_centaur",
    "cyclops": "Items/st_item_faction_cyclops", "nemesis": "Items/st_item_faction_nemesis",
}
ARMOR_CLASS_KEY = {"sorcerer": "sorc", "sorc": "sorc", "paladin": "pala", "pala": "pala"}


EFFECT_KEY = re.compile(
    r"(da_[\w+\-]+?)(?:\.\1)?\.m_Levels\.Levels\((\d+)\)\.Levels\.AffixEffects\((\d+)\)\.AffixEffects\.TooltipText$")


def _cores(name):
    """'suffix_1_Unique_HealthRegenPerSecond_High' -> core names to match by."""
    if "/" in name or "." in name:
        return []
    c = re.sub(r"^(?:da_)?(?:prefix|suffix|affix|implicit)_\d+_(?:x\d+_)?", "", name)
    c = re.sub(r"_(?:[+\-]?\d+|High|Low|Medium|org|shipcopy)$", "", c).lstrip("+")
    out = [c]
    if c.lower().startswith("unique_"):
        out.append(c[len("unique_"):])
    return out


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


class Loc:
    def __init__(self):
        self.by_key = {}        # key -> ru (first namespace wins)
        self.by_ns = {}         # (ns, key) -> ru
        self.unique_by_en = {}  # normalized english unique name -> ru
        self.effect_texts = {}  # (affix asset, effect index) -> ru, from per-level keys
        self.by_core = {}       # affix name without prefix/suffix decorations -> tooltip
        self.ok = False
        path = next((os.path.join(d, CSV_REL) for d in GAME_DIRS if os.path.exists(os.path.join(d, CSV_REL))), None)
        if path:
            self._load(path)

    def _load(self, path):
        with open(path, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                ru = r["LocalizedString"] or r["SourceString"]
                if not ru:
                    continue
                ns, key = r["Namespace"], r["Key"]
                self.by_ns[(ns, key)] = ru
                self.by_key.setdefault(key, ru)
                if ns in ("Items/st_item_names_unique", "Items/st_item_pets") and \
                        (key.endswith("_name") or key.endswith("_0name")) and len(_norm(r["SourceString"])) > 3:
                    self.unique_by_en.setdefault(_norm(r["SourceString"]), ru)
                if key.endswith(".TooltipText") and "text_gp" not in ru and "Levels(" not in key:
                    for c in _cores(key[:-len(".TooltipText")]):
                        self.by_core.setdefault(c, ru)
                m = EFFECT_KEY.search(key)
                if m:
                    k = (m.group(1), int(m.group(3)))
                    # Level 0 wording is the generic one; keep the lowest level seen.
                    if k not in self.effect_texts or int(m.group(2)) == 0:
                        self.effect_texts[k] = ru
        self.ok = True

    def get(self, key, ns=None):
        return self.by_ns.get((ns, key)) if ns else self.by_key.get(key)

    # ------------------------------------------------------------ grammar

    @staticmethod
    def _main(text):
        """'Лук<m1/>' -> ('Лук', 'm1')."""
        m = re.search(r"<(m1|f1|n1|n2)/>", text)
        return re.sub(r"<[^>]*>", "", text).strip(), (m.group(1) if m else "m1")

    @staticmethod
    def _adjective(text, gender):
        m = re.search(gender + r'="([^"]*)"', text)
        if m:
            return m.group(1)
        return "" if "text_gp" in text else re.sub(r"<[^>]*>", "", text).strip()

    # ------------------------------------------------------------ items

    def rarity(self, r):
        k = RARITY_KEYS.get(r)
        return self.get(k, "Items/st_item") if k else None

    def item_name(self, asset):
        if not self.ok or not asset:
            return None
        a = asset[3:] if asset.startswith("da_") else asset
        direct = self.get(asset + ".m_Name") or self.get(a)
        if direct:
            return direct
        if a == "item_gold":
            return self.get("gold", "Items/st_item")
        m = re.match(r"item_mat_tier\d+_(.+)$", a)
        if m:
            return self.get(f"item_crafting_material_{m.group(1).replace('_', '')}_name", "Items/st_item")
        if a.startswith("item_"):
            return self.get(a[5:], "Items/st_item")
        m = re.match(r"socket_(charm|relic)_([a-z0-9]+?)(?:\d+)?(?:_(\d+))?$", a)
        if m:
            kind, name, tier = m.group(1), m.group(2), m.group(3) or "01"
            pre = "cha" if kind == "charm" else "rel"
            return self.get(f"{pre}_{name}_name_{tier}") or self.get(f"{pre}_{name}_name_01")
        if a.startswith("potion_"):
            kind = a.split("_")[1]
            v = self.get(f"potion_{kind}_nameMain", "Items/st_item_misc")
            return self._main(v)[0] if v else None
        tail = a.rsplit("_", 1)[-1]
        if "unique" in a or a.startswith("pet_"):
            if a.startswith("armor_"):
                hit = self.get("ar_" + a[len("armor_"):], "Items/st_item_names_unique")
                if hit:
                    return hit
            hit = self.unique_by_en.get(_norm(tail))
            if hit:
                return hit
            for en, ru in self.unique_by_en.items():
                if len(tail) > 5 and (tail in en or en in tail):
                    return ru
        if a.startswith("armor_"):
            return self._armor_name(a)
        if a.startswith("weapon_"):
            return self._weapon_name(a)
        if a.startswith("jewelry_"):
            parts = a.split("_")
            return JEWELRY.get(parts[1])
        return None

    def _armor_name(self, a):
        # armor_<slot>_<faction>_<class>[...]
        parts = a.split("_")
        if len(parts) < 4:
            return None
        slot = ARMOR_SLOTS.get(parts[1])
        faction, cls = parts[2], parts[3]
        cls_key = ARMOR_CLASS_KEY.get(cls, cls)
        main_raw = self.get(f"ar_{cls_key}_nameMain_{slot}", "Items/st_item_common_armor") \
            or self.get(f"ar_{cls}_nameMain_{slot}", "Items/st_item_common_armor")
        main, gender = self._main(main_raw) if main_raw else (ARMOR_SLOT_RU.get(slot, "Броня"), "m1")
        adj_raw = None
        if faction in FACTION_NS:
            adj_raw = self.get(f"ar_{cls_key}_nameAdjective", FACTION_NS[faction])
        adj = self._adjective(adj_raw, gender) if adj_raw else ""
        return cap(f"{adj} {main}".strip())

    def _weapon_name(self, a):
        # weapon_<1h|2h>_<kind>_<normal|heavy>_<damage>_<faction>_<tier>
        parts = a.split("_")
        kind = next((WEAPON_KINDS[p] for p in parts if p in WEAPON_KINDS), "Оружие")
        dmg = next((p for p in parts if any(d in p for d in DAMAGE)), "")
        dmg_ru = ", ".join(DAMAGE[d] for d in dmg.split("-") if d in DAMAGE)
        hands = "двуручный" if "2h" in parts else ("одноручный" if "1h" in parts else "")
        tier = next((p.upper() for p in parts if re.fullmatch(r"t\d", p)), "")
        extra = ", ".join(x for x in (hands, dmg_ru, tier) if x)
        return f"{kind} ({extra})" if extra else kind

    # ------------------------------------------------------------ affixes

    def effect_texts_for(self, affix_path, n_effects, effect_names=()):
        """Per-effect tooltip templates (with {Value}) for an affix; None where unknown."""
        out = self._affix_texts(affix_path, n_effects)
        for i, en in enumerate(effect_names):
            if i < n_effects and not out[i] and en:
                n = re.sub(r"^bp_(?:test_)?ge_", "", en)
                n = n[:-2] if n.endswith("_C") else n
                cores = _cores(n)
                out[i] = next((self.by_core[c] for c in cores if c in self.by_core), None) \
                    or next((MANUAL[c] for c in cores if c in MANUAL), None)
            if i < n_effects and out[i] and not re.search("[а-яА-Я]", out[i]):
                core = re.sub(r"^affix_", "", affix_path.rsplit(".", 1)[-1][3:])
                out[i] = MANUAL_STAT.get(core, out[i])
        return out

    def _affix_texts(self, affix_path, n_effects):
        out = [None] * n_effects
        if not self.ok or not affix_path:
            return out
        full = affix_path.rsplit(".", 1)[-1]
        short = full[3:] if full.startswith("da_") else full
        for i in range(n_effects):
            out[i] = self.effect_texts.get((full, i))
        if all(out):
            return out
        t = self.get(short + ".TooltipText")
        if not t or "text_gp" in t:
            t = next((self.by_core[c] for c in _cores(short) if c in self.by_core), None)
        if t and "text_gp" not in t:
            lines = re.split(r"\\r\\n|\r\n|\n", t)
            lines = [x for x in lines if x.strip()]
            if len(lines) == n_effects:
                return [o or l for o, l in zip(out, lines)]
            if n_effects == 1:
                return [out[0] or t]
        if n_effects == 1 and not out[0]:
            m = re.match(r"affix_(?!1_)(.+)$", short)
            if m:
                out[0] = self.get(m.group(1), "st_stat_collection")
        return out

    def affix_title(self, affix_path):
        name = affix_path.rsplit(".", 1)[-1]
        if name.startswith("da_"):
            name = name[3:]
        t = self.get(name + ".TitleText")
        if not t:
            return None
        if "text_gp" in t:
            return self._adjective(t, "m1")
        return re.sub(r"<[^>]*>", "", t).strip()

    @staticmethod
    def render(text, value):
        """Substitute {Value} the way the game's text formatter does and strip markup.

        fmt(perc1) shows a multiplier as (x - 1) * 100 %, fmt(perc0) a fraction as
        x * 100 %, max_frac=N limits decimals (checked against in-game tooltips).
        """
        def num(v, fmt):
            v = to_game(value_kind_of(fmt), v)
            m = re.search(r"max_frac=(\d)", fmt)
            if m:
                s = f"{v:.{int(m.group(1))}f}"
                s = s.rstrip("0").rstrip(".") if "." in s else s
            else:
                s = f"{v:.0f}" if abs(v - round(v)) < 1e-6 or abs(v) >= 100 else f"{v:.1f}"
            if s in ("-0", ""):
                s = "0"
            return ("+" + s) if "sign" in fmt and v >= 0 else s

        def plural(m):
            forms = dict(x.split("=", 1) for x in m.group(1).split(",") if "=" in x)
            if value is None or abs(value - round(value)) > 1e-6:
                return forms.get("other", "")
            n = abs(int(round(value)))
            if n % 10 == 1 and n % 100 != 11:
                key = "one"
            elif 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
                key = "few"
            else:
                key = "many"
            return forms.get(key, forms.get("other", ""))

        def repl(m):
            fmt = m.group(2) or ""
            if value is None:
                return ""
            s = num(value, fmt)
            return s + "%" if "perc" in fmt else s

        out = re.sub(r"\{\w+\}\|plural\(([^)]*)\)", plural, text)
        out = re.sub(r"\{(\w+)\}(?:\|fmt\(([^)]*)\))?", repl, out)
        out = re.sub(r"<[^>]*>", "", out)
        out = out.replace("\\r\\n", " ").replace("\r\n", " ").replace("\n", " ").replace("\u00a0", " ")
        out = re.sub(r"\+\+", "+", out)
        out = re.sub(r"^\s*[+%]+\s*", "", out) if value is None else out
        out = re.sub(r"\s{2,}", " ", out).strip()
        return out[:1].upper() + out[1:]


def value_kind_of(fmt):
    """'perc0' / 'perc1' / 'perc100' from a fmt(...) argument list, else None."""
    m = re.search(r"perc(100|0|1)\b", fmt or "")
    return "perc" + m.group(1) if m else None


def value_kind(template):
    """How the {Value} of a tooltip template maps to the stored Scale."""
    if not template:
        return None
    m = re.search(r"\{Value\}\|fmt\(([^)]*)\)", template, re.I)
    return value_kind_of(m.group(1)) if m else None


def to_game(kind, v):
    """Stored Scale -> number shown in the game."""
    if kind == "perc1":
        return (v - 1.0) * 100.0
    if kind == "perc0":
        return v * 100.0
    return v


def from_game(kind, x):
    """Number as shown in the game -> stored Scale."""
    if kind == "perc1":
        return 1.0 + x / 100.0
    if kind == "perc0":
        return x / 100.0
    return x


# Effects the game's ru CSV has no text for (own wording).
MANUAL = {
    "implicit_armor_dodgeCDR": "{Value}|fmt(sign=true)% к скорости перезарядки уклонения",
    "FlatCritChance": "{Value}|fmt(sign=true)% к вероятности критического удара",
    "EnergyRegenPerSecond": "Восстановление энергии: {Value}|fmt(sign=true) ед. в секунду",
    "PerStunChance": "{Value}|fmt(sign=true)% к вероятности оглушения",
    "Energy": "{Value}|fmt(sign=true) ед. энергии",
}
# Stat texts with an English-only entry in the ru CSV; formats copied from the source string.
MANUAL_STAT = {
    "AddAllResistances": "{Value}|fmt(sign,perc0,max_frac=0) ко всем видам сопротивляемости",
    "AddSkillProjectileDamage": "{Value}|fmt(sign,max_frac=0) к урону умений со снарядами",
    "IncreasedProjectileSpeed": "+{Value}|fmt(perc1,max_frac=0) к скорости снарядов",
}


def cap(s):
    return s[:1].upper() + s[1:] if s else s


LOC = Loc()
