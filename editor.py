"""Titan Quest II item editor (tkinter GUI)."""
import copy
import os
import tkinter as tk
import traceback
from tkinter import messagebox, ttk

import tq2save
from loc import AFFIX_CATEGORIES, FIELD_LABELS, LOC
from loc import from_game, to_game
from tq2save import RARITIES, Session, effect_kinds, effect_labels, rarity_ru

# Item fields that have dedicated widgets or must not be touched.
HIDDEN_FIELDS = {"m_Level", "m_DroppedFromChangelist", "m_Seed"}


class AffixPicker(tk.Toplevel):
    def __init__(self, master, library, on_pick):
        super().__init__(master)
        self.title("Добавить аффикс")
        self.geometry("760x480")
        self.library = library
        self.on_pick = on_pick
        self.transient(master)

        self.query = tk.StringVar()
        e = ttk.Entry(self, textvariable=self.query)
        e.pack(fill="x", padx=8, pady=(8, 4))
        e.focus_set()
        self.query.trace_add("write", lambda *_: self.refresh())

        self.lb = tk.Listbox(self, activestyle="none")
        self.lb.pack(fill="both", expand=True, padx=8)
        self.lb.bind("<Double-Button-1>", lambda _: self.pick())

        ttk.Label(self, text="Аффикс копируется с предмета из сейва или из бэкапов редактора (проданные вещи) "
                             "вместе с уровнем и значением; потом их можно поменять.",
                  foreground="#666").pack(fill="x", padx=8, pady=4)
        ttk.Button(self, text="Добавить", command=self.pick).pack(pady=(0, 8))
        self.refresh()

    def refresh(self):
        q = self.query.get().lower()
        self.keys = [k for k in self.library if q in k.lower()]
        self.lb.delete(0, "end")
        for k in self.keys:
            self.lb.insert("end", k)

    def pick(self):
        sel = self.lb.curselection()
        if not sel:
            return
        self.on_pick(copy.deepcopy(self.library[self.keys[sel[0]]]))
        self.destroy()


