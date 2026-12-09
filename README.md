# robotank

Гусенична платформа: 2× GB37-3540 (12 В), 2× BTS7960, моторами керує Arduino Nano V3
або STM32F103 (Blue Pill), Raspberry Pi — «мозок», зв'язок з Pi по USB. Живлення — LiFePO4 4S.

## Структура

| Шлях | Що там |
|---|---|
| `firmware/wall_e_nano_v3/` | скетч Arduino IDE для Nano |
| `firmware/wall_e_stm32/` | той самий протокол на STM32 (PWM 20 кГц, OLED), див. README там |
| `firmware/oled_test/` | тест плати STM32 + OLED |
| `pi/` | Python-пакет `robot_pi`: клієнт протоколу, CLI `robot-tank`, десктопний GUI `wall-e-gui` |
| `docs/protocol.md` | підключення, протокол Nano ↔ Pi, калібрування |
| `ansible/` | підготовка Pi: пакети, udev `/dev/ttyTank`, venv з `robot_pi` |
| `.github/workflows/ci.yml` | збірка прошивки, ruff + pytest, тест GUI на macOS, syntax-check Ansible |

## Швидкий старт

**Прошивка** — відкрий в Arduino IDE `firmware/wall_e_nano_v3/wall_e_nano_v3.ino` (плата *Arduino Nano*)
або `firmware/wall_e_stm32/wall_e_stm32.ino` (налаштування — у `firmware/wall_e_stm32/README.md`).

**Pi (вручну):**

```bash
cd pi
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
robot-tank --port /dev/ttyUSB0 version
robot-tank status
robot-tank move 300 300 --hold 2
```

**Десктоп (macOS, також Linux/Windows) — GUI для керування й перевірки протоколу:**

```bash
cd pi
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[gui]"
wall-e-gui            # або: python -m robot_pi.gui
```

* Порт обирається зі списку (на macOS лише `/dev/cu.*`; контролери Nano/CH340 і STM32 позначені ★),
  можна вписати шлях вручну. Пункт «Симулятор» — спробувати без заліза.
* Керування: джойстик мишею, клавіші W/A/S/D або стрілки (з будь-якою розкладкою), вкладка «Гусениці»
  з окремими повзунками; «Макс. швидкість» обмежує все. `Esc` — `S`, пробіл — `X`.
  Поки рух ненульовий, `M` повторюється кожні 150 мс як keepalive; при втраті фокусу вікна танк зупиняється.
* «Команди протоколу» — кожна команда з `docs/protocol.md` з полями аргументів і відповіддю;
  внизу журнал обміну і поле для довільного рядка (з історією ↑/↓, без локальної перевірки довжини — видно `ERR LEN`).
* «Самоперевірка» проганяє всі команди та коди помилок, не рушаючи танк і не змінюючи налаштувань
  (A/D/T надсилаються з поточними значеннями з `C`; `B CAL`/`B RST` не чіпаються).
* Опитування `Q`/`B` скидає таймер failsafe — щоб перевірити `T`, зніми «Опитувати статус».

**Pi (Ansible):**

```bash
cd ansible
cp inventory.example.ini inventory.ini   # вкажи адресу Pi
ansible-playbook site.yml
```

Після цього контролер доступний як `/dev/ttyTank`, а CLI — у `~/.venvs/robotank/bin/robot-tank`.
Плата задається змінною `robot_mcu`: `nano` (типово, CH340 `1a86:7523`) або `stm32` (USB CDC `0483:5740`);
VID/PID — у `robot_mcu_usb_ids`.

## Розробка

* Зміни — у гілці, злиття в `main` через PR; CI має бути зеленим.
* `cd pi && ruff check . && ruff format . && pytest`
