"""毛大校友群王者荣耀内战 · 本地网页端

功能：上传战绩截图并按比赛日期归档、查看截图状态、按日期查看累计排行榜、重新运行统计脚本。
启动：python web/app.py，然后在浏览器打开 http://127.0.0.1:5000
"""
from collections import Counter
from datetime import date as Date
from pathlib import Path
import csv
import importlib.util
import os
import re
import threading

from flask import Flask, abort, jsonify, render_template, request, send_from_directory

from PIL import Image

import poster
import recognizer
import registry

ROOT = Path(__file__).resolve().parent.parent
SCREENSHOT_DIR = ROOT / "战绩截图"
RANKING_DIR = ROOT / "排行榜"
PENDING_PREFIX = "待识别_"
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024
data_lock = threading.Lock()


def poster_cleaner():
    """后台每 10 分钟清理一次超过 10 分钟的海报和插画。"""
    stop = threading.Event()
    while True:
        poster.cleanup()
        stop.wait(poster.KEEP_SECONDS)


threading.Thread(target=poster_cleaner, name="poster-cleaner", daemon=True).start()


def read_csv(name):
    path = ROOT / name
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def file_url(path):
    relative = path.relative_to(ROOT).as_posix()
    return f"/files/{relative}?v={int(path.stat().st_mtime)}"


def valid_date(value):
    if not DATE_PATTERN.match(value or ""):
        return False
    try:
        Date.fromisoformat(value)
    except ValueError:
        return False
    return True


def clean_name(filename):
    name = Path(filename.replace("\\", "/")).name
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return name or "截图.jpg"


def unique_path(folder, name):
    target = folder / name
    stem, suffix = target.stem, target.suffix
    index = 2
    while target.exists():
        target = folder / f"{stem}_{index}{suffix}"
        index += 1
    return target


@app.get("/")
def index():
    return render_template("index.html", today=Date.today().isoformat())


@app.get("/api/overview")
def overview():
    matches = read_csv("对局识别.csv")
    rankings = read_csv("玩家排名.csv")
    registered = {row["原始截图"] for row in matches if row.get("原始截图")}
    match_by_file = {row["原始截图"]: row for row in matches if row.get("原始截图")}

    screenshot_groups = []
    if SCREENSHOT_DIR.is_dir():
        for folder in sorted((p for p in SCREENSHOT_DIR.iterdir() if p.is_dir()), reverse=True):
            files = []
            for path in sorted(folder.iterdir()):
                if path.suffix.lower() not in IMAGE_SUFFIXES:
                    continue
                relative = path.relative_to(ROOT).as_posix()
                if relative in registered:
                    match = match_by_file[relative]
                    status, label = "registered", f'{match["时间"]} · {match["顶部结果"]}'
                elif path.name.startswith(PENDING_PREFIX):
                    status, label = "pending", "待识别"
                else:
                    status, label = "unregistered", "未登记"
                files.append({"name": path.name, "path": relative, "url": file_url(path), "status": status, "label": label})
            screenshot_groups.append({"date": folder.name, "files": files})

    day_counts = Counter(row["日期"] for row in matches)
    ranking_images = []
    if RANKING_DIR.is_dir():
        for path in sorted(RANKING_DIR.glob("内战战绩排行榜_*.png"), reverse=True):
            day = path.stem.split("_", 1)[1]
            ranking_images.append({"date": day, "url": file_url(path), "matches": day_counts.get(day, 0)})

    dates = sorted(row["日期"] for row in matches)
    summary = {
        "matches": len(matches),
        "players": len(rankings),
        "qualified": sum(row.get("排名状态") == "正式上榜" for row in rankings),
        "range": f"{dates[0]} 至 {dates[-1]}" if dates else "暂无对局",
        "pending": sum(f["status"] == "pending" for g in screenshot_groups for f in g["files"]),
    }
    return jsonify({"summary": summary, "screenshots": screenshot_groups, "rankings": ranking_images})


