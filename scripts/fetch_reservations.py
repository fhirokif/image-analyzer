"""
Lステップ予約データ自動取得スクリプト（複数salon対応）

保存済みトークンで reserve-api.liny.jp から空き状況を取得する。
初回は login_qr.py でトークンを取得する必要がある。

使い方:
  python3 scripts/fetch_reservations.py
"""

import json
import sys
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
SESSION_DIR = ROOT_DIR / "session"

API_BASE = "https://reserve-api.liny.jp/exapi"
WEEKDAYS = ["月", "火", "水", "木", "金", "土", "日"]

# 複数salon設定: (salon_key, liff_id, token_file)
SALONS = [
    {
        "salon_key": "7U7Boc8skS",
        "liff_id": "2006527961-0J7dGZQZ",
        "token_file": "reserve_token_7U7Boc8skS.json",
    },
    {
        "salon_key": "lFKxgVf23N",
        "liff_id": "2006806993-E1vDVWNN",
        "token_file": "reserve_token.json",
    },
    {
        "salon_key": "O2IMOSbfvw",
        "liff_id": "2007315069-axdw9RZm",
        "token_file": "reserve_token_O2IMOSbfvw.json",
    },
    {
        "salon_key": "cy1J6hkb91",
        "liff_id": "2008763723-9KrIRQPW",
        "token_file": "reserve_token_cy1J6hkb91.json",
    },
]


def get_reserve_token(salon_config):
    """保存済みトークンから reserve_token を取得。必要に応じて再生成する。"""
    token_path = SESSION_DIR / salon_config["token_file"]
    if not token_path.exists():
        print(f"  WARNING: {token_path} が見つかりません。スキップします。")
        return None

    data = json.loads(token_path.read_text())
    access_token = data.get("liff_access_token")
    reserve_token = data.get("reserve_token")

    if not reserve_token or not access_token:
        print(f"  WARNING: トークンが不完全です。スキップします。")
        return None

    # access_token から最新の reserve_token を取得
    try:
        body = json.dumps({"access_token": access_token}).encode()
        req = urllib.request.Request(
            f"{API_BASE}/reserve-verify",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            verify_data = json.loads(resp.read())
        new_token = verify_data.get("reserve_token")
        if new_token:
            # トークンファイルを更新
            data["reserve_token"] = new_token
            data["saved_at"] = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
            token_path.write_text(json.dumps(data, ensure_ascii=False, indent=2))
            return new_token
    except Exception as e:
        print(f"  reserve-verify 失敗: {e}")

    # フォールバック: 保存済みトークンを使う
    return reserve_token


def api_call(token, salon_key, endpoint, body=None):
    """API 呼び出しヘルパー"""
    headers = {
        "X-Linebot-Reserve-Auth-Token": token,
        "Content-Type": "application/json",
    }
    url = f"{API_BASE}/salon/{salon_key}/{endpoint}"
    data = json.dumps(body).encode() if body else None
    method = "POST" if data else "GET"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read())


def fetch_salon_data(token, salon_key):
    """1つの salon のデータを取得"""
    results = {}

    # initialize
    try:
        results["initialize"] = api_call(token, salon_key, "initialize")
        print(f"    initialize: OK")
    except Exception as e:
        print(f"    initialize: {e}")
        return results

    # status_month
    now = datetime.now()
    for month_offset in range(2):
        if month_offset == 0:
            y, m = now.year, now.month
        else:
            nm = now.month + 1
            y = now.year + (1 if nm > 12 else 0)
            m = nm if nm <= 12 else 1
        try:
            key = f"status_month_{y}_{m:02d}"
            results[key] = api_call(token, salon_key, "status_month", {"year": y, "month": m})
            print(f"    {key}: OK")
        except Exception as e:
            print(f"    status_month ({y}-{m:02d}): {e}")

    # status_week
    for week_offset in range(2):
        target = now + timedelta(weeks=week_offset)
        date_str = target.strftime("%Y-%m-%d")
        try:
            key = f"status_week_{target.strftime('%Y%m%d')}"
            results[key] = api_call(token, salon_key, "status_week", {"date": date_str})
            print(f"    {key}: OK")
        except Exception as e:
            print(f"    status_week ({date_str}): {e}")

    return results


