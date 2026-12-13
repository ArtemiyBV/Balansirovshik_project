

from __future__ import annotations

import asyncio
import csv
import io
from contextlib import asynccontextmanager
import ipaddress
import logging
import os
import time
from pathlib import Path
from typing import Optional

import yaml
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from analyzer.scoring import validate_weights
from automation.failover import RouteController
from network.clients import discover_clients
from network.interfaces import discover_roles
from network.routing import LinuxRouter, RoutingError
from network.speedtest import run_speedtest
from network.traffic import ClientTrafficMonitor
from providers.manager import ProviderManager
from storage.clients import ClientStore
from storage.history import HistoryStore
from utils.timezone import moscow_time
from system.diagnostics import collect_diagnostics

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config.yaml"
VERSION = "3.2"
LOGGER = logging.getLogger("balansirovshik")

@asynccontextmanager
async def app_lifespan(application: FastAPI):
    try:
        startup_result = await asyncio.to_thread(collect_diagnostics, load_config(), ROOT)
        state["startup_diagnostics"] = startup_result
        for check in startup_result.get("checks", []):
            if check.get("id") in {"web", "service_balansirovshik_service"}:
                continue
            if check.get("status") in {"warning", "error"}:
                record_event(
                    "ERROR" if check["status"] == "error" else "WARNING",
                    "SYSTEM_STARTUP_DIAGNOSTIC",
                    f"{check.get('title')}: {check.get('message')}",
                    details=check.get("details") or check.get("id"),
                )
    except Exception:
        LOGGER.exception("Стартовая самодиагностика не выполнена")
    task = asyncio.create_task(periodic())
    application.state.task = task
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

app = FastAPI(
    title=f"Балансировщик {VERSION}",
    version=VERSION,
    lifespan=app_lifespan,
)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

@app.middleware("http")
async def prevent_stale_panel_assets(request, call_next):
    response = await call_next(request)
    if request.url.path == "/control" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response

class SettingPatch(BaseModel):
    interval_seconds: Optional[float] = None
    auto_mode: Optional[bool] = None
    minimum_score: Optional[float] = None
    switch_margin: Optional[float] = None
    bad_cycles_before_switch: Optional[int] = None
    switch_cooldown_seconds: Optional[float] = None
    switching_mode: Optional[str] = None
    dry_run: Optional[bool] = None
    traffic_guard_enabled: Optional[bool] = None
    traffic_switch_block_mbps: Optional[float] = None
    idle_rebalance_enabled: Optional[bool] = None
    idle_cycles_before_rebalance: Optional[int] = None
    rebalance_min_difference_percent: Optional[float] = None
    rebalance_max_score_loss: Optional[float] = None

class ScoringPatch(BaseModel):
    ping_weight: Optional[float] = None
    jitter_weight: Optional[float] = None
    loss_weight: Optional[float] = None
    download_weight: Optional[float] = None
    upload_weight: Optional[float] = None

class ClientName(BaseModel):
    name: str = Field(min_length=1, max_length=80)

class WanAssign(BaseModel):
    wan: str

state = {
    "states": [],
    "history": [],
    "last_run": None,
    "busy": False,
    "message": "Ожидание проверки",
    "last_switches": [],
    "errors": [],
    "events": [],
    "traffic": {},
    "speedtests": {},
    "speedtest_history": [],
    "speedtest_busy": [],
    "speedtest_progress": {},
    "client_counts": {},
    "clients_cache": [],
    "clients_cache_updated_at": 0.0,
    "client_last_reachable": {},
    "wan_status": {},
    "guard_client_active": {},
    "guard_data_available": None,
    "startup_diagnostics": None,
    "diagnostic_findings": set(),
    "server_metrics_previous": {},
    "server_metrics_last_at": 0.0,
    "server_alerts": {},
    "client_traffic_totals_cache": {},
    "client_traffic_totals_cache_at": 0.0,
}

traffic_monitor = ClientTrafficMonitor()
history_store = HistoryStore(ROOT / "data" / "history.sqlite3")
controller: RouteController | None = None
speed_locks: dict[str, asyncio.Lock] = {}

PERIOD_UNITS = {
    "seconds": 1,
    "minutes": 60,
    "hours": 3600,
    "days": 86400,
    "weeks": 604800,
}
MAX_HISTORY_SECONDS = 30 * 86400

