"""
Chat logging utility for AI interactions.
"""

import contextlib
import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from colorama import Fore, Style

# Get project root for log directory
from primr.config.config import PROJECT_ROOT
from primr.utils.atomic_io import atomic_replace
from primr.utils.logging_config import get_logger
from primr.utils.security import mask_sensitive_data

logger = get_logger("chat_logger")

# Directory for storing chat logs
CHAT_LOG_DIR = Path(PROJECT_ROOT) / "logs" / "chat_history"
CHAT_LOG_DIR.mkdir(parents=True, exist_ok=True)


def get_log_file_path() -> Path:
    """Generates a log file path based on the current session timestamp."""
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    return CHAT_LOG_DIR / f"chat_log_{timestamp}.json"


def _safe_session_log_path(session_id: str) -> Path:
    import re

    sid = str(session_id or "general").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", sid) or sid in {".", ".."}:
        raise ValueError(f"Invalid chat log session_id: {session_id!r}")
    root = CHAT_LOG_DIR.resolve()
    candidate = (root / f"{sid}.json").resolve()
    if candidate.parent != root:
        raise ValueError(f"Chat log path escapes log directory: {session_id!r}")
    return candidate


def log_chat_interaction(prompt: Any, response: Any, session_id: str = "general") -> None:
    """
    Logs AI interactions (prompt and response) for debugging and explainability.

    - session_id: Identifies logs per company research session.
    - Stores conversations in JSON format for structured review.
    """
    from primr.utils.fs_safety import (
        path_contains_link_or_reparse_point,
        path_is_linked_or_nonregular_file,
    )

    try:
        log_file_path = _safe_session_log_path(session_id)
    except ValueError as e:
        logger.warning("Skipping chat log write: %s", e)
        return

    if path_contains_link_or_reparse_point(log_file_path) or path_is_linked_or_nonregular_file(
        log_file_path
    ):
        logger.warning(
            "Refusing to write chat log through link or reparse point: %s", log_file_path
        )
        return

    # Load existing logs if the file exists
    chat_history = []
    if log_file_path.exists():
        try:
            with open(log_file_path, encoding="utf-8") as f:
                chat_history = json.load(f)
        except json.JSONDecodeError:
            logger.warning("Corrupt chat log %s detected; starting a fresh log.", log_file_path)

    # Redact secrets before persisting. Chat logs are written directly to disk
    # (not routed through the logging SecretMaskingFilter), so an API key that
    # slips into a prompt or response would otherwise land in plaintext.
    chat_history.append(
        {
            "timestamp": datetime.now().isoformat(),
            "prompt": mask_sensitive_data(str(prompt)),
            "response": mask_sensitive_data(str(response)),
        }
    )

    tmp_path = log_file_path.with_suffix(f".{os.getpid()}.{time.time_ns()}.tmp")
    payload = json.dumps(chat_history, indent=4)
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write(payload)
        if os.name == "posix":
            with contextlib.suppress(OSError):
                os.chmod(tmp_path, 0o600)
        try:
            atomic_replace(tmp_path, log_file_path)
        except PermissionError as e:
            logger.warning(
                "Atomic chat-log save failed for %s; falling back to direct overwrite: %s",
                log_file_path,
                e,
            )
            if path_contains_link_or_reparse_point(
                log_file_path
            ) or path_is_linked_or_nonregular_file(log_file_path):
                raise OSError(f"Refusing to overwrite linked chat log: {log_file_path}") from e
            with open(log_file_path, "w", encoding="utf-8") as f:
                f.write(payload)
            if os.name == "posix":
                with contextlib.suppress(OSError):
                    os.chmod(log_file_path, 0o600)
    except Exception as e:
        logger.error("Failed to save chat log %s: %s", log_file_path, e)
    finally:
        with contextlib.suppress(OSError):
            if tmp_path.exists():
                tmp_path.unlink()


def read_chat_logs(session_id: str = "general") -> list[dict[str, Any]]:
    """Reads and returns chat logs for a given session."""
    try:
        log_file_path = _safe_session_log_path(session_id)
    except ValueError:
        return []

    if not log_file_path.exists():
        print(Fore.YELLOW + f"[WARNING] No logs found for session: {session_id}" + Style.RESET_ALL)
        return []

    try:
        with open(log_file_path, encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError:
        print(Fore.RED + f"[ERROR] Corrupt chat log file: {log_file_path}" + Style.RESET_ALL)
        return []


if __name__ == "__main__":
    # CLI Testing Mode
    while True:
        action = (
            input(
                Fore.BLUE
                + "\nEnter 'log' to save AI interaction, 'read' to view logs, or 'exit': "
                + Style.RESET_ALL
            )
            .strip()
            .lower()
        )

        if action == "log":
            prompt = input(Fore.CYAN + "Enter AI prompt: " + Style.RESET_ALL).strip()
            response = input(Fore.CYAN + "Enter AI response: " + Style.RESET_ALL).strip()
            session = (
                input(
                    Fore.CYAN + "Enter session ID (default: 'general'): " + Style.RESET_ALL
                ).strip()
                or "general"
            )
            log_chat_interaction(prompt, response, session)

        elif action == "read":
            session = (
                input(
                    Fore.CYAN
                    + "Enter session ID to read logs (default: 'general'): "
                    + Style.RESET_ALL
                ).strip()
                or "general"
            )
            logs = read_chat_logs(session)
            print(Fore.GREEN + f"\n[✔] Chat Logs for Session: {session}" + Style.RESET_ALL)
            for log in logs:
                print(
                    f"{log['timestamp']}: \n- **Prompt:** {log['prompt']}\n- **Response:** {log['response']}\n"
                )

        elif action == "exit":
            break

        else:
            print(
                Fore.RED
                + "[ERROR] Invalid input. Please enter 'log', 'read', or 'exit'."
                + Style.RESET_ALL
            )