def build_project_data(api_data):
    """1つの salon の API データからプロジェクトデータを構築"""
    init_data = api_data.get("initialize", {})
    web_config = init_data.get("salon_web_config", {})
    course_name = web_config.get("alt_course_name", "")
    salon_shop = init_data.get("salon_shop", {})
    project_name = course_name or salon_shop.get("name") or "Lステップ予約"

    order_period = web_config.get("order_period", {})
    period_from = order_period.get("from", "")[:10]
    period_to = order_period.get("to", "")[:10]

    # status_week データ統合
    all_start_times = set()
    day_slots = {}

    for key, data in sorted(api_data.items()):
        if not key.startswith("status_week_") or not isinstance(data, dict):
            continue
        start_times = data.get("start_times", [])
        all_start_times.update(start_times)
        for date, slots in data.get("data", {}).items():
            if slots is False:
                continue
            if period_to and date > period_to:
                continue
            if period_from and date < period_from:
                continue
            if isinstance(slots, list) and date not in day_slots:
                day_slots[date] = {"available": set(slots), "start_times": start_times}

    all_start_times = sorted(all_start_times)
    if not day_slots:
        return project_name, None, None

    # 日別スケジュール構築
    schedule = {}
    days_summary = {}
    alert_threshold = 70.0

    for date in sorted(day_slots.keys()):
        info = day_slots[date]
        times = info["start_times"] or all_start_times
        total = len(times)
        if total == 0:
            continue

        dt = datetime.strptime(date, "%Y-%m-%d")
        day_label = f"{dt.month}/{dt.day}({WEEKDAYS[dt.weekday()]})"

        day_schedule = {}
        available_count = 0
        for t in times:
            if t in info["available"]:
                day_schedule[t] = "◯"
                available_count += 1
            else:
                day_schedule[t] = "×"

        schedule[day_label] = day_schedule
        rate = round(available_count / total * 100, 1)
        days_summary[day_label] = {
            "date": date,
            "total_slots": total,
            "available_slots": available_count,
            "availability_rate": rate,
            "alert": rate <= alert_threshold,
        }

    # 詳細ファイル保存
    date_range = sorted(day_slots.keys())
    detail = {
        "source": "liny_api",
        "project_name": project_name,
        "date_range_start": date_range[0],
        "date_range_end": date_range[-1],
        "schedule": schedule,
        "summary": {},
    }
    for day, sched in schedule.items():
        avail = sum(1 for v in sched.values() if v == "◯")
        booked = sum(1 for v in sched.values() if v == "×")
        if booked == 0:
            detail["summary"][day] = f"全◯ ({avail}スロット)"
        else:
            booked_times = [t for t, v in sched.items() if v == "×"]
            detail["summary"][day] = (
                f"◯={avail}, ×={booked} "
                f"({', '.join(booked_times[:5])}{'...' if len(booked_times) > 5 else ''})"
            )

    safe_name = project_name.replace("/", "_").replace(" ", "_")[:30]
    start_date = date_range[0].replace("-", "")
    detail_filename = f"{safe_name}_{start_date}.json"
    detail_path = DATA_DIR / detail_filename
    detail_path.write_text(json.dumps(detail, ensure_ascii=False, indent=2))
    print(f"    保存: {detail_filename}")

    total_all = sum(d["total_slots"] for d in days_summary.values())
    avail_all = sum(d["available_slots"] for d in days_summary.values())
    alert_days = [d for d, s in days_summary.items() if s["alert"]]

    project_entry = {
        "source_file": detail_filename,
        "date_range_start": date_range[0],
        "date_range_end": date_range[-1],
        "days": days_summary,
        "overall": {
            "total_slots": total_all,
            "available_slots": avail_all,
            "availability_rate": round(avail_all / total_all * 100, 1) if total_all > 0 else 0,
            "alert_days": alert_days,
            "alert_count": len(alert_days),
        },
    }

    return project_name, project_entry, detail


def main():
    print("=" * 50)
    print("Lステップ予約データ自動取得（複数salon対応）")
    print("=" * 50)

    DATA_DIR.mkdir(exist_ok=True)
    all_projects = {}
    all_raw = {}

    for salon_config in SALONS:
        salon_key = salon_config["salon_key"]
        print(f"\n[salon: {salon_key}]")

        # トークン取得
        print("  トークン取得...")
        token = get_reserve_token(salon_config)
        if not token:
            continue
        print("  OK")

        # API データ取得
        print("  API データ取得...")
        api_data = fetch_salon_data(token, salon_key)
        if not api_data.get("initialize"):
            print("  WARNING: initialize 取得失敗。スキップ。")
            continue

        all_raw[salon_key] = api_data

        # プロジェクトデータ構築
        print("  データ変換...")
        name, entry, detail = build_project_data(api_data)
        if entry:
            all_projects[name] = entry
            print(f"    -> {name}: 空き率 {entry['overall']['availability_rate']}%")
        else:
            print(f"    -> {name}: 有効なデータなし")

    # master_status.json 保存
    master = {
        "generated_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "alert_threshold_pct": 70.0,
        "projects": all_projects,
    }
    master_path = DATA_DIR / "master_status.json"
    master_path.write_text(json.dumps(master, ensure_ascii=False, indent=2))
    print(f"\n  保存: {master_path}")

    raw_path = DATA_DIR / "raw_api_response.json"
    raw_path.write_text(json.dumps(all_raw, ensure_ascii=False, indent=2, default=str))

    # サマリー表示
    print("\n" + "=" * 50)
    print("完了!")
    print(f"  プロジェクト数: {len(all_projects)}")
    for name, proj in all_projects.items():
        rate = proj["overall"]["availability_rate"]
        alerts = proj["overall"]["alert_count"]
        print(f"\n  [{name}] 空き率 {rate}% / アラート {alerts}日")
        for day, info in proj["days"].items():
            mark = " [!]" if info["alert"] else ""
            print(f"    {day}: {info['available_slots']}/{info['total_slots']} ({info['availability_rate']}%){mark}")


if __name__ == "__main__":
    main()
