from datetime import datetime
from hashlib import sha256
from html import unescape
import json
import re
import subprocess

from src import config
from src.logger import logger


class CoolCliError(RuntimeError):
    pass


class CoolCliClient:
    def __init__(self, executable):
        self.executable = executable

    def fetch_assignments(self):
        courses = self._read_list("course", "list")
        if any(not course.get("id") for course in courses):
            raise CoolCliError("ntucool returned a course without an ID")

        assignments = {}
        errors = 0
        courses_loaded = 0
        for course_id in dict.fromkeys(str(course["id"]) for course in courses):
            try:
                rows = self._read_list("assignment", "list", "--course", course_id)
                dated = [
                    self._build_assignment(course_id, row) for row in rows
                    if row.get("due_at") and row.get("published") is not False
                ]
            except (CoolCliError, KeyError, TypeError, ValueError) as exc:
                logger.warning(f"Could not load assignments for COOL course {course_id}: {exc}")
                errors += 1
                continue

            courses_loaded += 1
            submissions = {}
            if dated:
                try:
                    submissions = self._read_submissions(course_id)
                except (CoolCliError, KeyError) as exc:
                    logger.warning(f"Could not load submissions for COOL course {course_id}: {exc}")
                    errors += 1

            for assignment in dated:
                assignment["submitted"] = submissions.get(assignment["assignment_id"])
                assignments[assignment["uid"]] = assignment

        if courses and not courses_loaded:
            raise CoolCliError("Could not load assignments from any active COOL course")

        logger.info(f"Loaded {len(assignments)} dated assignments from {courses_loaded} COOL courses.")
        return list(assignments.values()), errors

    def _read_list(self, *args):
        try:
            result = subprocess.run(
                [self.executable, "--json", *args],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise CoolCliError(f"ntucool {' '.join(args)} failed to run: {exc}") from exc

        if result.returncode:
            raise CoolCliError(
                f"ntucool {' '.join(args)} exited with code {result.returncode}. "
                "Check 'cool whoami' and course access."
            )
        try:
            rows = json.loads(result.stdout)
        except ValueError as exc:
            raise CoolCliError(f"ntucool {' '.join(args)} returned invalid JSON") from exc
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise CoolCliError(f"ntucool {' '.join(args)} did not return a list of records")
        return rows

    def _read_submissions(self, course_id):
        return {
            str(row["assignment_id"]): (
                bool(row.get("submitted_at"))
                or row.get("workflow_state") in ("submitted", "graded", "pending_review")
            )
            for row in self._read_list("submission", "mine", "--course", course_id)
        }

    def _build_assignment(self, course_id, row):
        assignment_id = str(row["id"])
        if not assignment_id.isdecimal():
            raise ValueError("assignment ID is missing or invalid")
        title = row.get("name") or "無標題作業"
        url = f"{config.COOL_BASE_URL}/courses/{course_id}/assignments/{assignment_id}"
        description = row.get("description") or ""
        description = re.sub(r"<br\b[^>]*>|</(?:p|div|li)>", "\n", description, flags=re.I)
        description = unescape(re.sub(r"<[^>]*>", "", description)).strip()
        link = f"🔗 {url}"
        description = f"{description}\n\n{link}" if description else link
        due_date = datetime.fromisoformat(row["due_at"].replace("Z", "+00:00"))
        due_date_iso = due_date.isoformat()
        return {
            "uid": f"event-assignment-{assignment_id}",
            "title": title,
            "description": description,
            "course_id": course_id,
            "assignment_id": assignment_id,
            "due_date": due_date,
            "due_date_iso": due_date_iso,
            "hash": sha256(f"{title}|{description}|{due_date_iso}".encode("utf-8")).hexdigest(),
        }
