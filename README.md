# Система моніторингу рівня шуму (ESP32, Adafruit IO)

Курсовий проєкт з ПЗІР, варіант 18. Маршрут А (Wokwi). Прошивка має режим BLE (збирається, на залізі не запускалась).

## Вимоги

Python 3.11+, VS Code з PlatformIO та Wokwi, акаунт Adafruit IO з feeds:
`telemetry`, `noise-a`, `noise-b`, `command`, `ack`, `state`.

## Запуск

```powershell
python -m pip install -r requirements.txt
$env:AIO_USER = "<username>"
$env:AIO_KEY  = "<aio key>"
python processor.py      # обробник
python gateway.py        # шлюз Wokwi -> MQTT (симулятор має працювати)
python api.py            # панель http://127.0.0.1:8000
```

Прошивка: PlatformIO Build (esp32dev), потім `Ctrl+Shift+P` -> `Wokwi: Start Simulator`.
Для BLE-варіанта: `Build -e esp32ble`, `python gateway_ble.py`.

### Діагностичне керування рівнем шуму (у терміналі `gateway.py`)
* `A=70` — задати індекс `70` для зони A (`0..100`)
* `B=20` — задати індекс `20` для зони B (`0..100`)
* `AUTO` — повернутися до автоматичного читання АЦП

## Відтворюваний сценарій (шлюз і Wokwi вимкнути)

```powershell
python tools/inject.py scenario
```

## Тести

```powershell
python -m unittest discover -s tests -v
```

## Структура

- `src/main.cpp` - прошивка
- `core.py` - правило та валідація
- `processor.py` - обробник
- `gateway.py`, `gateway_ble.py` - шлюзи
- `api.py` - панель
- `tools/inject.py` - тестові сценарії
- `evidence/` - бази даних із прогонів (докази)

## Обмеження

Дані Wokwi змодельовані; BLE на реальній платі не перевірявся; секрети не зберігаються у коді.