class Editor(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("TQ2 Item Editor")
        self.geometry("1280x780")
        self.minsize(1000, 600)
        self.session = None
        self.item = None
        self.item_by_iid = {}
        self.field_vars = {}

        self._build_toolbar()
        body = ttk.PanedWindow(self, orient="horizontal")
        body.pack(fill="both", expand=True, padx=6, pady=6)
        body.add(self._build_tree(body), weight=3)
        body.add(self._build_details(body), weight=4)

        self.status = tk.StringVar(value=f"Сейвы: {tq2save.SAVE_DIR}")
        ttk.Label(self, textvariable=self.status, anchor="w", relief="sunken").pack(fill="x", side="bottom")
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.report_callback_exception = self._on_error

        chars = tq2save.list_characters()
        self.char_combo["values"] = [tq2save.character_display(c) for c in chars]
        self.chars = chars
        if chars:
            self.char_combo.current(len(chars) - 1)
            self.load_character()

    # ------------------------------------------------------------ layout

    def _build_toolbar(self):
        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=6, pady=(6, 0))
        ttk.Label(bar, text="Персонаж:").pack(side="left")
        self.char_combo = ttk.Combobox(bar, state="readonly", width=40)
        self.char_combo.pack(side="left", padx=4)
        self.char_combo.bind("<<ComboboxSelected>>", lambda _: self.load_character())
        ttk.Button(bar, text="Перечитать", command=self.load_character).pack(side="left", padx=4)
        self.save_btn = ttk.Button(bar, text="Сохранить в игру", command=self.save)
        self.save_btn.pack(side="right")
        ttk.Label(bar, text="Перед сохранением закройте игру.", foreground="#a33").pack(side="right", padx=8)

    def _build_tree(self, parent):
        frame = ttk.Frame(parent)
        flt = ttk.Frame(frame)
        flt.pack(fill="x", pady=(0, 4))
        ttk.Label(flt, text="Поиск:").pack(side="left")
        self.filter_var = tk.StringVar()
        self.filter_var.trace_add("write", lambda *_: self.refresh_tree())
        ttk.Entry(flt, textvariable=self.filter_var).pack(side="left", fill="x", expand=True, padx=4)

        cols = ("count", "level", "rarity", "affixes")
        self.tree = ttk.Treeview(frame, columns=cols, selectmode="browse")
        self.tree.heading("#0", text="Предмет")
        for c, t, w in (("count", "Кол-во", 80), ("level", "Ур.", 45), ("rarity", "Редкость", 85), ("affixes", "Афф.", 45)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="e" if c != "rarity" else "w", stretch=False)
        self.tree.column("#0", width=330)
        sb = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        self.tree.bind("<<TreeviewSelect>>", lambda _: self.on_select())
        for r in RARITIES:
            self.tree.tag_configure(r, foreground=RARITY_COLORS.get(r, "black"))
        return frame

    def _build_details(self, parent):
        frame = ttk.Frame(parent, padding=(8, 0))
        self.title_var = tk.StringVar(value="Выберите предмет")
        ttk.Label(frame, textvariable=self.title_var, font=("Segoe UI", 13, "bold")).pack(anchor="w")
        self.path_var = tk.StringVar()
        ttk.Label(frame, textvariable=self.path_var, foreground="#666").pack(anchor="w", pady=(0, 6))

        self.form = ttk.LabelFrame(frame, text="Свойства", padding=6)
        self.form.pack(fill="x")

        aff = ttk.LabelFrame(frame, text="Аффиксы", padding=6)
        aff.pack(fill="both", expand=True, pady=6)
        self.aff_tree = ttk.Treeview(aff, columns=("level", "game", "scale"), height=9, selectmode="browse")
        self.aff_tree.heading("#0", text="Аффикс / эффект")
        self.aff_tree.heading("level", text="Уровень")
        self.aff_tree.heading("game", text="В игре")
        self.aff_tree.heading("scale", text="В сейве")
        self.aff_tree.column("#0", width=420)
        self.aff_tree.column("level", width=65, anchor="e")
        self.aff_tree.column("game", width=75, anchor="e")
        self.aff_tree.column("scale", width=85, anchor="e")
        self.aff_tree.pack(fill="both", expand=True)
        self.aff_tree.bind("<<TreeviewSelect>>", lambda _: self.on_affix_select())

        row = ttk.Frame(aff)
        row.pack(fill="x", pady=(6, 0))
        self.aff_edit_label = ttk.Label(row, text="Значение:")
        self.aff_edit_label.pack(side="left")
        self.aff_value = tk.StringVar()
        self.aff_entry = ttk.Entry(row, textvariable=self.aff_value, width=12)
        self.aff_entry.pack(side="left", padx=4)
        self.aff_entry.bind("<Return>", lambda _: self.apply_affix_value())
        ttk.Button(row, text="Задать", command=self.apply_affix_value).pack(side="left")
        ttk.Button(row, text="Удалить аффикс", command=self.remove_affix).pack(side="right")
        self.add_aff_btn = ttk.Button(row, text="Добавить аффикс…", command=self.add_affix)
        self.add_aff_btn.pack(side="right", padx=4)

        act = ttk.LabelFrame(frame, text="Действия", padding=6)
        act.pack(fill="x")
        ttk.Label(act, text="Копировать в:").pack(side="left")
        self.target_combo = ttk.Combobox(act, state="readonly", width=30)
        self.target_combo.pack(side="left", padx=4)
        ttk.Button(act, text="Копировать", command=self.duplicate).pack(side="left")
        ttk.Button(act, text="Удалить предмет", command=self.delete_item).pack(side="right")
        return frame

    # ------------------------------------------------------------ data

    def load_character(self):
        if self.session and self.session.dirty and not messagebox.askyesno(
                "Несохранённые изменения", "Отбросить изменения и перечитать сейв?"):
            return
        idx = self.char_combo.current()
        if idx < 0:
            return
        self.session = Session(self.chars[idx])
        self.target_combo["values"] = [c.label for c in self.session.containers]
        self.item = None
        self.refresh_tree()
        self.show_item(None)
        n = sum(1 for _ in self.session.all_items())
        self.set_status(f"Загружен {self.chars[idx]}: {n} предметов")

    def refresh_tree(self, select=None):
        keep = select or self.item
        self.tree.delete(*self.tree.get_children())
        self.item_by_iid = {}
        if not self.session:
            return
        q = self.filter_var.get().lower().strip()
        sel_iid = None
        for ci, c in enumerate(self.session.containers):
            items = [it for it in c.items() if not q or q in it.name.lower()]
            node = self.tree.insert("", "end", text=f"{c.label}  ({len(c.items())}, ячеек {c.num_slots})",
                                    open=bool(items))
            for it in items:
                aff = it.affixes
                iid = self.tree.insert(node, "end", text=f"[{it.slot}] {it.name}",
                                       values=(f"{it.count:,}".replace(",", " "), it.field("m_Level", ""),
                                               rarity_ru(it.rarity), len(aff) if aff else ""),
                                       tags=(it.rarity or "",))
                self.item_by_iid[iid] = it
                if keep is not None and it.entry is keep.entry:
                    sel_iid = iid
        if sel_iid:
            self.tree.selection_set(sel_iid)
            self.tree.see(sel_iid)
        self.update_title()

    def on_select(self):
        sel = self.tree.selection()
        it = self.item_by_iid.get(sel[0]) if sel else None
        if it is not None and (self.item is None or it.entry is not self.item.entry):
            self.show_item(it)

    def show_item(self, it):
        self.item = it
        for w in self.form.winfo_children():
            w.destroy()
        self.field_vars = {}
        self.aff_tree.delete(*self.aff_tree.get_children())
        if it is None:
            self.title_var.set("Выберите предмет")
            self.path_var.set("")
            return
        h = it.handle
        self.title_var.set(it.name)
        self.path_var.set(f"{it.container.label}, ячейка {it.slot}   ·   {h.asset}")

        rows = [(FIELD_LABELS["count"], "count", it.count)]
        if it.field("m_Level") is not None:
            rows.append((FIELD_LABELS["m_Level"], "m_Level", it.field("m_Level")))
        for i, (label, key, val) in enumerate(rows):
            self._form_entry(i, label, key, val)
        r = len(rows)
        if it.rarity is not None:
            ttk.Label(self.form, text=FIELD_LABELS["rarity"]).grid(row=r, column=0, sticky="w", pady=2)
            var = tk.StringVar(value=rarity_ru(it.rarity))
            cb = ttk.Combobox(self.form, textvariable=var, values=[rarity_ru(x) for x in RARITIES],
                              state="readonly", width=16)
            cb.grid(row=r, column=1, sticky="w", pady=2)
            self.field_vars["rarity"] = var
            r += 1
        for p in it.numeric_fields():
            if p.name in HIDDEN_FIELDS:
                continue
            self._form_entry(r, FIELD_LABELS.get(p.name, p.name.removeprefix("m_")), p.name, p.value)
            r += 1
        ttk.Button(self.form, text="Применить", command=self.apply_fields).grid(row=r, column=1, sticky="w", pady=(6, 0))
        self.form.columnconfigure(2, weight=1)

        self.fill_affixes()
        self.add_aff_btn.state(["!disabled"] if it.affixes is not None else ["disabled"])

    def _form_entry(self, row, label, key, value):
        ttk.Label(self.form, text=label).grid(row=row, column=0, sticky="w", pady=2, padx=(0, 10))
        var = tk.StringVar(value=_fmt(value))
        e = ttk.Entry(self.form, textvariable=var, width=18)
        e.grid(row=row, column=1, sticky="w", pady=2)
        e.bind("<Return>", lambda _: self.apply_fields())
        self.field_vars[key] = var

    def fill_affixes(self, select=None):
        self.aff_tree.delete(*self.aff_tree.get_children())
        self.aff_nodes = {}
        for ai, a in enumerate(self.item.affixes or []):
            cat = str(a["Category"]).split("::")[-1] if "Category" in a else ""
            title = LOC.affix_title(a["pAffix"])
            text = f"{AFFIX_CATEGORIES.get(cat, cat).capitalize()} аффикс" + (f" «{title}»" if title else "")
            iid = self.aff_tree.insert("", "end", text=text, values=(a["Level"], "", ""), open=True)
            self.aff_nodes[iid] = (ai, None)
            labels = effect_labels(a)
            kinds = effect_kinds(a)
            for ei, eff in enumerate(a["AffixEffectInstances"].items):
                cid = self.aff_tree.insert(iid, "end", text=labels[ei],
                                           values=("", _game(kinds[ei], eff["Scale"]), _fmt(eff["Scale"])))
                self.aff_nodes[cid] = (ai, ei)
                if select == (ai, ei):
                    self.aff_tree.selection_set(cid)
            if select == (ai, None):
                self.aff_tree.selection_set(iid)

    def selected_affix(self):
        sel = self.aff_tree.selection()
        return self.aff_nodes.get(sel[0]) if sel else None

    def on_affix_select(self):
        s = self.selected_affix()
        if s is None:
            return
        ai, ei = s
        a = self.item.affixes[ai]
        if ei is None:
            self.aff_edit_label.configure(text="Уровень аффикса:")
            self.aff_value.set(str(a["Level"]))
        else:
            kind = effect_kinds(a)[ei]
            self.aff_edit_label.configure(text="Значение (как в игре, %):" if kind else "Значение (как в игре):")
            self.aff_value.set(_fmt(round(to_game(kind, a["AffixEffectInstances"].items[ei]["Scale"]), 4)))

    # ------------------------------------------------------------ edits

    def apply_fields(self):
        it = self.item
        if it is None:
            return
        try:
            for key, var in self.field_vars.items():
                raw = var.get().strip().replace(" ", "")
                if key == "count":
                    v = int(raw)
                    if v < 1:
                        raise ValueError("Количество должно быть ≥ 1")
                    if v != it.count:
                        it.count = v
                elif key == "rarity":
                    picked = next((x for x in RARITIES if rarity_ru(x).replace(" ", "") == raw), None)
                    if picked and picked != it.rarity:
                        it.rarity = picked
                else:
                    p = it.data.get(key)
                    v = float(raw.replace(",", ".")) if p.type.name in ("FloatProperty", "DoubleProperty") else int(raw)
                    if v != p.value:
                        p.value = v
                        it.container.owner.dirty = True
        except ValueError as e:
            messagebox.showerror("Неверное значение", str(e))
            return
        self.refresh_tree()
        self.set_status(f"Изменено: {it.name}")

    def apply_affix_value(self):
        s = self.selected_affix()
        if s is None:
            return
        ai, ei = s
        a = self.item.affixes[ai]
        try:
            raw = self.aff_value.get().strip().replace(",", ".")
            if ei is None:
                a["Level"] = int(raw)
            else:
                kind = effect_kinds(a)[ei]
                a["AffixEffectInstances"].items[ei]["Scale"] = from_game(kind, float(raw.rstrip("%").strip()))
        except ValueError:
            messagebox.showerror("Неверное значение", "Нужно число")
            return
        self.item.container.owner.dirty = True
        self.fill_affixes(select=s)
        self.update_title()

    def remove_affix(self):
        s = self.selected_affix()
        if s is None:
            return
        a = self.item.affixes[s[0]]
        if str(a["Category"]).endswith("::Base") and not messagebox.askyesno(
                "Базовый аффикс",
                "Это базовый аффикс — основа предмета (тип оружия/брони). Без него игра не может "
                "собрать название и показывает служебную метку вроде #BOW#.\n\nВсё равно удалить?",
                icon="warning"):
            return
        del self.item.affixes[s[0]]
        self.item.container.owner.dirty = True
        self.fill_affixes()
        self.refresh_tree()

    def add_affix(self):
        if self.item is None or self.item.affixes is None:
            return
        lib = self.session.affix_library()

        def pick(affix):
            self.item.affixes.append(affix)
            self.item.container.owner.dirty = True
            self.fill_affixes(select=(len(self.item.affixes) - 1, None))
            self.refresh_tree()

        AffixPicker(self, lib, pick)

    def duplicate(self):
        if self.item is None:
            return
        idx = self.target_combo.current()
        if idx < 0:
            messagebox.showinfo("Копирование", "Выберите, куда копировать")
            return
        target = self.session.containers[idx]
        if target.owner is not self.item.container.owner:
            messagebox.showerror("Копирование", "Между файлами персонажа и каравана копировать нельзя")
            return
        try:
            new = target.add_copy(self.item)
        except ValueError as e:
            messagebox.showerror("Копирование", str(e))
            return
        self.refresh_tree(select=new)
        self.show_item(new)
        self.set_status(f"Скопировано: {new.name} → {target.label}, ячейка {new.slot}")

    def delete_item(self):
        it = self.item
        if it is None or not messagebox.askyesno("Удаление", f"Удалить «{it.name}»?"):
            return
        it.container.remove(it)
        self.show_item(None)
        self.refresh_tree()

    def save(self):
        if not self.session or not self.session.dirty:
            self.set_status("Нет изменений")
            return
        if not messagebox.askyesno("Сохранение", "Игра закрыта? Сейв будет перезаписан (бэкап создаётся автоматически)."):
            return
        backup_dir, written = self.session.save_all()
        self.update_title()
        self.set_status(f"Сохранено: {', '.join(written)}. Бэкап: {backup_dir}")
        messagebox.showinfo("Готово", f"Сохранено.\n\nБэкап оригиналов:\n{backup_dir}")

    # ------------------------------------------------------------ misc

    def update_title(self):
        dirty = self.session is not None and self.session.dirty
        self.title("TQ2 Item Editor" + (" — есть несохранённые изменения" if dirty else ""))

    def set_status(self, text):
        self.status.set(text)

    def on_close(self):
        if self.session and self.session.dirty and not messagebox.askyesno(
                "Выход", "Есть несохранённые изменения. Выйти без сохранения?"):
            return
        self.destroy()

    def _on_error(self, exc, val, tb):
        traceback.print_exception(exc, val, tb)
        messagebox.showerror("Ошибка", f"{exc.__name__}: {val}")


RARITY_COLORS = {
    "Common": "#444444", "Infrequent": "#2e7d32", "Magic": "#1565c0",
    "Rare": "#b8860b", "Epic": "#7b1fa2", "Legendary": "#d84315",
}


def _fmt(v):
    if isinstance(v, float):
        return f"{v:g}"
    return str(v)


def _game(kind, scale):
    """In-game number for the 'В игре' column."""
    v = to_game(kind, scale)
    s = f"{v:.1f}".rstrip("0").rstrip(".")
    return s + " %" if kind else s


if __name__ == "__main__":
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    Editor().mainloop()
