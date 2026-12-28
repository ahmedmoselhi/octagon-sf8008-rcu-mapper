# -*- coding: utf-8 -*-
"""RedFlag Araclar - Define ekran menusu (framebuffer + kumanda)."""
import json
import os
import signal
import sys
import textwrap
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rfekl import core  # noqa: E402
from rfekl import dil  # noqa: E402
from rfekl.dil import T  # noqa: E402
from rfekl.ui_fb import FrameBuffer, Font, Icons, Remote  # noqa: E402

STATE = "/tmp/rfekl-menu.json"
BACKUP = "/tmp/rfekl-fb.bak"

# Renkler
BG = (16, 20, 28)
PANEL = (26, 32, 44)
SEL = (44, 86, 150)
TXT = (235, 238, 243)
DIM = (150, 160, 175)
ACC = (230, 60, 60)
OKC = (70, 180, 100)
KEYC = {"red": (210, 50, 50), "green": (50, 160, 70), "yellow": (220, 180, 40), "blue": (50, 100, 210)}
TYPE_TR = {"app": "Uygulama", "action": "İşlem", "service": "Servis", "menu": "Araç seti"}


# ---------------------------------------------------------------------------
# Donma / geri alma (bianbiang)
# ---------------------------------------------------------------------------

def firmware_pids():
    out = []
    for n in os.listdir("/proc"):
        if not n.isdigit():
            continue
        try:
            with open("/proc/%s/comm" % n) as f:
                if f.read().strip() == "bianbiang":
                    out.append(int(n))
        except OSError:
            pass
    return out


def freeze(fb):
    if os.environ.get("RFEKL_NO_FREEZE"):
        return
    pids = firmware_pids()
    fb.backup(BACKUP)
    with open(STATE + ".tmp", "w") as f:
        json.dump({"menu_pid": os.getpid(), "firmware": pids, "backup": BACKUP}, f)
    os.replace(STATE + ".tmp", STATE)
    for p in pids:
        try:
            os.kill(p, signal.SIGSTOP)
        except OSError:
            pass


def thaw(fb=None):
    """Menu kapanirken ya da cokerse (daemon cagirir) ekrani ve bianbiang'i geri getirir."""
    try:
        with open(STATE) as f:
            st = json.load(f)
    except (OSError, ValueError):
        return False
    own = fb is None
    try:
        if fb is None:
            fb = FrameBuffer()
        fb.restore(st.get("backup") or BACKUP)
    except Exception:
        pass
    finally:
        if own and fb is not None:
            fb.close()
    for p in st.get("firmware", []):
        try:
            os.kill(int(p), signal.SIGCONT)
        except OSError:
            pass
    for path in (STATE, BACKUP):
        try:
            os.unlink(path)
        except OSError:
            pass
    return True


# ---------------------------------------------------------------------------
# Test icin betikli kumanda
# ---------------------------------------------------------------------------

class ScriptedRemote(object):
    def __init__(self, keys, shots):
        self.keys = [k for k in keys.split(",") if k]
        self.shots = shots
        self.n = 0
        self.ui = None

    def read(self, timeout=None):
        if self.shots and self.ui is not None:
            self.ui.fb.flush()
            os.replace(self.ui.fb.sim, "%s-%02d.raw" % (self.shots, self.n))
            self.n += 1
        if not self.keys:
            return "exit"
        return self.keys.pop(0)

    def grab(self, on):
        pass

    def drain(self):
        pass

    def close(self):
        pass


# ---------------------------------------------------------------------------
# Arayuz
# ---------------------------------------------------------------------------

