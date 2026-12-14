"""ロゴボード(Artifact)の公開用の静的ページ docs/rating/board/index.html を作る。
入力: tools/board_template.html(ボードの index.html をそのまま保存したもの)
      tools/board_logos_db.json(ボードの logos コレクション: {id: {team, dark, ...}})
      logos/(ロゴ画像。vct_render の名前ルールで照合)
出力: docs/rating/board/index.html、docs/rating/board/logos/<id>.png(96px)
ボードを更新したら template と db を差し替えて実行する。"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import vct_render as vr  # noqa: E402
from PIL import Image  # noqa: E402

OUT = os.path.join(HERE, "docs", "rating", "board")


def auto_name(team):
    return re.sub(r"[^0-9A-Za-z_-]+", "_", team).strip("_") or "team"


def main():
    tpl = open(os.path.join(HERE, "tools", "board_template.html"), encoding="utf-8").read()
    db = json.load(open(os.path.join(HERE, "tools", "board_logos_db.json"), encoding="utf-8"))
    vr._INDEX = vr._build_index()
    os.makedirs(os.path.join(OUT, "logos"), exist_ok=True)
    for f in os.listdir(os.path.join(OUT, "logos")):
        os.remove(os.path.join(OUT, "logos", f))
    logos, missing = {}, []
    for i, d in db.items():
        team = d["team"]
        e = vr._INDEX.get(vr._key(team))
        fp = os.path.join(vr.LOGO_DIR, e["file"]) if e else None
        if not fp and not vr._key(team):  # 英数字の無い名前(例: 雨のち晴れ)は、ファイル名の完全一致で探す
            for root, _d, fs in os.walk(vr.LOGO_DIR):
                for ext in (".png", "-dark.png"):
                    if team + ext in fs:
                        fp = os.path.join(root, team + ext)
        if not fp:
            ap = os.path.join(HERE, "logos_auto", auto_name(team) + ".png")
            fp = ap if os.path.exists(ap) else None
        if not fp:
            missing.append(team)
            continue
        im = Image.open(fp).convert("RGBA")
        im.thumbnail((96, 96))
        im.save(os.path.join(OUT, "logos", i + ".png"), "PNG", optimize=True)
        logos[i] = {"url": "logos/" + i + ".png", "dark": bool(d.get("dark"))}
    start = tpl.index("(async()=>{\n try{\n  const db=await claude.use")
    end = tpl.index("})();", start) + len("})();")
    static = ("logos=" + json.dumps(logos, ensure_ascii=False) + ";canUp=false;render();\n"
              "document.getElementById('bulkbtn').hidden=true;document.getElementById('zip').hidden=true;")
    html = tpl[:start] + static + tpl[end:]
    html = html.replace("<title>VCT Logo Board</title>", "<title>VCT ロゴボード</title>", 1)
    html = html.replace("</head>", "<style>.plus{display:none!important}</style></head>", 1)
    open(os.path.join(OUT, "index.html"), "w", encoding="utf-8").write(html)
    print(f"logos={len(logos)} missing={len(missing)}")
    print("missing:", sorted(missing))


if __name__ == "__main__":
    main()
