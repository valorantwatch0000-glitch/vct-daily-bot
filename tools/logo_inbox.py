"""logo_inbox/ の zip(や画像)を、ファイル名でチームに合わせて logos/ に保存する。

  python tools/logo_inbox.py          (毎回の更新の前に rating-daily.yml が実行する)
"""
import glob
import io
import json
import os
import re
import sys
import zipfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "tools"))
import vct_render as vr  # noqa: E402
from tools.oq_daily import nkey  # noqa: E402

INBOX = os.path.join(HERE, "logo_inbox")
EXT = (".png", ".jpg", ".jpeg", ".webp")


def P(*a):
    return os.path.join(HERE, *a)


def team_names() -> dict:
    """照合用: 正規化した名前 -> チーム名(レート表の表記)。別名(logo_alias / board_alias)も同じチームに向ける。"""
    names = {}
    try:
        for r in json.load(open(P("docs", "rating", "rating.json"), encoding="utf8")):
            names[nkey(r["team"])] = r["team"]
    except Exception:
        pass
    cfg = json.load(open(P("rating_config.json"), encoding="utf8"))
    for k in ("logo_alias", "board_alias"):
        for team, other in (cfg.get(k) or {}).items():
            names.setdefault(nkey(other), team)
            names.setdefault(nkey(team), team)
    return names


def clean_stem(fn: str) -> str:
    s = os.path.splitext(os.path.basename(fn))[0]
    s = re.sub(r"[\s_\-]*\(\d+\)$", "", s)
    s = re.sub(r"[\s_\-]*(logo|ロゴ|icon|emblem|1x|2x|512|1024)$", "", s, flags=re.I)
    s = re.sub(r"^(logo|ロゴ)[\s_\-]*", "", s, flags=re.I)
    s = re.sub(r"[\s_\-]+dark$", "", s, flags=re.I)  # ロゴボードの書き出し(白ロゴは「-dark」付き)
    return s.replace("_", " ").strip()


def to_logo(data: bytes):
    from PIL import Image

    im = Image.open(io.BytesIO(data)).convert("RGBA")
    bb = im.getbbox()
    if bb:
        im = im.crop(bb)
    sc = 512 * 0.92 / max(im.size)
    im = im.resize((max(1, round(im.width * sc)), max(1, round(im.height * sc))), Image.LANCZOS)
    out = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    out.paste(im, ((512 - im.width) // 2, (512 - im.height) // 2), im)
    buf = io.BytesIO()
    out.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def region_dir(team: str) -> str:
    try:
        b = json.load(open(P("board_status.json"), encoding="utf8"))
        v = b.get("sub", {}).get(team)
        if v and v[0] in ("Americas", "EMEA", "Pacific", "China"):
            return v[0]
    except Exception:
        pass
    return "Other"


def collect():
    """(表示名, 画像バイト列) の一覧。zip の中身と、inbox 直下・unmatched/ の画像を集める。"""
    items, used = [], []
    for zp in sorted(glob.glob(os.path.join(INBOX, "*.zip"))):
        try:
            with zipfile.ZipFile(zp) as z:
                for n in z.namelist():
                    if n.lower().endswith(EXT) and "__MACOSX" not in n and not os.path.basename(n).startswith("."):
                        items.append((os.path.basename(n), z.read(n)))
        except Exception as e:
            print("zip error", zp, e)
            continue
        used.append(zp)
    for fp in sorted(glob.glob(os.path.join(INBOX, "*")) + glob.glob(os.path.join(INBOX, "unmatched", "*"))):
        if fp.lower().endswith(EXT):
            items.append((os.path.basename(fp), open(fp, "rb").read()))
            used.append(fp)
    return items, used


def main() -> int:
    if not os.path.isdir(INBOX):
        return 0
    items, used = collect()
    if not items:
        return 0
    names = team_names()
    vr._find_by_filename("")  # 索引を作る
    ok, bad = [], []
    for fn, data in items:
        team = names.get(nkey(clean_stem(fn)))
        if not team:
            bad.append((fn, data))
            continue
        try:
            png = to_logo(data)
        except Exception as e:
            print("image error", fn, e)
            bad.append((fn, data))
            continue
        e = vr._INDEX.get(vr._key(team))
        dest = os.path.join(vr.LOGO_DIR, e["file"]) if e else os.path.join(vr.LOGO_DIR, region_dir(team), re.sub(r'[\\/:*?"<>|]', "", team) + ".png")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        open(dest, "wb").write(png)
        ok.append((fn, team, os.path.relpath(dest, vr.LOGO_DIR)))
    for fp in used:
        os.remove(fp)
    ud = os.path.join(INBOX, "unmatched")
    if bad:
        os.makedirs(ud, exist_ok=True)
        for fn, data in bad:
            open(os.path.join(ud, fn), "wb").write(data)
    elif os.path.isdir(ud) and not os.listdir(ud):
        os.rmdir(ud)
    lines = [f"登録 {len(ok)} 件 / 名前が合わず未登録 {len(bad)} 件"] + [f"OK  {fn} -> {t} ({d})" for fn, t, d in ok] + [f"NG  {fn} (チーム名に合うものが無い)" for fn, _ in bad]
    open(os.path.join(INBOX, "last_import.txt"), "w", encoding="utf8").write("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
