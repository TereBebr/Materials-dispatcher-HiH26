"""Ядро расчёта резервов. Чистая логика без зависимостей от web-слоя.

Правила (выведены из кейса и эталонов):
  * порядок обработки: priority по возрастанию (1 раньше 2 и 3), при равенстве - по номеру заявки (id);
  * резерв создаётся только на всю заявку целиком, частичного резерва нет;
  * заявка, которой не хватает материалов, получает статус waiting и список дефицитов
    (недостающее количество по каждой позиции относительно свободного остатка на момент её обработки);
    ожидающая заявка не блокирует заявки с более низким приоритетом;
  * отмена: можно отменить только действующий резерв (reserved). Материалы возвращаются на склад,
    резервы остальных заявок сохраняются, распределение запускается только среди waiting.
"""
from __future__ import annotations

import re
import time
from copy import copy, deepcopy
from dataclasses import dataclass, field
from typing import Any

from .warehouses import WarehouseInventory, single_warehouse, validate_config

MAX_REQUESTS = 500
MAX_MATERIALS = 100
MAX_ITEMS_PER_REQUEST = 20

RESERVED = "reserved"
WAITING = "waiting"
CANCELLED = "cancelled"


class ValidationError(ValueError):
    """Ошибка входных данных. message - причина, понятная диспетчеру."""


class ActionError(ValueError):
    """Недопустимое действие (например, отмена несуществующего резерва)."""

    def __init__(self, message: str, code: int = 400):
        super().__init__(message)
        self.code = code


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _natural_key(s: str):
    """Натуральная сортировка номера заявки: R2 < R10, детерминированно."""
    return [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in re.split(r"(\d+)", s) if p != ""]


def _validate_stock(stock, key):
    if not isinstance(stock, dict):
        raise ValidationError(f"Поле «{key}» должно сопоставлять коды материалов с остатками")
    if len(stock) > MAX_MATERIALS:
        raise ValidationError(f"Материалов в наборе {len(stock)}, максимум {MAX_MATERIALS}")
    for code, qty in stock.items():
        if not code.strip():
            raise ValidationError(f"Код материала в {key} не может быть пустым")
        if not _is_int(qty):
            raise ValidationError(f"Остаток «{code}» должен быть целым числом, получено: {qty!r}")
        if qty < 0:
            raise ValidationError(f"Остаток «{code}» отрицательный ({qty}): остатки не могут быть меньше нуля")

def _request_rows(reqs):
    if not isinstance(reqs, list):
        raise ValidationError("Поле «requests» должно быть массивом заявок")
    if len(reqs) > MAX_REQUESTS:
        raise ValidationError(f"Заявок в наборе {len(reqs)}, максимум {MAX_REQUESTS}")

    seen: set[str] = set()
    for idx, r in enumerate(reqs, 1):
        where = f"Заявка №{idx}"
        if not isinstance(r, dict):
            raise ValidationError(f"{where}: ожидался объект")
        rid = r.get("id")
        if not isinstance(rid, str) or not rid.strip():
            raise ValidationError(f"{where}: поле «id» должно быть непустой строкой")
        where = f"Заявка {rid}"
        if rid in seen:
            raise ValidationError(f"{where}: дублирующийся номер заявки")
        seen.add(rid)
        yield rid, r


def validate(data: Any) -> dict:
    """Проверяет набор и возвращает нормализованную копию. Бросает ValidationError с причиной."""
    if not isinstance(data, dict):
        raise ValidationError("Корень файла должен быть JSON-объектом с полями stock и requests")
    for key in ("stock", "requests"):
        if key not in data:
            raise ValidationError(f"Отсутствует обязательное поле «{key}»")
    stock = data["stock"]
    _validate_stock(stock, "stock")
    out_reqs = []
    for rid, r in _request_rows(data["requests"]):
        where = f"Заявка {rid}"
        prio = r.get("priority")
        if not _is_int(prio):
            raise ValidationError(f"{where}: поле «priority» должно быть целым числом")
        if prio < 1:
            raise ValidationError(f"{where}: приоритет должен быть не меньше 1 (получено {prio})")
        items = r.get("items")
        if not isinstance(items, dict) or not items:
            raise ValidationError(f"{where}: поле «items» должно быть непустым объектом {{\"КОД\": количество}}")
        if len(items) > MAX_ITEMS_PER_REQUEST:
            raise ValidationError(f"{where}: позиций {len(items)}, максимум {MAX_ITEMS_PER_REQUEST}")
        for code, qty in items.items():
            if code not in stock:
                raise ValidationError(f"{where}: материал «{code}» отсутствует в stock")
            if not _is_int(qty) or qty <= 0:
                raise ValidationError(f"{where}: количество «{code}» должно быть целым числом больше нуля, получено: {qty!r}")
        entry = {"id": rid, "priority": prio, "items": dict(items)}
        sd = r.get("scheduledDate")
        if isinstance(sd, str) and sd.strip():
            entry["scheduledDate"] = sd.strip()  # только для отображения, на расчёт не влияет
        out_reqs.append(entry)

    return {"stock": dict(stock), "requests": out_reqs}


