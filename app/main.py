"""Flask-приложение: JSON API + раздача статического фронта. Сеанс хранится в памяти."""
import json
import pathlib
import threading

from flask import Flask, Response, jsonify, request, send_from_directory

from .engine import ActionError, SavedResult, Session, ValidationError
from .warehouses import WarehouseConfigError, validate_config

ROOT = pathlib.Path(__file__).resolve().parents[1]
STATIC = ROOT / "static"
DEMO = ROOT / "data" / "demo.json"

app = Flask(__name__, static_folder=None)
app.json.ensure_ascii = False
app.json.sort_keys = False

_lock = threading.Lock()
_session: Session | SavedResult | None = None


def _err(message: str, code: int = 400):
    return jsonify({"error": message}), code


def _working_set_required():
    if isinstance(_session, SavedResult):
        return _err("Открыт сохранённый результат. Для расчёта загрузите исходный набор с полем stock.", 409)
    return _err("Сначала загрузите набор данных", 409)


def _parse_body() -> object:
    """Достаёт JSON из тела запроса (сырой JSON или multipart-файл). Бросает ValidationError."""
    if request.files:
        raw = next(iter(request.files.values())).read()
    else:
        raw = request.get_data()
    if not raw or not raw.strip():
        raise ValidationError("Файл пуст")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValidationError("Файл должен быть в кодировке UTF-8")
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise ValidationError(f"Некорректный JSON: {e.msg} (строка {e.lineno}, столбец {e.colno})")


def _state():
    return jsonify({"loaded": True, **_session.details()})


def _load(data):
    """Подменяет сеанс только при успешной валидации - при ошибке прежний набор сохраняется."""
    global _session
    if isinstance(data, dict) and "free_stock" in data and "stock" not in data:
        _session = SavedResult.load(data)
    else:
        _session = Session.load(data)


@app.get("/api/state")
def state():
    with _lock:
        if _session is None:
            return jsonify({"loaded": False})
        return _state()


@app.post("/api/import")
def import_file():
    try:
        data = _parse_body()
        with _lock:
            _load(data)
            return _state()
    except ValidationError as e:
        return _err(str(e), 400)


@app.post("/api/demo")
def load_demo():
    with _lock:
        _load(json.loads(DEMO.read_text("utf-8")))
        return _state()


@app.post("/api/warehouses/validate")
@app.post("/api/warehouses")
def warehouse_settings():
    global _session
    with _lock:
        if not isinstance(_session, Session):
            return _working_set_required()
        try:
            data = _parse_body()
            if request.path.endswith("/validate"):
                return jsonify(validate_config(data, _session.stock, _session.requests))
            _session = _session.reconfigured(data)
            return _state()
        except (ValidationError, WarehouseConfigError) as e:
            return _err(str(e), 400)


@app.post("/api/requests/<path:rid>/cancel")
def cancel(rid: str):
    with _lock:
        if not isinstance(_session, Session):
            return _working_set_required()
        try:
            target = request.args.get("for_request")
            if target is not None and target not in _session.preview_cancel(rid)["newly_reserved"]:
                return _err("Расчёт изменился. Повторите поиск варианта для заявки.", 409)
            _session.cancel(rid)
        except ActionError as e:
            return _err(str(e), e.code)
        return _state()


@app.post("/api/reset")
def reset():
    """Закрывает текущий набор (возврат на стартовый экран)."""
    global _session
    with _lock:
        _session = None
    return jsonify({"loaded": False})


@app.get("/api/demo-file")
def demo_file():
    return send_from_directory(DEMO.parent, DEMO.name, as_attachment=True, download_name="demo.json")


@app.get("/api/requests/<path:rid>/fulfilment-options")
def fulfilment_options(rid: str):
    with _lock:
        if not isinstance(_session, Session):
            return _working_set_required()
        try:
            return jsonify({"options": _session.fulfilment_options(rid)})
        except ActionError as e:
            return _err(str(e), e.code)


@app.get("/api/requests/<path:rid>/preview-cancel")
def preview_cancel(rid: str):
    with _lock:
        if not isinstance(_session, Session):
            return _working_set_required()
        try:
            return jsonify(_session.preview_cancel(rid))
        except ActionError as e:
            return _err(str(e), e.code)


@app.post("/api/undo")
def undo():
    with _lock:
        if not isinstance(_session, Session):
            return _working_set_required()
        try:
            _session.undo()
        except ActionError as e:
            return _err(str(e), e.code)
        return _state()


@app.get("/api/export")
def export():
    with _lock:
        if _session is None:
            return _err("Нет данных для выгрузки: сначала загрузите набор", 409)
        body = json.dumps(_session.snapshot(), ensure_ascii=False, indent=2)
    return Response(
        body + "\n",
        mimetype="application/json; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="result.json"'},
    )


@app.get("/")
def index():
    return send_from_directory(STATIC, "index.html")


@app.get("/<path:path>")
def assets(path: str):
    return send_from_directory(STATIC, path)