class UI(object):
    def __init__(self, fb, remote):
        self.fb, self.rc = fb, remote
        self.font = Font()
        try:
            self.icons = Icons(os.path.join(core.data_dir(), "onbellek", "simge"))
        except Exception:
            self.icons = Icons()
        big = fb.h >= 1000
        self.s = fb.h / 720.0
        self.f_title, self.f_name, self.f_text, self.f_small = (40, 32, 26, 26) if big else (32, 26, 22, 22)
        self.m = int(40 * self.s)

    def S(self, v):
        return int(v * self.s)

    # temel cizimler
    def circle(self, cx, cy, r, rgb):
        for dy in range(-r, r + 1):
            dx = int((r * r - dy * dy) ** 0.5)
            self.fb.fill(cx - dx, cy + dy, 2 * dx + 1, 1, rgb)

    def rrect(self, x, y, w, h, r, rgb):
        """Yuvarlak koseli dolu dikdortgen."""
        r = max(0, min(r, w // 2, h // 2))
        self.fb.fill(x, y + r, w, h - 2 * r, rgb)
        for i in range(r):
            dy = r - i - 0.5
            dx = r - int(round((r * r - dy * dy) ** 0.5))
            self.fb.fill(x + dx, y + i, w - 2 * dx, 1, rgb)
            self.fb.fill(x + dx, y + h - 1 - i, w - 2 * dx, 1, rgb)

    def text(self, x, y, t, size, fg=TXT, bg=BG, bold=False, maxw=None):
        return self.font.draw(self.fb, x, y, t, size, fg, bg, bold, maxw)

    def header(self, title, sub=""):
        fb = self.fb
        fb.fill(0, 0, fb.w, fb.h, BG)
        fb.fill(0, 0, fb.w, self.S(76), PANEL)
        fb.fill(0, self.S(76), fb.w, self.S(3), ACC)
        self.text(self.m, self.S(18), title, self.f_title, TXT, PANEL, True)
        if sub:
            w = self.font.width(sub, self.f_small)
            self.text(fb.w - self.m - w, self.S(28), sub, self.f_small, DIM, PANEL)

    def footer(self, hints):
        fb = self.fb
        y = fb.h - self.S(60)
        fb.fill(0, y, fb.w, self.S(60), PANEL)
        x = self.m
        for key, label in hints:
            if key in KEYC:
                fb.fill(x, y + self.S(20), self.S(22), self.S(22), KEYC[key])
                x += self.S(30)
            else:
                lab = {"ok": "OK", "exit": "EXIT", "info": "INFO"}.get(key, key.upper())
                x += self.text(x, y + self.S(16), lab, self.f_small, TXT, PANEL, True) + self.S(8)
            x += self.text(x, y + self.S(16), label, self.f_small, DIM, PANEL) + self.S(32)

    def wrap(self, text, size, maxw):
        """Metni once cevirir, sonra satirlara boler (parcalar tekrar cevrilmez)."""
        out = []
        text = T(text or "")
        W = self.font._w
        for para in text.replace("\r", "").expandtabs(4).split("\n"):
            if not para:
                out.append("")
                continue
            line = ""
            for word in para.split(" "):
                cand = (line + " " + word) if line else word
                if W(cand, size) <= maxw:
                    line = cand
                else:
                    if line:
                        out.append(line)
                    while W(word, size) > maxw and len(word) > 1:
                        cut = len(word)
                        while cut > 1 and W(word[:cut], size) > maxw:
                            cut -= 1
                        out.append(word[:cut])
                        word = word[cut:]
                    line = word
            out.append(line)
        return out

    # ---------------------------------------------------------------
    def message(self, title, body, confirm=False):
        """Kaydirilabilir metin penceresi. confirm=True ise OK -> True, EXIT -> False."""
        fb = self.fb
        lines = self.wrap(body, self.f_text, fb.w - 2 * self.m - self.S(40))
        lh = self.font.line_height(self.f_text) + self.S(4)
        top = self.S(110)
        rows = max(1, (fb.h - top - self.S(90)) // lh)
        first = 0
        while True:
            self.header(title)
            fb.fill(self.m, top - self.S(14), fb.w - 2 * self.m, rows * lh + self.S(28), PANEL)
            for i, ln in enumerate(lines[first:first + rows]):
                self.text(self.m + self.S(20), top + i * lh, ln, self.f_text, TXT, PANEL)
            if len(lines) > rows:
                info = "%d-%d / %d" % (first + 1, min(len(lines), first + rows), len(lines))
                self.text(fb.w - self.m - self.font.width(info, self.f_small), self.S(28), info, self.f_small, DIM, PANEL)
            self.footer([("ok", "Evet" if confirm else "Tamam"), ("exit", "Hayır" if confirm else "Kapat")])
            fb.flush()
            k = self.rc.read()
            if k in ("down", "pagedown") and first + rows < len(lines):
                first = min(len(lines) - rows, first + (rows if k == "pagedown" else 1))
            elif k in ("up", "pageup") and first > 0:
                first = max(0, first - (rows if k == "pageup" else 1))
            elif k == "ok":
                return True
            elif k in ("exit", "menu", "power"):
                return False

    def busy(self, title, text):
        fb = self.fb
        self.header(title)
        w = self.font.width(text, self.f_name, True)
        self.text((fb.w - w) // 2, fb.h // 2 - self.S(20), text, self.f_name, TXT, BG, True)
        fb.flush()

    # ---------------------------------------------------------------
    def list_screen(self, title, items, hints, sub="", compact=False):
        """items: [(name, desc, right, icon_path)] ; donus: (tus, indeks)
        compact=True: simgesiz, tek satirlik kisa liste (il secimi gibi)."""
        fb = self.fb
        rowh = self.S(60) if compact else self.S(96)
        top = self.S(100)
        rows = max(1, (fb.h - top - self.S(104)) // rowh)
        sel = getattr(self, "_sel_" + title, 0)
        while True:
            sel = max(0, min(sel, len(items) - 1)) if items else 0
            first = (sel // rows) * rows
            self.header(title, sub)
            if not items:
                self.text(self.m, top + self.S(20), "Liste boş.", self.f_text, DIM, BG)
            for i, it in enumerate(items[first:first + rows]):
                idx = first + i
                y = top + i * rowh
                bg = SEL if idx == sel else PANEL
                fb.fill(self.m, y, fb.w - 2 * self.m, rowh - self.S(8), bg)
                if compact:
                    rw = self.font.width(it[2], self.f_small) if it[2] else 0
                    self.text(self.m + self.S(20), y + self.S(12), it[0], self.f_name, TXT, bg, idx == sel,
                              fb.w - 2 * self.m - self.S(60) - rw)
                    if it[2]:
                        self.text(fb.w - self.m - self.S(20) - rw, y + self.S(14), it[2], self.f_small, TXT, bg)
                    continue
                isz = self.S(64)
                icon = self.icons.rows(fb, it[3], isz, bg) if it[3] else None
                ix = self.m + self.S(14)
                iy = y + (rowh - self.S(8) - isz) // 2
                if icon:
                    w, h, data = icon
                    fb.blit_rows(ix + (isz - w) // 2, iy + (isz - h) // 2, w, data)
                else:
                    fb.fill(ix, iy, isz, isz, ACC if idx == sel else (60, 70, 90))
                    ch = (T(it[0])[:1] or "?").upper()
                    cw = self.font.width(ch, self.f_name, True)
                    self.text(ix + (isz - cw) // 2, iy + self.S(14), ch, self.f_name, TXT, ACC if idx == sel else (60, 70, 90), True)
                tx = ix + isz + self.S(20)
                rw = self.font.width(it[2], self.f_small) if it[2] else 0
                avail = fb.w - self.m - self.S(20) - tx - rw - self.S(20)
                self.text(tx, y + self.S(12), it[0], self.f_name, TXT, bg, True, avail)
                self.text(tx, y + self.S(50), it[1], self.f_small, DIM if idx != sel else TXT, bg, False, avail)
                if it[2]:
                    self.text(fb.w - self.m - self.S(20) - rw, y + self.S(30), it[2], self.f_small, TXT, bg)
            if len(items) > rows:
                pg = "Sayfa %d/%d" % (first // rows + 1, (len(items) + rows - 1) // rows)
                self.text(fb.w - self.m - self.font.width(pg, self.f_small), fb.h - self.S(100), pg, self.f_small, DIM, BG)
            self.footer(hints)
            fb.flush()
            k = self.rc.read()
            if k == "down":
                sel = (sel + 1) % max(1, len(items))
            elif k == "up":
                sel = (sel - 1) % max(1, len(items))
            elif k == "pagedown":
                sel = min(len(items) - 1, sel + rows)
            elif k == "pageup":
                sel = max(0, sel - rows)
            elif k is None:
                continue
            else:
                setattr(self, "_sel_" + title, sel)
                return k, sel


# ---------------------------------------------------------------------------
# Menu mantigi
# ---------------------------------------------------------------------------

def plugin_row(p):
    right = TYPE_TR.get(p.type, p.type)
    if p.type == "menu":
        right = "%d işlem" % len(p.actions())
    if p.type == "service":
        st = p.status()
        right = {"calisiyor": "Çalışıyor", "durdu": "Durdu"}.get(st, "Servis")
        if p.autostart():
            right += " · Otomatik"
    desc = p.description or ("%s %s" % (TYPE_TR.get(p.type, ""), p.version))
    return (T(p.name), T(desc), right, p.icon_path())


def _foreground(ui, p, key, title):
    ui.busy(title, "Açılıyor…")
    ui.rc.grab(False)
    try:
        rc = p.run_foreground(key)
    finally:
        ui.rc.grab(True)
        ui.rc.drain()
    if rc != 0:
        ui.message(title, "Uygulama hata koduyla kapandı: %d\n\nAyrıntı: %s/logs/araclar.log" % (rc, core.data_dir()))


def menu_plugin(ui, p):
    acts = p.actions()
    title = T(p.name)
    while True:
        items = [(a["name"], a.get("description", ""), a.get("badge", ""), None) for a in acts]
        k, i = ui.list_screen(title, items, [("ok", "Çalıştır"), ("exit", "Geri")], "%d işlem" % len(acts),
                              compact=not any(a.get("description") for a in acts))
        if k in ("exit", "menu", "power"):
            return
        if k != "ok":
            continue
        a = acts[i]
        if a.get("confirm") and not ui.message(a["name"], a["confirm"], confirm=True):
            continue
        if a.get("mode") == "app":
            _foreground(ui, p, a, a["name"])
            continue
        ui.busy(a["name"], "Çalışıyor…")
        rc, out = p.run(a, timeout=int(a.get("timeout", 600)))
        ui.message(a["name"], (out.strip() or "Tamamlandı.") + ("" if rc == 0 else "\n\n[Hata kodu: %d]" % rc))


def run_plugin(ui, p):
    if p.type == "app":
        _foreground(ui, p, "run", T(p.name))
    elif p.type == "menu":
        menu_plugin(ui, p)
    elif p.type == "action":
        ui.busy(T(p.name), "Çalışıyor…")
        rc, out = p.run("run", timeout=600)
        ui.message(T(p.name), (out.strip() or "Tamamlandı.") + ("" if rc == 0 else "\n\n[Hata kodu: %d]" % rc))
    else:
        st = p.status()
        key = "stop" if st == "calisiyor" else "start"
        ui.busy(T(p.name), "Durduruluyor…" if key == "stop" else "Başlatılıyor…")
        rc, out = p.run(key, timeout=120)
        ui.message(T(p.name), ("Durduruldu." if key == "stop" else "Başlatıldı.") if rc == 0 else
                   "İşlem başarısız (%d)\n\n%s" % (rc, out.strip()))


def install_screen(ui):
    ui.busy("Araç Yükle", "Kaynaklar taranıyor…")
    entries = []
    for u in core.usb_packages():
        m = u["manifest"]
        if m is None:
            entries.append(("usb-err", u, os.path.basename(u["path"]), "Geçersiz paket: " + u["error"], "USB", None))
        else:
            entries.append(("usb", u, "%s %s" % (m["name"], m["version"]), m.get("description", ""), "USB", None))
    cat, errors = core.catalog()
    installed = {p.id: p for p in core.list_plugins(True)}
    for e in cat:
        cur = installed.get(e["id"])
        tag = "Çevrim içi"
        if cur is not None:
            tag = "Güncelleme" if core.newer(e.get("version", "0"), cur.version) else "Kurulu"
        entries.append(("cat", e, "%s %s" % (e.get("name", e["id"]), e.get("version", "")), e.get("description", ""), tag, None))
    if not entries:
        roots = core.usb_roots()
        msg = "USB bellekte '%s' klasörü ya da çevrim içi katalog bulunamadı." % core.USB_FOLDERS[0]
        msg += "\n\nTaranan bağlı diskler: " + (", ".join(roots) if roots else "yok (USB takılı/bağlı değil)")
        if not core.config().get("catalog_urls"):
            msg += "\n\nÇevrim içi katalog adresi ayarlanmamış (config.json: catalog_urls)."
        if errors:
            msg += "\n\nKatalog hataları:\n" + "\n".join(errors)
        ui.message("Araç Yükle", msg)
        return
    sub = ("Katalog hatası: %d" % len(errors)) if errors else ""
    while True:
        k, i = ui.list_screen("Araç Yükle", [(e[2], e[3], e[4], e[5]) for e in entries],
                              [("ok", "Kur"), ("exit", "Geri")], sub)
        if k in ("exit", "menu", "power"):
            return
        if k != "ok" or not entries:
            continue
        kind, obj = entries[i][0], entries[i][1]
        if kind == "usb-err":
            ui.message("Araç Yükle", obj["error"])
            continue
        name = entries[i][2]
        if not ui.message("Araç Yükle", "%s kurulsun mu?" % name, confirm=True):
            continue
        ui.busy("Araç Yükle", "Kuruluyor…")
        try:
            p = core.install_file(obj["path"]) if kind == "usb" else core.install_from_catalog(obj)
            dil.sifirla_sozluk()
            ui.message("Araç Yükle", "%s %s kuruldu." % (T(p.name), p.version))
            return
        except Exception as e:
            ui.message("Araç Yükle", "Kurulamadı:\n%s" % e)


def sirali(plugins):
    """Kullanicinin siralamasi (config: siralama); listede olmayanlar sona, eski sirayla."""
    sira = core.config().get("siralama") or []
    yer = {pid: i for i, pid in enumerate(sira)}
    return sorted(plugins, key=lambda p: (yer.get(p.id, len(sira)), plugins.index(p)))


def sirala_ekrani(ui, plugins):
    """OK: araci tut / birak, ▲▼: tasi, YESIL: kaydet, EXIT: vazgec."""
    fb, S, m = ui.fb, ui.S, ui.m
    liste = list(plugins)
    sec, tutulan = 0, False
    rowh = S(56)
    top = S(100)
    rows = max(1, (fb.h - top - S(120)) // rowh)
    while True:
        first = max(0, min(sec - rows // 2, len(liste) - rows))
        ui.header("Araçları Sırala", "OK ile tutun, ▲▼ ile taşıyın")
        for i, p in enumerate(liste[first:first + rows]):
            idx = first + i
            y = top + i * rowh
            bg = (ACC if tutulan else SEL) if idx == sec else PANEL
            fb.fill(m, y, fb.w - 2 * m, rowh - S(8), bg)
            ui.text(m + S(20), y + S(10), "%2d.  %s%s" % (idx + 1, "»  " if (tutulan and idx == sec) else "", T(p.name)),
                    ui.f_name, TXT, bg, idx == sec, fb.w - 2 * m - S(40))
        ui.footer([("ok", "Bırak" if tutulan else "Tut"), ("▲▼", "Taşı" if tutulan else "Gez"),
                   ("green", "Kaydet"), ("yellow", "Varsayılan sıra"), ("exit", "Vazgeç")])
        fb.flush()
        k = ui.rc.read()
        if k in ("up", "down"):
            yeni = (sec + (-1 if k == "up" else 1)) % len(liste)
            if tutulan:
                liste[sec], liste[yeni] = liste[yeni], liste[sec]
            sec = yeni
        elif k == "ok":
            tutulan = not tutulan
        elif k == "yellow":
            cfg = core.config()
            cfg.pop("siralama", None)
            core.save_config(cfg)
            return
        elif k == "green":
            cfg = core.config()
            cfg["siralama"] = [p.id for p in liste]
            core.save_config(cfg)
            return
        elif k in ("exit", "menu", "power"):
            return


IZGARA_SUTUN, IZGARA_SATIR = 5, 2


def izgara_olcu(w, h):
    """Izgara geometrisi (ekran boyutuna gore). Simge on-isitma da ayni olculeri kullanir."""
    s = h / 720.0
    S = lambda v: int(v * s)  # noqa: E731
    m = S(40)
    top, alt, ac_h = S(96), S(60), S(124)
    alan = h - top - alt - ac_h - S(34)
    cw, ch = (w - 2 * m) // IZGARA_SUTUN, alan // IZGARA_SATIR
    isz = min(S(112), cw - S(48), ch - S(90))
    return {"m": m, "top": top, "ac_y": h - alt - ac_h, "ac_h": ac_h, "cw": cw, "ch": ch, "isz": isz,
            "nokta_y": top + ch * IZGARA_SATIR + S(12)}


def yuvarlak_mi():
    return core.config().get("simge_bicimi", "yuvarlak") != "kare"


def meta_yazi(p, durum):
    parca = [TYPE_TR.get(p.type, p.type), "Sürüm %s" % p.version]
    if p.type == "menu":
        parca.append("%d işlem" % len(p.actions()))
    if p.type == "service":
        parca.append(durum.get(p.id, "durum okunuyor…"))
    return "  ·  ".join(parca)


def servis_durumu(p):
    st = p.status()
    t = {"calisiyor": "Çalışıyor", "durdu": "Durdu"}.get(st, "Servis")
    return t + ("  ·  Açılışta başlar" if p.autostart() else "")


def izgara_ekrani(ui, plugins, sec, durum, hints):
    """Simge izgarasi; alt bantta secili aracin aciklamasi. Donus: (tus, indeks)."""
    fb, S = ui.fb, ui.S
    g = izgara_olcu(fb.w, fb.h)
    m, isz = g["m"], g["isz"]
    sayfa_n = IZGARA_SUTUN * IZGARA_SATIR
    n = len(plugins)
    sayfa_say = max(1, (n + sayfa_n - 1) // sayfa_n)
    yuv = yuvarlak_mi()
    ciz = True
    while True:
        sec = max(0, min(sec, n - 1)) if n else 0
        sayfa = sec // sayfa_n
        if ciz:
            ui.header("RedFlag Araçlar", "Sürüm %s%s" % (core.CORE_VERSION,
                                                          ("   ·   Sayfa %d/%d" % (sayfa + 1, sayfa_say)) if sayfa_say > 1 else ""))
            if not n:
                ui.text(m, g["top"] + S(40), "Henüz kurulu araç yok. Yüklemek için yeşil tuşa basın.", ui.f_name, DIM, BG)
            for j, p in enumerate(plugins[sayfa * sayfa_n:(sayfa + 1) * sayfa_n]):
                idx = sayfa * sayfa_n + j
                cx = m + (j % IZGARA_SUTUN) * g["cw"]
                cy = g["top"] + (j // IZGARA_SUTUN) * g["ch"]
                secili = idx == sec
                bg = SEL if secili else BG
                if secili:
                    ui.rrect(cx + S(8), cy + S(6), g["cw"] - S(16), g["ch"] - S(12), S(18), SEL)
                ix, iy = cx + (g["cw"] - isz) // 2, cy + S(16)
                ikon = ui.icons.rows(fb, p.icon_path(), isz, bg, yuv) if p.icon_path() else None
                if ikon:
                    w, h, data = ikon
                    fb.blit_rows(ix + (isz - w) // 2, iy + (isz - h) // 2, w, data)
                elif yuv:
                    ui.circle(ix + isz // 2, iy + isz // 2, isz // 2, ACC if secili else (60, 70, 90))
                else:
                    ui.rrect(ix, iy, isz, isz, isz // 5, ACC if secili else (60, 70, 90))
                if not ikon:
                    harf = (T(p.name)[:1] or "?").upper()
                    hw = ui.font.width(harf, ui.f_title, True)
                    ui.text(ix + (isz - hw) // 2, iy + (isz - ui.font.line_height(ui.f_title, True)) // 2, harf,
                            ui.f_title, TXT, ACC if secili else (60, 70, 90), True)
                satir = ui.wrap(T(p.name), ui.f_text, g["cw"] - S(24))
                if len(satir) > 2:
                    satir = [satir[0], ui.font.fit(" ".join(satir[1:]), ui.f_text, g["cw"] - S(24), secili)]
                for si, ad in enumerate(satir):
                    ad = ui.font.fit(ad, ui.f_text, g["cw"] - S(24), secili)
                    aw = ui.font.width(ad, ui.f_text, secili)
                    ui.text(cx + (g["cw"] - aw) // 2, iy + isz + S(8) + si * S(26), ad, ui.f_text, TXT, bg, secili)
            if sayfa_say > 1:
                r, ara = S(6), S(26)
                x0 = fb.w // 2 - (sayfa_say - 1) * ara // 2
                for k in range(sayfa_say):
                    ui.circle(x0 + k * ara, g["nokta_y"], r if k == sayfa else r - S(2), ACC if k == sayfa else DIM)
            # aciklama bandi
            y0 = g["ac_y"]
            fb.fill(0, y0, fb.w, g["ac_h"], PANEL)
            fb.fill(0, y0, fb.w, S(2), (40, 48, 64))
            if n:
                p = plugins[sec]
                meta = meta_yazi(p, durum)
                mw = ui.font.width(meta, ui.f_small)
                ui.text(fb.w - m - mw, y0 + S(18), meta, ui.f_small, DIM, PANEL)
                ui.text(m, y0 + S(14), T(p.name), ui.f_name, TXT, PANEL, True, fb.w - 3 * m - mw)
                acik = T(p.description) if p.description else "Açıklama yok."
                for i, ln in enumerate(ui.wrap(acik, ui.f_text, fb.w - 2 * m)[:2]):
                    ui.text(m, y0 + S(56) + i * S(32), ln, ui.f_text, DIM, PANEL)
            ui.footer(hints)
            fb.flush()
            ciz = False
        # bekleyen is: secili servisin durumu, sonra simge on-hazirligi
        if n and plugins[sec].type == "service" and plugins[sec].id not in durum:
            durum[plugins[sec].id] = servis_durumu(plugins[sec])
            ciz = True
            continue
        eksik = None
        for p in plugins[max(0, (sayfa - 1) * sayfa_n):(sayfa + 2) * sayfa_n]:
            yol = p.icon_path()
            for b in (BG, SEL):
                if yol and not ui.icons.cached(fb, yol, isz, b, yuv):
                    eksik = (yol, b)
                    break
            if eksik:
                break
        k = ui.rc.read(0.05 if eksik else None)
        if k is None:
            if eksik:
                ui.icons.rows(fb, eksik[0], isz, eksik[1], yuv)
            continue
        once = sec
        if k == "right" and n:
            sec = (sec + 1) % n                       # sondan basa
        elif k == "left" and n:
            sec = (sec - 1) % n                       # bastan sona
        elif k == "down" and n:
            if sec + IZGARA_SUTUN < n:
                sec += IZGARA_SUTUN
            elif (n - 1) // IZGARA_SUTUN > sec // IZGARA_SUTUN:
                sec = n - 1
            else:
                sec = sec % IZGARA_SUTUN              # son satirdan ilk satira
        elif k == "up" and n:
            if sec - IZGARA_SUTUN >= 0:
                sec -= IZGARA_SUTUN
            else:                                     # ilk satirdan ayni sutunun son ogesine
                son = sec + ((n - 1 - sec) // IZGARA_SUTUN) * IZGARA_SUTUN
                sec = son if son < n else n - 1
        elif k == "pagedown" and (sayfa + 1) * sayfa_n < n:
            sec = min(n - 1, sec + sayfa_n)
        elif k == "pageup" and sayfa > 0:
            sec -= sayfa_n
        elif k in ("up", "down", "left", "right", "pageup", "pagedown"):
            pass
        else:
            return k, sec
        ciz = sec != once


def simgeleri_isit():
    """Acilista (servis) kurulu araclarin izgara simgelerini diske hazirlar; menu ilk acilista hizli acilir."""
    from rfekl.ui_fb import Icons as _Icons
    fb = FrameBuffer()
    try:
        g = izgara_olcu(fb.w, fb.h)
        ic = _Icons(os.path.join(core.data_dir(), "onbellek", "simge"))
        say = 0
        for p in core.list_plugins():
            yol = p.icon_path()
            for b in (BG, SEL):
                if yol and not ic.cached(fb, yol, g["isz"], b, yuvarlak_mi()):
                    ic.rows(fb, yol, g["isz"], b, yuvarlak_mi())
                    say += 1
        return say
    finally:
        fb.close()


DIL_ADLARI = {"otomatik": "Otomatik", "tr": "Türkçe", "en": "English"}
DIL_SIRASI = ("otomatik", "tr", "en")


def dil_yazisi():
    t = dil.tercih()
    if t == "otomatik":
        return "%s (%s)" % (T("Otomatik"), DIL_ADLARI[dil.sistem_dili()])
    return DIL_ADLARI[t]


def ayarlar_ekrani(ui, plugins):
    while True:
        bicim = "Yuvarlak" if yuvarlak_mi() else "Kare"
        items = [("Araçları sırala", "", "", None), ("Simge biçimi", "", bicim, None),
                 ("Dil / Language", "", dil_yazisi(), None)]
        setattr(ui, "_sel_Ayarlar", getattr(ui, "_sel_Ayarlar", 0))
        k, i = ui.list_screen("Ayarlar", items, [("ok", "Seç / değiştir"), ("exit", "Geri")],
                              sub="RedFlag Araçlar menüsü", compact=True)
        if k in ("exit", "menu", "power"):
            return
        if k != "ok":
            continue
        if i == 0:
            sirala_ekrani(ui, plugins)
            return
        cfg = core.config()
        if i == 1:
            cfg["simge_bicimi"] = "kare" if yuvarlak_mi() else "yuvarlak"
        else:
            t = dil.tercih()
            cfg["dil"] = DIL_SIRASI[(DIL_SIRASI.index(t) + 1) % len(DIL_SIRASI)]
        core.save_config(cfg)
        dil.yenile()


def main_menu(ui):
    durum = {}
    sec_id = None
    while True:
        dil.yenile()                    # sistem dili menu acikken degismis olabilir
        plugins = sirali(core.list_plugins())
        ids = [p.id for p in plugins]
        sec = ids.index(sec_id) if sec_id in ids else 0
        hints = [("ok", "Aç"), ("green", "Yükle"), ("yellow", "Ayarlar"), ("red", "Kaldır"), ("blue", "Bilgi"), ("exit", "Çıkış")]
        k, i = izgara_ekrani(ui, plugins, sec, durum, hints)
        p = plugins[i] if plugins else None
        sec_id = p.id if p else None
        if p is not None and k in ("ok", "blue", "info", "red"):
            durum.pop(p.id, None)
        if k in ("exit", "menu", "power"):
            return
        if k == "green":
            install_screen(ui)
        elif p is None:
            continue
        elif k == "ok":
            run_plugin(ui, p)
        elif k == "yellow":
            ayarlar_ekrani(ui, plugins)
        elif k == "red":
            if p.builtin:
                ui.message(T(p.name), "Bu araç imaja gömülü; kaldırılamaz.")
            elif ui.message(T(p.name), "%s kaldırılsın mı?" % T(p.name), confirm=True):
                try:
                    core.remove(p.id)
                    dil.sifirla_sozluk()
                except core.EklentiError as e:
                    ui.message(T(p.name), str(e))
        elif k in ("blue", "info"):
            meta = []
            meta.append("Ad: %s" % T(p.name))
            meta.append("Kimlik: %s" % p.id)
            meta.append("Sürüm: %s" % p.version)
            meta.append("Tür: %s" % TYPE_TR.get(p.type, p.type))
            if p.author:
                meta.append("Yazar: %s" % p.author)
            meta.append("Konum: %s%s" % (p.path, " (imaja gömülü)" if p.builtin else ""))
            if p.description:
                meta += ["", T(p.description)]
            if p.type == "service":
                meta += ["", "Açılışta otomatik başlatma: %s" % ("AÇIK" if p.autostart() else "KAPALI"),
                         "Değiştirmek için OK, çıkmak için EXIT."]
                if ui.message("Araç Bilgisi", "\n".join(meta), confirm=True):
                    p.set_autostart(not p.autostart())
                    ui.message(T(p.name), "Açılışta otomatik başlatma: %s" % ("AÇIK" if p.autostart() else "KAPALI"))
            else:
                ui.message("Araç Bilgisi", "\n".join(meta))


def main():
    keys = os.environ.get("RFEKL_KEYS")
    fb = rc = None
    froze = False
    try:
        fb = FrameBuffer()
        rc = ScriptedRemote(keys, os.environ.get("RFEKL_SHOTS")) if keys is not None else Remote()
        if keys is None:
            freeze(fb)
            froze = True
            rc.drain()
        ui = UI(fb, rc)
        if isinstance(rc, ScriptedRemote):
            rc.ui = ui
        main_menu(ui)
        return 0
    except Exception:
        core.log("menu hatasi:\n" + traceback.format_exc())
        return 1
    finally:
        try:
            if rc is not None:
                rc.close()
        finally:
            if froze:
                thaw(fb)
            if fb is not None:
                fb.close()


if __name__ == "__main__":
    sys.exit(main())
