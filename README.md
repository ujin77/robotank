# robotank

Гусенична платформа (wall_e): 2× GB37-3540 (12 В), 2× BTS7960, Arduino Nano V3 керує моторами,
Raspberry Pi — «мозок», зв'язок Nano ↔ Pi по USB. Живлення — LiFePO4 4S.
Окремо в роботі плата STM32 (Blue Pill) з OLED-дисплеєм — поки що лише тестовий скетч.

## Структура

| Шлях | Що там |
|---|---|
| `firmware/wall_e_nano_v3/` | прошивка моторів для Nano (`tank_fw.ino`) |
| `firmware/wall_e_stm32/` | Blue Pill STM32F103 + OLED SSD1306: тестовий скетч `oled_test.ino` |
| `pi/` | Python-пакет `robot_pi`: клієнт протоколу + CLI `robot-tank` |
| `docs/protocol.md` | підключення, протокол Nano ↔ Pi, калібрування |
| `ansible/` | підготовка Pi: пакети, udev `/dev/ttyNano`, venv з `robot_pi` |
| `.github/workflows/ci.yml` | збірка прошивки Nano (див. примітку нижче), ruff + pytest, syntax-check Ansible |

## Швидкий старт

**Прошивка Nano** — `firmware/wall_e_nano_v3/tank_fw.ino`, плата *Arduino Nano*,
деталі в [`firmware/wall_e_nano_v3/README.md`](firmware/wall_e_nano_v3/README.md).

**STM32 (OLED-тест)** — `firmware/wall_e_stm32/oled_test.ino`,
деталі в [`firmware/wall_e_stm32/README.md`](firmware/wall_e_stm32/README.md).

> Arduino IDE / `arduino-cli` вимагають, щоб папка скетчу й головний `.ino` мали однакову назву.
> Зараз це не так для обох скетчів (`wall_e_nano_v3/tank_fw.ino`, `wall_e_stm32/oled_test.ino`):
> IDE при відкритті запропонує перенести файл у папку з назвою файлу, а `arduino-cli compile <папка>`
> не знайде скетч. З тієї ж причини CI (`ci.yml` досі дивиться на `firmware/tank_fw/`) зараз
> пропускає збірку прошивки.

**Pi (вручну):**

```bash
cd pi
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
robot-tank --port /dev/ttyUSB0 version
robot-tank status
robot-tank move 300 300 --hold 2
```

**Pi (Ansible):**

```bash
cd ansible
cp inventory.example.ini inventory.ini   # вкажи адресу Pi
ansible-playbook site.yml
```

Після цього Nano доступна як `/dev/ttyNano` (типово CH340 `1a86:7523`; для FTDI зміни
`robot_nano_usb_vendor/product`), а CLI — у `~/.venvs/robotank/bin/robot-tank`.

## Розробка

* Зміни — у гілці, злиття в `main` через PR; CI має бути зеленим.
* `cd pi && ruff check . && ruff format . && pytest`