@dataclass
class SavedResult:
    """Снимок выгрузки без исходных материалов и приоритетов для перерасчёта."""
    requests: list[dict]
    free_stock: dict

    @classmethod
    def load(cls, data):
        stock = data["free_stock"]
        _validate_stock(stock, "free_stock")
        rows = []
        for rid, row in _request_rows(data.get("requests")):
            status, lack = row.get("status"), row.get("shortages")
            if status not in (RESERVED, WAITING, CANCELLED):
                raise ValidationError(f"Заявка {rid}: неизвестный статус")
            if not isinstance(lack, dict) or len(lack) > MAX_ITEMS_PER_REQUEST:
                raise ValidationError(f"Заявка {rid}: неверный список shortages")
            if bool(lack) != (status == WAITING):
                raise ValidationError(f"Заявка {rid}: дефицит не соответствует статусу")
            for code, qty in lack.items():
                if code not in stock or not _is_int(qty) or qty <= 0:
                    raise ValidationError(f"Заявка {rid}: неверный материал или количество в shortages для «{code}»")
            rows.append({"id": rid, "status": status, "shortages": dict(lack)})
        return cls(rows, dict(stock))

    def snapshot(self):
        return {"requests": self.requests, "free_stock": self.free_stock}

    def details(self):
        summary = {RESERVED: 0, WAITING: 0, CANCELLED: 0, "total": len(self.requests)}
        for row in self.requests:
            summary[row["status"]] += 1
        return {**self.snapshot(), "read_only": True, "summary": summary}


