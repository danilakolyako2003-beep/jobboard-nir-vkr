
import asyncio
import csv
import itertools
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import asyncpg


BASE = Path(__file__).resolve().parents[1]
OUT = BASE / "nir_results"
REPEATS = 3

SUITES = {
    "unit": 14,
    "integration": 6,
    "api": 11,
}

DEFECTS = [
    (
        "D01", "validation", "Invalid email",
        "src/schemas/user.py",
        "class UserBase(BaseModel):\n    email: EmailStr",
        "class UserBase(BaseModel):\n    email: str",
    ),
    (
        "D02", "validation", "Negative salary",
        "src/schemas/job.py",
        "salary_from: int = Field(..., gt=0)",
        "salary_from: int",
    ),
    (
        "D03", "business_logic", "Equal salary limits",
        "src/schemas/job.py",
        'if field > values["salary_from"]:',
        'if field >= values["salary_from"]:',
    ),
    (
        "D04", "validation", "Numeric vacancy title",
        "src/schemas/job.py",
        "if not field.isnumeric():",
        "if field:",
    ),
    (
        "D05", "validation", "Password mismatch",
        "src/schemas/user.py",
        'if "password" in values and values["password"] != password:',
        "if False:",
    ),
    (
        "D06", "validation", "Short password",
        "src/schemas/user.py",
        "password: constr(min_length=8)",
        "password: constr(min_length=3)",
    ),
    (
        "D07", "authentication", "Incorrect password accepted",
        "src/core/security.py",
        "if not verify_password(password, user.hashed_password):",
        "if False:",
    ),
    (
        "D08", "authorization", "Unauthorized update",
        "src/db/repositories/jobs.py",
        "if job.user_id == user_db.id or user_db.is_superuser:\n"
        "            obj_dict = obj_in.dict(exclude_none=True)",
        "if user_db.is_company or user_db.is_superuser:\n"
        "            obj_dict = obj_in.dict(exclude_none=True)",
    ),
    (
        "D09", "database", "Incorrect stored salary",
        "src/db/repositories/jobs.py",
        'obj_dict["user_id"] = user_db.id\n'
        "        instance = self.model(**obj_dict)",
        'obj_dict["user_id"] = user_db.id\n'
        '        obj_dict["salary_from"] += 1\n'
        "        instance = self.model(**obj_dict)",
    ),
    (
        "D10", "business_logic", "Vacancy not archived",
        "src/db/repositories/jobs.py",
        "values(is_active=False, updated_at=datetime.utcnow())",
        "values(is_active=True, updated_at=datetime.utcnow())",
    ),
    (
        "D11", "data_integrity", "Duplicate email",
        "src/db/models/users.py",
        "email = Column(String, unique=True, index=True)",
        "email = Column(String, unique=False, index=True)",
    ),
    (
        "D12", "database", "Application not saved",
        "src/db/repositories/jobs.py",
        '{"user_id": user_db.id, "job_id": job_pk}\n'
        "        )\n"
        "        await db.execute(query)",
        '{"user_id": user_db.id, "job_id": job_pk}\n'
        "        )",
    ),
    (
        "D13", "error_handling", "Incorrect HTTP status",
        "src/db/repositories/jobs.py",
        'status_code=status.HTTP_404_NOT_FOUND, detail="There is no object"',
        'status_code=status.HTTP_400_BAD_REQUEST, detail="There is no object"',
    ),
    (
        "D14", "filtering", "Category filter ignored",
        "src/db/repositories/jobs.py",
        "self.model.category.in_([*job_categories]),\n"
        "                             self.model.is_active == true()",
        "self.model.is_active == true()",
    ),
]

BASELINE = ("B00", "baseline", "Original version", "", "", "")


def write_csv(path, rows):
    if not rows:
        return

    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def apply_defect(work, defect):
    defect_id, _, _, filename, old, new = defect

    if defect_id == "B00":
        return

    path = work / filename
    source = path.read_text(encoding="utf-8")

    if source.count(old) != 1:
        raise RuntimeError(f"Incorrect source match: {defect_id}")

    changed = source.replace(old, new, 1)
    compile(changed, str(path), "exec")
    path.write_text(changed, encoding="utf-8")


async def reset_database():
    connection = await asyncpg.connect(
        host="localhost",
        port=5432,
        user="postgres",
        password="admin",
        database="github_actions",
    )

    try:
        await connection.execute("DROP SCHEMA public CASCADE")
        await connection.execute("CREATE SCHEMA public")
    finally:
        await connection.close()


