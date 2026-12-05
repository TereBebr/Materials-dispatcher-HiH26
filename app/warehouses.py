"""Остатки и планирование прямых поставок для одного рабочего набора."""
from copy import deepcopy


class WarehouseConfigError(ValueError):
    pass


def single_warehouse(stock):
    return {"default_warehouse": "Основной", "warehouses": {"Основной": dict(stock)},
            "destinations": {}, "routes": []}


def validate_config(config, stock, requests):
    if not isinstance(config, dict):
        raise WarehouseConfigError("Настройки складов должны быть JSON-объектом")
    warehouses = config.get("warehouses")
    if not isinstance(warehouses, dict) or not warehouses:
        raise WarehouseConfigError("Укажите хотя бы один склад в warehouses")
    totals = dict.fromkeys(stock, 0)
    for name, items in warehouses.items():
        if not name.strip() or not isinstance(items, dict):
            raise WarehouseConfigError("Для каждого склада укажите название и остатки")
        for code, qty in items.items():
            if code not in stock:
                raise WarehouseConfigError(f"Склад «{name}»: в основном наборе нет материала «{code}»")
            if type(qty) is not int or qty < 0:
                raise WarehouseConfigError(f"Склад «{name}», {code}: остаток должен быть целым числом от нуля")
            totals[code] += qty
    for code, total in totals.items():
        if total != stock[code]:
            raise WarehouseConfigError(f"{code}: распределено {total}, в основном файле {stock[code]}")

    def known(name):
        return isinstance(name, str) and name in warehouses

    default = config.get("default_warehouse")
    if not known(default):
        raise WarehouseConfigError("Выберите существующий склад выдачи по умолчанию")
    destinations = config.get("destinations", {})
    if not isinstance(destinations, dict):
        raise WarehouseConfigError("Поле destinations должно сопоставлять номера заявок со складами")
    for rid, name in destinations.items():
        if rid not in requests or not known(name):
            raise WarehouseConfigError(f"Назначение «{rid}»: неизвестная заявка или склад")
    routes = config.get("routes", [])
    if not isinstance(routes, list):
        raise WarehouseConfigError("Поле routes должно быть списком маршрутов")
    seen = set()
    for route in routes:
        if not isinstance(route, dict):
            raise WarehouseConfigError("Для маршрута нужны поля from, to и minutes")
        origin, dest, minutes = (route.get(k) for k in ("from", "to", "minutes"))
        if not known(origin) or not known(dest) or origin == dest:
            raise WarehouseConfigError("Маршрут должен соединять два разных существующих склада")
        if type(minutes) is not int or minutes <= 0:
            raise WarehouseConfigError(f"{origin} → {dest}: укажите целое положительное время в минутах")
        if (origin, dest) in seen:
            raise WarehouseConfigError(f"Маршрут {origin} → {dest} указан дважды")
        seen.add((origin, dest))
    return {"warehouses": deepcopy(warehouses), "default_warehouse": default,
            "destinations": dict(destinations), "routes": deepcopy(routes)}


class WarehouseInventory:
    def __init__(self, config):
        self.config = config
        self.free = deepcopy(config["warehouses"])
        self.reservations = {}
        self.sources = {name: {name: 0} for name in self.free}
        for route in sorted(config["routes"], key=lambda r: (r["minutes"], r["from"])):
            self.sources[route["to"]][route["from"]] = route["minutes"]

    def destination(self, rid):
        return self.config["destinations"].get(rid, self.config["default_warehouse"])

    def reserve(self, rid, items):
        """Списывает материал с конкретных складов только после подбора всей заявки."""
        plan = {}
        shortages = {}
        for code, need in items.items():
            remaining = need
            for origin in self.sources[self.destination(rid)]:
                qty = min(remaining, self.free[origin].get(code, 0))
                if qty:
                    plan.setdefault(origin, {})[code] = qty
                    remaining -= qty
                if not remaining:
                    break
            if remaining:
                shortages[code] = remaining
        if not shortages:
            for origin, amounts in plan.items():
                for code, qty in amounts.items():
                    self.free[origin][code] -= qty
            self.reservations[rid] = plan
        return shortages

    def release(self, rid):
        for origin, items in self.reservations.pop(rid).items():
            for code, qty in items.items():
                self.free[origin][code] += qty

    def supply(self, rid):
        dest = self.destination(rid)
        plan = self.reservations.get(rid, {})
        return [{"from": origin, "to": dest, "minutes": minutes, "items": plan[origin]}
                for origin, minutes in self.sources[dest].items() if origin in plan]
