"""Count Gemini model POST attempts in every inherited Python process."""

import json
import os
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

counter_path = os.environ.get("CS224V_HTTP_COUNTER")
if counter_path:
    try:
        import fcntl
        import requests
    except Exception:
        # Python normally ignores startup-hook errors. Stop instead of running uncapped.
        os._exit(121)

    original_post = requests.post

    def safe_text(value, headers):
        text = str(value)
        for name, header in headers.items():
            if str(name).lower() == "authorization":
                pieces = str(header).split(None, 1)
                if len(pieces) == 2 and pieces[0].lower() == "bearer":
                    text = text.replace(pieces[1], "[REDACTED]")
        text = re.sub(r"(?i)bearer\s+\S+", "Bearer [REDACTED]", text)
        return text[:1000]

    def save_attempt(record):
        # Append metadata only: no request bodies, headers, or successful content.
        log_path = Path(counter_path).with_name("http_attempts.jsonl")
        with log_path.open("a") as log:
            fcntl.flock(log, fcntl.LOCK_EX)
            log.write(json.dumps(record) + "\n")
            log.flush()

    def limited_post(url, *args, **kwargs):
        address = urlsplit(str(url))
        is_model_request = (
            address.hostname == "generativelanguage.googleapis.com"
            and address.path.rstrip("/") == "/v1beta/openai/chat/completions"
        )
        if is_model_request:
            # A file lock makes the cap work across LOCA's spawned processes.
            with open(counter_path, "r+") as counter:
                fcntl.flock(counter, fcntl.LOCK_EX)
                state = json.load(counter)
                if state["attempts"] >= state["limit"]:
                    raise SystemExit("Stopped: 20 Gemini model POST attempts reached.")
                interval = state.get("min_interval_seconds", 0)
                previous = state.get("last_request_monotonic")
                if previous is not None:
                    time.sleep(max(0, interval - (time.monotonic() - previous)))
                state["last_request_monotonic"] = time.monotonic()
                state["attempts"] += 1
                counter.seek(0)
                json.dump(state, counter, indent=2)
                counter.truncate()
                counter.flush()
                attempt = state["attempts"]
            # A redirect could otherwise issue an uncounted second HTTP POST.
            kwargs["allow_redirects"] = False
        else:
            return original_post(url, *args, **kwargs)

        record = {"attempt": attempt}
        try:
            response = original_post(url, *args, **kwargs)
        except Exception as error:
            record["network_exception_class"] = type(error).__name__
            save_attempt(record)
            raise
        record["http_status"] = getattr(response, "status_code", None)
        try:
            data = response.json()
        except (AttributeError, ValueError, TypeError):
            data = {}
        if isinstance(data, list) and len(data) == 1 and isinstance(data[0], dict):
            data = data[0]
        if not isinstance(data, dict):
            data = {}
        headers = kwargs.get("headers") or {}
        record["finish_reasons"] = [
            safe_text(choice.get("finish_reason"), headers)
            for choice in data.get("choices", []) if isinstance(choice, dict)
        ]
        error = data.get("error")
        if isinstance(error, dict):
            record["api_error"] = {
                "status": safe_text(error.get("status", ""), headers),
                "message": safe_text(error.get("message", ""), headers),
            }
        elif error is not None:
            record["api_error"] = {"message": safe_text(error, headers)}
        usage = data.get("usage")
        if isinstance(usage, dict):
            record["usage"] = {name: value for name, value in usage.items()
                               if isinstance(value, (int, float)) and not isinstance(value, bool)}
        save_attempt(record)
        return response

    limited_post.cs224v_request_guard = True
    requests.post = limited_post