def period_seconds(value: float | None = None, unit: str = "minutes") -> float:
    if value is None:
        return 30 * 60
    if unit not in PERIOD_UNITS:
        raise HTTPException(
            status_code=400,
            detail="Единица периода должна быть seconds/minutes/hours/days/weeks",
        )

    try:
        amount = float(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Период должен быть числом") from exc

    if not 1 <= amount <= 10080:
        raise HTTPException(
            status_code=400,
            detail="Период должен быть от 1 до 10080 единиц",
        )

    seconds = amount * PERIOD_UNITS[unit]
    if seconds > MAX_HISTORY_SECONDS:
        raise HTTPException(
            status_code=400,
            detail="Максимальный период — 30 дней",
        )

    return seconds

def record_event(
    level: str,
    event: str,
    description: str,
    client: dict | None = None,
    wan: str | None = None,
    traffic_mbps: float | None = None,
    threshold_mbps: float | None = None,
    reason: str | None = None,
    details: dict | str | None = None,
) -> dict:
    client_data = client or {}
    event_record = {
        "timestamp": time.time(),
        "time": moscow_time(),
        "level": str(level).upper(),
        "event": str(event),
        "description": str(description),
        "client_name": client_data.get("name") or client_data.get("hostname"),
        "client_ip": client_data.get("ip"),
        "client_mac": client_data.get("mac"),
        "wan": wan,
        "traffic_mbps": traffic_mbps,
        "threshold_mbps": threshold_mbps,
        "reason": reason,
        "details": details,
    }

    if event.startswith("TRAFFIC_GUARD_CLIENT") and not event_record["client_name"]:
        event_record["client_name"] = "Клиент не определён"

    state["events"].append(event_record)
    state["events"] = state["events"][-500:]

    try:
        history_store.append("event", event_record)
    except Exception:
        LOGGER.exception("Не удалось сохранить событие %s", event)

    return event_record

def client_lookup(clients: list[dict]) -> dict[str, dict]:
    return {
        client["ip"]: client
        for client in clients
        if client.get("ip")
    }

def update_client_counts(clients: list[dict], config: dict) -> None:
    clients = exclude_server_lan_address(clients, config)
    counts = {
        provider.get("name"): 0
        for provider in config.get("wan", [])
        if provider.get("name")
    }
    assignments = config.get("clients", {}).get("assignments", {})

    try:
        route_controller = get_controller(config)
    except Exception:
        route_controller = None

    enriched_clients = []
    for client in clients:
        ip_address = client.get("ip")
        assigned_wan = assignments.get(ip_address)
        if not assigned_wan and route_controller is not None:
            assigned_wan = route_controller.client_wan.get(ip_address)

        enriched_clients.append({**client, "wan": assigned_wan})
        if assigned_wan in counts:
            counts[assigned_wan] += 1

    state["clients_cache"] = enriched_clients
    state["clients_cache_updated_at"] = time.monotonic()
    state["client_counts"] = counts

CLIENT_OFFLINE_GRACE_SECONDS = 20.0

def refresh_visible_clients(discovered: list[dict], config: dict) -> list[dict]:

    now = time.monotonic()
    discovered = exclude_server_lan_address(discovered, config)
    seen = state.setdefault("client_last_reachable", {})
    cached = {str(item.get("ip")): dict(item) for item in state.get("clients_cache", []) if item.get("ip")}

    for client in discovered:
        ip_address = str(client.get("ip", ""))
        if not ip_address or str(client.get("state", "")).upper() != "REACHABLE":
            continue
        seen[ip_address] = now
        cached[ip_address] = dict(client)

    visible = []
    for ip_address, client in cached.items():
        last_seen = seen.get(ip_address)
        if last_seen is None or now - float(last_seen) > CLIENT_OFFLINE_GRACE_SECONDS:
            seen.pop(ip_address, None)
            continue
        visible.append(client)

    state["clients_cache"] = visible
    state["clients_cache_updated_at"] = now
    return visible

def exclude_server_lan_address(clients: list[dict], config: dict) -> list[dict]:

    try:
        own_ip = str(ipaddress.ip_interface(config.get("lan", {}).get("address", "")).ip)
    except (TypeError, ValueError):
        own_ip = ""
    return [client for client in clients if str(client.get("ip")) != own_ip]

def client_traffic_totals() -> dict[str, dict[str, int]]:
    now = time.time()
    cached_at = float(state.get("client_traffic_totals_cache_at", 0) or 0)
    cached = state.get("client_traffic_totals_cache", {})
    if cached_at > 0 and now - cached_at < 10:
        return {ip: dict(values) for ip, values in cached.items()}
    windows = {"hour": now - 3600, "day": now - 86400, "week": now - 7 * 86400}
    result: dict[str, dict[str, int]] = {}
    offset = 0
    page_size = 10000
    while True:
        records = history_store.recent(
            "client_traffic", since=windows["week"], limit=page_size, offset=offset
        )
        for record in records:
            timestamp = float(record.get("timestamp", 0) or 0)
            for ip_address, data in (record.get("clients") or {}).items():
                totals = result.setdefault(ip_address, {"hour_bytes": 0, "day_bytes": 0, "week_bytes": 0})
                byte_count = max(0, int((data or {}).get("bytes", 0) or 0))
                if timestamp >= windows["week"]:
                    totals["week_bytes"] += byte_count
                if timestamp >= windows["day"]:
                    totals["day_bytes"] += byte_count
                if timestamp >= windows["hour"]:
                    totals["hour_bytes"] += byte_count
        if len(records) < page_size:
            break
        offset += len(records)
    state["client_traffic_totals_cache"] = {ip: dict(values) for ip, values in result.items()}
    state["client_traffic_totals_cache_at"] = now
    return result

def _csv_response(filename: str, rows: list[list[Any]]) -> Response:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";")
    for row in rows:
        safe_row = []
        for value in row:
            text_value = "" if value is None else str(value)
            if text_value.startswith(("=", "+", "-", "@")):
                text_value = "'" + text_value
            safe_row.append(text_value)
        writer.writerow(safe_row)
    content = "\ufeff" + buffer.getvalue()
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )

