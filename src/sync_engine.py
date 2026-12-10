import json
import os
import re
from urllib.parse import unquote, urlsplit
from src.todo_client import TodoClient
from src import config
import requests
from datetime import datetime
from src.logger import logger

class SyncEngine:
    def __init__(self, todo_client: TodoClient):
        self.todo_client = todo_client
        self.state_file = config.SYNC_STATE_FILE
        self.state = self._load_state()

    def _load_state(self):
        if os.path.exists(self.state_file):
            with open(self.state_file, 'r', encoding='utf-8') as f:
                return json.load(f)
        return {}

    def _save_state(self):
        with open(self.state_file, 'w', encoding='utf-8') as f:
            json.dump(self.state, f, indent=4)

    def sync(self, assignments, source_errors=0):
        list_name = config.TODO_LIST_NAME
        list_id = self.todo_client.get_or_create_list(list_name)
        self._migrate_override_tasks(list_id, assignments)
        reminder_mins = config.REMINDER_MINUTES_BEFORE
        
        stats = {"created": 0, "updated": 0, "completed": 0, "skipped": 0, "errors": source_errors}

        
        for idx, assignment in enumerate(assignments):
            uid = assignment['uid']
            
            try:
                submitted = assignment.get("submitted")
                completion_payload = {"status": "completed"} if submitted is True else None

                if uid not in self.state:
                    # New task
                    logger.info(f"[{idx+1}/{len(assignments)}] Creating new task: {assignment['title']}")
                    task_id = self.todo_client.create_task(list_id, assignment, reminder_mins, completion_payload)
                    self.state[uid] = {
                        "taskId": task_id,
                        "hash": assignment['hash'],
                        "submitted": submitted is True
                    }
                    stats["created"] += 1
                    if submitted is True:
                        stats["completed"] += 1
                else:
                    # Existing task - check if changed
                    saved_hash = self.state[uid].get('hash')
                    current_hash = assignment['hash']
                    task_id = self.state[uid].get('taskId')
                    was_submitted = self.state[uid].get('submitted') is True
                    
                    if not task_id:
                        # Corrupted state
                        logger.warning(f"[{idx+1}/{len(assignments)}] Recovering orphaned task: {assignment['title']}")
                        task_id = self.todo_client.create_task(list_id, assignment, reminder_mins, completion_payload)
                        self.state[uid] = {
                            "taskId": task_id,
                            "hash": current_hash,
                            "submitted": submitted is True
                        }
                        stats["created"] += 1
                        if submitted is True:
                            stats["completed"] += 1
                    elif saved_hash != current_hash:
                        # Task content updated in Canvas
                        logger.info(f"[{idx+1}/{len(assignments)}] Updating changed task: {assignment['title']}")
                        try:
                            self.todo_client.update_task(list_id, task_id, assignment, reminder_mins, completion_payload)
                        except requests.exceptions.HTTPError as e:
                            if e.response is not None and e.response.status_code == 404:
                                logger.warning(f"[{idx+1}/{len(assignments)}] Task missing in To Do, recreating: {assignment['title']}")
                                task_id = self.todo_client.create_task(list_id, assignment, reminder_mins, completion_payload)
                                self.state[uid]['taskId'] = task_id
                            else:
                                raise
                        self.state[uid]['hash'] = current_hash
                        if submitted is True:
                            self.state[uid]['submitted'] = True
                            if not was_submitted:
                                stats["completed"] += 1
                        stats["updated"] += 1
                    elif submitted is True and not was_submitted:
                        logger.info(f"[{idx+1}/{len(assignments)}] Marking submitted task complete: {assignment['title']}")
                        try:
                            self.todo_client.update_task_status(list_id, task_id, "completed")
                        except requests.exceptions.HTTPError as e:
                            if e.response is not None and e.response.status_code == 404:
                                logger.warning(f"[{idx+1}/{len(assignments)}] Task missing in To Do, recreating: {assignment['title']}")
                                task_id = self.todo_client.create_task(list_id, assignment, reminder_mins, completion_payload)
                                self.state[uid]['taskId'] = task_id
                            else:
                                raise
                        self.state[uid]['submitted'] = True
                        stats["completed"] += 1
                    else:
                        logger.info(f"[{idx+1}/{len(assignments)}] No change for: {assignment['title']}")
                        stats["skipped"] += 1

            except Exception as e:
                logger.error(f"Error syncing task '{assignment['title']}': {str(e)}")
                stats["errors"] += 1
                
        # Update the sync status task
        self._update_sync_status_task(list_id, stats)
        
        # Persist state
        self._save_state()
        
        logger.info("--- Sync Summary ---")
        logger.info(f"Tasks Created: {stats['created']}")
        logger.info(f"Tasks Updated: {stats['updated']}")
        logger.info(f"Tasks Completed: {stats['completed']}")
        logger.info(f"Tasks Skipped: {stats['skipped']}")
        logger.info(f"Sync Errors:   {stats['errors']}")

    def _migrate_override_tasks(self, list_id, assignments):
        # A legacy override UID identifies the override, so recover the assignment ID from its task link.
        override_keys = {
            item["taskId"]: uid for uid, item in self.state.items()
            if uid.startswith("event-assignment-override-") and item.get("taskId")
        }
        untracked = {
            (item["course_id"], item["assignment_id"]): item["uid"]
            for item in assignments if item["uid"] not in self.state
        }
        if not override_keys or not untracked:
            return

        cool_hosts = {"cool.ntu.edu.tw", urlsplit(config.COOL_BASE_URL).netloc}
        for task in self.todo_client.list_task_bodies(list_id):
            old_uid = override_keys.get(task["id"])
            if not old_uid:
                continue

            body = task.get("body", {}).get("content") or ""
            matches = set()
            for url in re.findall(r"https?://[^\s<>\"']+", body):
                link = urlsplit(unquote(url))
                if link.netloc not in cool_hosts:
                    continue
                context = link.path + "?" + link.query + "#" + link.fragment
                course = re.search(r"(?:courses/|course[_/])(\d+)", context)
                assignment = re.search(r"(?:assignments/|assignment[_/])(\d+)", context)
                if course and assignment:
                    matches.add((course[1], assignment[1]))

            if len(matches) == 1:
                uid = untracked.pop(matches.pop(), None)
                if uid:
                    self.state[uid] = self.state.pop(old_uid)
                    logger.info(f"Linked existing assignment override task to {uid}.")
        
    def _update_sync_status_task(self, list_id, stats):
        try:
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            title = f"🔄 Last Sync: {now_str}"
            body = (
                f"✅ Last sync run at {now_str}.\n\n"
                f"--- Stats for this run ---\n"
                f"Tasks Created: {stats['created']}\n"
                f"Tasks Updated: {stats['updated']}\n"
                f"Tasks Completed: {stats['completed']}\n"
                f"Tasks Skipped: {stats['skipped']}\n"
                f"Sync Errors: {stats['errors']}\n\n"
                "This task updates automatically for monitoring. If you check it off, it will be un-completed on the next run."
            )
            
            pseudo_assignment = {
                "title": title,
                "description": body,
                "due_date": None,
                "due_date_iso": None
            }
            
            uid = "__sync_status__"
            task_id = self.state.get(uid, {}).get("taskId")
            extra_payload = {"status": "notStarted"}
            
            if not task_id:
                task_id = self.todo_client.create_task(list_id, pseudo_assignment, 0, extra_payload)
                self.state[uid] = {"taskId": task_id}
                logger.info(f"Created sync status tracking task.")
            else:
                try:
                    self.todo_client.update_task(list_id, task_id, pseudo_assignment, 0, extra_payload)
                    logger.info(f"Updated sync status tracking task.")
                except requests.exceptions.HTTPError as e:
                    if e.response.status_code == 404:
                        # Task was deleted by the user, recreate it
                        task_id = self.todo_client.create_task(list_id, pseudo_assignment, 0, extra_payload)
                        self.state[uid] = {"taskId": task_id}
                        logger.info(f"Recreated missing sync status tracking task.")
                    else:
                        raise e
        except Exception as e:
            if hasattr(e, 'response') and e.response is not None:
                logger.error(f"Failed to update sync status tracking task: {e.response.status_code} - {e.response.text}")
            else:
                logger.error(f"Failed to update sync status tracking task: {e}")
