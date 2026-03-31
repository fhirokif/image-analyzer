"""
Lステップ予約データ自動取得スクリプト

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
TOKEN_FILE = SESSION_DIR / "reserve_token.json"

SALON_KEY = "lFKxgVf23N"
API_BASE = "https://reserve-api.liny.jp/exapi"

WEEKDAYS = ["月", "火", "水", "木", "金", "土", "日"]


def get_token():
    """保存済みトークンファイルから reserve_token を取得"""
    if not TOKEN_FILE.exists():
        print("ERROR: トークンファイルが見つかりません")
        print("先に login_qr.py を実行してください:")
        print("  python3 scripts/login_qr.py")
        sys.exit(1)

    data = json.loads(TOKEN_FILE.read_text())
    token = data.get("reserve_token")
    if not token:
        print("ERROR: reserve_token が空です。再ログインしてください:")
        print("  python3 scripts/login_qr.py")
        sys.exit(1)

    return token


def api_call(token, endpoint, body=None):
    """API 呼び出しヘルパー"""
    headers = {
        "X-Linebot-Reserve-Auth-Token": token,
        "Content-Type": "application/json",
    }
    url = f"{API_BASE}/salon/{SALON_KEY}/{endpoint}"
    data = json.dumps(body).encode() if body else None
    method = "POST" if data else "GET"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read())


def fetch_all_data(token):
    """全データを取得: initialize + status_month + status_week"""
    results = {}

    # 1. salon initialize
    try:
        results["initialize"] = api_call(token, "initialize")
        print("  salon/initialize: OK")
    except Exception as e:
        print(f"  salon/initialize: {e}")

    # 2. status_month (今月と来月)
    now = datetime.now()
    for month_offset in range(2):
        if month_offset == 0:
            target_year, target_month = now.year, now.month
        else:
            next_m = now.month + 1
            target_year = now.year + (1 if next_m > 12 else 0)
            target_month = next_m if next_m <= 12 else 1

        try:
            key = f"status_month_{target_year}_{target_month:02d}"
            results[key] = api_call(token, "status_month", {
                "year": target_year, "month": target_month
            })
            print(f"  {key}: OK")
        except Exception as e:
            print(f"  status_month ({target_year}-{target_month:02d}): {e}")

    # 3. status_week (今日起点で2週間分) - date文字列形式で呼ぶ
    for week_offset in range(2):
        target = now + timedelta(weeks=week_offset)
        date_str = target.strftime("%Y-%m-%d")
        try:
            key = f"status_week_{target.strftime('%Y%m%d')}"
            results[key] = api_call(token, "status_week", {"date": date_str})
            print(f"  {key}: OK")
        except Exception as e:
            print(f"  status_week ({date_str}): {e}")

    return results


def convert_to_dashboard_format(api_data):
    """API レスポンスをダッシュボード用の JSON 形式に変換

    status_week のデータ形式:
      start_times: ["09:00", "09:30", ...]
      data: {"2026-03-31": ["11:30", "12:00", ...], "2026-04-01": [], ...}
      required_time: 120

    各日付のvalue = 空き時間帯のリスト（リストにある = ◯、ない = ×）
    value が false の場合は予約受付期間外
    """
    generated_at = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")

    # initialize からプロジェクト名・コース名を取得
    init_data = api_data.get("initialize", {})
    web_config = init_data.get("salon_web_config", {})
    course_name = web_config.get("alt_course_name", "")
    salon_shop = init_data.get("salon_shop", {})
    project_name = course_name or salon_shop.get("name") or "Lステップ予約"

    # order_period（予約受付期間）を取得
    order_period = web_config.get("order_period", {})
    period_from = order_period.get("from", "")[:10]  # "2026-03-31"
    period_to = order_period.get("to", "")[:10]  # "2026-04-07"

    # 全 status_week データを統合して日別スロットを構築
    all_start_times = set()
    day_slots = {}  # {"2026-03-31": ["11:30", "12:00", ...], ...}

    for key, data in sorted(api_data.items()):
        if not key.startswith("status_week_"):
            continue
        if not isinstance(data, dict):
            continue

        start_times = data.get("start_times", [])
        all_start_times.update(start_times)

        week_data = data.get("data", {})
        for date, slots in week_data.items():
            if slots is False:
                continue  # 予約受付期間外
            # order_period の範囲外は除外
            if period_to and date > period_to:
                continue
            if period_from and date < period_from:
                continue
            if isinstance(slots, list) and date not in day_slots:
                day_slots[date] = {
                    "available": set(slots),
                    "start_times": start_times,
                }

    all_start_times = sorted(all_start_times)

    if not day_slots:
        print("  WARNING: 有効な週間データがありません")
        # status_month から日単位のサマリーを生成
        return _convert_month_only(api_data, generated_at, project_name)

    # 日別のスケジュール & サマリーを構築
    schedule = {}
    days_summary = {}
    alert_threshold = 70.0

    for date in sorted(day_slots.keys()):
        info = day_slots[date]
        available_set = info["available"]
        times = info["start_times"] or all_start_times
        total = len(times)

        if total == 0:
            continue

        dt = datetime.strptime(date, "%Y-%m-%d")
        day_label = f"{dt.month}/{dt.day}({WEEKDAYS[dt.weekday()]})"

        day_schedule = {}
        available_count = 0
        for t in times:
            if t in available_set:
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

    # プロジェクト詳細ファイル保存
    date_range = sorted(day_slots.keys())
    detail = {
        "source": "liny_api",
        "project_name": project_name,
        "date_range_start": date_range[0] if date_range else "",
        "date_range_end": date_range[-1] if date_range else "",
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
            detail["summary"][day] = f"◯={avail}, ×={booked} ({', '.join(booked_times[:5])}{'...' if len(booked_times) > 5 else ''})"

    safe_name = project_name.replace("/", "_").replace(" ", "_")[:30]
    start_date = date_range[0].replace("-", "") if date_range else "unknown"
    detail_filename = f"{safe_name}_{start_date}.json"
    detail_path = DATA_DIR / detail_filename
    detail_path.write_text(json.dumps(detail, ensure_ascii=False, indent=2))
    print(f"  保存: {detail_path}")

    # 全体集計
    total_all = sum(d["total_slots"] for d in days_summary.values())
    avail_all = sum(d["available_slots"] for d in days_summary.values())
    alert_days = [d for d, s in days_summary.items() if s["alert"]]

    projects = {
        project_name: {
            "source_file": detail_filename,
            "date_range_start": date_range[0] if date_range else "",
            "date_range_end": date_range[-1] if date_range else "",
            "days": days_summary,
            "overall": {
                "total_slots": total_all,
                "available_slots": avail_all,
                "availability_rate": round(avail_all / total_all * 100, 1) if total_all > 0 else 0,
                "alert_days": alert_days,
                "alert_count": len(alert_days),
            },
        }
    }

    master = {
        "generated_at": generated_at,
        "alert_threshold_pct": alert_threshold,
        "projects": projects,
    }

    # master_status.json 保存
    master_path = DATA_DIR / "master_status.json"
    master_path.write_text(json.dumps(master, ensure_ascii=False, indent=2))
    print(f"  保存: {master_path}")

    # raw_api_response.json 保存
    raw_path = DATA_DIR / "raw_api_response.json"
    raw_path.write_text(json.dumps(api_data, ensure_ascii=False, indent=2, default=str))
    print(f"  保存: {raw_path}")

    return master


def _convert_month_only(api_data, generated_at, project_name):
    """status_week がない場合、status_month だけで月間サマリーを生成"""
    days_summary = {}
    alert_threshold = 70.0

    for key, data in sorted(api_data.items()):
        if not key.startswith("status_month_"):
            continue
        if not isinstance(data, dict):
            continue

        month_data = data.get("data", {})
        for date, has_availability in sorted(month_data.items()):
            if date in days_summary:
                continue
            dt = datetime.strptime(date, "%Y-%m-%d")
            day_label = f"{dt.month}/{dt.day}({WEEKDAYS[dt.weekday()]})"
            days_summary[day_label] = {
                "date": date,
                "total_slots": 1,
                "available_slots": 1 if has_availability else 0,
                "availability_rate": 100.0 if has_availability else 0.0,
                "alert": not has_availability,
            }

    total_all = sum(d["total_slots"] for d in days_summary.values())
    avail_all = sum(d["available_slots"] for d in days_summary.values())
    alert_days = [d for d, s in days_summary.items() if s["alert"]]

    projects = {
        project_name: {
            "source_file": "",
            "date_range_start": "",
            "date_range_end": "",
            "days": days_summary,
            "overall": {
                "total_slots": total_all,
                "available_slots": avail_all,
                "availability_rate": round(avail_all / total_all * 100, 1) if total_all > 0 else 0,
                "alert_days": alert_days,
                "alert_count": len(alert_days),
            },
        }
    }

    master = {
        "generated_at": generated_at,
        "alert_threshold_pct": alert_threshold,
        "projects": projects,
    }

    master_path = DATA_DIR / "master_status.json"
    master_path.write_text(json.dumps(master, ensure_ascii=False, indent=2))
    print(f"  保存: {master_path}")

    raw_path = DATA_DIR / "raw_api_response.json"
    raw_path.write_text(json.dumps(api_data, ensure_ascii=False, indent=2, default=str))
    print(f"  保存: {raw_path}")

    return master


def main():
    print("=" * 50)
    print("Lステップ予約データ自動取得")
    print("=" * 50)

    DATA_DIR.mkdir(exist_ok=True)

    # トークン取得
    print("\n[1] トークン読み込み...")
    token = get_token()
    print("  reserve_token: OK")

    # API からデータ取得
    print("\n[2] API からデータ取得...")
    api_data = fetch_all_data(token)

    if not api_data:
        print("WARNING: API からデータが取得できませんでした")
        sys.exit(1)

    # データ変換＆保存
    print("\n[3] ダッシュボード用データに変換...")
    master = convert_to_dashboard_format(api_data)

    print("\n完了!")
    print(f"  プロジェクト数: {len(master['projects'])}")
    for name, proj in master["projects"].items():
        rate = proj["overall"]["availability_rate"]
        alerts = proj["overall"]["alert_count"]
        print(f"  - {name}: 空き率 {rate}% / アラート {alerts}日")
        for day, info in proj["days"].items():
            mark = " [!]" if info["alert"] else ""
            print(f"    {day}: {info['available_slots']}/{info['total_slots']} ({info['availability_rate']}%){mark}")


if __name__ == "__main__":
    main()