def run_suite(work, defect, repeat, suite):
    asyncio.run(reset_database())

    defect_id, category, description, _, _, _ = defect
    label = f"{defect_id}_r{repeat}_{suite}"

    xml_path = OUT / f"{label}.xml"
    log_path = OUT / f"{label}.log"

    command = [
        sys.executable,
        "-m", "pytest",
        "-o", "addopts=",
        "-q",
        "--tb=short",
        f"--junitxml={xml_path}",
        f"nir_tests/{suite}",
    ]

    start = time.perf_counter()

    process = subprocess.run(
        command,
        cwd=work,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        timeout=180,
    )

    elapsed = time.perf_counter() - start
    log_path.write_text(process.stdout, encoding="utf-8")

    cases = []

    if xml_path.exists():
        root = ET.parse(xml_path).getroot()
        cases = list(root.iter("testcase"))

    failed = sum(c.find("failure") is not None for c in cases)
    errors = sum(c.find("error") is not None for c in cases)
    skipped = sum(c.find("skipped") is not None for c in cases)

    valid = (
        process.returncode in (0, 1)
        and len(cases) == SUITES[suite]
        and errors == 0
        and skipped == 0
        and (process.returncode == 1) == (failed > 0)
    )

    status = "invalid"

    if valid:
        status = "detected" if failed else "not_detected"

    row = {
        "defect": defect_id,
        "category": category,
        "description": description,
        "repeat": repeat,
        "suite": suite,
        "total": len(cases),
        "passed": len(cases) - failed - errors - skipped,
        "failed": failed,
        "errors": errors,
        "skipped": skipped,
        "status": status,
        "duration_seconds": round(elapsed, 3),
        "commit": os.getenv("GITHUB_SHA", ""),
    }

    print(
        f"{label}: {status}, failed={failed}, "
        f"time={elapsed:.2f}s",
        flush=True,
    )

    return row


def build_combinations(results):
    grouped = {}

    for row in results:
        key = (row["defect"], row["repeat"])
        grouped.setdefault(key, {})[row["suite"]] = row

    output = []

    for (defect, repeat), rows in grouped.items():
        for size in range(1, 4):
            for combo in itertools.combinations(SUITES, size):
                selected = [rows[name] for name in combo]

                valid = all(
                    row["status"] != "invalid"
                    for row in selected
                )

                detected = any(
                    row["status"] == "detected"
                    for row in selected
                )

                duration = sum(
                    row["duration_seconds"]
                    for row in selected
                )

                output.append({
                    "defect": defect,
                    "category": selected[0]["category"],
                    "repeat": repeat,
                    "combination": "+".join(combo),
                    "detected": int(detected) if valid else "",
                    "valid": int(valid),
                    "duration_seconds": round(duration, 3),
                })

    return output


def main():
    if (
        os.getenv("GITHUB_ACTIONS") != "true"
        or os.getenv("NIR_EXPERIMENT") != "isolated"
    ):
        raise RuntimeError(
            "Run only in the isolated NIR experiment workflow"
        )

    OUT.mkdir(exist_ok=True)
    results = []
    rng = random.Random(42)

    manifest = [
        {
            "defect": d[0],
            "category": d[1],
            "description": d[2],
            "file": d[3],
            "before": d[4],
            "after": d[5],
        }
        for d in DEFECTS
    ]

    write_csv(OUT / "defects.csv", manifest)

    for repeat in range(1, REPEATS + 1):
        defects = DEFECTS.copy()
        rng.shuffle(defects)

        for defect in [BASELINE] + defects:
            with tempfile.TemporaryDirectory() as directory:
                work = Path(directory)

                shutil.copytree(BASE / "src", work / "src")
                shutil.copytree(
                    BASE / "nir_tests", work / "nir_tests"
                )
                shutil.copy2(
                    BASE / "pytest.ini", work / "pytest.ini"
                )

                (work / "src" / "static").mkdir(exist_ok=True)
                apply_defect(work, defect)

                suites = list(SUITES)
                rng.shuffle(suites)

                for suite in suites:
                    row = run_suite(
                        work, defect, repeat, suite
                    )

                    results.append(row)
                    write_csv(OUT / "results.csv", results)

                    if (
                        defect[0] == "B00"
                        and row["status"] != "not_detected"
                    ):
                        raise RuntimeError(
                            "Baseline validation failed"
                        )

    combinations = build_combinations(results)

    write_csv(
        OUT / "combinations.csv",
        combinations,
    )

    print("Experiment completed", flush=True)

    if any(row["status"] == "invalid" for row in results):
        raise RuntimeError("Some runs require investigation")


if __name__ == "__main__":
    main()