def load_config() -> dict:
    try:
        config = yaml.safe_load(CONFIG.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise HTTPException(status_code=500, detail=f"config.yaml: {exc}") from exc

    config.setdefault("settings", {})
    config.setdefault("wan", [])
    config.setdefault("clients", {})
    config["clients"].setdefault("assignments", {})
    config.setdefault("scoring", {})
    config.setdefault("lan", {})
    config["lan"].setdefault("domain", "bsrk.home")
    return config

def save_config(config: dict) -> None:
    if CONFIG.exists():
        backup_directory = ROOT / "data" / "config-backups"
        backup_directory.mkdir(parents=True, exist_ok=True)
        backup_path = backup_directory / f"config-{int(time.time() * 1000)}.yaml"
        backup_path.write_bytes(CONFIG.read_bytes())
        old_backups = sorted(
            backup_directory.glob("config-*.yaml"),
            key=lambda path: path.stat().st_mtime,
        )
        for old_backup in old_backups[:-20]:
            old_backup.unlink(missing_ok=True)
    temporary_path = CONFIG.with_suffix(".yaml.tmp")
    temporary_path.write_text(
        yaml.safe_dump(config, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    temporary_path.replace(CONFIG)
    try:
        record_event(
            "INFO",
            "CONFIG_CHANGED",
            "Центральная конфигурация проекта обновлена.",
            details="Создана локальная резервная копия config.yaml перед записью.",
        )
    except Exception:
        LOGGER.exception("Не удалось записать событие изменения конфигурации")

def get_controller(config: dict) -> RouteController:
    global controller

    dry_run = bool(config["settings"].get("dry_run", True))
    if controller is None or controller.router.dry_run != dry_run:
        controller = RouteController(
            LinuxRouter(dry_run),
            config["wan"],
            config["settings"],
        )

    controller.settings = config["settings"]
    controller.providers = config["wan"]
    controller.client_wan.update(config["clients"]["assignments"])
    return controller

async def apply_assignment(
    config: dict,
    ip_address: str,
    provider: dict,
    reason: str,
) -> dict:
    route_controller = get_controller(config)

    if not route_controller.router.dry_run:
        route_controller.router.setup_wan_table(provider)
        route_controller.router.enable_forwarding()

    result = route_controller.apply(ip_address, provider)
    if result.get("applied") and config["settings"].get("verify_after_switch", True):
        verified = route_controller.router.verify_client_rule(
            ip_address,
            provider["table"],
        )
        if not verified:
            raise RoutingError(
                f"Правило маршрутизации для {ip_address} не прошло проверку"
            )

    if result.get("applied"):
        config["clients"]["assignments"][ip_address] = provider["name"]
        save_config(config)

    return result

async def analyze_once() -> None:
    while state["busy"]:
        await asyncio.sleep(0.05)
        if not state["busy"]:
            return

    state["busy"] = True
    try:
        config = load_config()
        provider_states = await asyncio.to_thread(
            ProviderManager(config["wan"], config["scoring"]).test_all
        )

        previous_status = dict(state["wan_status"])
        state["states"] = provider_states
        state["last_run"] = time.time()
        state["errors"] = [
            f"{provider.name} ({provider.interface}): {provider.error}"
            for provider in provider_states
            if provider.error
        ]
        state["message"] = (
            "Проверка завершена" if provider_states else "WAN не настроены"
        )

        for provider in provider_states:
            old_status = previous_status.get(provider.name)
            if old_status is None or old_status == provider.status:
                continue

            is_available = provider.status == "ONLINE"
            event_code = "WAN_RECOVERED" if is_available else "WAN_UNAVAILABLE"
            event_level = "INFO" if is_available else "WARNING"
            description = (
                f"{provider.name} ({provider.interface}): {provider.status}. "
                f"{provider.error or 'Связь восстановлена'}"
            )
            record_event(
                event_level,
                event_code,
                description,
                wan=provider.name,
                details={
                    "interface": provider.interface,
                    "status": provider.status,
                    "error": provider.error,
                },
            )

        state["wan_status"] = {
            provider.name: provider.status
            for provider in provider_states
        }

        timestamp = time.time()
        history_entry = {
            "time": moscow_time(),
            "timestamp": timestamp,
            "wans": {},
        }
        for provider in provider_states:
            history_entry["wans"][provider.name] = {
                "score": round(float(provider.scores.get("score", 0)), 2),
                "ping_ms": provider.metrics.get("ping_ms"),
                "jitter_ms": provider.metrics.get("jitter_ms"),
                "loss_percent": provider.metrics.get("loss_percent"),
                "download_mbps": provider.metrics.get("download_mbps"),
                "upload_mbps": provider.metrics.get("upload_mbps"),
                "online": provider.online,
            }

        state["history"].append(history_entry)
        state["history"] = state["history"][-600:]
        try:
            history_store.append("analyzer", history_entry)
        except Exception as exc:
            message = f"История не сохранена: {str(exc)[:160]}"
            state["errors"].append(message)
            LOGGER.exception("Не удалось сохранить историю Analyzer")

        lan_interface = config.get("lan", {}).get("interface") or None
        discovered = await asyncio.to_thread(
            discover_clients,
            lan_interface,
            True,
            False,
        )
        clients = refresh_visible_clients(discovered, config)
        client_store = ClientStore(ROOT / "clients.json")
        clients = [
            {
                "name": client_store.name_for(
                    client["ip"],
                    client.get("hostname") or "",
                ),
            }
            for client in clients
        ]
        allowed_client_ips = {str(client.get("ip")) for client in clients if client.get("ip")}
        traffic_rates = await asyncio.to_thread(traffic_monitor.sample, allowed_client_ips)
        traffic_status = traffic_monitor.status()
        state["traffic"] = traffic_status
        update_client_counts(clients, config)
        elapsed = traffic_monitor.last_elapsed_seconds
        if elapsed is not None and elapsed > 0:
            assignments_for_history = config.get("clients", {}).get("assignments", {})
            controller_for_history = get_controller(config)
            client_sample = {}
            for client in clients:
                ip_address = str(client.get("ip"))
                rate = float(traffic_rates.get(ip_address, 0.0))
                client_sample[ip_address] = {
                    "bytes": max(0, int(rate * 1_000_000 / 8 * elapsed)),
                    "mbps": round(rate, 4),
                    "upload_mbps": round(float(traffic_monitor.last_upload_rates.get(ip_address, 0.0)), 4),
                    "download_mbps": round(float(traffic_monitor.last_download_rates.get(ip_address, 0.0)), 4),
                    "wan": assignments_for_history.get(ip_address) or controller_for_history.client_wan.get(ip_address),
                }
            try:
                history_store.append("client_traffic", {
                    "timestamp": time.time(),
                    "interval_seconds": elapsed,
                    "clients": client_sample,
                })
            except Exception:
                LOGGER.exception("Не удалось сохранить историю трафика клиентов")

        previous_availability = state["guard_data_available"]
        current_availability = traffic_status["available"]
        if current_availability != previous_availability:
            state["guard_data_available"] = current_availability
            if current_availability:
                record_event(
                    "INFO",
                    "TRAFFIC_GUARD_DATA_AVAILABLE",
                    "Статистика клиентского трафика доступна.",
                )
            else:
                record_event(
                    "WARNING",
                    "TRAFFIC_GUARD_DATA_UNAVAILABLE",
                    "Статистика клиентского трафика недоступна; Traffic Guard "
                    "не будет блокировать аварийный failover.",
                    details={"error": traffic_status.get("error")},
                )

        if not config["settings"].get("auto_mode", True) or not provider_states:
            return

        assignments = config["clients"]["assignments"]
        route_controller = get_controller(config)
        best_provider = route_controller.best(provider_states)
        if best_provider is None:
            return

        wan_loads = {
            provider.get("name"): 0.0
            for provider in config["wan"]
        }
        for client in clients:
            assigned_wan = (
                assignments.get(client["ip"])
                or route_controller.client_wan.get(client["ip"])
            )
            if assigned_wan and client["ip"] in traffic_rates:
                wan_loads[assigned_wan] = (
                    wan_loads.get(assigned_wan, 0.0)
                    + traffic_rates[client["ip"]]
                )

        clients_by_ip = client_lookup(clients)
        guard_enabled = bool(
            config["settings"].get("traffic_guard_enabled", False)
        )
        traffic_ready = bool(traffic_status["ready"])

        if guard_enabled and traffic_ready:
            try:
                lan_network = ipaddress.ip_network(
                    config.get("lan", {}).get("subnet"),
                    strict=False,
                )
            except (TypeError, ValueError):
                lan_network = None

            threshold = float(
                config["settings"].get("traffic_switch_block_mbps", 20)
            )
            for unknown_ip, traffic_mbps in traffic_rates.items():
                try:
                    is_lan_client = (
                        lan_network is not None
                        and ipaddress.ip_address(unknown_ip) in lan_network
                    )
                except ValueError:
                    is_lan_client = False

                if (
                    not is_lan_client
                    or unknown_ip in clients_by_ip
                    or traffic_mbps < threshold
                ):
                    continue

                if not state["guard_client_active"].get(unknown_ip, False):
                    assigned_wan = (
                        assignments.get(unknown_ip)
                        or route_controller.client_wan.get(unknown_ip)
                    )
                    record_event(
                        "WARNING",
                        "TRAFFIC_GUARD_CLIENT_ACTIVE",
                        f"Обнаружена активность {traffic_mbps:.1f} Мбит/с выше "
                        f"порога {threshold:.1f} Мбит/с, но устройство не удалось "
                        "надёжно сопоставить с MAC/hostname.",
                        client={"ip": unknown_ip},
                        wan=assigned_wan,
                        traffic_mbps=traffic_mbps,
                        threshold_mbps=threshold,
                        reason=(
                            "Клиент не определён; устройство не найдено "
                            "в актуальной таблице соседей"
                        ),
                    )

                state["guard_client_active"][unknown_ip] = True

        for client in clients:
            ip_address = client["ip"]
            current_wan = (
                assignments.get(ip_address)
                or route_controller.client_wan.get(ip_address)
            )

            if not current_wan:
                provider = next(
                    (
                        item
                        for item in config["wan"]
                        if item["name"] == best_provider.name
                    ),
                    None,
                )
                if provider is None:
                    continue

                if not route_controller.router.dry_run:
                    try:
                        await apply_assignment(
                            config,
                            ip_address,
                            provider,
                            "initial auto assignment",
                        )
                    except Exception as exc:
                        state["errors"].append(f"{ip_address}: {exc}")
                        record_event(
                            "ERROR",
                            "CLIENT_ASSIGNMENT_FAILED",
                            f"Не удалось назначить {ip_address} на "
                            f"{best_provider.name}: {exc}",
                            client=client,
                            wan=best_provider.name,
                            details=str(exc),
                        )
                else:
                    route_controller.client_wan[ip_address] = best_provider.name
                    switch_event = {
                        "time": moscow_time(),
                        "ip": ip_address,
                        "from": None,
                        "to": best_provider.name,
                        "reason": "DRY-RUN: initial auto assignment",
                        "status": "not applied",
                    }
                    already_recorded = any(
                        item.get("ip") == ip_address
                        and item.get("to") == best_provider.name
                        and item.get("status") == "not applied"
                        for item in state["last_switches"][-20:]
                    )
                    if not already_recorded:
                        state["last_switches"].append(switch_event)
                        record_event(
                            "INFO",
                            "CLIENT_AUTO_ASSIGNMENT",
                            f"В DRY-RUN клиент назначен на {best_provider.name}; "
                            "реальные правила не изменены.",
                            client=client,
                            wan=best_provider.name,
                            reason="initial auto assignment",
                        )
                continue

            desired_provider, reason = route_controller.decide(
                ip_address,
                provider_states,
                traffic_mbps=(
                    traffic_rates.get(ip_address, 0.0)
                    if traffic_ready
                    else None
                ),
                wan_loads=wan_loads,
                traffic_available=traffic_ready,
            )

            guard_active = bool(
                guard_enabled and reason.startswith("Клиент активен")
            )
            was_guard_active = state["guard_client_active"].get(
                ip_address,
                False,
            )
            if guard_active and not was_guard_active:
                traffic_mbps = traffic_rates.get(ip_address)
                threshold = float(
                    config["settings"].get("traffic_switch_block_mbps", 20)
                )
                record_event(
                    "WARNING",
                    "TRAFFIC_GUARD_CLIENT_ACTIVE",
                    "Traffic Guard удерживает клиента на текущем WAN: "
                    f"нагрузка {traffic_mbps:.1f} Мбит/с при пороге "
                    f"{threshold:.1f} Мбит/с.",
                    client=clients_by_ip.get(ip_address),
                    wan=current_wan,
                    traffic_mbps=traffic_mbps,
                    threshold_mbps=threshold,
                    reason=reason,
                )
            elif was_guard_active and not guard_active:
                record_event(
                    "INFO",
                    "TRAFFIC_GUARD_CLIENT_CLEARED",
                    "Клиент больше не превышает порог активности Traffic Guard.",
                    client=clients_by_ip.get(ip_address),
                    wan=current_wan,
                )

            state["guard_client_active"][ip_address] = guard_active
            if desired_provider is None or desired_provider.name == current_wan:
                continue

            target_provider = next(
                (
                    item
                    for item in config["wan"]
                    if item["name"] == desired_provider.name
                ),
                None,
            )
            old_provider = next(
                (
                    item
                    for item in config["wan"]
                    if item["name"] == current_wan
                ),
                None,
            )
            if target_provider is None:
                continue

            try:
                if not route_controller.router.dry_run:
                    result = await apply_assignment(
                        config,
                        ip_address,
                        target_provider,
                        reason,
                    )
                    if not result.get("applied"):
                        continue
                    switch_status = "applied"
                else:
                    switch_status = "DRY-RUN: not applied"

                state["last_switches"].append(
                    {
                        "time": moscow_time(),
                        "ip": ip_address,
                        "from": current_wan,
                        "to": desired_provider.name,
                        "reason": reason,
                        "status": switch_status,
                    }
                )
                record_event(
                    "INFO",
                    "CLIENT_WAN_SWITCH",
                    f"Клиент переназначен: {current_wan} → "
                    f"{desired_provider.name}. Причина: {reason}",
                    client=clients_by_ip.get(ip_address),
                    wan=desired_provider.name,
                    reason=reason,
                    details={
                        "from": current_wan,
                        "to": desired_provider.name,
                        "status": switch_status,
                    },
                )
            except Exception as exc:
                if old_provider and not route_controller.router.dry_run:
                    try:
                        await apply_assignment(
                            config,
                            ip_address,
                            old_provider,
                            "automatic rollback after verification failure",
                        )
                    except Exception as rollback_error:
                        state["errors"].append(
                            f"{ip_address}: rollback failed: {rollback_error}"
                        )
                        record_event(
                            "ERROR",
                            "CLIENT_ROLLBACK_FAILED",
                            f"Не удалось вернуть клиента {ip_address} "
                            f"на прежний WAN: {rollback_error}",
                            client=clients_by_ip.get(ip_address),
                            wan=current_wan,
                        )

                state["errors"].append(f"{ip_address}: {exc}")
                record_event(
                    "ERROR",
                    "CLIENT_WAN_SWITCH_FAILED",
                    f"Не удалось переключить клиента {ip_address}: {exc}",
                    client=clients_by_ip.get(ip_address),
                    wan=desired_provider.name,
                    reason=reason,
                    details=str(exc),
                )

        state["last_switches"] = state["last_switches"][-150:]
        update_client_counts(clients, config)

    except Exception as exc:
        state["message"] = f"Ошибка анализа: {str(exc)[:240]}"
        state["errors"] = [state["message"]]
        LOGGER.exception("Ошибка цикла Analyzer")
        record_event(
            "ERROR",
            "ANALYZER_ERROR",
            state["message"],
            details=repr(exc),
        )
    finally:
        state["busy"] = False

async def periodic() -> None:
    while True:
        await analyze_once()
        try:
            await system_metrics(60, "minutes")
        except Exception:
            LOGGER.exception("Не удалось обновить метрики сервера")
        try:
            config = load_config()
            interval = float(config["settings"].get("interval_seconds", 5))
        except Exception:
            interval = 5
        await asyncio.sleep(max(2, min(300, interval)))

@app.get("/")
async def root() -> dict:
    return {
        "app": f"Балансировщик {VERSION}",
        "version": VERSION,
        "ui": "/control",
        "api": "/docs",
    }

@app.get("/control", include_in_schema=False)
async def control() -> FileResponse:
    return FileResponse(ROOT / "static" / "index.html")

@app.get("/api/health")
async def health() -> dict:
    return {"ok": True, "version": VERSION, "busy": state["busy"]}

@app.get("/api/system")
async def system() -> dict:
    import psutil

    config = load_config()
    return {
        "name": config.get("app", {}).get("name", "Балансировщик"),
        "version": VERSION,
        "cpu": psutil.cpu_percent(),
        "ram": psutil.virtual_memory().percent,
        "uptime": int(time.time() - psutil.boot_time()),
        "dry_run": config["settings"].get("dry_run", True),
        "last_run": state["last_run"],
        "message": state["message"],
        "errors": state["errors"],
    }

@app.get("/api/system/metrics")
async def system_metrics(period_value: float = 60, period_unit: str = "minutes") -> dict:
    import psutil

    now = time.time()
    process = psutil.Process(os.getpid())
    memory = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    net = psutil.net_io_counters(pernic=True)
    previous = state.get("server_metrics_previous", {})
    previous_at = float(state.get("server_metrics_last_at", 0) or 0)
    elapsed = max(0.1, now - previous_at) if previous_at else None
    interfaces_data = {}
    current_counters = {}
    for name, counters in net.items():
        current_counters[name] = {"bytes_sent": counters.bytes_sent, "bytes_recv": counters.bytes_recv}
        old = previous.get(name, {})
        if elapsed and old:
            rx = max(0, counters.bytes_recv - int(old.get("bytes_recv", counters.bytes_recv))) * 8 / elapsed / 1_000_000
            tx = max(0, counters.bytes_sent - int(old.get("bytes_sent", counters.bytes_sent))) * 8 / elapsed / 1_000_000
        else:
            rx = tx = 0.0
        interfaces_data[name] = {"rx_mbps": round(rx, 3), "tx_mbps": round(tx, 3)}
    state["server_metrics_previous"] = current_counters
    state["server_metrics_last_at"] = now

    current = {
        "timestamp": now,
        "cpu_percent": psutil.cpu_percent(interval=None),
        "ram_percent": memory.percent,
        "ram_used_bytes": memory.used,
        "ram_total_bytes": memory.total,
        "disk_percent": disk.percent,
        "disk_used_bytes": disk.used,
        "disk_free_bytes": disk.free,
        "uptime_seconds": int(now - psutil.boot_time()),
        "process_cpu_percent": process.cpu_percent(interval=None),
        "process_rss_bytes": process.memory_info().rss,
        "interfaces": interfaces_data,
    }
    for metric_name, metric_value in (("CPU", current["cpu_percent"]), ("RAM", current["ram_percent"]), ("DISK", current["disk_percent"])):
        is_high = float(metric_value) >= 90
        was_high = bool(state["server_alerts"].get(metric_name, False))
        if is_high and not was_high:
            record_event(
                "WARNING",
                "SYSTEM_HIGH_LOAD",
                f"Высокая нагрузка сервера: {metric_name} = {float(metric_value):.1f}%.",
                details={"metric": metric_name, "value_percent": round(float(metric_value), 1), "threshold_percent": 90},
            )
        elif was_high and float(metric_value) < 80:
            record_event(
                "INFO",
                "SYSTEM_LOAD_NORMAL",
                f"Нагрузка сервера по показателю {metric_name} вернулась к нормальному уровню.",
                details={"metric": metric_name, "value_percent": round(float(metric_value), 1)},
            )
        state["server_alerts"][metric_name] = is_high if is_high or float(metric_value) < 80 else was_high

    if now - float(state.get("server_metrics_sampled_at", 0) or 0) >= 15:
        try:
            history_store.append("server_metrics", current)
            state["server_metrics_sampled_at"] = now
        except Exception:
            LOGGER.exception("Не удалось сохранить историю нагрузки сервера")
    since = now - period_seconds(period_value, period_unit)
    history = history_store.sampled("server_metrics", since=since, limit=1200)
    return {"current": current, "history": history}

@app.get("/api/diagnostics")
async def diagnostics() -> dict:
    config = load_config()
    result = await asyncio.to_thread(collect_diagnostics, config, ROOT)
    current_findings = {
        f"{check['id']}:{check['status']}"
        for check in result.get("checks", [])
        if check.get("status") in {"warning", "error"}
    }
    previous_findings = state.get("diagnostic_findings", set())
    for finding in current_findings - previous_findings:
        check_id, status_value = finding.split(":", 1)
        check = next(item for item in result["checks"] if item["id"] == check_id)
        record_event(
            "ERROR" if status_value == "error" else "WARNING",
            "SYSTEM_DIAGNOSTIC_" + check_id.upper(),
            f"{check['title']}: {check['message']}",
            details=check.get("details") or check_id,
        )
    state["diagnostic_findings"] = current_findings
    return result

@app.get("/api/interfaces")
async def interfaces() -> dict:
    return discover_roles()

@app.get("/api/wans")
async def wans() -> list[dict]:
    if not state["states"]:
        await analyze_once()

    config = load_config()
    if (
        state["clients_cache_updated_at"] <= 0
        or time.monotonic() - state["clients_cache_updated_at"] > 3
    ):
        lan_interface = config.get("lan", {}).get("interface") or None
        discovered = await asyncio.to_thread(
            discover_clients,
            lan_interface,
            True,
            False,
        )
        clients = refresh_visible_clients(discovered, config)
        update_client_counts(clients, config)

    return [
        {
            "name": provider.name,
            "interface": provider.interface,
            "gateway": provider.gateway,
            "table": provider.table,
            "online": provider.online,
            "status": provider.status,
            "error": provider.error,
            "metrics": provider.metrics,
            "scores": provider.scores,
            "client_count": state["client_counts"].get(provider.name, 0),
            "last_speedtest": state["speedtests"].get(provider.name),
            "speedtest_busy": provider.name in state["speedtest_busy"],
        }
        for provider in state["states"]
    ]

@app.get("/api/history")
async def history(
    limit: int = 3000,
    period_value: float = 30,
    period_unit: str = "minutes",
) -> list[dict]:
    if not 1 <= limit <= 10000:
        raise HTTPException(status_code=400, detail="limit должен быть 1..10000")

    since = time.time() - period_seconds(period_value, period_unit)
    try:
        return history_store.sampled("analyzer", since=since, limit=min(limit, 5000))
    except Exception as exc:
        LOGGER.exception("Не удалось прочитать историю Analyzer")
        raise HTTPException(
            status_code=503,
            detail="Не удалось прочитать историю Analyzer",
        ) from exc

@app.get("/api/clients")
async def clients() -> list[dict]:
    config = load_config()
    client_store = ClientStore(ROOT / "clients.json")
    lan_interface = config.get("lan", {}).get("interface") or None
    cache_is_fresh = (
        state["clients_cache_updated_at"] > 0
        and time.monotonic() - state["clients_cache_updated_at"] <= 3
    )
    if cache_is_fresh:
        found_clients = list(state["clients_cache"])
    else:
        discovered = await asyncio.to_thread(
            discover_clients,
            lan_interface,
            True,
            False,
        )
        found_clients = refresh_visible_clients(discovered, config)
    found_clients = exclude_server_lan_address(found_clients, config)

    assignments = config["clients"]["assignments"]
    route_controller = get_controller(config)
    result = []
    for client in found_clients:
        ip_address = client["ip"]
        name = client_store.name_for(
            ip_address,
            client.get("hostname") or ip_address,
        )
        assigned_wan = (
            assignments.get(ip_address)
            or route_controller.client_wan.get(ip_address)
        )
        known_wans = {
            provider.get("name")
            for provider in config.get("wan", [])
        }
        result.append(
            {
                "name": name,
                "wan": assigned_wan,
                "assignment_saved": ip_address in assignments,
                "wan_known": assigned_wan in known_wans,
                "traffic_mbps": (
                    state["traffic"].get("rates_mbps", {}).get(ip_address)
                    if state["traffic"].get("ready") else None
                ),
                "upload_mbps": (
                    state["traffic"].get("upload_mbps", {}).get(ip_address)
                    if state["traffic"].get("ready") else None
                ),
                "download_mbps": (
                    state["traffic"].get("download_mbps", {}).get(ip_address)
                    if state["traffic"].get("ready") else None
                ),
            }
        )

    update_client_counts(result, config)
    state["clients_cache"] = [
        {**client, "name": client["name"]}
        for client in result
    ]
    return result

@app.get("/api/clients/stats")
async def client_stats() -> dict:
    totals = client_traffic_totals()
    try:
        config = load_config()
        own_ip = str(ipaddress.ip_interface(config.get("lan", {}).get("address", "")).ip)
        totals.pop(own_ip, None)
    except (TypeError, ValueError):
        pass
    return {"clients": totals, "updated_at": time.time(), "retention_days": 30}

@app.get("/api/clients/{ip_address}/history")
async def client_history(
    ip_address: str,
    period_value: float = 24,
    period_unit: str = "hours",
) -> dict:
    try:
        ip_address = str(ipaddress.ip_address(ip_address))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Некорректный IP клиента") from exc
    try:
        config = load_config()
        own_ip = str(ipaddress.ip_interface(config.get("lan", {}).get("address", "")).ip)
    except (TypeError, ValueError):
        own_ip = ""
    if ip_address == own_ip:
        raise HTTPException(status_code=400, detail="IP маршрутизатора не является LAN-клиентом")
    since = time.time() - period_seconds(period_value, period_unit)
    records = history_store.recent("client_traffic", since=since, limit=10000)
    points = []
    for record in records:
        client_data = (record.get("clients") or {}).get(ip_address)
        if client_data is None:
            continue
        points.append({
            "timestamp": record.get("timestamp"),
            "bytes": int(client_data.get("bytes", 0) or 0),
            "mbps": float(client_data.get("mbps", 0) or 0),
            "upload_mbps": float(client_data.get("upload_mbps", 0) or 0),
            "download_mbps": float(client_data.get("download_mbps", 0) or 0),
            "wan": client_data.get("wan"),
        })
    return {"ip": ip_address, "points": points, "period_seconds": period_seconds(period_value, period_unit)}

@app.get("/api/export/clients.csv")
async def export_clients_csv(period: str = "week", scope: str = "per_client") -> Response:
    period_fields = {"hour": "hour_bytes", "day": "day_bytes", "week": "week_bytes"}
    if period not in period_fields:
        raise HTTPException(status_code=400, detail="period должен быть hour/day/week")
    if scope not in {"per_client", "overall"}:
        raise HTTPException(status_code=400, detail="scope должен быть per_client/overall")

    current_clients = await clients()
    current_by_ip = {client["ip"]: client for client in current_clients}
    totals = client_traffic_totals()
    try:
        config = load_config()
        own_ip = str(ipaddress.ip_interface(config.get("lan", {}).get("address", "")).ip)
        totals.pop(own_ip, None)
    except (TypeError, ValueError):
        pass
    selected_field = period_fields[period]
    rows: list[list[Any]] = [["Имя", "IP", "MAC", "WAN", "Upload, Мбит/с", "Download, Мбит/с", "Объём за период, байт"]]
    if scope == "overall":
        rows.append(["Все LAN-клиенты", "", "", "", "", "", sum(int(value.get(selected_field, 0)) for value in totals.values())])
    else:
        client_store = ClientStore(ROOT / "clients.json")
        for ip_address in sorted(set(totals) | set(current_by_ip)):
            client = current_by_ip.get(ip_address, {})
            stats = totals.get(ip_address, {})
            rows.append([
                client.get("name") or client_store.name_for(ip_address, ip_address),
                ip_address,
                client.get("mac", ""),
                client.get("wan", ""),
                client.get("upload_mbps", ""),
                client.get("download_mbps", ""),
                stats.get(selected_field, 0),
            ])
    return _csv_response("balansirovshik-clients.csv", rows)

@app.get("/api/export/wans.csv")
async def export_wans_csv(period: str = "week") -> Response:
    periods = {"hour": 3600, "day": 86400, "week": 7 * 86400, "month": 30 * 86400}
    if period not in periods:
        raise HTTPException(status_code=400, detail="period должен быть hour/day/week/month")
    since = time.time() - periods[period]
    samples = history_store.recent("analyzer", since=since, limit=10000)
    rows: list[list[Any]] = [["Время (Москва)", "WAN", "Score", "Ping, мс", "Jitter, мс", "Loss, %", "Download, Мбит/с", "Upload, Мбит/с"]]
    for sample in samples:
        stamp = sample.get("timestamp")
        formatted = moscow_time(float(stamp)) if stamp else sample.get("time", "")
        for wan_name, metrics in (sample.get("wans") or {}).items():
            rows.append([formatted, wan_name, metrics.get("score"), metrics.get("ping_ms"), metrics.get("jitter_ms"), metrics.get("loss_percent"), metrics.get("download_mbps"), metrics.get("upload_mbps")])
    return _csv_response("balansirovshik-wans.csv", rows)

@app.get("/api/config")
async def config() -> dict:
    return load_config()

def event_category(event_name: str) -> str:
    if event_name.startswith("TRAFFIC_GUARD"):
        return "traffic_guard"
    if event_name.startswith("WAN_"):
        return "wan"
    if event_name.startswith("CLIENT_"):
        return "client"
    if event_name.startswith("SPEEDTEST_"):
        return "speedtest"
    return "system"

def traffic_status_payload(config: dict | None = None) -> dict:
    current = dict(state["traffic"])
    if config is None:
        try:
            config = load_config()
        except Exception:
            config = {}
    settings = config.get("settings", {})
    current["guard_enabled"] = bool(settings.get("traffic_guard_enabled", False))
    current["threshold_mbps"] = float(
        settings.get("traffic_switch_block_mbps", 20)
    )
    current["updated_at"] = state.get("last_run")
    return current

@app.get("/api/events")
async def events(
    limit: int = 500,
    period_value: float = 24,
    period_unit: str = "hours",
    level: str = "all",
    category: str = "all",
    search: str = "",
) -> dict:
    if not 1 <= limit <= 1000:
        raise HTTPException(status_code=400, detail="limit должен быть 1..1000")
    if level.lower() not in {"all", "info", "warning", "error"}:
        raise HTTPException(status_code=400, detail="Недопустимый уровень события")
    valid_categories = {
        "all", "traffic_guard", "wan", "client", "speedtest", "system"
    }
    if category not in valid_categories:
        raise HTTPException(status_code=400, detail="Недопустимая категория события")

    since = time.time() - period_seconds(period_value, period_unit)
    try:
        event_items = history_store.recent("event", since=since, limit=10000)
    except Exception as exc:
        LOGGER.exception("Не удалось прочитать журнал событий")
        raise HTTPException(
            status_code=503,
            detail="Не удалось прочитать журнал событий",
        ) from exc

    normalized_search = search.strip().casefold()
    filtered = []
    for item in event_items:
        item_timestamp = item.get("timestamp")
        if item_timestamp is not None:
            try:
                if float(item_timestamp) < since:
                    continue
            except (TypeError, ValueError):
                continue
        if level.lower() != "all" and str(item.get("level", "")).lower() != level.lower():
            continue
        if category != "all" and event_category(str(item.get("event", ""))) != category:
            continue
        if normalized_search:
            searchable = " ".join(
                str(item.get(field) or "")
                for field in (
                    "event", "description", "client_name", "client_ip",
                    "client_mac", "wan", "reason",
                )
            ).casefold()
            if normalized_search not in searchable:
                continue
        filtered.append(item)

    return {
        "switches": state["last_switches"],
        "errors": state["errors"],
        "message": state["message"],
        "traffic": traffic_status_payload(),
        "events": filtered[-limit:],
        "total_events": len(filtered),
        "period_seconds": period_seconds(period_value, period_unit),
    }

@app.get("/api/traffic")
async def traffic() -> dict:
    return traffic_status_payload()

@app.get("/api/routing")
async def routing() -> dict:
    config = load_config()
    router = LinuxRouter(bool(config["settings"].get("dry_run", True)))
    return router.show_state()

@app.post("/api/speedtest/{wan_name}")
async def speedtest_one(wan_name: str) -> dict:
    config = load_config()
    provider = next(
        (item for item in config["wan"] if item["name"] == wan_name),
        None,
    )
    if provider is None:
        raise HTTPException(status_code=404, detail="WAN не найден")

    lock = speed_locks.setdefault(wan_name, asyncio.Lock())
    if lock.locked():
        raise HTTPException(
            status_code=409,
            detail="Тест скорости этого WAN уже выполняется",
        )

    async with lock:
        state["speedtest_busy"].append(wan_name)
        started_at = time.time()
        started_clock = time.monotonic()
        state["speedtest_progress"][wan_name] = {
            "step": "Подготовка",
            "started_at": started_at,
        }

        def update_progress(step: str) -> None:
            state["speedtest_progress"][wan_name] = {
                "step": step,
                "started_at": started_at,
            }

        try:
            result = await asyncio.to_thread(
                run_speedtest,
                provider,
                update_progress,
            )
            result["duration_seconds"] = round(
                time.monotonic() - started_clock,
                1,
            )
            state["speedtests"][wan_name] = result
            history_entry = {
                "time": result["tested_at"],
                "timestamp": time.time(),
                "wans": {wan_name: result},
            }
            state["speedtest_history"].append(history_entry)
            state["speedtest_history"] = state["speedtest_history"][-120:]
            try:
                history_store.append("speedtest", history_entry)
            except Exception:
                LOGGER.exception("Не удалось сохранить результат Speedtest")

            record_event(
                "INFO",
                "SPEEDTEST_COMPLETED",
                f"Тест скорости {wan_name} завершён: Download "
                f"{result['download_mbps']} / Upload "
                f"{result['upload_mbps']} Мбит/с.",
                wan=wan_name,
                details=result,
            )
            return result

        except Exception as exc:
            result = {
                "wan": wan_name,
                "interface": provider["interface"],
                "status": "ERROR",
                "error": str(exc)[:240],
                "duration_seconds": round(
                    time.monotonic() - started_clock,
                    1,
                ),
                "tested_at": moscow_time(),
            }
            state["speedtests"][wan_name] = result
            history_entry = {
                "time": result["tested_at"],
                "timestamp": time.time(),
                "wans": {wan_name: result},
            }
            state["speedtest_history"].append(history_entry)
            state["speedtest_history"] = state["speedtest_history"][-120:]
            try:
                history_store.append("speedtest", history_entry)
            except Exception:
                LOGGER.exception("Не удалось сохранить ошибку Speedtest")

            record_event(
                "ERROR",
                "SPEEDTEST_FAILED",
                f"Тест скорости {wan_name} завершился ошибкой: {result['error']}",
                wan=wan_name,
                details=result,
            )
            raise HTTPException(status_code=502, detail=result["error"]) from exc

        finally:
            state["speedtest_progress"].pop(wan_name, None)
            if wan_name in state["speedtest_busy"]:
                state["speedtest_busy"].remove(wan_name)

@app.get("/api/speedtest/status")
async def speedtest_status() -> dict:
    return {
        "busy": list(state["speedtest_busy"]),
        "progress": dict(state["speedtest_progress"]),
    }

@app.get("/api/speedtest/history")
async def speedtest_history(
    limit: int = 3000,
    period_value: float = 30,
    period_unit: str = "minutes",
) -> list[dict]:
    if not 1 <= limit <= 10000:
        raise HTTPException(status_code=400, detail="limit должен быть 1..10000")

    since = time.time() - period_seconds(period_value, period_unit)
    try:
        return history_store.recent("speedtest", since=since, limit=limit)
    except Exception as exc:
        LOGGER.exception("Не удалось прочитать историю Speedtest")
        raise HTTPException(
            status_code=503,
            detail="Не удалось прочитать историю Speedtest",
        ) from exc

@app.post("/api/speedtest")
async def speedtest_all() -> dict:
    config = load_config()
    results = []
    for provider in config["wan"]:
        try:
            result = await speedtest_one(provider["name"])
        except HTTPException as exc:
            result = {
                "wan": provider["name"],
                "status": "ERROR",
                "error": exc.detail,
            }
        results.append(result)
    return {"results": results}

@app.patch("/api/settings")
async def patch_settings(patch: SettingPatch) -> dict:
    config = load_config()
    data = patch.model_dump(exclude_none=True)

    if data.get("switching_mode") not in (None, "margin", "bad_cycles", "both"):
        raise HTTPException(status_code=400, detail="Неверный режим")
    if "interval_seconds" in data and not 2 <= data["interval_seconds"] <= 300:
        raise HTTPException(status_code=400, detail="Интервал 2..300 секунд")
    if "bad_cycles_before_switch" in data and data["bad_cycles_before_switch"] < 1:
        raise HTTPException(status_code=400, detail="Циклы >= 1")
    if (
        "traffic_switch_block_mbps" in data
        and not 0.1 <= data["traffic_switch_block_mbps"] <= 100000
    ):
        raise HTTPException(
            status_code=400,
            detail="Порог трафика должен быть 0.1..100000 Мбит/с",
        )
    if (
        "idle_cycles_before_rebalance" in data
        and data["idle_cycles_before_rebalance"] < 1
    ):
        raise HTTPException(status_code=400, detail="Циклы простоя >= 1")
    if (
        "rebalance_min_difference_percent" in data
        and not 1 <= data["rebalance_min_difference_percent"] <= 100
    ):
        raise HTTPException(
            status_code=400,
            detail="Разница загрузки должна быть 1..100%",
        )
    if (
        "rebalance_max_score_loss" in data
        and not 0 <= data["rebalance_max_score_loss"] <= 100
    ):
        raise HTTPException(
            status_code=400,
            detail="Допустимое снижение рейтинга 0..100",
        )
    if "dry_run" in data and data["dry_run"] is False and os.geteuid() != 0:
        raise HTTPException(
            status_code=403,
            detail="Для отключения DRY-RUN нужен root backend",
        )

    config["settings"].update(data)
    save_config(config)
    return config["settings"]

@app.patch("/api/scoring")
async def patch_scoring(patch: ScoringPatch) -> dict:
    config = load_config()
    data = patch.model_dump(exclude_none=True)
    updated_weights = {**config["scoring"], **data}

    try:
        validate_weights(updated_weights)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    config["scoring"] = updated_weights
    save_config(config)
    return config["scoring"]

@app.put("/api/clients/{ip}/name")
async def rename(ip: str, patch: ClientName) -> dict:
    try:
        ipaddress.ip_address(ip)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Некорректный IP") from exc

    name = patch.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Имя не может быть пустым")

    ClientStore(ROOT / "clients.json").set_name(ip, name)
    return {"ok": True}

@app.post("/api/clients/{ip}/wan")
async def assign(ip: str, patch: WanAssign) -> dict:
    try:
        address = ipaddress.ip_address(ip)
        if address.version != 4 or address.is_unspecified or address.is_multicast:
            raise ValueError("Недопустимый IPv4-адрес")
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail="Нужен корректный IPv4 клиента",
        ) from exc

    config = load_config()
    target = next(
        (provider for provider in config["wan"] if provider["name"] == patch.wan),
        None,
    )
    if target is None:
        raise HTTPException(status_code=404, detail="WAN не найден")

    old_name = config["clients"]["assignments"].get(str(address))
    old_provider = next(
        (provider for provider in config["wan"] if provider["name"] == old_name),
        None,
    )
    route_controller = get_controller(config)

    try:
        result = await apply_assignment(
            config,
            str(address),
            target,
            "manual assignment",
        )
        if not result.get("applied"):
            route_controller.client_wan[str(address)] = target["name"]
            record_event(
                "INFO",
                "CLIENT_WAN_MANUAL_DRY_RUN",
                f"В DRY-RUN клиент {address} назначен на {target['name']}; "
                "реальные правила не изменены.",
                client={"ip": str(address)},
                wan=target["name"],
                details={
                    "from": old_name,
                    "to": target["name"],
                    "status": "not applied",
                },
            )
            update_client_counts(state["clients_cache"], config)
            return {
                "ok": True,
                "applied": False,
                "dry_run": True,
                "commands": route_controller.router.last_commands[-10:],
                "message": "DRY-RUN: реальные правила не изменены",
            }

        state["last_switches"].append(
            {
                "time": moscow_time(),
                "ip": str(address),
                "from": old_name,
                "to": target["name"],
                "reason": "manual",
                "status": "applied",
            }
        )
        record_event(
            "INFO",
            "CLIENT_WAN_MANUAL_ASSIGNMENT",
            f"Ручное назначение клиента {address} на {target['name']} "
            "применено и проверено.",
            client={"ip": str(address)},
            wan=target["name"],
            details={"from": old_name, "to": target["name"]},
        )
        update_client_counts(state["clients_cache"], config)
        return {
            "ok": True,
            "applied": True,
            "message": f"Маршрут {address} → {target['name']} применён и проверен",
        }

    except Exception as exc:
        if old_provider and not route_controller.router.dry_run:
            try:
                await apply_assignment(
                    config,
                    str(address),
                    old_provider,
                    "rollback after manual failure",
                )
            except Exception:
                LOGGER.exception("Не удалось откатить ручное назначение %s", address)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

@app.post("/api/analyze")
async def analyze() -> dict:
    await analyze_once()
    return {"ok": True, "message": state["message"]}
