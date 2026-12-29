import json
import os
import tempfile
import threading


_json_lock = threading.RLock()


def openJsonFile(filePath):
    from utils.commonUtils import jsonFile as stateJsonFile
    from storage import StateSnapshot, database_enabled, load_state

    is_state_file = os.path.abspath(filePath) == os.path.abspath(stateJsonFile)
    if database_enabled() and is_state_file:
        return load_state(filePath)

    try:
        with _json_lock:
            with open(filePath, 'r', encoding='utf-8') as jsonFile:
                data = json.load(jsonFile)
        return StateSnapshot(data) if is_state_file and isinstance(data, dict) else data
    except FileNotFoundError:
        print(f"File '{filePath}' not found.")
        return StateSnapshot({}) if is_state_file else None
    except json.JSONDecodeError:
        print(f"Error decoding JSON in file '{filePath}'.")
        return None


def writeToJsonFile(filePath, data):
    from utils.commonUtils import jsonFile as stateJsonFile
    from storage import StateSnapshot, database_enabled, merge_state_value, save_state

    if database_enabled() and os.path.abspath(filePath) == os.path.abspath(stateJsonFile):
        save_state(data)
        return

    directory = os.path.dirname(os.path.abspath(filePath)) or "."
    os.makedirs(directory, exist_ok=True)
    tempPath = None
    try:
        with _json_lock:
            payload = data
            if isinstance(data, StateSnapshot):
                try:
                    with open(filePath, "r", encoding="utf-8") as source:
                        current = json.load(source)
                except FileNotFoundError:
                    current = {}
                payload = merge_state_value(data.original, data, current)
            with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=directory, delete=False) as tempFile:
                tempPath = tempFile.name
                json.dump(payload, tempFile, indent=2, ensure_ascii=False)
                tempFile.write("\n")
                tempFile.flush()
                os.fsync(tempFile.fileno())
            os.replace(tempPath, filePath)
            if isinstance(data, StateSnapshot):
                data.mark_saved()
    except (TypeError, OSError) as error:
        if tempPath and os.path.exists(tempPath):
            try:
                os.unlink(tempPath)
            except OSError:
                pass
        print(f"Error writing JSON data to file '{filePath}': {error}")
