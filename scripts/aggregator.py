#!/usr/bin/env python3
"""
Aggregator - data/ 内の全JSONを集約し、日ごとの空き率・アラートを算出
出力: data/master_status.json
"""

import json
from pathlib import Path


ALERT_THRESHOLD = 70.0  # 空き率がこの値未満で alert: true
AVAILABLE_SYMBOLS = {"◯", "△"}


def calc_day_stats(slots: dict) -> dict:
    """1日分のスロット辞書から統計を算出"""
    total = len(slots)
    available = sum(1 for v in slots.values() if v in AVAILABLE_SYMBOLS)
    rate = (available / total * 100) if total > 0 else 0.0

    return {
        "total_slots": total,
        "available_slots": available,
        "availability_rate": round(rate, 1),
        "alert": rate < ALERT_THRESHOLD,
    }


def aggregate(data_dir: Path) -> dict:
    """data/ 内の全JSONを読み込み、プロジェクト×日ごとに集計"""
    json_files = sorted(data_dir.glob("*.json"))
    # master_status.json 自身は除外
    json_files = [f for f in json_files if f.name != "master_status.json"]

    if not json_files:
        print("JSONファイルが見つかりません")
        return {}

    print(f"対象ファイル: {len(json_files)}")

    projects = {}

    for fpath in json_files:
        with open(fpath, "r", encoding="utf-8") as f:
            data = json.load(f)

        # プロジェクト名をファイル名から抽出 (例: ProjectA_20260318 → ProjectA)
        parts = fpath.stem.split("_")
        project_name = parts[0] if parts else fpath.stem

        schedule = data.get("schedule", {})
        if not schedule:
            print(f"  {fpath.name}: schedule が空、スキップ")
            continue

        days = {}
        total_all = 0
        available_all = 0
        alert_days = []

        for day_key, slots in schedule.items():
            stats = calc_day_stats(slots)
            days[day_key] = stats

            total_all += stats["total_slots"]
            available_all += stats["available_slots"]
            if stats["alert"]:
                alert_days.append(day_key)

        overall_rate = (available_all / total_all * 100) if total_all > 0 else 0.0

        projects[project_name] = {
            "source_file": fpath.name,
            "date_range_start": data.get("date_range_start", ""),
            "days": days,
            "overall": {
                "total_slots": total_all,
                "available_slots": available_all,
                "availability_rate": round(overall_rate, 1),
                "alert_days": alert_days,
                "alert_count": len(alert_days),
            },
        }

        print(f"  {fpath.name} → {project_name}: "
              f"{len(days)}日, 空き率={overall_rate:.1f}%, "
              f"アラート={len(alert_days)}日")

    return projects


def main():
    base_dir = Path(__file__).parent.parent
    data_dir = base_dir / "data"

    projects = aggregate(data_dir)
    if not projects:
        return

    result = {
        "generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "alert_threshold_pct": ALERT_THRESHOLD,
        "projects": projects,
    }

    output_path = data_dir / "master_status.json"
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    print(f"\n→ {output_path}")

    # サマリー表示
    print("\n=== マスターステータス ===")
    for name, proj in projects.items():
        ov = proj["overall"]
        print(f"\n  [{name}] 全体空き率: {ov['availability_rate']}% "
              f"({ov['available_slots']}/{ov['total_slots']})")
        for day_key, stats in proj["days"].items():
            flag = " ⚠ ALERT" if stats["alert"] else ""
            print(f"    {day_key}: {stats['availability_rate']}% "
                  f"({stats['available_slots']}/{stats['total_slots']}){flag}")


if __name__ == "__main__":
    main()
