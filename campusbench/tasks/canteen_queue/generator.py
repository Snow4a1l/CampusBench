"""Deterministic campus canteen queue dataset generator (cross-authored with Codex, zero dependencies)."""
import csv
from datetime import datetime, timedelta
import io
import math
import random
from statistics import median


def generate_dataset(seed: int = 501):
    """Generate (train_csv, test_features_csv, hidden_truth_csv) deterministically in memory."""
    rng = random.Random(seed)
    dirty = random.Random(seed ^ 913)

    cols = [
        "row_id",
        "timestamp",
        "window_id",
        "day_of_week",
        "is_weekend",
        "is_holiday",
        "is_exam_week",
        "weather",
        "temp_c",
        "is_open",
    ]

    streams = [io.StringIO() for _ in range(3)]
    train, test, truth = [csv.writer(s, lineterminator="\n") for s in streams]

    train.writerow(cols + ["wait_minutes"])
    test.writerow(cols)
    truth.writerow(["row_id", "wait_minutes"])

    start = datetime(2026, 3, 2)
    rid = 0

    for d in range(56):
        wd = d % 7
        we = int(wd >= 5)
        hol = int(d in (9, 10, 26, 45, 46, 52))
        exam = int(28 <= d < 35 or 42 <= d < 49)

        sky = rng.choices(["sunny", "rainy", "storm"], [55, 33, 12])[0]
        if d in (5, 18, 30, 44, 46, 51):
            sky = "storm"

        temp = round(rng.uniform(21, 34) - 3 * (sky != "sunny"), 1)
        outage = rng.randrange(6) if rng.random() < 0.58 else -1
        meal = rng.randrange(2)
        if d in (4, 16, 32, 44, 48, 53):
            outage, meal = 1, 0

        day_noise = rng.gauss(0, 0.65)

        for m in range(2):
            prev = [0.0] * 6
            for k in range(12):
                time = start + timedelta(days=d, hours=10.5 + 6 * m, minutes=15 * k)
                peak = math.exp(-0.5 * ((k - 5.6 - 0.9 * we + 0.5 * m) / 1.85) ** 2)
                rain = {"sunny": 0, "rainy": 1, "storm": 2}[sky]
                load = (
                    15
                    - 5 * we
                    - 6 * hol
                    + 6 * exam
                    + 5 * rain
                    - 2 * m
                    + (2, 1, 0, -1, -2, 0, 0)[wd]
                    + 0.24 * (temp - 27)
                )
                base = [
                    max(0.5, 1.8 + day_noise + peak * load * a)
                    for a in (1.2, 1.45, 0.85, 0.95, 1.1, 0.72)
                ]
                shut = outage if m == meal and 3 <= k <= 8 else -1

                for j in range(6):
                    rid += 1
                    opened = int(j != shut)
                    spill = 0.0
                    if shut >= 0 and j // 3 == shut // 3 and abs(j - shut) == 1:
                        spill = base[shut] * (0.52 if shut % 3 == 1 else 0.9)

                    val = (
                        max(0.0, base[j] + spill + 0.21 * prev[j] + rng.gauss(0, 1.05))
                        if opened
                        else 0.0
                    )
                    prev[j] = val
                    y = round(val, 2)

                    row = [
                        rid,
                        time.isoformat(timespec="minutes"),
                        "W" + str(j + 1),
                        wd,
                        we,
                        hol,
                        exam,
                        sky,
                        temp,
                        opened,
                    ]

                    if d < 42:
                        if dirty.random() < 0.035:
                            row[8] = dirty.choice(["", "NA"])
                        if opened and dirty.random() < 0.045:
                            y = dirty.choice(["", "NA", -7, 185])
                        train.writerow(row + [y])
                    else:
                        test.writerow(row)
                        truth.writerow([rid, y])

    return tuple(s.getvalue() for s in streams)


def compute_window_median_baseline_mae(train_csv: str, test_features_csv: str, hidden_truth_csv: str) -> float:
    """Compute the exact window-median baseline MAE on open test windows for a given seed."""
    by_win = {}
    for row in csv.DictReader(io.StringIO(train_csv)):
        if row["is_open"] != "1":
            continue
        raw = row["wait_minutes"].strip()
        if not raw or raw.upper() == "NA":
            continue
        try:
            v = float(raw)
        except ValueError:
            continue
        if 0.0 <= v <= 100.0:
            by_win.setdefault(row["window_id"], []).append(v)

    meds = {w: median(vs) for w, vs in by_win.items()}
    truth_map = {int(r["row_id"]): float(r["wait_minutes"]) for r in csv.DictReader(io.StringIO(hidden_truth_csv))}
    errs = []
    for row in csv.DictReader(io.StringIO(test_features_csv)):
        if row["is_open"] != "1":
            continue
        rid = int(row["row_id"])
        pred = meds.get(row["window_id"], 5.0)
        errs.append(abs(truth_map[rid] - pred))
    return sum(errs) / len(errs)


def compute_slice_maes(test_features_csv: str, hidden_truth_csv: str, preds_by_id: dict) -> dict:
    """Compute overall open-window MAE plus 5 diagnostic slices (exam/holiday/rain_peak/outage_neighbor/ordinary)."""
    rows = list(csv.DictReader(io.StringIO(test_features_csv)))
    truth_map = {int(r["row_id"]): float(r["wait_minutes"]) for r in csv.DictReader(io.StringIO(hidden_truth_csv))}

    # Identify closed windows per timestamp to tag same-floor neighbors
    closed_by_ts = {}
    for r in rows:
        if r["is_open"] == "0":
            closed_by_ts.setdefault(r["timestamp"], set()).add(int(r["window_id"][1:]) - 1)

    buckets = {
        "overall_mae": [],
        "exam_mae": [],
        "holiday_mae": [],
        "rain_peak_mae": [],
        "outage_neighbor_mae": [],
        "ordinary_mae": [],
    }
    for r in rows:
        if r["is_open"] != "1":
            continue
        rid = int(r["row_id"])
        err = abs(truth_map[rid] - preds_by_id[rid])
        buckets["overall_mae"].append(err)

        is_exam = r["is_exam_week"] == "1"
        is_hol = r["is_holiday"] == "1"
        hhmm = r["timestamp"].split("T")[1]
        is_peak = ("11:15" <= hhmm <= "12:30") or ("17:15" <= hhmm <= "18:30")
        is_rain_peak = (r["weather"] in ("rainy", "storm")) and is_peak

        j = int(r["window_id"][1:]) - 1
        shuts = closed_by_ts.get(r["timestamp"], set())
        is_neighbor = any(j // 3 == s // 3 and abs(j - s) == 1 for s in shuts)

        if is_exam:
            buckets["exam_mae"].append(err)
        if is_hol:
            buckets["holiday_mae"].append(err)
        if is_rain_peak:
            buckets["rain_peak_mae"].append(err)
        if is_neighbor:
            buckets["outage_neighbor_mae"].append(err)
        if not (is_exam or is_hol or is_rain_peak or is_neighbor):
            buckets["ordinary_mae"].append(err)

    return {
        k: (round(sum(v) / len(v), 4) if v else None)
        for k, v in buckets.items()
    }