@dataclass
class Session:
    """Состояние одного рабочего набора (хранится в памяти).

    Откат реализован пересборкой: исходный набор + список выполненных отмен без последней.
    Расчёт детерминирован, поэтому результат отката точно совпадает с состоянием до отмены.
    """

    stock: dict[str, int] = field(default_factory=dict)          # исходные остатки
    requests: dict[str, dict] = field(default_factory=dict)      # id -> {id, priority, items}
    status: dict[str, str] = field(default_factory=dict)         # id -> reserved|waiting|cancelled
    shortages: dict[str, dict[str, int]] = field(default_factory=dict)
    inventory: WarehouseInventory = field(init=False)
    source: dict = field(default_factory=dict)                   # проверенный исходный набор
    cancels: list[str] = field(default_factory=list)             # выполненные отмены по порядку
    history: list[dict] = field(default_factory=list)            # журнал для интерфейса (не в выгрузке)

    # ---- загрузка ----
    @classmethod
    def load(cls, data: Any) -> "Session":
        clean = validate(data)
        s = cls._build(clean)
        s._log("import", f"Загружен набор: заявок {len(s.requests)}, материалов {len(s.stock)}")
        return s

    @classmethod
    def _build(cls, clean: dict, cancels=(), config=None) -> "Session":
        s = cls(stock=dict(clean["stock"]), source=clean)
        s.requests = {r["id"]: r for r in clean["requests"]}
        s.inventory = WarehouseInventory(config if config is not None else single_warehouse(s.stock))
        s.status = {rid: WAITING for rid in s.requests}
        s.shortages = {rid: {} for rid in s.requests}
        s._allocate(list(s.requests))
        for rid in cancels:
            if s.status[rid] == WAITING:
                # После смены схемы ранее отменённой заявке могло бы не хватить материалов.
                s.status[rid] = CANCELLED
                s.shortages[rid] = {}
            else:
                s._apply_cancel(rid)
        s.cancels = list(cancels)
        return s

    @property
    def free(self):
        totals = dict.fromkeys(self.stock, 0)
        for items in self.inventory.free.values():
            for code, qty in items.items():
                totals[code] += qty
        return totals

    def reconfigured(self, data) -> "Session":
        config = validate_config(data, self.stock, self.requests)
        new = Session._build(self.source, self.cancels, config)
        new.history = self.history.copy()
        new._log("warehouses", "Пересчитаны резервы по складам", diff=new._diff(self._mark()))
        return new

    # ---- распределение ----
    def _order(self, ids) -> list[str]:
        return sorted(ids, key=lambda i: (self.requests[i]["priority"], _natural_key(i)))

    def _allocate(self, candidates: list[str]) -> None:
        """Пробует зарезервировать заявки-кандидаты в порядке приоритета. Только целиком."""
        for rid in self._order(candidates):
            lack = self.inventory.reserve(rid, self.requests[rid]["items"])
            self.status[rid] = WAITING if lack else RESERVED
            self.shortages[rid] = lack

    # ---- отмена ----
    def _apply_cancel(self, rid: str) -> None:
        if rid not in self.requests:
            raise ActionError(f"Заявка «{rid}» не найдена", 404)
        st = self.status[rid]
        if st == CANCELLED:
            raise ActionError(f"Заявка {rid} уже отменена", 409)
        if st != RESERVED:
            raise ActionError(f"У заявки {rid} нет действующего резерва (статус: {st}), отменять нечего", 409)
        self.inventory.release(rid)
        self.status[rid] = CANCELLED
        self.shortages[rid] = {}
        waiting = [i for i, s in self.status.items() if s == WAITING]
        self._allocate(waiting)

    def cancel(self, rid: str) -> None:
        before = self._mark()
        self._apply_cancel(rid)
        self.cancels.append(rid)
        d = self._diff(before)
        got = [c["id"] for c in d["changes"] if c["id"] != rid and c["to"] == RESERVED]
        text = f"Отменён резерв {rid}. " + (f"Получили резерв: {', '.join(got)}" if got else "Новых резервов нет")
        self._log("cancel", text, rid, d)

    def undo(self) -> None:
        """Откатывает последнюю отмену. Журнал не стирается: откат тоже записывается."""
        if not self.cancels:
            raise ActionError("Нет отмен, которые можно откатить", 409)
        before = self._mark()
        rid = self.cancels[-1]
        rebuilt = Session._build(self.source, self.cancels[:-1], self.inventory.config)
        self.status, self.shortages, self.inventory = rebuilt.status, rebuilt.shortages, rebuilt.inventory
        self.cancels = rebuilt.cancels
        d = self._diff(before)
        lost = [c["id"] for c in d["changes"] if c["id"] != rid and c["to"] == WAITING]
        text = f"Выполнен откат отмены {rid}" + (f". Снова ожидают: {', '.join(lost)}" if lost else "")
        self._log("undo", text, rid, d)

    def preview_cancel(self, rid: str) -> dict:
        """Что произойдёт при отмене - без изменения текущего состояния."""
        c = deepcopy(self)
        before = c._mark()
        c._apply_cancel(rid)  # бросит ActionError, если отменять нельзя
        d = c._diff(before)
        return {
            "request": rid,
            "released": dict(self.requests[rid]["items"]),
            "released_by_warehouse": self.inventory.supply(rid),
            "newly_reserved": [x["id"] for x in d["changes"] if x["id"] != rid and x["to"] == RESERVED],
            "still_waiting": [
                {"id": i, "shortages": dict(c.shortages[i])}
                for i in sorted(c.requests, key=_natural_key) if c.status[i] == WAITING
            ],
            "free_before": d["free_before"],
            "free_after": d["free_after"],
        }

    def fulfilment_options(self, rid: str) -> list[dict]:
        if rid not in self.requests:
            raise ActionError(f"Заявка «{rid}» не найдена", 404)
        if self.status[rid] != WAITING:
            raise ActionError("Поиск доступен для ожидающей заявки", 409)

        inv = self.inventory
        sources = inv.sources[inv.destination(rid)]
        missing = {}
        for code, qty in self.requests[rid]["items"].items():
            available = sum(inv.free[w].get(code, 0) for w in sources)
            if qty > available:
                missing[code] = qty - available

        waiting = self._order(i for i in self.requests if self.status[i] == WAITING)
        queue = waiting[:waiting.index(rid) + 1]
        options = []
        for donor, plan in inv.reservations.items():
            reachable = [items for origin, items in plan.items() if origin in sources]
            if any(sum(items.get(c, 0) for items in reachable) < need for c, need in missing.items()):
                continue
            # Только свободные остатки и записи резервов меняются при release/reserve.
            trial = copy(inv)
            trial.free = {w: items.copy() for w, items in inv.free.items()}
            trial.reservations = {donor: plan}
            trial.release(donor)
            for candidate in queue:
                trial.reserve(candidate, self.requests[candidate]["items"])
            if rid in trial.reservations:
                options.append({"request": donor, "priority": self.requests[donor]["priority"],
                                "released": dict(self.requests[donor]["items"])})
        return sorted(options, key=lambda o: (-o["priority"], _natural_key(o["request"])))

    # ---- журнал и сравнение состояний ----
    def _mark(self):
        return dict(self.status), dict(self.free)

    def _diff(self, before) -> dict:
        b_status, b_free = before
        changes = [
            {"id": rid, "from": b_status[rid], "to": self.status[rid]}
            for rid in sorted(self.requests, key=_natural_key) if b_status[rid] != self.status[rid]
        ]
        return {"changes": changes, "free_before": dict(b_free), "free_after": dict(self.free)}

    def _log(self, kind: str, text: str, request: str | None = None, diff: dict | None = None) -> None:
        self.history.append({
            "n": len(self.history) + 1,
            "type": kind,
            "time": time.strftime("%H:%M:%S"),
            "text": text,
            "request": request,
            "changes": diff["changes"] if diff else [],
            "free_before": diff["free_before"] if diff else None,
            "free_after": diff["free_after"] if diff else dict(self.free),
        })

    # ---- представление ----
    def snapshot(self) -> dict:
        """Формат выгрузки, совпадающий с эталонами: requests (по id), free_stock."""
        reqs = [
            {"id": rid, "status": self.status[rid], "shortages": dict(self.shortages[rid])}
            for rid in sorted(self.requests, key=_natural_key)
        ]
        return {"requests": reqs, "free_stock": self.free}

    def _holders(self) -> dict[tuple[str, str], list[dict]]:
        """Кто сейчас удерживает каждый материал (действующие резервы, в порядке обработки)."""
        holders = {}
        for rid in self._order(self.requests):
            for origin, items in self.inventory.reservations.get(rid, {}).items():
                for c, q in items.items():
                    holders.setdefault((origin, c), []).append(
                        {"id": rid, "priority": self.requests[rid]["priority"], "qty": q, "warehouse": origin})
        return holders

    def details(self) -> dict:
        """Расширенное представление для интерфейса (приоритет, состав, причины ожидания, журнал)."""
        order = {rid: n for n, rid in enumerate(self._order(self.requests), 1)}
        holders = self._holders()
        reqs = []
        for rid in sorted(self.requests, key=_natural_key):
            r = self.requests[rid]
            warehouse = self.inventory.destination(rid)
            sources = self.inventory.sources[warehouse]
            reasons = [
                {"material": c, "need": r["items"][c], "lack": lack,
                 "free": sum(self.inventory.free[w].get(c, 0) for w in sources),
                 "reachable_stock": sum(self.inventory.config["warehouses"][w].get(c, 0) for w in sources),
                 "holders": [h for w in sources for h in holders.get((w, c), [])]}
                for c, lack in self.shortages[rid].items()
            ] if self.status[rid] == WAITING else []
            reqs.append({
                "id": rid,
                "priority": r["priority"],
                "order": order[rid],
                "scheduledDate": r.get("scheduledDate"),
                "items": dict(r["items"]),
                "status": self.status[rid],
                "shortages": dict(self.shortages[rid]),
                "reasons": reasons,
                "warehouse": warehouse,
                "supply": self.inventory.supply(rid),
            })
        last = self.history[-1] if self.history else None
        return {
            "requests": reqs,
            "stock": dict(self.stock),
            "free_stock": self.free,
            "warehouse_config": self.inventory.config,
            "warehouse_free": self.inventory.free,
            "summary": {
                "total": len(reqs),
                RESERVED: sum(1 for s in self.status.values() if s == RESERVED),
                WAITING: sum(1 for s in self.status.values() if s == WAITING),
                CANCELLED: sum(1 for s in self.status.values() if s == CANCELLED),
            },
            "history": self.history,
            "can_undo": bool(self.cancels),
            "undo_target": self.cancels[-1] if self.cancels else None,
            "last_change": last if last and last["type"] in ("cancel", "undo", "warehouses") else None,
        }
