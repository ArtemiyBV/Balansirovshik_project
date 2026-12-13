import subprocess

def get_default_route():
    try:
        p = subprocess.run(
            ["ip", "route", "show", "default"],
            capture_output=True, text=True, timeout=2
        )
        for line in p.stdout.splitlines():
            parts = line.split()
            if "dev" in parts:
                return parts[parts.index("dev") + 1]
    except Exception:
        pass
    return None

def set_default_route(interface):





    gateway = None
    try:
        p = subprocess.run(
            ["ip", "route", "show", "default", "dev", interface],
            capture_output=True, text=True, timeout=2
        )
        for line in p.stdout.splitlines():
            parts = line.split()
            if "via" in parts:
                gateway = parts[parts.index("via") + 1]
                break
    except Exception:
        return False, "Не удалось определить gateway."

    if not gateway:
        return False, f"Для {interface} не найден gateway."

    try:
        subprocess.run(
            ["ip", "route", "replace", "default", "via", gateway, "dev", interface],
            check=True, capture_output=True, text=True, timeout=3
        )
        return True, f"Маршрут переключён на {interface}."
    except subprocess.CalledProcessError as e:
        return False, e.stderr.strip() or "Ошибка изменения маршрута."