def load_stats_module():
    """复用 统计数据.py 的排名逻辑，保证网页表格与排行榜图片口径一致。"""
    spec = importlib.util.spec_from_file_location("stats", ROOT / "统计数据.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stats = load_stats_module()


@app.get("/api/ranking")
def ranking():
    return jsonify(ranking_payload(request.args.get("date", "")))


def ranking_payload(date):
    _, details = stats.read_csv("玩家逐局明细.csv")
    dates = sorted({row["日期"] for row in details})
    if not dates:
        return {"date": None, "rows": []}
    if date not in dates:
        date = dates[-1]
    subset = [row for row in details if row["日期"] <= date]
    rows = []
    for item in stats.build_rankings(subset):
        rows.append({
            "rank": item["排名"], "name": item["昵称"], "games": item["游戏数"], "qualified": item["游戏数"] > 5,
            "avg_score": float(item["场均评分"]), "mvp": item["MVP数"], "win_mvp": item["胜方MVP"],
            "loss_mvp": item["败方MVP"], "mvp_rate": float(item["MVP率"]), "wins": item["胜场"],
            "win_rate": float(item["胜率"]), "kills": item["总杀敌"], "deaths": item["总死亡"],
            "assists": item["总助攻"], "avg_kills": float(item["场均杀敌"]),
            "avg_deaths": float(item["场均死亡"]), "avg_assists": float(item["场均助攻"]),
        })
    image = RANKING_DIR / f"内战战绩排行榜_{date}.png"
    return {
        "date": date, "start": dates[0], "matches": len({row["图片编号"] for row in subset}),
        "players": len(rows), "qualified": sum(r["qualified"] for r in rows),
        "image": file_url(image) if image.is_file() else None, "rows": rows,
    }


# ---------- 卡通海报 ----------
def poster_request():
    data = request.get_json(force=True) or {}
    payload = ranking_payload(data.get("date", ""))
    player = next((row for row in payload["rows"] if row["name"] == data.get("name")), None)
    if not player:
        raise ValueError("在该日期的排行中找不到这位选手")
    hero = str(data.get("hero", "")).strip()[:20]
    style = data.get("style") if data.get("style") in poster.STYLES else "both"
    return data, payload, player, hero, style


@app.post("/api/poster/plan")
def poster_plan():
    try:
        _, _, player, hero, style = poster_request()
    except ValueError as error:
        return jsonify({"ok": False, "error": str(error)}), 400
    return jsonify({"ok": True, **poster.plan(player, hero, style)})


@app.post("/api/poster")
def poster_generate():
    try:
        data, payload, player, hero, style = poster_request()
        quote = str(data.get("quote", "")).strip()[:40]
        planned = None
        if not quote or (hero and not data.get("hero_look")):
            planned = poster.plan(player, hero, style)
        quote = quote or planned["quote"]
        hero_look = data.get("hero_look") or (planned or {}).get("hero_look", "")
        mascot = data.get("mascot") if data.get("mascot") is not None else (planned or {}).get("mascot", "")
        illustration = poster.illustrate(poster.build_prompt(player, hero, style, hero_look, mascot))
        illus_path = poster.save(illustration, payload["date"], player["name"], "插画")
        image = poster.compose(illustration, payload, player, hero, quote)
        path = poster.save(image, payload["date"], player["name"])
    except ValueError as error:
        return jsonify({"ok": False, "error": str(error)}), 400
    except (poster.PosterError, recognizer.RecognizeError) as error:
        return jsonify({"ok": False, "error": str(error)}), 502
    except Exception as error:
        return jsonify({"ok": False, "error": f"生成失败：{error}"}), 500
    return jsonify({
        "ok": True, "url": file_url(path), "path": path.relative_to(ROOT).as_posix(),
        "illustration": illus_path.relative_to(ROOT).as_posix(), "quote": quote,
    })


@app.post("/api/poster/recompose")
def poster_recompose():
    try:
        data, payload, player, hero, _ = poster_request()
        illus = (ROOT / str(data.get("illustration", ""))).resolve()
        if poster.POSTER_DIR.resolve() not in illus.parents or not illus.is_file():
            raise ValueError("之前的插画已超过 10 分钟被清理，请重新画一张")
        quote = str(data.get("quote", "")).strip()[:40] or poster.fallback_plan(player, hero)["quote"]
        with Image.open(illus) as illustration:
            image = poster.compose(illustration.convert("RGB"), payload, player, hero, quote)
        path = poster.save(image, payload["date"], player["name"])
    except ValueError as error:
        return jsonify({"ok": False, "error": str(error)}), 400
    return jsonify({"ok": True, "url": file_url(path), "path": path.relative_to(ROOT).as_posix(), "quote": quote})


@app.post("/api/upload")
def upload():
    match_date = request.form.get("date", "")
    if not valid_date(match_date):
        return jsonify({"ok": False, "error": "比赛日期格式不正确，应为 YYYY-MM-DD"}), 400
    files = [item for item in request.files.getlist("files") if item and item.filename]
    if not files:
        return jsonify({"ok": False, "error": "没有收到截图文件"}), 400
    for item in files:
        if Path(item.filename).suffix.lower() not in IMAGE_SUFFIXES:
            return jsonify({"ok": False, "error": f"不支持的文件类型：{item.filename}（仅限 jpg、png、webp）"}), 400

    folder = SCREENSHOT_DIR / match_date
    folder.mkdir(parents=True, exist_ok=True)
    saved = []
    for item in files:
        target = unique_path(folder, PENDING_PREFIX + clean_name(item.filename))
        item.save(target)
        saved.append(target.relative_to(ROOT).as_posix())
    return jsonify({"ok": True, "saved": saved})


@app.post("/api/regenerate")
def regenerate():
    if not data_lock.acquire(blocking=False):
        return jsonify({"ok": False, "error": "正在处理其他数据操作，请稍候"}), 409
    try:
        ok, output = registry.run_stats()
    finally:
        data_lock.release()
    if not ok:
        return jsonify({"ok": False, "error": "统计脚本校验未通过", "output": output}), 500
    return jsonify({"ok": True, "output": output})


# ---------- 识别接口设置 ----------
@app.get("/api/settings")
def get_settings():
    return jsonify(recognizer.public_settings())


@app.post("/api/settings")
def post_settings():
    try:
        recognizer.save_settings(request.get_json(force=True) or {})
    except ValueError as error:
        return jsonify({"ok": False, "error": str(error)}), 400
    return jsonify({"ok": True, "settings": recognizer.public_settings()})


@app.post("/api/models")
def models():
    """用弹窗里当前填写的地址和 Key 获取模型列表；Key 留空时使用已保存的 Key。"""
    data = request.get_json(force=True) or {}
    saved = recognizer.load_settings()
    if data.get("purpose") == "image" and not data.get("share", True):
        protocol = "openai"
        base_url = data.get("base_url") or saved["image"]["base_url"]
        api_key = data.get("api_key") or saved["image"].get("api_key", "")
    else:
        protocol = data.get("protocol") or saved["protocol"]
        base_url = data.get("base_url") or saved["base_url"]
        api_key = data.get("api_key") or saved.get("api_key", "")
    try:
        items = recognizer.list_models(protocol, base_url, api_key)
    except ValueError as error:
        return jsonify({"ok": False, "error": str(error)}), 400
    except recognizer.RecognizeError as error:
        return jsonify({"ok": False, "error": str(error)}), 502
    return jsonify({"ok": True, "models": items})


@app.post("/api/settings/test")
def test_settings():
    try:
        reply = recognizer.test_connection()
    except recognizer.RecognizeError as error:
        return jsonify({"ok": False, "error": str(error)}), 400
    except Exception as error:
        return jsonify({"ok": False, "error": f"连接失败：{error}"}), 500
    return jsonify({"ok": True, "reply": reply})


# ---------- 识别与登记 ----------
@app.post("/api/recognize")
def recognize():
    relative = (request.get_json(force=True) or {}).get("file", "")
    try:
        path = registry.resolve_file(relative)
        draft = recognizer.recognize(path, registry.known_names())
    except ValueError as error:
        return jsonify({"ok": False, "error": str(error)}), 400
    except recognizer.RecognizeError as error:
        return jsonify({"ok": False, "error": str(error)}), 502
    except Exception as error:
        return jsonify({"ok": False, "error": f"识别失败：{error}"}), 500
    errors, warnings = registry.check(draft, relative)
    return jsonify({"ok": True, "draft": draft, "errors": errors, "warnings": warnings, "known_names": registry.known_names()})


@app.post("/api/check")
def check_draft():
    data = request.get_json(force=True) or {}
    draft = registry.clean_draft(data.get("draft") or {})
    errors, warnings = registry.check(draft, data.get("file", ""))
    return jsonify({"ok": True, "errors": errors, "warnings": warnings})


@app.post("/api/register")
def register_match():
    data = request.get_json(force=True) or {}
    draft = registry.clean_draft(data.get("draft") or {})
    if not data_lock.acquire(blocking=False):
        return jsonify({"ok": False, "error": "正在处理其他数据操作，请稍候"}), 409
    try:
        saved, output = registry.register(draft, data.get("file", ""))
    except (ValueError, RuntimeError) as error:
        return jsonify({"ok": False, "error": str(error)}), 400
    finally:
        data_lock.release()
    return jsonify({"ok": True, "saved": saved, "output": output})


@app.get("/files/<path:subpath>")
def files(subpath):
    top = subpath.split("/", 1)[0]
    if top not in (SCREENSHOT_DIR.name, RANKING_DIR.name, poster.POSTER_DIR.name):
        abort(404)
    return send_from_directory(ROOT, subpath)


if __name__ == "__main__":
    # 默认仅本机访问；Docker 中通过环境变量 HOST=0.0.0.0 对外监听
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "5000")), debug=False)
